"""Fail-closed serialization helpers for public and curator representations."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any


class PublicRepresentationError(ValueError):
    """A document cannot safely be emitted as a public representation."""


_WORD_CHARACTER = re.compile(r"\w")
_RESTRICTED_LOCAL_KEYS = {
    "hnf1bcuration",
    "email",
    "reviewer",
    "revieweremail",
    "reviewerid",
    "comment",
    "comments",
    "password",
    "credential",
    "credentials",
    "sourcereportid",
    "sourcedatasetid",
    "sourcesystem",
    "sourceidentity",
    "raw",
    "rawvalue",
    "rawvalues",
    "rawreport",
    "migrationmetadata",
    "apikey",
    "api_key",
    "accesstoken",
    "access_token",
    "secret",
    "clientsecret",
    "client_secret",
    "dateofbirth",
}


def _normalize_key(key: str) -> str:
    """Fold case and separators so ``api_key`` and ``apiKey`` compare equal."""
    return re.sub(r"[^a-z0-9]", "", key.lower())


_RESTRICTED_NORMALIZED_KEYS = frozenset(map(_normalize_key, _RESTRICTED_LOCAL_KEYS))


@lru_cache(maxsize=4096)
def _forbidden_key(key: str) -> bool:
    """Return whether key represents local restricted provenance or PII.

    Runs for every key of every publicly served document, and those documents
    share a small vocabulary, so the verdict is cached per distinct key.
    """
    return _normalize_key(key) in _RESTRICTED_NORMALIZED_KEYS


def _contains_email(text: str) -> bool:
    r"""Return whether ``text`` contains an email-like token, in linear time.

    Exactly equivalent to searching for ``\b[^\s@]+@[^\s@]+\.[^\s@]+\b``,
    which backtracks quadratically on long strings without whitespace.
    """
    if "@" not in text:
        return False
    for token in text.split():
        runs = token.split("@")
        for local, domain in zip(runs, runs[1:]):
            dot = domain.find(".", 1)
            if (
                dot != -1
                and _WORD_CHARACTER.search(domain, dot + 1)
                and _WORD_CHARACTER.search(local)
            ):
                return True
    return False


def _redact(value: Any) -> Any:
    """Recursively remove only known local restricted keys from a document."""
    if isinstance(value, dict):
        return {
            key: _redact(nested)
            for key, nested in value.items()
            if not _forbidden_key(key)
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str) and _contains_email(value):
        return None
    return value


def redact_public_document(document: dict[str, Any]) -> dict[str, Any]:
    """Return the recursive public GA4GH-safe projection of ``document``.

    Local curation/provenance keys are recursively removed, including snake- /
    camel-case aliases. All remaining fields are preserved so public list,
    detail, search, related, and export representations cannot silently lose
    valid GA4GH fields.
    """
    if not isinstance(document, dict):
        raise PublicRepresentationError("phenopacket document must be an object")
    return _redact(document)


def strip_restricted_for_ga4gh(value: Any) -> Any:
    """Remove only local restricted material, preserving parser-valid GA4GH keys."""
    if isinstance(value, list):
        return [strip_restricted_for_ga4gh(item) for item in value]
    if not isinstance(value, dict):
        if isinstance(value, str) and _contains_email(value):
            raise PublicRepresentationError(
                "GA4GH representation contains email-like data"
            )
        return value
    return {
        key: strip_restricted_for_ga4gh(nested)
        for key, nested in value.items()
        if not _forbidden_key(key)
    }


def sanitize_profile_document(
    document: dict[str, Any],
    *,
    curation_provenance_keys: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Return curator profile content after refusing credential/email leakage.

    Args:
        document: Curator-visible phenopacket document.
        curation_provenance_keys: Normalized otherwise-restricted keys that may
            appear inside ``hnf1bCuration``. Callers pass these only after
            validating that block, so an undeclared key is still refused.
    """

    def check(value: Any, path: str, permitted: frozenset[str]) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                nested_path = f"{path}.{key}"
                if key.lower() == "hnf1bcuration":
                    check(nested, nested_path, curation_provenance_keys)
                    continue
                if _forbidden_key(key) and _normalize_key(key) not in permitted:
                    raise PublicRepresentationError(
                        f"profile contains restricted field at {nested_path}"
                    )
                check(nested, nested_path, permitted)
        elif isinstance(value, list):
            for index, nested in enumerate(value):
                check(nested, f"{path}[{index}]", permitted)
        elif isinstance(value, str) and _contains_email(value):
            raise PublicRepresentationError(
                f"profile contains restricted email-like value at {path}"
            )

    check(document, "$", frozenset())
    return document
