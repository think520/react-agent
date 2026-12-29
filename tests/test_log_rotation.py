"""Tests for Windows-safe Copy+Truncate redacted rotating log handler."""

from __future__ import annotations

import logging
import logging.config

from core.log_rotation import (
    CopyTruncateRotatingFileHandler,
    DEFAULT_BACKUP_COUNT,
    DEFAULT_MAX_BYTES,
)


def test_defaults_match_10mb_by_5_backups():
    assert DEFAULT_MAX_BYTES == 10 * 1024 * 1024
    assert DEFAULT_BACKUP_COUNT == 5


def test_redacts_secrets_in_message_args_and_tracebacks(tmp_path):
    log_path = tmp_path / "web.log"
    handler = CopyTruncateRotatingFileHandler(
        log_path,
        maxBytes=1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger = logging.getLogger("test.log_rotation.redact")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.handlers.clear()
    logger.addHandler(handler)
    try:
        logger.info("Using key %s and header Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", "sk-1234567890abcdef12345678")
        try:
            raise RuntimeError("Upstream rejected api_key=my_very_secret_password_99")
        except RuntimeError:
            logger.exception("Request failed")
    finally:
        handler.close()
        logger.removeHandler(handler)

    text = log_path.read_text(encoding="utf-8")
    assert "sk-1234567890abcdef12345678" not in text
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in text
    assert "my_very_secret_password_99" not in text
    assert "[REDACTED_API_KEY]" in text
    assert "Bearer [REDACTED]" in text
    assert "[REDACTED]" in text


def test_copy_truncate_rotates_without_error_while_reader_holds_handle(tmp_path):
    """Critical Windows safety test: Copy+Truncate must never raise PermissionError
    even when another handle holds the active log file open for reading."""
    log_path = tmp_path / "web.log"
    handler = CopyTruncateRotatingFileHandler(
        log_path,
        maxBytes=120,
        backupCount=5,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("test.log_rotation.rollover")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.handlers.clear()
    logger.addHandler(handler)

    try:
        logger.info("bootstrap-entry-00000000000000000000")
        with open(log_path, "r", encoding="utf-8") as open_reader:
            assert "bootstrap-entry" in open_reader.read()
            for idx in range(30):
                logger.info("record-%02d-%s", idx, "x" * 60)
    finally:
        handler.close()
        logger.removeHandler(handler)

    assert log_path.exists()
    assert (tmp_path / "web.log.1").exists()
    assert (tmp_path / "web.log.5").exists()
    assert not (tmp_path / "web.log.6").exists()
    assert "record-29-" in log_path.read_text(encoding="utf-8")


def test_dict_config_compatibility(tmp_path):
    log_path = tmp_path / "dict.log"
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"simple": {"format": "%(levelname)s %(message)s"}},
            "handlers": {
                "rot": {
                    "class": "core.log_rotation.CopyTruncateRotatingFileHandler",
                    "formatter": "simple",
                    "filename": str(log_path),
                    "maxBytes": 200,
                    "backupCount": 2,
                    "encoding": "utf-8",
                }
            },
            "loggers": {
                "test.log_rotation.dict": {
                    "handlers": ["rot"],
                    "level": "INFO",
                    "propagate": False,
                }
            },
        }
    )
    logger = logging.getLogger("test.log_rotation.dict")
    try:
        logger.info("token=sk-abcdefghijklmnopqrstuvwx")
    finally:
        for h in list(logger.handlers):
            h.close()
            logger.removeHandler(h)

    content = log_path.read_text(encoding="utf-8")
    assert "sk-abcdefghijklmnopqrstuvwx" not in content
    assert "[REDACTED_API_KEY]" in content
