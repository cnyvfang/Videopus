from .inspect_video import execute_inspect_video, inspect_video_tool
from .registry import ToolRegistry


TOOLS = {
    "inspect_video": inspect_video_tool,
}

TOOL_FUNCTIONS = {
    "inspect_video": execute_inspect_video,
}

DEFAULT_TOOL_REGISTRY = ToolRegistry(
    tools=TOOLS,
    tool_functions=TOOL_FUNCTIONS,
)

__all__ = [
    "DEFAULT_TOOL_REGISTRY",
    "TOOLS",
    "TOOL_FUNCTIONS",
    "ToolRegistry",
    "execute_inspect_video",
]
