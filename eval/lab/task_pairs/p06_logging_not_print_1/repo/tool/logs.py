"""The project's loggers: get_logger(name)."""
import logging


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"tool.{name}")
