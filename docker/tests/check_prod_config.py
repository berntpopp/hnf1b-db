#!/usr/bin/env python3
"""Check the production Compose configuration as Compose itself renders it.

Merge rules decide what production really gets (an empty `ports: []` in an
overlay removes nothing), so reading the YAML files is not enough. Renders the
base file plus the NPM overlay with `.env.docker.example` in a temporary
directory and never touches a real `.env.docker`. Needs the Docker CLI only.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRETS = {"JWT_SECRET", "ADMIN_PASSWORD", "POSTGRES_PASSWORD", "SMTP_PASSWORD"}
# Set in .env.docker by operators, and must arrive in the MCP container.
MCP_SETTINGS = {
    "HNF1B_MCP_API_KEY": "example-key",
    "HNF1B_MCP_TRUSTED_PROXIES": "192.0.2.0/24",
}
# The same for the API container.
API_SETTINGS = {
    "TRUSTED_PROXY_IPS": "192.0.2.0/24",
    "CSRF_COOKIE_DOMAIN": "example.org",
}
TRUTHY = {"true", "yes", "on", "1", "t", "y"}


def render() -> dict:
    """Return the merged production configuration."""
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        shutil.copytree(ROOT / "docker", workdir / "docker")
        settings = "".join(
            f"\n{k}={v}" for k, v in (MCP_SETTINGS | API_SETTINGS).items()
        )
        (workdir / ".env.docker").write_text(
            (ROOT / ".env.docker.example").read_text() + settings
        )
        # Only these reach Compose: exported variables would override the
        # example values, and the checks below should see the worst case.
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
        env["HOST_BIND_IP"] = "0.0.0.0"
        result = subprocess.run(
            [
                "docker",
                "compose",
                "--env-file=.env.docker",
                "--file=docker/docker-compose.yml",
                "--file=docker/docker-compose.npm.yml",
                "config",
                "--format=json",
            ],
            cwd=workdir,
            env=env,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
    return json.loads(result.stdout)


def find_problems(config: dict) -> list[str]:
    """Return one message for each unsafe production setting."""
    problems = []
    services = config["services"]
    for name, service in services.items():
        environment = service.get("environment") or {}
        if service.get("ports"):
            published = [port.get("published") for port in service["ports"]]
            problems.append(f"{name} publishes host ports {published}")
        if str(environment.get("ENABLE_DEV_AUTH", "")).lower() in TRUTHY:
            problems.append(f"{name} enables the development login")
    for name in ("hnf1b_api", "hnf1b_migrate", "hnf1b_mcp"):
        environment = services[name].get("environment") or {}
        if environment.get("ENVIRONMENT") != "production":
            problems.append(f"{name} does not run with ENVIRONMENT=production")
    leaked = SECRETS & set(services["hnf1b_mcp"].get("environment") or {})
    if leaked:
        problems.append(f"the public MCP container receives {sorted(leaked)}")
    mcp_environment = services["hnf1b_mcp"].get("environment") or {}
    for variable in ("HNF1B_MCP_API_BASE_URL", "HNF1B_MCP_REDIS_URL"):
        if not mcp_environment.get(variable):
            problems.append(f"the MCP container does not receive {variable}")
    for variable, value in MCP_SETTINGS.items():
        if mcp_environment.get(variable) != value:
            problems.append(
                f"{variable} from .env.docker does not reach the MCP server"
            )
    api_environment = services["hnf1b_api"].get("environment") or {}
    for variable, value in API_SETTINGS.items():
        if api_environment.get(variable) != value:
            problems.append(f"{variable} from .env.docker does not reach the API")
    api_url = services["hnf1b_frontend"]["build"]["args"].get("VITE_API_URL", "")
    if not api_url.startswith("/"):
        problems.append(
            f"VITE_API_URL is {api_url!r}; the web app must call the API on its "
            "own origin, or a page reload logs the user out"
        )
    return problems


def main() -> int:
    """Print the result and return the process exit code."""
    problems = find_problems(render())
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if not problems:
        print("Production Compose configuration is safe.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
