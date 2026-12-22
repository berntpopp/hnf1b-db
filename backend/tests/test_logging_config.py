"""Application logging: records are emitted, and carry no secrets."""

import io
import logging
import re
import secrets
import sys
from types import SimpleNamespace

import pytest

from app import main
from app.auth.email import (
    ConsoleEmailSender,
    send_email_in_background,
    wait_for_pending_emails,
)
from app.core.config import Settings, settings
from app.core.logging_config import AppLogHandler, configure_logging, mask_email

LOGIN = "/api/v2/auth/login"


@pytest.fixture
def log_output(monkeypatch):
    """Configure logging as at startup and return a reader for its output."""
    root = logging.getLogger()
    previous_level = root.level
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stream)
    configure_logging("INFO")
    # pytest swaps sys.stderr between setup and test; the second configuration
    # some tests do must land in the same stream.
    monkeypatch.setattr("app.core.logging_config.sys", SimpleNamespace(stderr=stream))
    yield stream.getvalue
    for handler in list(root.handlers):
        if isinstance(handler, AppLogHandler):
            root.removeHandler(handler)
    root.setLevel(previous_level)


@pytest.mark.asyncio
async def test_login_events_are_emitted(async_client, test_user, log_output):
    """Successful and failed logins and the lockout reach the output stream."""
    wrong = {"username": "testuser", "password": "Sup3rSecretTypo!"}
    await async_client.post(LOGIN, json={**wrong, "password": "TestPass123!"})
    await async_client.post(LOGIN, json={**wrong, "username": "hunter2-as-name"})
    for _ in range(settings.MAX_LOGIN_ATTEMPTS + 1):
        await async_client.post(LOGIN, json=wrong)

    output = log_output()

    assert re.search(r'INFO \[audit\] USER_ACTION .*"action": "LOGIN"', output)
    for reason in ("UNKNOWN_USER", "BAD_PASSWORD", "ACCOUNT_LOCKED", "LOCKED_OUT"):
        assert f'"reason": "{reason}"' in output
    assert '"client_ip": "127.0.0.1"' in output
    for secret in ("TestPass123!", "Sup3rSecretTypo!", "hunter2", test_user.email):
        assert secret not in output


@pytest.mark.asyncio
async def test_audit_events_survive_a_strict_level(async_client, test_user, log_output):
    """LOG_LEVEL=ERROR silences the application but not the audit trail."""
    configure_logging("ERROR")

    logging.getLogger("app.anything").warning("chatter")
    await async_client.post(
        LOGIN, json={"username": "testuser", "password": "TestPass123!"}
    )

    output = log_output()
    assert "USER_ACTION" in output
    assert "chatter" not in output


@pytest.mark.asyncio
async def test_no_tokens_or_addresses_outside_development(
    async_client, admin_headers, test_user, log_output, monkeypatch
):
    """Invites and resets are audited without the link or the address."""
    monkeypatch.setattr(settings, "environment", "staging")
    issued = []
    real_token = secrets.token_urlsafe

    def recording_token(size=None):
        issued.append(real_token(size))
        return issued[-1]

    monkeypatch.setattr(secrets, "token_urlsafe", recording_token)
    email = {"email": "invited@example.com"}

    invite = await async_client.post(
        "/api/v2/auth/users/invite", json=email, headers=admin_headers
    )
    reset = await async_client.post(
        "/api/v2/auth/password-reset/request", json={"email": test_user.email}
    )
    await wait_for_pending_emails(timeout=5)

    # Anyone may request a reset: the link belongs in the owner's mailbox only.
    assert invite.json().get("token") is None
    assert reset.json().get("token") is None
    assert len(issued) >= 2
    output = log_output()
    assert "USER_INVITED" in output
    assert "i***@example.com" in output
    for secret in ("invited@example.com", test_user.email, *issued):
        assert secret not in output


@pytest.mark.asyncio
async def test_failed_delivery_is_logged_without_the_address(log_output, monkeypatch):
    """SMTP errors quote the recipient, so only their type is logged."""

    async def fail(self, to, subject, body_html):
        raise RuntimeError(f"rejected {to}")

    monkeypatch.setattr(ConsoleEmailSender, "send", fail)
    send_email_in_background(
        to="someone@example.com", subject="Hi", body_html="", context="test"
    )
    await wait_for_pending_emails(timeout=5)

    output = log_output()
    assert "Email dispatch failed" in output
    assert "RuntimeError" in output
    assert "someone@example.com" not in output


def test_access_log_hides_credential_tokens(log_output):
    """Uvicorn logs the path, and these paths contain single-use tokens."""
    access = logging.getLogger("uvicorn.access")
    line = '%s - "%s %s HTTP/%s" %d'
    for path in (
        "/api/v2/auth/password-reset/confirm/s3cret-token",
        "/api/v2/auth/verify-email/s3cret-token?x=1",
        "/api/v2/auth/verify-email/resend",
    ):
        access.warning(line, "1.2.3.4", "POST", path, "1.1", 200)

    output = log_output()
    assert "s3cret-token" not in output
    assert output.count("[redacted]") == 2
    assert "/verify-email/resend" in output


def test_configuring_twice_does_not_duplicate_lines(log_output):
    """Reloads must not multiply the output."""
    configure_logging("INFO")
    logging.getLogger("app.test").info("only once")
    assert log_output().count("only once") == 1


@pytest.mark.asyncio
async def test_startup_configures_logging(monkeypatch):
    """The lifespan applies LOG_LEVEL before anything else can log."""
    calls = []

    async def record(*args, **kwargs):
        calls.append("later")

    monkeypatch.setattr(main, "configure_logging", calls.append)
    for name in ("init_cache", "init_mv_cache", "prepare_auth", "close_cache"):
        monkeypatch.setattr(main, name, record)

    async with main.lifespan(main.app):
        pass

    assert calls[0] == settings.LOG_LEVEL


@pytest.mark.parametrize(
    ("raw", "level"),
    [("debug", "DEBUG"), (" Warning ", "WARNING"), ("", "INFO"), ("loud", "INFO")],
)
def test_log_level_is_normalized(raw, level):
    """A typo in LOG_LEVEL must not keep the API from starting."""
    assert Settings(LOG_LEVEL=raw).LOG_LEVEL == level


def test_mask_email():
    """Enough is left to recognise an address, not to use it."""
    assert mask_email("jane@example.org") == "j***@example.org"
    assert mask_email("not-an-address") == "***"


def test_database_detail_is_hidden(log_output):
    """PostgreSQL quotes the failing row in DETAIL, password hash included."""
    try:
        raise ValueError(
            "null value in column violates not-null constraint\n"
            "DETAIL:  Failing row contains (7, a@example.org,\nargon2-hash-value).\n"
            "HINT:  keep me"
        )
    except ValueError as exc:
        logging.getLogger("app.test").exception("insert failed: %s", exc)

    output = log_output()

    assert "insert failed" in output and "keep me" in output
    assert "DETAIL: [hidden]" in output
    assert "a@example.org" not in output and "argon2-hash-value" not in output


def test_uvicorn_errors_go_through_the_same_filter(log_output, monkeypatch):
    """Uvicorn's own handler would print the exception a second time, unfiltered."""
    own = logging.StreamHandler(io.StringIO())
    server_logger = logging.getLogger("uvicorn")
    monkeypatch.setattr(server_logger, "handlers", [own])
    monkeypatch.setattr(server_logger, "propagate", False)
    configure_logging("INFO")

    logging.getLogger("uvicorn.error").error("boom\nDETAIL:  Failing row (a@b.org)")

    assert own.stream.getvalue() == ""
    assert "boom\nDETAIL: [hidden]" in log_output()
