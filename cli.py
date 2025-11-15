"""
Main CLI interface for queuectl.
"""

import argparse
import sys
import json
from datetime import datetime
from typing import Optional

from .models import Job, JobState
from .storage import JobStorage
from .worker import run_worker
from .config import get_config, update_config, QueueConfig


def format_job_table(jobs: list[Job]) -> str:
    """Format jobs as a table."""
    if not jobs:
        return "No jobs found."
    
    # Calculate column widths
    id_width = max(8, max(len(job.id[:8]) for job in jobs))
    cmd_width = max(20, max(len(job.command[:50]) for job in jobs))
    state_width = max(10, max(len(job.state.value) for job in jobs))
    
    # Header
    header = f"{'ID':<{id_width}} {'Command':<{cmd_width}} {'State':<{state_width}} {'Attempts':<8} {'Created':<19}"
    separator = "-" * len(header)
    
    lines = [header, separator]
    
    # Job rows
    for job in jobs:
        job_id = job.id[:8]
        command = job.command[:50] + "..." if len(job.command) > 50 else job.command
        created = job.created_at.strftime("%Y-%m-%d %H:%M:%S")
        
        line = f"{job_id:<{id_width}} {command:<{cmd_width}} {job.state.value:<{state_width}} {job.attempts:<8} {created:<19}"
        lines.append(line)
    
    return "\n".join(lines)


def cmd_add(args):
    """Add a new job to the queue."""
    storage = JobStorage(args.db or get_config().db_path)
    
    job = Job(
        command=args.command,
        max_retries=args.retries or get_config().default_max_retries
    )
    
    if storage.add_job(job):
        print(f"Job added successfully: {job.id}")
        if args.json:
            print(json.dumps(job.to_dict(), indent=2))
    else:
        print(f"Failed to add job (job ID {job.id} already exists)", file=sys.stderr)
        sys.exit(1)


def _fix_powershell_json(json_str: str) -> str:
    """Fix JSON string that was mangled by PowerShell quote handling."""
    # Check if it looks like mangled JSON (has curly braces but no quotes around keys)
    if json_str.startswith('{') and json_str.endswith('}') and ':' in json_str:
        # Simple heuristic: if we don't have quoted keys, it's probably mangled
        if not ('"id"' in json_str or "'id'" in json_str):
            # Try to fix common PowerShell mangling
            # Replace unquoted keys and values with quoted versions
            import re
            # Pattern to match key:value pairs where key and value are unquoted
            fixed = re.sub(r'([a-zA-Z_][a-zA-Z0-9_-]*):([^,}]+)', r'"\1":"\2"', json_str)
            # Clean up any extra quotes around already quoted strings
            fixed = re.sub(r'""([^"]+)""', r'"\1"', fixed)
            return fixed
    return json_str


def cmd_enqueue(args):
    """Add a new job using JSON specification or simple command."""
    storage = JobStorage(args.db or get_config().db_path)
    
    job_spec = args.job_spec
    
    # Try to parse as JSON first
    try:
        # First attempt with original string
        job_data = json.loads(job_spec)
    except json.JSONDecodeError:
        try:
            # Try to fix PowerShell mangled JSON
            fixed_json = _fix_powershell_json(job_spec)
            job_data = json.loads(fixed_json)
        except json.JSONDecodeError:
            # Treat as simple command string
            job = Job(
                command=job_spec,
                max_retries=get_config().default_max_retries
            )
            
            if storage.add_job(job):
                print(f"Job enqueued successfully: {job.id}")
                if args.json:
                    print(json.dumps(job.to_dict(), indent=2))
            else:
                print(f"Failed to enqueue job (job ID {job.id} already exists)", file=sys.stderr)
                sys.exit(1)
            return
    
    # Ensure we have a command field
    if "command" not in job_data:
        print("JSON job specification must include a 'command' field", file=sys.stderr)
        sys.exit(1)
    
    job = Job(
        command=job_data["command"],
        job_id=job_data.get("id"),
        max_retries=job_data.get("max_retries", get_config().default_max_retries)
    )
    
    if storage.add_job(job):
        print(f"Job enqueued successfully: {job.id}")
        if args.json:
            print(json.dumps(job.to_dict(), indent=2))
    else:
        print(f"Failed to enqueue job (job ID {job.id} already exists)", file=sys.stderr)
        sys.exit(1)


def cmd_list(args):
    """List jobs in the queue."""
    storage = JobStorage(args.db or get_config().db_path)
    
    if args.state:
        try:
            state = JobState(args.state)
            jobs = storage.get_jobs_by_state(state)
        except ValueError:
            print(f"Invalid state: {args.state}", file=sys.stderr)
            print(f"Valid states: {', '.join(s.value for s in JobState)}", file=sys.stderr)
            sys.exit(1)
    else:
        jobs = storage.get_all_jobs()
    
    if args.json:
        job_data = [job.to_dict() for job in jobs]
        print(json.dumps(job_data, indent=2))
    else:
        print(format_job_table(jobs))


def cmd_status(args):
    """Show queue status and statistics."""
    storage = JobStorage(args.db or get_config().db_path)
    stats = storage.get_stats()
    
    if args.json:
        print(json.dumps(stats, indent=2))
    else:
        print("Queue Status:")
        print(f"  Total jobs: {stats['total']}")
        for state in JobState:
            count = stats.get(state.value, 0)
            print(f"  {state.value.capitalize()}: {count}")


def cmd_worker(args):
    """Enhanced worker process management."""
    
    if hasattr(args, 'worker_command') and args.worker_command == "start":
        # Workers always run in background by default for better UX
        background = True  # Always use background mode
        count = getattr(args, 'count', 1)
        
        if background:
            # Start workers in background processes
            import subprocess
            import sys
            import os
            
            print(f"Starting {count} background worker(s)...")
            
            for i in range(count):
                worker_id = f"{args.worker_id or 'worker'}-{i+1}"
                
                # Create background process
                cmd = [
                    sys.executable, 
                    os.path.join(os.path.dirname(__file__), '..', 'queuectl.py'),
                    'worker', 'run-single',
                    '--worker-id', worker_id
                ]
                
                if args.db:
                    cmd.extend(['--db', args.db])
                
                # Start process in background (detached)
                if os.name == 'nt':  # Windows
                    proc = subprocess.Popen(
                        cmd,
                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL
                    )
                else:  # Unix-like
                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        preexec_fn=os.setsid
                    )
                
                print(f"Started background worker: {worker_id} (PID: {proc.pid})")
                
                # Store worker info for management
                _store_worker_info(worker_id, proc.pid)

    
    elif hasattr(args, 'worker_command') and args.worker_command == "stop":
        # Stop background workers
        _stop_background_workers()
    
    elif hasattr(args, 'worker_command') and args.worker_command == "list":
        # List running workers
        _list_running_workers()
    
    elif hasattr(args, 'worker_command') and args.worker_command == "run-single":
        # Internal command for background workers
        cmd_worker_legacy(args)
    
    else:
        # Default behavior
        cmd_worker_legacy(args)


def _store_worker_info(worker_id, pid):
    """Store worker information for management."""
    import os
    import json
    
    worker_file = os.path.join(os.path.expanduser("~"), ".queuectl_workers.json")
    
    try:
        if os.path.exists(worker_file):
            with open(worker_file, 'r') as f:
                workers = json.load(f)
        else:
            workers = {}
        
        workers[worker_id] = {
            "pid": pid,
            "started": datetime.now().isoformat()
        }
        
        with open(worker_file, 'w') as f:
            json.dump(workers, f, indent=2)
    except Exception:
        pass  # Ignore errors in worker tracking


def _stop_background_workers():
    """Stop all background workers."""
    import os
    import json
    import signal
    
    worker_file = os.path.join(os.path.expanduser("~"), ".queuectl_workers.json")
    
    if not os.path.exists(worker_file):
        print("No background workers found.")
        return
    
    try:
        with open(worker_file, 'r') as f:
            workers = json.load(f)
        
        if not workers:
            print("No background workers found.")
            return
        
        stopped_count = 0
        for worker_id, info in workers.items():
            pid = info['pid']
            try:
                if os.name == 'nt':  # Windows
                    import subprocess
                    subprocess.run(['taskkill', '/F', '/PID', str(pid)], 
                                 capture_output=True, check=True)
                else:  # Unix-like
                    os.kill(pid, signal.SIGTERM)
                
                print(f"Stopped worker: {worker_id} (PID: {pid})")
                stopped_count += 1
            except (ProcessLookupError, subprocess.CalledProcessError):
                print(f"Worker {worker_id} (PID: {pid}) not running")
        
        # Clear worker file
        os.remove(worker_file)
        print(f"Stopped {stopped_count} background worker(s).")
        
    except Exception as e:
        print(f"Error stopping workers: {e}", file=sys.stderr)


def _list_running_workers():
    """List currently running workers."""
    import os
    import json
    import psutil
    
    worker_file = os.path.join(os.path.expanduser("~"), ".queuectl_workers.json")
    
    if not os.path.exists(worker_file):
        print("No background workers found.")
        return
    
    try:
        with open(worker_file, 'r') as f:
            workers = json.load(f)
        
        if not workers:
            print("No background workers found.")
            return
        
        print("Running Background Workers:")
        print(f"{'Worker ID':<20} {'PID':<8} {'Status':<10} {'Started':<20}")
        print("-" * 70)
        
        active_workers = {}
        for worker_id, info in workers.items():
            pid = info['pid']
            try:
                # Check if process is still running
                if os.name == 'nt':  # Windows
                    import subprocess
                    result = subprocess.run(['tasklist', '/FI', f'PID eq {pid}'], 
                                          capture_output=True, text=True)
                    is_running = str(pid) in result.stdout
                else:  # Unix-like
                    try:
                        process = psutil.Process(pid)
                        is_running = process.is_running()
                    except psutil.NoSuchProcess:
                        is_running = False
                
                status = "Running" if is_running else "Stopped"
                started = info.get('started', 'Unknown')[:19]  # Truncate timestamp
                
                print(f"{worker_id:<20} {pid:<8} {status:<10} {started:<20}")
                
                if is_running:
                    active_workers[worker_id] = info
            
            except Exception:
                print(f"{worker_id:<20} {pid:<8} {'Error':<10} {'Unknown':<20}")
        
        # Update worker file with only active workers
        with open(worker_file, 'w') as f:
            json.dump(active_workers, f, indent=2)
        
    except Exception as e:
        print(f"Error listing workers: {e}", file=sys.stderr)


def cmd_worker_legacy(args):
    """Run a single worker process (legacy behavior)."""
    try:
        run_worker(
            worker_id=args.worker_id,
            db_path=args.db or get_config().db_path
        )
    except KeyboardInterrupt:
        print("\nWorker stopped by user")
    except Exception as e:
        print(f"Worker error: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_clear(args):
    """Clear jobs from the queue."""
    storage = JobStorage(args.db or get_config().db_path)
    
    state = None
    if args.state:
        try:
            state = JobState(args.state)
        except ValueError:
            print(f"Invalid state: {args.state}", file=sys.stderr)
            print(f"Valid states: {', '.join(s.value for s in JobState)}", file=sys.stderr)
            sys.exit(1)
    
    if not args.force:
        if state:
            response = input(f"Are you sure you want to clear all {state.value} jobs? (y/N): ")
        else:
            response = input("Are you sure you want to clear ALL jobs? (y/N): ")
        
        if response.lower() not in ['y', 'yes']:
            print("Operation cancelled.")
            return
    
    count = storage.clear_jobs(state)
    
    if state:
        print(f"Cleared {count} {state.value} job(s)")
    else:
        print(f"Cleared {count} job(s)")


def cmd_config(args):
    """Manage configuration (legacy interface)."""
    config = get_config()
    
    if args.get:
        # Get configuration value
        if hasattr(config, args.get):
            value = getattr(config, args.get)
            if args.json:
                print(json.dumps({args.get: value}, indent=2))
            else:
                print(f"{args.get}: {value}")
        else:
            print(f"Unknown configuration key: {args.get}", file=sys.stderr)
            sys.exit(1)
    
    elif args.set:
        # Set configuration value
        key, value = args.set
        if not hasattr(config, key):
            print(f"Unknown configuration key: {key}", file=sys.stderr)
            sys.exit(1)
        
        # Try to convert value to the appropriate type
        current_value = getattr(config, key)
        try:
            if isinstance(current_value, bool):
                value = value.lower() in ['true', '1', 'yes', 'on']
            elif isinstance(current_value, int):
                value = int(value)
            elif isinstance(current_value, float):
                value = float(value)
            # str values don't need conversion
        except ValueError:
            print(f"Invalid value for {key}: {value}", file=sys.stderr)
            sys.exit(1)
        
        update_config(**{key: value})
        print(f"Configuration updated: {key} = {value}")
    
    else:
        # Show all configuration
        if args.json:
            print(json.dumps(config.to_dict(), indent=2))
        else:
            print("Current configuration:")
            for key, value in config.to_dict().items():
                print(f"  {key}: {value}")


def cmd_config_new(args):
    """Enhanced configuration management."""
    config = get_config()
    
    # Configuration key aliases
    key_aliases = {
        'max_retries': 'default_max_retries'
    }
    
    if args.config_command == "set":
        # Convert kebab-case to snake_case for internal use
        key = args.key.replace('-', '_')
        # Apply alias mapping
        key = key_aliases.get(key, key)
        value = args.value
        
        if not hasattr(config, key):
            print(f"Unknown configuration key: {key}", file=sys.stderr)
            print(f"Available keys: {', '.join(config.to_dict().keys())}", file=sys.stderr)
            sys.exit(1)
        
        # Try to convert value to the appropriate type
        current_value = getattr(config, key)
        try:
            if isinstance(current_value, bool):
                value = value.lower() in ['true', '1', 'yes', 'on']
            elif isinstance(current_value, int):
                value = int(value)
            elif isinstance(current_value, float):
                value = float(value)
            # str values don't need conversion
        except ValueError:
            print(f"Invalid value for {key}: {value}", file=sys.stderr)
            sys.exit(1)
        
        update_config(**{key: value})
        print(f"Configuration updated: {key} = {value}")
    
    elif args.config_command == "get":
        # Convert kebab-case to snake_case for internal use
        key = args.key.replace('-', '_')
        # Apply alias mapping
        key = key_aliases.get(key, key)
        
        if hasattr(config, key):
            value = getattr(config, key)
            if args.json:
                print(json.dumps({key: value}, indent=2))
            else:
                print(f"{key}: {value}")
        else:
            print(f"Unknown configuration key: {key}", file=sys.stderr)
            print(f"Available keys: {', '.join(config.to_dict().keys())}", file=sys.stderr)
            sys.exit(1)
    
    elif args.config_command == "list":
        # Show all configuration
        if args.json:
            print(json.dumps(config.to_dict(), indent=2))
        else:
            print("Current configuration:")
            for key, value in config.to_dict().items():
                # Convert to kebab-case for display
                display_key = key.replace('_', '-')
                print(f"  {display_key}: {value}")
    
    else:
        print("Configuration command not specified. Use 'set', 'get', or 'list'.", file=sys.stderr)
        sys.exit(1)


def cmd_get(args):
    """Get details of a specific job."""
    storage = JobStorage(args.db or get_config().db_path)
    
    job = storage.get_job(args.job_id)
    if not job:
        print(f"Job not found: {args.job_id}", file=sys.stderr)
        sys.exit(1)
    
    if args.json:
        print(json.dumps(job.to_dict(), indent=2))
    else:
        print(f"Job ID: {job.id}")
        print(f"Command: {job.command}")
        print(f"State: {job.state.value}")
        print(f"Attempts: {job.attempts}/{job.max_retries}")
        print(f"Created: {job.created_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print(f"Updated: {job.updated_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
        if job.last_error:
            print(f"Last Error: {job.last_error}")
        if job.next_retry_at:
            print(f"Next Retry: {job.next_retry_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")


def cmd_dlq(args):
    """Dead Letter Queue operations."""
    storage = JobStorage(args.db or get_config().db_path)
    
    if args.dlq_command == "list":
        # List DLQ jobs
        jobs = storage.get_jobs_by_state(JobState.DEAD)
        
        if args.json:
            job_data = [job.to_dict() for job in jobs]
            print(json.dumps(job_data, indent=2))
        else:
            print(format_job_table(jobs))
    
    elif args.dlq_command == "retry":
        # Retry a job from DLQ
        job = storage.get_job(args.job_id)
        if not job:
            print(f"Job not found: {args.job_id}", file=sys.stderr)
            sys.exit(1)
        
        if job.state != JobState.DEAD:
            print(f"Job {args.job_id} is not in Dead Letter Queue (current state: {job.state.value})", file=sys.stderr)
            sys.exit(1)
        
        # Reset job for retry
        job.update_state(JobState.PENDING)
        job.attempts = 0
        job.last_error = None
        job.next_retry_at = None
        
        if hasattr(args, 'retries') and args.retries is not None:
            job.max_retries = args.retries
        
        storage.update_job(job)
        print(f"Job {job.id} moved from DLQ back to pending queue")
    
    else:
        print("DLQ command not specified. Use 'list' or 'retry'.", file=sys.stderr)
        sys.exit(1)


def create_parser():
    """Create the argument parser."""
    parser = argparse.ArgumentParser(
        prog="queuectl",
        description="CLI-based background job queue system"
    )
    
    parser.add_argument(
        "--db",
        help="Path to the database file (default: queuectl.db)"
    )
    

    
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # Add command
    add_parser = subparsers.add_parser("add", help="Add a new job to the queue")
    add_parser.add_argument("command", help="Command to execute")
    add_parser.add_argument(
        "--retries",
        type=int,
        help="Maximum number of retries (default: 3)"
    )
    add_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    add_parser.set_defaults(func=cmd_add)
    
    # Enqueue command (alias for add with JSON job spec support)
    enqueue_parser = subparsers.add_parser("enqueue", help="Add a new job to the queue (JSON format)")
    enqueue_parser.add_argument("job_spec", help="Job specification as JSON string or command")
    enqueue_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    enqueue_parser.set_defaults(func=cmd_enqueue)
    
    # List command
    list_parser = subparsers.add_parser("list", help="List jobs in the queue")
    list_parser.add_argument(
        "--state",
        choices=[s.value for s in JobState],
        help="Filter by job state"
    )
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    list_parser.set_defaults(func=cmd_list)
    
    # Status command
    status_parser = subparsers.add_parser("status", help="Show queue status")
    status_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    status_parser.set_defaults(func=cmd_status)
    
    # Worker command
    worker_parser = subparsers.add_parser("worker", help="Worker process management")
    worker_subparsers = worker_parser.add_subparsers(dest="worker_command", help="Worker commands")
    
    # Worker start (default behavior)
    worker_start_parser = worker_subparsers.add_parser("start", help="Start background worker process(es)")
    worker_start_parser.add_argument(
        "--worker-id",
        help="Custom worker ID (default: auto-generated)"
    )
    worker_start_parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="Number of workers to start (default: 1)"
    )

    worker_start_parser.set_defaults(func=cmd_worker)
    
    # Worker stop
    worker_stop_parser = worker_subparsers.add_parser("stop", help="Stop running background workers")
    worker_stop_parser.set_defaults(func=cmd_worker)
    
    # Worker list
    worker_list_parser = worker_subparsers.add_parser("list", help="List running workers")
    worker_list_parser.set_defaults(func=cmd_worker)
    
    # Internal command for background workers
    worker_single_parser = worker_subparsers.add_parser("run-single", help="Internal: Run single worker")
    worker_single_parser.add_argument("--worker-id", help="Worker ID")
    worker_single_parser.set_defaults(func=cmd_worker)
    
    # Default worker behavior (for backward compatibility)
    worker_parser.add_argument(
        "--worker-id",
        help="Custom worker ID (default: auto-generated)"
    )
    worker_parser.set_defaults(func=cmd_worker_legacy)
    
    # Clear command
    clear_parser = subparsers.add_parser("clear", help="Clear jobs from the queue")
    clear_parser.add_argument(
        "--state",
        choices=[s.value for s in JobState],
        help="Clear only jobs with this state"
    )
    clear_parser.add_argument(
        "--force",
        action="store_true",
        help="Skip confirmation prompt"
    )
    clear_parser.set_defaults(func=cmd_clear)
    
    # Config command
    config_parser = subparsers.add_parser("config", help="Manage configuration")
    config_subparsers = config_parser.add_subparsers(dest="config_command", help="Configuration commands")
    
    # Config set
    config_set_parser = config_subparsers.add_parser("set", help="Set configuration value")
    config_set_parser.add_argument("key", help="Configuration key (e.g., max-retries, backoff-base)")
    config_set_parser.add_argument("value", help="Configuration value")
    config_set_parser.set_defaults(func=cmd_config_new)
    
    # Config get
    config_get_parser = config_subparsers.add_parser("get", help="Get configuration value")
    config_get_parser.add_argument("key", help="Configuration key")
    config_get_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    config_get_parser.set_defaults(func=cmd_config_new)
    
    # Config list (default)
    config_list_parser = config_subparsers.add_parser("list", help="List all configuration")
    config_list_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    config_list_parser.set_defaults(func=cmd_config_new)
    
    # Legacy config (for backward compatibility)
    config_group = config_parser.add_mutually_exclusive_group()
    config_group.add_argument(
        "--get",
        help="Get a configuration value"
    )
    config_group.add_argument(
        "--set",
        nargs=2,
        metavar=("KEY", "VALUE"),
        help="Set a configuration value"
    )
    config_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    config_parser.set_defaults(func=cmd_config)
    
    # Get command
    get_parser = subparsers.add_parser("get", help="Get details of a specific job")
    get_parser.add_argument("job_id", help="Job ID")
    get_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    get_parser.set_defaults(func=cmd_get)
    
    # DLQ command
    dlq_parser = subparsers.add_parser("dlq", help="Dead Letter Queue operations")
    dlq_subparsers = dlq_parser.add_subparsers(dest="dlq_command", help="DLQ commands")
    
    # DLQ list
    dlq_list_parser = dlq_subparsers.add_parser("list", help="List jobs in Dead Letter Queue")
    dlq_list_parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format"
    )
    dlq_list_parser.set_defaults(func=cmd_dlq)
    
    # DLQ retry
    dlq_retry_parser = dlq_subparsers.add_parser("retry", help="Retry a job from Dead Letter Queue")
    dlq_retry_parser.add_argument("job_id", help="Job ID to retry")
    dlq_retry_parser.add_argument(
        "--retries",
        type=int,
        help="New maximum retry count (default: keep original)"
    )
    dlq_retry_parser.set_defaults(func=cmd_dlq)
    
    return parser


def main():
    """Main entry point."""
    parser = create_parser()
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\nOperation cancelled by user")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()