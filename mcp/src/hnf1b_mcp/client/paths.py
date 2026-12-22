"""Build concrete API paths from the contract's path templates."""

from __future__ import annotations

from urllib.parse import quote

from ..services.errors import McpToolError


def build_path(template: str, **params: str) -> str:
    """Fill a path template with caller-supplied identifiers.

    Every value ends up as exactly one path segment. Percent-encoding alone
    cannot guarantee that: servers decode ``%2F`` back to ``/`` before routing,
    so a value containing a slash (or a dot segment) would reach a different
    route than the allowlist checked. Such a value cannot name a record, so it
    is refused.

    Args:
        template: A path constant from the generated contract, e.g.
            ``/phenopackets/{phenopacket_id}``.
        **params: One value per placeholder.

    Returns:
        The path with every value percent-encoded (``safe=""``).

    Raises:
        McpToolError: ``invalid_input`` when a value is empty, a dot segment, or
            contains a path separator or control character.
    """
    quoted: dict[str, str] = {}
    for name, raw in params.items():
        value = str(raw).strip()
        if (
            not value
            or value in (".", "..")
            or "/" in value
            or "\\" in value
            or not value.isprintable()
        ):
            raise McpToolError(
                "invalid_input",
                f"{raw!r} is not a valid {name}",
                field=name,
                hint=(
                    "use an identifier returned by hnf1b_search or"
                    " hnf1b_search_variants unchanged"
                ),
            )
        quoted[name] = quote(value, safe="")
    return template.format(**quoted)
