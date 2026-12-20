"""Filesystem-safe naming helpers shared by command-line entry points."""

from __future__ import annotations

import re
from typing import Any


UNSAFE_PATH_COMPONENT_RE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_path_component(value: Any, fallback: str) -> str:
    """Return a portable, non-empty filename component."""
    normalized = UNSAFE_PATH_COMPONENT_RE.sub("_", str(value or "").strip())
    return normalized.strip("._-") or fallback


def normalize_output_suffix(value: str | None) -> str:
    """Normalize an optional user-provided run-directory suffix."""
    suffix = UNSAFE_PATH_COMPONENT_RE.sub("_", str(value or "").strip())
    suffix = suffix.strip("._-")
    if value and not suffix:
        raise ValueError(
            "--output_suffix must contain a letter, number, dot, dash, "
            "or underscore."
        )
    return suffix


__all__ = ["normalize_output_suffix", "safe_path_component"]
