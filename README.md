# drive link for the CLI demo
https://drive.google.com/file/d/1xV3vQcd9nnAFwFeIgxK9xoL6MWdFJiXz/view?usp=drivesdk

# QueueCtl - CLI Job Queue System

A lightweight, CLI-based job queue system built with Python and SQLite. Designed for reliable background task processing with retry logic and dead letter queue support.

## Setup Instructions

### Prerequisites
- Python 3.7+ (tested with Python 3.12)
- Windows PowerShell (for Windows users)

### Installation

1. **Clone and install the package:**
   ```bash
   git clone <repository-url>
   cd queuectl
   pip install -e .
   ```

2. **Verify installation:**
   ```bash
   queuectl --help
   ```

The installation creates a global `queuectl` command accessible from any directory.

## Usage Examples

### Basic Job Management

**Enqueue simple jobs:**
```bash
$ queuectl enqueue "echo Hello World"
Job enqueued: job_20241115_143022_abc123

$ queuectl enqueue "timeout /t 2"  # Windows sleep command
Job enqueued: job_20241115_143025_def456
```

**Enqueue jobs with JSON specifications:**
```bash
$ queuectl enqueue '{"id":"backup-job","command":"echo Starting backup","max_retries":5}'
Job enqueued: backup-job
```

**Check queue status:**
```bash
$ queuectl status
Queue Status:
  Total jobs: 3
  Pending: 2
  Processing: 1
  Completed: 0
  Failed: 0
  Dead: 0
```

### Worker Management

**Start background workers:**
```bash
$ queuectl worker start --count 2
Started 2 background workers
Worker PIDs: 12345, 12346

$ queuectl worker list
Running Workers:
  PID 12345: Started 2024-11-15 14:30:22
  PID 12346: Started 2024-11-15 14:30:22
```

**Monitor job processing:**
```bash
$ queuectl list --state processing
Processing Jobs:
  backup-job | processing | echo Starting backup

$ queuectl list --state completed
Completed Jobs:
  job_20241115_143022_abc123 | completed | echo Hello World
  job_20241115_143025_def456 | completed | timeout /t 2
```

### Dead Letter Queue Management

**Handle failed jobs:**
```bash
$ queuectl dlq list
Dead Letter Queue:
  failed-job-789 | failed 3 times | python nonexistent_script.py

$ queuectl dlq retry failed-job-789 --retries 2
Retrying job failed-job-789 with 2 retries
```

### Configuration Management

**View and modify settings:**
```bash
$ queuectl config list
Configuration:
  default-max-retries: 3
  backoff-base: 3.0
  max-backoff-seconds: 300
  worker-timeout-seconds: 300
  poll-interval-seconds: 1.0

$ queuectl config set default-max-retries 5
Configuration updated: default-max-retries = 5
```

## Architecture Overview

### Job Lifecycle

Jobs progress through the following states:

```
pending → processing → completed
   ↓           ↓
   ↓        failed → (retry) → pending
   ↓           ↓
   ↓        dead (max retries exceeded)
   ↓
(worker timeout) → failed
```

**State Descriptions:**
- **pending**: Job queued, waiting for worker
- **processing**: Currently being executed by worker
- **completed**: Successfully finished
- **failed**: Execution failed, eligible for retry
- **dead**: Failed maximum times, moved to Dead Letter Queue

### Data Persistence

**SQLite Database (`queuectl.db`)**
- **jobs table**: Stores job specifications, state, and execution history
- **config table**: Stores configuration key-value pairs
- **Thread-safe**: Uses WAL mode and proper connection handling
- **Atomic operations**: Job state transitions are atomic

**Worker Tracking (`~/.queuectl_workers.json`)**
- Tracks background worker processes
- Stores PID and start time for each worker
- Enables proper cleanup and status reporting

### Worker Logic

**Background Process Model:**
```python
# Windows process creation with proper flags
subprocess.Popen(
    [python_executable, "-m", "queuectl.worker"],
    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL
)
```

**Worker Execution Flow:**
1. Poll database for pending jobs (configurable interval)
2. Atomically claim job by updating state to 'processing'
3. Execute command using subprocess with timeout
4. Update job state based on result (completed/failed)
5. Implement exponential backoff for failed jobs
6. Move to DLQ after max retries exceeded

**Retry Logic:**
- Exponential backoff: `delay = backoff_base ^ attempt_number`
- Maximum backoff cap to prevent excessive delays
- Configurable retry limits per job or globally

## Assumptions & Trade-offs

### Design Decisions

**SQLite as Storage Backend:**
- **Assumption**: Single-node deployment, moderate throughput requirements
- **Trade-off**: Simpler setup and no external dependencies vs. scalability limitations
- **Rationale**: Perfect for local development, CI/CD pipelines, and small-scale automation

**Polling-based Worker Model:**
- **Assumption**: Job frequency is moderate (not high-throughput streaming)
- **Trade-off**: Simple implementation vs. real-time responsiveness
- **Rationale**: Configurable poll intervals balance responsiveness with resource usage

**Process-based Workers:**
- **Assumption**: Jobs are independent shell commands or scripts
- **Trade-off**: Isolation and crash resilience vs. memory overhead
- **Rationale**: Each worker failure doesn't affect others; easier debugging

### Simplifications Made

**No Distributed Locking:**
- Multiple workers use database transactions for job claiming
- Assumes SQLite's built-in locking is sufficient for single-node use

**Basic Retry Logic:**
- Exponential backoff with simple multiplier
- No jitter or advanced retry strategies
- Sufficient for most common failure scenarios

**Limited Job Prioritization:**
- FIFO processing order based on creation time
- No priority queues or job scheduling features

**No Authentication/Authorization:**
- Assumes trusted local environment
- All users can access and modify queue

## Testing Instructions

### Basic Functionality Test

**1. Installation Verification:**
```bash
# Test installation
queuectl --help
queuectl config list
```

**2. Job Processing Test:**
```bash
# Start a worker
queuectl worker start

# Add test jobs
queuectl enqueue "echo Test successful"
queuectl enqueue "timeout /t 1"

# Verify processing
queuectl status
queuectl list --state completed

# Clean up
queuectl worker stop
```

**3. Retry Logic Test:**
```bash
# Start worker
queuectl worker start

# Add a job that will fail
queuectl enqueue "python nonexistent_file.py"

# Wait and check failure handling
sleep 5
queuectl list --state failed
queuectl dlq list

# Test retry
queuectl dlq retry <failed-job-id>

# Clean up
queuectl worker stop
queuectl clear --force
```

### Comprehensive Test Suite

**4. Multiple Workers Test:**
```bash
# Start multiple workers
queuectl worker start --count 3

# Add multiple jobs
for i in {1..5}; do
    queuectl enqueue "echo Job $i"
done

# Verify concurrent processing
queuectl worker list
queuectl status
queuectl list --state completed

# Stop all workers
queuectl worker stop
```

**5. Configuration Test:**
```bash
# Test configuration management
queuectl config get max-retries
queuectl config set max-retries 2
queuectl config get max-retries

# Reset configuration
queuectl config set max-retries 3
```

**6. JSON Job Specification Test:**
```bash
queuectl worker start
queuectl enqueue '{"id":"json-test","command":"echo JSON job works","max_retries":1}'
queuectl get json-test
queuectl worker stop
```

### Expected Test Outcomes

- All jobs should complete successfully
- Failed jobs should move to DLQ after max retries
- Workers should run in background without blocking terminal
- Configuration changes should persist
- JSON job specifications should be parsed correctly

### Troubleshooting Tests

If tests fail, check:
```bash
# Worker status
queuectl worker list

# Job details
queuectl get <job-id>

# Database state
ls -la queuectl.db

# Worker log files (if any errors occur)
```