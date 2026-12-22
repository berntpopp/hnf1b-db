"""Exceptions of the Ensembl REST clients."""

from typing import Optional


class VEPError(Exception):
    """Base exception for VEP API errors."""


class VEPRateLimitError(VEPError):
    """Rate limit exceeded (429)."""

    def __init__(self, message: str, retry_after: Optional[float] = None) -> None:
        """Store how many seconds the upstream asked to wait."""
        super().__init__(message)
        self.retry_after = retry_after


class VEPNotFoundError(VEPError):
    """Variant not found or invalid format (400/404)."""


class VEPTimeoutError(VEPError):
    """API request timed out."""


class VEPAPIError(VEPError):
    """General API error."""
