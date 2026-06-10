"""Input safety filters and PII redaction for Harness V2."""

from __future__ import annotations

import re
from typing import Pattern

# Patterns considered dangerous in shell/code execution context
_BLOCKED_PATTERNS: list[Pattern[str]] = [
    re.compile(r"\bsudo\s+rm\s+", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\s+/", re.IGNORECASE),
    re.compile(r"\bchmod\s+777\b", re.IGNORECASE),
    re.compile(r"\bmkfs\.", re.IGNORECASE),
    re.compile(r"\bdd\s+if=.*of=/dev/", re.IGNORECASE),
    re.compile(r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;", re.IGNORECASE),  # fork bomb
    re.compile(r"\bcurl\b.*\|\s*(bash|sh)\b", re.IGNORECASE),
    re.compile(r"\bwget\b.*\|\s*(bash|sh)\b", re.IGNORECASE),
    re.compile(r"\b(shutdown|reboot|halt|poweroff)\b", re.IGNORECASE),
]

# Simple PII patterns for redaction
_PII_PATTERNS: list[tuple[Pattern[str], str]] = [
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"), "[EMAIL_REDACTED]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN_REDACTED]"),
    (re.compile(r"\b(?:sk|pk)[-_][A-Za-z0-9]{20,}\b"), "[API_KEY_REDACTED]"),
]


def is_safe(text: str) -> tuple[bool, str]:
    """Check if text contains dangerous commands.

    Args:
        text: The text to check.

    Returns:
        Tuple of (is_safe, reason). If safe, reason is empty string.
    """
    for pattern in _BLOCKED_PATTERNS:
        if pattern.search(text):
            return False, f"Blocked dangerous pattern: {pattern.pattern}"
    return True, ""


def redact_pii(text: str) -> str:
    """Redact personally identifiable information from text.

    Args:
        text: The text to redact.

    Returns:
        Text with PII replaced by placeholders.
    """
    result = text
    for pattern, replacement in _PII_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def validate_file_path(path: str, allowed_dirs: list[str]) -> tuple[bool, str]:
    """Check if a file path is within allowed directories.

    Args:
        path: The file path to validate.
        allowed_dirs: List of allowed directory paths.

    Returns:
        Tuple of (is_valid, reason).
    """
    from pathlib import Path

    try:
        resolved = Path(path).resolve()
    except (OSError, ValueError) as e:
        return False, f"Invalid path: {e}"

    for allowed in allowed_dirs:
        try:
            allowed_resolved = Path(allowed).resolve()
            if str(resolved).startswith(str(allowed_resolved)):
                return True, ""
        except (OSError, ValueError):
            continue

    return False, f"Path {path} is outside allowed directories: {allowed_dirs}"
