"""Convert Chat Completions tools to the standard Responses schema."""

from __future__ import annotations

from typing import Any

from ..config import config_bool


def to_responses_tools(
    tools: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Convert Chat Completions function tools to Responses API tools."""
    responses_tools = []
    strict_enabled = config_bool(config.get("responses_tool_strict_enabled"), True)

    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") != "function":
            responses_tools.append(tool)
            continue
        function = tool.get("function")
        if not function:
            responses_tools.append(tool)
            continue

        function_name = function["name"]
        description = function.get("description", "")
        parameters = function.get("parameters", {})
        responses_tool = {
            "type": "function",
            "name": function_name,
            "description": description,
            "parameters": parameters,
        }
        if "strict" in function:
            responses_tool["strict"] = strict_enabled and function["strict"]
        responses_tools.append(responses_tool)
    return responses_tools


__all__ = ["to_responses_tools"]
