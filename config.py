"""
Configuration management for queuectl.
"""

import json
import os
from typing import Dict, Any
from dataclasses import dataclass, asdict


@dataclass
class QueueConfig:
    """Configuration for the queue system."""
    
    # Database settings
    db_path: str = "queuectl.db"
    
    # Retry settings
    default_max_retries: int = 3
    backoff_base: float = 2.0
    max_backoff_seconds: int = 300  # 5 minutes
    
    # Worker settings
    worker_timeout_seconds: int = 300  # 5 minutes
    poll_interval_seconds: float = 1.0
    
    # Job cleanup
    cleanup_completed_after_hours: int = 24
    cleanup_dead_after_days: int = 7
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert config to dictionary."""
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'QueueConfig':
        """Create config from dictionary."""
        return cls(**data)
    
    def save(self, config_path: str = "queuectl.json"):
        """Save configuration to file."""
        with open(config_path, 'w') as f:
            json.dump(self.to_dict(), f, indent=2)
    
    @classmethod
    def load(cls, config_path: str = "queuectl.json") -> 'QueueConfig':
        """Load configuration from file."""
        if not os.path.exists(config_path):
            return cls()  # Return default config
        
        try:
            with open(config_path, 'r') as f:
                data = json.load(f)
            return cls.from_dict(data)
        except (json.JSONDecodeError, TypeError, KeyError):
            return cls()  # Return default config on error


# Global configuration instance
_config = None


def get_config() -> QueueConfig:
    """Get the current configuration."""
    global _config
    if _config is None:
        _config = QueueConfig.load()
    return _config


def set_config(config: QueueConfig):
    """Set the current configuration."""
    global _config
    _config = config


def reload_config():
    """Reload configuration from file."""
    global _config
    _config = QueueConfig.load()


def update_config(**kwargs):
    """Update configuration with new values."""
    config = get_config()
    for key, value in kwargs.items():
        if hasattr(config, key):
            setattr(config, key, value)
    config.save()
    set_config(config)