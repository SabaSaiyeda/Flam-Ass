"""
Persistent storage for jobs using SQLite with proper locking mechanisms.
"""

import sqlite3
import json
import threading
from typing import List, Optional, Dict, Any
from contextlib import contextmanager
from datetime import datetime
import os

from .models import Job, JobState


class JobStorage:
    """SQLite-based job storage with thread safety and locking."""
    
    def __init__(self, db_path: str = "queuectl.db"):
        self.db_path = db_path
        self.lock = threading.RLock()
        self._init_database()
    
    def _init_database(self):
        """Initialize the database schema."""
        with self.get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    command TEXT NOT NULL,
                    state TEXT NOT NULL,
                    attempts INTEGER DEFAULT 0,
                    max_retries INTEGER DEFAULT 3,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_error TEXT,
                    next_retry_at TEXT,
                    worker_id TEXT
                )
            """)
            
            # Create index for efficient querying
            conn.execute("CREATE INDEX IF NOT EXISTS idx_state ON jobs(state)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_next_retry ON jobs(next_retry_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_worker ON jobs(worker_id)")
            conn.commit()
    
    @contextmanager
    def get_connection(self):
        """Get a database connection with proper locking."""
        with self.lock:
            conn = sqlite3.connect(self.db_path, timeout=30.0)
            conn.row_factory = sqlite3.Row
            # Enable WAL mode for better concurrency
            conn.execute("PRAGMA journal_mode=WAL")
            try:
                yield conn
            finally:
                conn.close()
    
    def add_job(self, job: Job) -> bool:
        """Add a new job to the storage."""
        try:
            with self.get_connection() as conn:
                job_data = job.to_dict()
                conn.execute("""
                    INSERT INTO jobs (
                        id, command, state, attempts, max_retries,
                        created_at, updated_at, last_error, next_retry_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    job_data["id"],
                    job_data["command"],
                    job_data["state"],
                    job_data["attempts"],
                    job_data["max_retries"],
                    job_data["created_at"],
                    job_data["updated_at"],
                    job_data["last_error"],
                    job_data["next_retry_at"]
                ))
                conn.commit()
                return True
        except sqlite3.IntegrityError:
            return False
    
    def get_job(self, job_id: str) -> Optional[Job]:
        """Get a job by ID."""
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row:
                return self._row_to_job(row)
            return None
    
    def update_job(self, job: Job) -> bool:
        """Update an existing job."""
        job_data = job.to_dict()
        with self.get_connection() as conn:
            cursor = conn.execute("""
                UPDATE jobs SET
                    command = ?, state = ?, attempts = ?, max_retries = ?,
                    updated_at = ?, last_error = ?, next_retry_at = ?, worker_id = ?
                WHERE id = ?
            """, (
                job_data["command"],
                job_data["state"],
                job_data["attempts"],
                job_data["max_retries"],
                job_data["updated_at"],
                job_data["last_error"],
                job_data["next_retry_at"],
                getattr(job, 'worker_id', None),
                job_data["id"]
            ))
            conn.commit()
            return cursor.rowcount > 0
    
    def get_jobs_by_state(self, state: JobState) -> List[Job]:
        """Get all jobs with a specific state."""
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE state = ? ORDER BY created_at",
                (state.value,)
            ).fetchall()
            return [self._row_to_job(row) for row in rows]
    
    def get_all_jobs(self) -> List[Job]:
        """Get all jobs."""
        with self.get_connection() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
            return [self._row_to_job(row) for row in rows]
    
    def claim_job(self, worker_id: str) -> Optional[Job]:
        """Atomically claim a job for processing."""
        with self.get_connection() as conn:
            # Start a transaction
            conn.execute("BEGIN IMMEDIATE")
            
            try:
                # Find an available job
                row = conn.execute("""
                    SELECT * FROM jobs 
                    WHERE (
                        state = 'pending' 
                        OR (state = 'failed' AND attempts < max_retries)
                    )
                    AND (worker_id IS NULL OR worker_id = '')
                    AND (next_retry_at IS NULL or next_retry_at <= ?)
                    ORDER BY created_at
                    LIMIT 1
                """, (datetime.utcnow().isoformat() + "Z",)).fetchone()
                
                if not row:
                    conn.rollback()
                    return None
                
                # Claim the job
                job_id = row["id"]
                conn.execute("""
                    UPDATE jobs SET 
                        state = 'processing', 
                        worker_id = ?,
                        updated_at = ?
                    WHERE id = ? AND (worker_id IS NULL OR worker_id = '')
                """, (worker_id, datetime.utcnow().isoformat() + "Z", job_id))
                
                # Verify we got the lock
                if conn.execute("SELECT changes()").fetchone()[0] == 0:
                    conn.rollback()
                    return None
                
                conn.commit()
                
                # Return the updated job
                updated_row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
                job = self._row_to_job(updated_row)
                job.worker_id = worker_id
                return job
                
            except Exception:
                conn.rollback()
                raise
    
    def release_job(self, job_id: str, worker_id: str):
        """Release a job from worker ownership."""
        with self.get_connection() as conn:
            conn.execute("""
                UPDATE jobs SET 
                    worker_id = NULL,
                    state = CASE 
                        WHEN state = 'processing' THEN 'pending'
                        ELSE state
                    END,
                    updated_at = ?
                WHERE id = ? AND (worker_id = ? OR worker_id IS NULL)
            """, (datetime.utcnow().isoformat() + "Z", job_id, worker_id))
            conn.commit()
    
    def delete_job(self, job_id: str) -> bool:
        """Delete a job from storage."""
        with self.get_connection() as conn:
            cursor = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            conn.commit()
            return cursor.rowcount > 0
    
    def clear_jobs(self, state: Optional[JobState] = None) -> int:
        """Clear jobs, optionally filtered by state."""
        with self.get_connection() as conn:
            if state:
                cursor = conn.execute("DELETE FROM jobs WHERE state = ?", (state.value,))
            else:
                cursor = conn.execute("DELETE FROM jobs")
            conn.commit()
            return cursor.rowcount
    
    def get_stats(self) -> Dict[str, int]:
        """Get job statistics."""
        with self.get_connection() as conn:
            stats = {}
            for state in JobState:
                count = conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE state = ?", 
                    (state.value,)
                ).fetchone()[0]
                stats[state.value] = count
            
            stats['total'] = sum(stats.values())
            return stats
    
    def _row_to_job(self, row) -> Job:
        """Convert database row to Job object."""
        job_data = {
            "id": row["id"],
            "command": row["command"],
            "state": row["state"],
            "attempts": row["attempts"],
            "max_retries": row["max_retries"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_error": row["last_error"],
            "next_retry_at": row["next_retry_at"]
        }
        
        job = Job.from_dict(job_data)
        if row["worker_id"]:
            job.worker_id = row["worker_id"]
        return job
    
    def cleanup_stale_jobs(self, timeout_seconds: int = 300):
        """Clean up jobs that have been processing for too long."""
        cutoff_time = (datetime.utcnow().timestamp() - timeout_seconds)
        cutoff_iso = datetime.fromtimestamp(cutoff_time).isoformat() + "Z"
        
        with self.get_connection() as conn:
            cursor = conn.execute("""
                UPDATE jobs SET 
                    state = 'pending',
                    worker_id = NULL,
                    updated_at = ?
                WHERE state = 'processing' AND updated_at < ?
            """, (datetime.utcnow().isoformat() + "Z", cutoff_iso))
            conn.commit()
            return cursor.rowcount