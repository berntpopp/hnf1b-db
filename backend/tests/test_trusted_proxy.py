"""Only trusted proxies may say who the client is."""

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from starlette.requests import Request

from app.core.config import DEFAULT_TRUSTED_PROXY_IPS, Settings, settings
from app.main import app
from app.middleware.rate_limiter import get_client_ip

LOGIN = "/api/v2/auth/login"
CREDENTIALS = {"username": "nobody", "password": "WrongPass123!"}


def _request(peer: str | None, **headers: str) -> Request:
    return Request(
        {
            "type": "http",
            "client": (peer, 1234) if peer else None,
            "headers": [
                (name.replace("_", "-").lower().encode(), value.encode())
                for name, value in headers.items()
            ],
        }
    )


@pytest.mark.parametrize(
    "peer", ["127.0.0.1", "172.18.0.5", "10.1.2.3", "::1", "::ffff:172.18.0.5"]
)
def test_trusted_peer_speaks_for_the_client(peer):
    """Nginx and the MCP container connect from the Docker network."""
    assert get_client_ip(_request(peer, X_Real_IP="203.0.113.9")) == "203.0.113.9"
    forwarded = _request(peer, X_Forwarded_For="1.1.1.1, 203.0.113.9")
    assert get_client_ip(forwarded) == "203.0.113.9"


@pytest.mark.parametrize("peer", ["198.51.100.7", "2001:db8::7", "172.32.0.1"])
def test_untrusted_peer_is_identified_by_its_socket(peer):
    """A header from the open internet proves nothing."""
    request = _request(peer, X_Real_IP="203.0.113.9", X_Forwarded_For="203.0.113.9")
    assert get_client_ip(request) == peer


def test_unusable_header_falls_back():
    """Garbage must not become a bucket of its own."""
    both = _request("127.0.0.1", X_Real_IP="nonsense", X_Forwarded_For="203.0.113.9")
    assert get_client_ip(both) == "203.0.113.9"
    assert get_client_ip(_request("10.0.0.1", X_Real_IP="nonsense")) == "10.0.0.1"
    assert get_client_ip(_request(None, X_Real_IP="203.0.113.9")) == "unknown"


def test_trusted_networks_are_configurable(monkeypatch):
    """An operator can narrow the default to the one proxy that exists."""
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "172.18.0.5, 192.0.2.0/24")
    trusted = _request("172.18.0.5", X_Real_IP="203.0.113.9")
    neighbour = _request("172.18.0.6", X_Real_IP="203.0.113.9")
    assert get_client_ip(trusted) == "203.0.113.9"
    assert get_client_ip(neighbour) == "172.18.0.6"


def test_setting_is_validated_at_startup():
    """A typo must not silently change who is trusted."""
    assert Settings(TRUSTED_PROXY_IPS="").TRUSTED_PROXY_IPS == DEFAULT_TRUSTED_PROXY_IPS
    with pytest.raises(ValidationError):
        Settings(TRUSTED_PROXY_IPS="172.18.0.0/99")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("peer", "last_status"), [("198.51.100.7", 429), ("172.18.0.5", 401)]
)
async def test_rotating_the_header_does_not_evade_the_login_limit(peer, last_status):
    """Direct callers share one bucket; clients behind a proxy have their own."""
    transport = ASGITransport(app=app, client=(peer, 1234))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for i in range(11):
            response = await client.post(
                LOGIN, json=CREDENTIALS, headers={"X-Real-IP": f"203.0.113.{i}"}
            )
    assert response.status_code == last_status
