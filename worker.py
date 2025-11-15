"""
Worker process implementation with command execution and retry logic.
"""

import subprocess
import time
import signal
import threading
import uuid
from datetime import datetime, timedelta
from typing import Optional
import logging

from .models import Job, JobState
from .storage import JobStorage
from .config import get_config


class Worker:
    """Worker process that executes jobs with retry logic."""
    
    def __init__(self, worker_id: Optional[str] = None, storage: Optional[JobStorage] = None):
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.storage = storage or JobStorage()
        self.config = get_config()
        self.running = False
        self.current_job = None
        self.shutdown_event = threading.Event()
        
        # Set up logging
        self.logger = logging.getLogger(f"queuectl.worker.{self.worker_id}")
        
        # Set up signal handlers for graceful shutdown (only on supported platforms)
        try:
            signal.signal(signal.SIGINT, self._signal_handler)
            if hasattr(signal, 'SIGTERM'):
                signal.signal(signal.SIGTERM, self._signal_handler)
        except (ValueError, OSError):
            # Signal handling may not be available in all contexts
            pass
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully."""
        self.logger.info(f"Received signal {signum}, initiating graceful shutdown...")
        self.shutdown()
    
    def start(self):
        """Start the worker process."""
        self.logger.info(f"Starting worker {self.worker_id}")
        self.running = True
        
        try:
            while self.running and not self.shutdown_event.is_set():
                try:
                    # Clean up stale jobs
                    self.storage.cleanup_stale_jobs(self.config.worker_timeout_seconds)
                    
                    # Try to claim a job
                    job = self.storage.claim_job(self.worker_id)
                    
                    if job:
                        self.current_job = job
                        self._process_job(job)
                        self.current_job = None
                    else:
                        # No jobs available, wait before polling again
                        time.sleep(self.config.poll_interval_seconds)
                
                except Exception as e:
                    self.logger.error(f"Error in worker loop: {e}")
                    time.sleep(self.config.poll_interval_seconds)
        
        finally:
            self._cleanup()
            self.logger.info(f"Worker {self.worker_id} stopped")
    
    def shutdown(self):
        """Shutdown the worker gracefully."""
        self.running = False
        self.shutdown_event.set()
        
        # If we have a current job, release it
        if self.current_job:
            self.logger.info(f"Releasing current job {self.current_job.id}")
            self.storage.release_job(self.current_job.id, self.worker_id)
    
    def _cleanup(self):
        """Cleanup worker resources."""
        if self.current_job:
            self.storage.release_job(self.current_job.id, self.worker_id)
    
    def _process_job(self, job: Job):
        """Process a single job."""
        self.logger.info(f"Processing job {job.id}: {job.command}")
        
        try:
            # Execute the command
            success, error_msg = self._execute_command(job.command)
            
            if success:
                # Job completed successfully
                job.update_state(JobState.COMPLETED)
                # Clear worker_id since job is done
                if hasattr(job, 'worker_id'):
                    job.worker_id = None
                self.storage.update_job(job)
                self.logger.info(f"Job {job.id} completed successfully")
            else:
                # Job failed
                self._handle_job_failure(job, error_msg)
        
        except Exception as e:
            # Unexpected error during job processing
            error_msg = f"Unexpected error: {str(e)}"
            self._handle_job_failure(job, error_msg)
        
        finally:
            # Only release if job is still processing (not completed/failed)
            current_job = self.storage.get_job(job.id)
            if current_job and current_job.state == JobState.PROCESSING:
                self.storage.release_job(job.id, self.worker_id)
    
    def _execute_command(self, command: str):
        """
        Execute a shell command and return success status and error message.
        
        Returns:
            tuple: (success, error_message)
        """
        try:
            # Use shell=True to allow complex commands
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=self.config.worker_timeout_seconds
            )
            
            if result.returncode == 0:
                return True, None
            else:
                error_msg = f"Command failed with exit code {result.returncode}"
                if result.stderr:
                    error_msg += f": {result.stderr.strip()}"
                return False, error_msg
        
        except subprocess.TimeoutExpired:
            return False, f"Command timed out after {self.config.worker_timeout_seconds} seconds"
        
        except FileNotFoundError:
            return False, "Command not found"
        
        except Exception as e:
            return False, f"Execution error: {str(e)}"
    
    def _handle_job_failure(self, job: Job, error_msg: str):
        """Handle job failure with retry logic."""
        job.increment_attempts()
        job.update_state(JobState.FAILED, error_msg)
        
        self.logger.warning(f"Job {job.id} failed (attempt {job.attempts}/{job.max_retries}): {error_msg}")
        
        if job.should_retry():
            # Calculate backoff delay
            delay_seconds = self._calculate_backoff_delay(job.attempts)
            job.next_retry_at = datetime.utcnow() + timedelta(seconds=delay_seconds)
            
            self.logger.info(f"Job {job.id} will be retried in {delay_seconds} seconds")
            # Clear worker_id so it can be picked up again
            if hasattr(job, 'worker_id'):
                job.worker_id = None
            self.storage.update_job(job)
        else:
            # Move to Dead Letter Queue
            job.update_state(JobState.DEAD)
            # Clear worker_id since job is done
            if hasattr(job, 'worker_id'):
                job.worker_id = None
            self.storage.update_job(job)
            self.logger.error(f"Job {job.id} moved to Dead Letter Queue after {job.attempts} attempts")
    
    def _calculate_backoff_delay(self, attempt: int) -> int:
        """Calculate exponential backoff delay."""
        delay = int(self.config.backoff_base ** attempt)
        return min(delay, self.config.max_backoff_seconds)


def run_worker(worker_id: Optional[str] = None, db_path: Optional[str] = None):
    """Run a worker process."""
    # Set up logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Create storage with custom path if provided
    storage = JobStorage(db_path) if db_path else JobStorage()
    
    # Create and start worker
    worker = Worker(worker_id, storage)
    
    try:
        worker.start()
    except KeyboardInterrupt:
        worker.shutdown()
    except Exception as e:
        logging.error(f"Worker crashed: {e}")
        worker.shutdown()
        raise