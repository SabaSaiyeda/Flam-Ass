"""
Job data models and enums for the queue system.
"""

import uuid
from datetime import datetime
from enum import Enum
from typing import Dict, Any, Optional
import json


class JobState(Enum):
    """Job state enumeration."""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    DEAD = "dead"


class Job:
    """Represents a job in the queue system."""
    
    def __init__(
        self,
        command: str,
        job_id: Optional[str] = None,
        max_retries: int = 3,
        state: JobState = JobState.PENDING,
        attempts: int = 0,
        created_at: Optional[datetime] = None,
        updated_at: Optional[datetime] = None,
        last_error: Optional[str] = None,
        next_retry_at: Optional[datetime] = None
    ):
        self.id = job_id or str(uuid.uuid4())
        self.command = command
        self.state = state
        self.attempts = attempts
        self.max_retries = max_retries
        self.created_at = created_at or datetime.utcnow()
        self.updated_at = updated_at or datetime.utcnow()
        self.last_error = last_error
        self.next_retry_at = next_retry_at
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert job to dictionary."""
        return {
            "id": self.id,
            "command": self.command,
            "state": self.state.value,
            "attempts": self.attempts,
            "max_retries": self.max_retries,
            "created_at": self.created_at.isoformat() + "Z",
            "updated_at": self.updated_at.isoformat() + "Z",
            "last_error": self.last_error,
            "next_retry_at": self.next_retry_at.isoformat() + "Z" if self.next_retry_at else None
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        """Create job from dictionary."""
        job = cls(
            job_id=data["id"],
            command=data["command"],
            state=JobState(data["state"]),
            attempts=data["attempts"],
            max_retries=data["max_retries"],
            created_at=datetime.fromisoformat(data["created_at"].rstrip("Z")),
            updated_at=datetime.fromisoformat(data["updated_at"].rstrip("Z")),
            last_error=data.get("last_error")
        )
        
        if data.get("next_retry_at"):
            job.next_retry_at = datetime.fromisoformat(data["next_retry_at"].rstrip("Z"))
        
        return job
    
    def update_state(self, new_state: JobState, error: Optional[str] = None):
        """Update job state and timestamp."""
        self.state = new_state
        self.updated_at = datetime.utcnow()
        if error:
            self.last_error = error
    
    def increment_attempts(self):
        """Increment attempt count."""
        self.attempts += 1
        self.updated_at = datetime.utcnow()
    
    def should_retry(self) -> bool:
        """Check if job should be retried."""
        return self.attempts < self.max_retries and self.state == JobState.FAILED
    
    def is_ready_for_retry(self) -> bool:
        """Check if job is ready for retry (past the backoff time)."""
        if not self.next_retry_at:
            return True
        return datetime.utcnow() >= self.next_retry_at
    
    def __str__(self) -> str:
        """String representation of the job."""
        return f"Job({self.id[:8]}): {self.command} [{self.state.value}]"
    
    def __repr__(self) -> str:
        """Detailed string representation."""
        return (
            f"Job(id={self.id}, command='{self.command}', state={self.state.value}, "
            f"attempts={self.attempts}, max_retries={self.max_retries})"
        )