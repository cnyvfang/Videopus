"""Per-request tool selection, independent of saved API configurations."""
from __future__ import annotations

import json
from pathlib import Path


def validate_tool_mode(value: object = None) -> str:
    if value is None:
        return "auto"
    if value not in ("auto", "disabled", "forced"):
        raise ValueError("Tool mode must be auto, disabled, or forced.")
    return value


def validate_question(question: object) -> str:
    if not isinstance(question, str) or not question.strip() or len(question) > 20000:
        raise ValueError("Enter a question between 1 and 20,000 characters.")
    return question.strip()


def saved_tool_mode(folder: Path) -> str:
    for name in ("request.json", "trajectory.json"):
        path = folder / name
        if path.is_file():
            data = json.loads(path.read_text())
            if "tool_mode" in data:
                return validate_tool_mode(data["tool_mode"])
    return "auto"
