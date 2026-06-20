"""
Logger Module
Centralized logging for all scraper activity, errors, and analytics events.
"""

import logging
import os
from datetime import datetime
from pathlib import Path


class ScraperLogger:
    """
    Centralized logger for the Smart Scraper Platform.
    Writes to both console and rotating log files.
    """

    _instances = {}  # Registry pattern — one logger per name

    def __new__(cls, name: str = "scraper", log_dir: str = "logs"):
        if name not in cls._instances:
            instance = super().__new__(cls)
            cls._instances[name] = instance
        return cls._instances[name]

    def __init__(self, name: str = "scraper", log_dir: str = "logs"):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self.name = name
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(exist_ok=True)
        self.logger = self._setup_logger()

    def _setup_logger(self) -> logging.Logger:
        logger = logging.getLogger(self.name)
        logger.setLevel(logging.DEBUG)

        if logger.handlers:
            return logger  # Avoid duplicate handlers on re-init

        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        # Console handler — INFO and above
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)
        ch.setFormatter(formatter)
        logger.addHandler(ch)

        # File handler — DEBUG and above (full detail)
        log_file = self.log_dir / f"{self.name}_{datetime.now().strftime('%Y%m%d')}.log"
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(formatter)
        logger.addHandler(fh)

        return logger

    # ── Convenience methods ──────────────────────────────────────────────────

    def info(self, msg: str) -> None:
        self.logger.info(msg)

    def debug(self, msg: str) -> None:
        self.logger.debug(msg)

    def warning(self, msg: str) -> None:
        self.logger.warning(msg)

    def error(self, msg: str, exc_info: bool = False) -> None:
        self.logger.error(msg, exc_info=exc_info)

    def critical(self, msg: str) -> None:
        self.logger.critical(msg)

    def scrape_event(self, url: str, items_found: int, status: str = "OK") -> None:
        """Log a structured scrape event for audit trails."""
        self.logger.info(f"SCRAPE | status={status} | items={items_found} | url={url}")

    def db_event(self, operation: str, table: str, rows: int) -> None:
        """Log a structured database operation."""
        self.logger.debug(f"DB | op={operation.upper()} | table={table} | rows={rows}")
