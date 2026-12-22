"""Audit logging for variant searches, authentication and user administration.

Records go to the ``audit`` logger with their fields in ``extra=``;
:mod:`app.core.logging_config` renders those fields as JSON.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from app.core.logging_config import mask_email

# Own level: audit events are emitted whatever LOG_LEVEL is.
audit_logger = logging.getLogger("audit")
audit_logger.setLevel(logging.INFO)


def log_variant_search(
    client_ip: str,
    user_id: Optional[str],
    query: Optional[str],
    variant_type: Optional[str],
    classification: Optional[str],
    gene: Optional[str],
    consequence: Optional[str],
    result_count: int,
    request_path: str,
) -> None:
    """Log variant search query for audit trail.

    Args:
        client_ip: Client IP address; recorded for signed-in users only, because
            a visitor's address next to a variant can point to their own health
        user_id: Authenticated user ID (if available, otherwise "anonymous");
            an email address is masked
        query: Search query text (HGVS notation, variant ID, etc.)
        variant_type: Variant type filter applied
        classification: Classification filter applied
        gene: Gene filter applied
        consequence: Molecular consequence filter applied
        result_count: Number of results returned
        request_path: Full request path/URL

    Audit Log Format:
        Structured JSON log entry with timestamp, user info, search criteria,
        and results count.

    GDPR Compliance:
        - Logs search queries (not actual patient data)
        - Captures user actions for accountability
        - Enables data access auditing
        - Can be used to demonstrate compliance with data protection regulations

    Example Log Entry:
        {
            "event": "VARIANT_SEARCH",
            "timestamp": "2025-10-27T12:34:56.789Z",
            "client_ip": "192.168.1.100",
            "user_id": "u***@example.com",
            "search_criteria": {
                "query": "c.1654-2A>T",
                "variant_type": "SNV",
                "classification": "PATHOGENIC",
                "gene": "HNF1B",
                "consequence": "Splice Acceptor"
            },
            "result_count": 3,
            "request_path": "/api/v2/phenopackets/aggregate/all-variants"
        }
    """
    # Build search criteria dictionary (only include non-None values)
    search_criteria = {}
    if query:
        search_criteria["query"] = query
    if variant_type:
        search_criteria["variant_type"] = variant_type
    if classification:
        search_criteria["classification"] = classification
    if gene:
        search_criteria["gene"] = gene
    if consequence:
        search_criteria["consequence"] = consequence

    # Create structured log entry
    log_entry = {
        "event": "VARIANT_SEARCH",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "client_ip": client_ip if user_id else None,
        "user_id": mask_email(user_id)
        if user_id and "@" in user_id
        else user_id or "anonymous",
        "search_criteria": search_criteria,
        "result_count": result_count,
        "request_path": request_path,
    }

    # Log as structured JSON (easy to parse for analysis)
    audit_logger.info("VARIANT_SEARCH", extra=log_entry)


def log_rate_limit_exceeded(
    client_ip: str,
    request_count: int,
    request_path: str,
) -> None:
    """Log rate limit violation for security monitoring.

    Args:
        client_ip: Client IP address that exceeded limit
        request_count: Number of requests made
        request_path: Request path that was rate limited

    Use Case:
        - Security monitoring for API abuse
        - Identify potential DDoS attempts
        - Track repeated violations for blocking
    """
    log_entry = {
        "event": "RATE_LIMIT_EXCEEDED",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "client_ip": client_ip,
        "request_count": request_count,
        "request_path": request_path,
        "severity": "WARNING",
    }

    audit_logger.warning("RATE_LIMIT_EXCEEDED", extra=log_entry)


def log_user_action(*, user_id: int, action: str, details: str) -> None:
    """Log an authentication or user-management action.

    Args:
        user_id: User the action applies to
        action: Action type (LOGIN, LOGOUT, PASSWORD_CHANGE, etc.)
        details: Action details; must not contain secrets or raw emails
    """
    audit_logger.info(
        "USER_ACTION",
        extra={
            "event": "USER_ACTION",
            "action": action,
            "user_id": user_id,
            "details": details,
        },
    )


def log_auth_failure(*, reason: str, client_ip: str, user_id: int | None) -> None:
    """Log a rejected credential.

    The submitted username is not logged for unknown accounts: people type
    passwords into the wrong field.

    Args:
        reason: BAD_PASSWORD, UNKNOWN_USER, LOCKED_OUT, ACCOUNT_LOCKED,
            INACTIVE, BAD_CURRENT_PASSWORD or REFRESH_TOKEN_REUSED
        client_ip: Client IP address
        user_id: Account concerned, if it exists
    """
    audit_logger.warning(
        "AUTH_FAILURE",
        extra={
            "event": "AUTH_FAILURE",
            "reason": reason,
            "client_ip": client_ip,
            "user_id": user_id,
        },
    )
