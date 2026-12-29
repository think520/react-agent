"""Windows-safe Copy+Truncate rotating file handler with secret redaction.

Standard `logging.handlers.RotatingFileHandler` rotates via `os.rename`, which
fails with `PermissionError` (`WinError 32`) on Windows whenever another thread
or process (antivirus, log viewer, Electron diagnostics) holds an open handle on
the active log file. Copy+Truncate copies the active log to `.1` and truncates
the active file in place while keeping the handle valid.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from core.secret_redaction import redact_secrets_text

DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10 MB
DEFAULT_BACKUP_COUNT = 5


class RedactingFormatter(logging.Formatter):
    """Logging formatter that scrubs API keys, Bearer tokens, and passwords."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets_text(super().format(record))


class CopyTruncateRotatingFileHandler(logging.FileHandler):
    """Windows-safe Copy+Truncate rotating handler (`10 MB x 5` by default).

    Redacts secrets via `core.secret_redaction.redact_secrets_text` right before
    writing to disk so secrets in message templates, args, or exception
    tracebacks never hit log files.
    """

    def __init__(
        self,
        filename: str | os.PathLike[str],
        mode: str = "a",
        maxBytes: int = DEFAULT_MAX_BYTES,
        backupCount: int = DEFAULT_BACKUP_COUNT,
        encoding: str | None = "utf-8",
        delay: bool = False,
        errors: str | None = None,
        redact: bool = True,
    ) -> None:
        self.maxBytes = max(0, int(maxBytes))
        self.backupCount = max(0, int(backupCount))
        self.redact = bool(redact)
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(
            os.fspath(filename),
            mode=mode,
            encoding=encoding,
            delay=delay,
            errors=errors,
        )

    def _current_size(self) -> int:
        try:
            if self.stream is not None:
                self.stream.flush()
                return os.fstat(self.stream.fileno()).st_size
            return os.path.getsize(self.baseFilename)
        except OSError:
            return 0

    def _should_rollover_text(self, text: str) -> bool:
        if self.maxBytes <= 0:
            return False
        encoded_len = len(text.encode(self.encoding or "utf-8", errors="replace"))
        current = self._current_size()
        return current > 0 and (current + encoded_len) >= self.maxBytes

    def _shift_backup(self, src: str, dst: str) -> None:
        if not os.path.exists(src):
            return
        try:
            os.replace(src, dst)
        except PermissionError:
            shutil.copyfile(src, dst)

    def doRollover(self) -> None:
        """Rotate backups using Copy+Truncate without renaming the active file."""
        if self.stream is None:
            self.stream = self._open()

        self.stream.flush()

        if self.backupCount > 0:
            for index in range(self.backupCount - 1, 0, -1):
                src = f"{self.baseFilename}.{index}"
                dst = f"{self.baseFilename}.{index + 1}"
                self._shift_backup(src, dst)

            first_backup = f"{self.baseFilename}.1"
            if os.path.exists(self.baseFilename):
                shutil.copyfile(self.baseFilename, first_backup)

        # Truncate in place: never renames or unlinks `self.baseFilename`,
        # so Windows readers/antivirus holding a handle never cause WinError 32.
        self.stream.seek(0)
        self.stream.truncate(0)
        self.stream.flush()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if self.stream is None:
                self.stream = self._open()
            msg = self.format(record)
            if self.redact:
                msg = redact_secrets_text(msg)
            line = msg + self.terminator
            if self._should_rollover_text(line):
                self.doRollover()
            self.stream.write(line)
            self.flush()
        except RecursionError:
            raise
        except Exception:
            self.handleError(record)


def build_rotating_file_handler(
    log_file: str | os.PathLike[str],
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    level: int = logging.INFO,
) -> CopyTruncateRotatingFileHandler:
    """Create a configured redacting Copy+Truncate rotating file handler."""
    handler = CopyTruncateRotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
        redact=True,
    )
    handler.setLevel(level)
    handler.setFormatter(
        RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    return handler
