"""Structured logging for Harness V2.

Provides dual-output logging: rich console output and JSON file output.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.logging import RichHandler
from rich.theme import Theme

if TYPE_CHECKING:
    from core.config import LoggingConfig

HARNESS_THEME = Theme(
    {
        "info": "cyan",
        "warning": "yellow",
        "error": "bold red",
        "success": "bold green",
        "phase": "bold magenta",
        "agent": "bold blue",
    }
)

console = Console(theme=HARNESS_THEME)


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for attr in ("phase", "agent", "round_num", "event", "details"):
            val = getattr(record, attr, None)
            if val is not None:
                entry[attr] = val
        if record.exc_info and record.exc_info[1]:
            entry["exception"] = str(record.exc_info[1])
        return json.dumps(entry, ensure_ascii=False)


class PhaseFilter(logging.Filter):
    """Injects phase/agent/round context into every log record."""

    def __init__(self) -> None:
        super().__init__()
        self.phase: str = "init"
        self.agent: str = ""
        self.round_num: int = 0

    def set_context(self, phase: str = "", agent: str = "", round_num: int = 0) -> None:
        if phase:
            self.phase = phase
        if agent:
            self.agent = agent
        self.round_num = round_num

    def filter(self, record: logging.LogRecord) -> bool:
        record.phase = self.phase
        record.agent = self.agent
        record.round_num = self.round_num
        return True


_phase_filter = PhaseFilter()


def setup_logger(name: str = "harness", config: LoggingConfig | None = None) -> logging.Logger:
    """Create and configure the harness logger.

    Args:
        name: Logger name.
        config: Logging configuration. Uses defaults if None.

    Returns:
        Configured logger instance.
    """
    logger = logging.getLogger(name)

    if logger.handlers:
        return logger

    logger.setLevel(getattr(logging, (config or LoggingConfig()).level.upper(), logging.INFO))
    logger.propagate = False

    use_console = config.console if config else True
    use_structured = config.structured if config else True
    log_file = config.file if config else "harness.log"

    if use_console:
        rich_handler = RichHandler(
            console=console,
            show_time=True,
            show_path=False,
            markup=True,
            rich_tracebacks=True,
        )
        rich_handler.setLevel(logging.DEBUG)
        rich_handler.addFilter(_phase_filter)
        logger.addHandler(rich_handler)

    if use_structured and log_file:
        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(JsonFormatter())
        file_handler.addFilter(_phase_filter)
        logger.addHandler(file_handler)

    return logger


def set_log_context(phase: str = "", agent: str = "", round_num: int = 0) -> None:
    """Update the phase/agent context for all subsequent log calls."""
    _phase_filter.set_context(phase=phase, agent=agent, round_num=round_num)


def log_phase(logger: logging.Logger, phase: str, message: str) -> None:
    """Log a phase transition with emphasis."""
    set_log_context(phase=phase)
    logger.info(f"[phase]━━━ {phase.upper()} ━━━[/phase] {message}", extra={"event": "phase_change"})


def log_agent(logger: logging.Logger, agent: str, message: str, round_num: int = 0) -> None:
    """Log an agent action."""
    set_log_context(agent=agent, round_num=round_num)
    logger.info(f"[agent]{agent}[/agent] {message}", extra={"event": "agent_action"})


def log_progress(logger: logging.Logger, message: str) -> None:
    """Log a progress update to console only."""
    console.print(f"  → {message}", style="dim")
    logger.debug(message)
