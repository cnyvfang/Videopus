"""Public labels for immutable conversation configurations; never expose settings."""
from __future__ import annotations

import json
from pathlib import Path


def configuration_label(value) -> dict:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError("Invalid configuration label.")
    identifier, name = value.get("id", ""), value.get("name") or "Conversation configuration"
    if not isinstance(identifier, str) or len(identifier) > 128 or not isinstance(name, str) or len(name) > 128:
        raise ValueError("Invalid configuration label.")
    return {"id": identifier, "name": name.strip() or "Conversation configuration"}


def saved_configuration_label(folder: Path) -> dict | None:
    try:
        value = json.loads((folder / "request.json").read_text()).get("configuration")
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None
