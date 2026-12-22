"""Runtime configuration for the HNF1B MCP server."""

from __future__ import annotations

from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven settings (prefix HNF1B_MCP_)."""

    # extra="ignore": a leftover variable of a removed setting in an existing
    # .env must not stop the server from starting.
    model_config = SettingsConfigDict(
        env_prefix="HNF1B_MCP_", env_file=".env", extra="ignore"
    )

    api_base_url: str = "https://api.hnf1b.org/api/v2"
    request_timeout_seconds: float = 30.0
    cache_ttl_default_seconds: int = 300
    cache_max_bytes: int = Field(default=64 * 1024 * 1024, ge=0)
    host: str = "0.0.0.0"
    port: int = 8788
    mode_char_budgets: dict[str, int] = {
        "minimal": 4000,
        "compact": 12000,
        "standard": 24000,
        "full": 48000,
    }
    allowed_origins: Annotated[list[str], NoDecode] = [
        "https://claude.ai",
        "https://claude.com",
    ]
    redis_url: str | None = None
    rate_limit_global_rps: float = Field(default=50.0, gt=0)
    rate_limit_client_rps: float = Field(default=5.0, gt=0)
    # Peers (addresses or CIDR ranges) allowed to state the end client's address
    # in X-Forwarded-For / X-Real-IP. Empty = trust nobody and use the peer
    # address, so a caller can never choose its own rate-limit identity.
    trusted_proxies: Annotated[list[str], NoDecode] = []
    api_key: str | None = None
    require_origin: bool = False

    @field_validator("allowed_origins", "trusted_proxies", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept a comma-separated string for list settings from env vars.

        pydantic-settings would otherwise expect a JSON array for a ``list``
        field, so a plain ``HNF1B_MCP_ALLOWED_ORIGINS=https://a,https://b``
        env value fails to parse. Split it into a list here.
        """
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def _check_networks(cls, value: list[str]) -> list[str]:
        """Reject a malformed proxy range at startup instead of ignoring it."""
        for item in value:
            ip_network(item, strict=False)
        return value

    @property
    def trusted_proxy_networks(self) -> tuple[IPv4Network | IPv6Network, ...]:
        """Return :attr:`trusted_proxies` as parsed networks."""
        return tuple(ip_network(item, strict=False) for item in self.trusted_proxies)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read from the environment once."""
    return Settings()


def char_budget(response_mode: str) -> int:
    """Return the character budget of *response_mode* (``compact`` if unknown)."""
    budgets = get_settings().mode_char_budgets
    return budgets.get(response_mode, budgets.get("compact", 12000))
