"""Shared account-region filtering for OpenAI-compatible HTTP responses."""

import re
from typing import Any


DEFAULT_BLOCKED_ACCOUNT_REGIONS = (
    "australiaeast",
    "uksouth",
    "swedencentral",
)


class BlockedAccountRegionError(RuntimeError):
    """Raised when a completed response came from a blocked backend region."""


def normalize_account_region(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def normalize_blocked_region(value: Any) -> str:
    normalized = normalize_account_region(value)
    for prefix in ("globaltt", "global"):
        if normalized.startswith(prefix) and len(normalized) > len(prefix):
            return normalized[len(prefix) :]
    return normalized


def blocked_account_region(account_id: str | None, blocked_regions) -> str | None:
    normalized_account_id = normalize_account_region(account_id)
    if not normalized_account_id or not blocked_regions:
        return None
    if isinstance(blocked_regions, str):
        blocked_regions = [blocked_regions]
    for region in blocked_regions:
        normalized_region = normalize_blocked_region(region)
        if normalized_region and normalized_region in normalized_account_id:
            return normalized_region
    return None


def resolve_blocked_account_regions(config: dict) -> tuple[str, ...]:
    value = config.get(
        "api_blocked_account_regions",
        DEFAULT_BLOCKED_ACCOUNT_REGIONS,
    )
    if value is None:
        return ()
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple, set)):
        raise ValueError(
            "api_blocked_account_regions must be a list or comma-separated string"
        )
    return tuple(str(region).strip() for region in value if str(region).strip())


def parse_response_with_account_region_guard(
    raw_response,
    blocked_regions,
    *,
    api_name: str = "OpenAI API",
):
    """Reject a blocked raw response, otherwise return its parsed SDK object."""
    account_id = raw_response.headers.get("x-account-id")
    blocked_region = blocked_account_region(account_id, blocked_regions)
    if blocked_region is not None:
        raise BlockedAccountRegionError(
            f"{api_name} returned blocked account region {blocked_region!r} "
            f"from x-account-id {account_id!r}; discarding response."
        )
    return raw_response.parse()
