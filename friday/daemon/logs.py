"""Rotating daemon logs with secret redaction.

Logs must be useful after a crash and safe to share in a bug
report: API-key-shaped values, bearer tokens and password
assignments are redacted before they hit disk. Rotation is
size-based with bounded backups; total footprint is capped.
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

_REDACTIONS = [
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{8,}"),
     r"\1 [redacted]"),
    (re.compile(r"\b(nvapi|sk|sk-or|gsk|xai|AIza)[-_A-Za-z0-9]{8,}\b"),
     r"\1-[redacted]"),
    (re.compile(r"(?i)\b(api[_-]?key|password|passwd|secret|token|"
                r"authorization)\s*[:=]\s*(?!Bearer\b|\[redacted\])"
                r"\S+"),
     r"\1=[redacted]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[email]"),
]


def redact(text: str) -> str:
    out = str(text)
    for pattern, repl in _REDACTIONS:
        out = pattern.sub(repl, out)
    return out


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:
            pass
        return True


def setup_daemon_logging(log_dir: Path, *, max_bytes: int = 2_000_000,
                         backups: int = 5,
                         level: int = logging.INFO) -> logging.Logger:
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("jarvis.daemon")
    logger.setLevel(level)
    logger.propagate = False
    target = str((log_dir / "daemon.log").resolve())
    for handler in list(logger.handlers):
        if isinstance(handler, RotatingFileHandler) and \
                handler.baseFilename == target:
            return logger
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(
        target, maxBytes=max_bytes, backupCount=backups,
        encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)
    return logger
