"""Built-in settings: every section and key that exists, with its type."""

DEFAULTS = {
    "server": {"host": "127.0.0.1", "port": 8025, "debug": False},
    "smtp": {"relay": "localhost", "timeout": 10.0, "retries": 3, "starttls": True},
    "spool": {"path": "./spool", "max_mb": 512},
}
