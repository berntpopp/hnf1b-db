import subprocess
import sys

import pytest
from pydantic import ValidationError

from hnf1b_mcp.config import Settings, char_budget, get_settings


def test_defaults(monkeypatch):
    monkeypatch.delenv("HNF1B_MCP_API_BASE_URL", raising=False)
    s = Settings()
    assert s.api_base_url.endswith("/api/v2")
    assert s.mode_char_budgets["compact"] == 12000
    assert "claude.ai" in " ".join(s.allowed_origins) or s.allowed_origins == ["*"]


def test_env_override(monkeypatch):
    monkeypatch.setenv("HNF1B_MCP_API_BASE_URL", "http://hnf1b_api:8000/api/v2")
    assert Settings().api_base_url == "http://hnf1b_api:8000/api/v2"


def test_allowed_origins_csv_env(monkeypatch):
    monkeypatch.setenv(
        "HNF1B_MCP_ALLOWED_ORIGINS", "https://claude.ai,https://claude.com"
    )
    s = Settings()
    assert s.allowed_origins == ["https://claude.ai", "https://claude.com"]


def test_allowed_origins_csv_with_spaces(monkeypatch):
    monkeypatch.setenv("HNF1B_MCP_ALLOWED_ORIGINS", " https://a.test , https://b.test ")
    assert Settings().allowed_origins == ["https://a.test", "https://b.test"]


def test_leftover_variable_of_a_removed_setting_is_ignored(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("HNF1B_MCP_PROTOCOL_VERSION=2025-11-25\n")
    monkeypatch.chdir(tmp_path)
    assert Settings().port == 8788


def test_trusted_proxies_default_to_nobody(monkeypatch):
    monkeypatch.delenv("HNF1B_MCP_TRUSTED_PROXIES", raising=False)
    assert Settings().trusted_proxy_networks == ()


def test_trusted_proxies_csv(monkeypatch):
    monkeypatch.setenv("HNF1B_MCP_TRUSTED_PROXIES", "10.0.0.0/8, 192.0.2.7")
    networks = Settings().trusted_proxy_networks
    assert [str(n) for n in networks] == ["10.0.0.0/8", "192.0.2.7/32"]


def test_malformed_trusted_proxy_stops_startup(monkeypatch):
    monkeypatch.setenv("HNF1B_MCP_TRUSTED_PROXIES", "not-a-network")
    with pytest.raises(ValidationError):
        Settings()


def test_settings_are_read_once():
    assert get_settings() is get_settings()


def test_char_budget_of_unknown_mode_is_compact():
    assert char_budget("minimal") == 4000
    assert char_budget("nonsense") == char_budget("compact") == 12000


def test_starting_the_server_does_not_load_the_response_models():
    """They serve the contract tests only and take memory and start-up time."""
    code = (
        "import sys, hnf1b_mcp.server;"
        "sys.exit('hnf1b_mcp.contract._generated_models' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
