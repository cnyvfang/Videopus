import copy

from ...inspection_modes import prompt_terms

_TOOL_TEMPLATE = {
    "type": "function",
    "function": {
        "name": "inspect_video",
        "description": (
            "Inspect one or more candidate video time ranges and return evidence from sampled frames."
        ),
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "ranges": {
                    "type": "array",
                    "description": "Candidate video time ranges to inspect.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start": {
                                "type": "number",
                                "description": "Start timestamp in seconds.",
                            },
                            "end": {
                                "type": "number",
                                "description": "End timestamp in seconds.",
                            },
                            "query": {
                                "type": "string",
                                "description": "Evidence request for this range.",
                            },
                            "mode": {
                                "type": "string",
                                "description": "Inspection mode for this range.",
                                "enum": ["{coverage}", "{detail}"],
                            },
                        },
                        "required": ["start", "end", "query", "mode"],
                        "additionalProperties": False,
                    },
                    "minItems": 1,
                },
            },
            "required": ["ranges"],
            "additionalProperties": False,
        },
    },
}


def build_inspect_video_tool(config: dict | None = None) -> dict:
    """Build a fresh schema using the same vocabulary as the instructions."""
    tool = copy.deepcopy(_TOOL_TEMPLATE)
    items = tool["function"]["parameters"]["properties"]["ranges"]["items"]
    mode = items["properties"]["mode"]
    terms = prompt_terms(config)
    mode["enum"] = [name.format_map(terms) for name in mode["enum"]]
    return tool


inspect_video_tool = build_inspect_video_tool()
