"""Application logging setup.

Without this, Python's last-resort handler drops everything below WARNING, so
the audit trail (login, user administration, variant searches) never reached
the container logs.
"""

import json
import logging
import re
import sys

# Attributes every LogRecord has; whatever else a record carries was passed
# through ``extra=`` and holds the event's structured fields.
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "color_message",  # added by uvicorn for its own formatter
}

# These log request URLs or SQL at INFO. Outbound URLs can carry API keys, so
# they stay quiet unless LOG_LEVEL is stricter anyway.
_NOISY_LOGGERS = ("httpx", "httpcore", "aiosmtplib", "sqlalchemy.engine")

# Single-use credential tokens that are part of a request path.
_TOKEN_PATH = re.compile(
    r"(/auth/(?:invite/accept|password-reset/confirm|verify-email)/)(?!resend\b)[^/?\s]+"
)


# PostgreSQL's DETAIL quotes the offending row on constraint errors, which can
# include an email address or a password hash.
_DB_DETAIL = re.compile(
    r"^DETAIL:.*?(?=\n(?:HINT|CONTEXT|\[SQL|\(Background|\n|Traceback)|\Z)",
    re.MULTILINE | re.DOTALL,
)


class StructuredFormatter(logging.Formatter):
    """Append ``extra=`` fields to the log line as JSON."""

    def format(self, record: logging.LogRecord) -> str:
        """Format one record, adding its structured fields if it has any."""
        line = _DB_DETAIL.sub("DETAIL: [hidden]", super().format(record))
        extra = {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS}
        return f"{line} {json.dumps(extra, default=str)}" if extra else line


class RedactTokenPathFilter(logging.Filter):
    """Hide credential tokens in uvicorn access-log paths."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record in place; never drops it."""
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN_PATH.sub(r"\1[redacted]", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


class AppLogHandler(logging.StreamHandler):
    """Marker type, so configuring twice does not duplicate every line."""


def configure_logging(level: str) -> None:
    """Send application logs at ``level`` and above to stderr.

    The ``audit`` logger sets its own INFO level, so audit events are emitted
    even when ``LOG_LEVEL`` is stricter. Handlers installed by others are kept.

    Args:
        level: Standard level name, e.g. ``"INFO"``
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, AppLogHandler):
            root.removeHandler(handler)

    handler = AppLogHandler(sys.stderr)
    handler.setFormatter(
        StructuredFormatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    root.addHandler(handler)
    root.setLevel(level)

    for name in _NOISY_LOGGERS:
        logging.getLogger(name).setLevel(max(root.level, logging.WARNING))

    # uvicorn logs every unhandled exception again through a handler of its own,
    # which would print the database details hidden above.
    server_logger = logging.getLogger("uvicorn")
    server_logger.handlers.clear()
    server_logger.propagate = True

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactTokenPathFilter) for f in access_logger.filters):
        access_logger.addFilter(RedactTokenPathFilter())


def mask_email(email: str) -> str:
    """Shorten an address so logs can be correlated without storing it."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"
