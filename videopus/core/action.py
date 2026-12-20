import json
from typing import Any, Dict, Mapping, Optional

from ..inspection_modes import DETAIL_MODE, inspect_mode_display_name


class Action:
    """
    Represents an action with:
      - function_name (e.g. 'inspect_video')
      - parameters    (a dictionary of parameter_name -> value)
    """

    def __init__(
        self,
        function_name: str,
        parameters: Optional[Mapping[str, Any]] = None,
        function_id: Optional[str] = None,
    ):
        self.function_name = function_name
        self.parameters = dict(parameters) if parameters else {}
        self.function_id = function_id

    def __str__(self) -> str:
        return self.log_summary()

    def to_dict(self) -> Dict[str, Any]:
        return {"function": self.function_name, "parameters": self.parameters, "id": self.function_id}

    def log_summary(self) -> str:
        """Return a compact one-line summary for human-readable logs."""
        parts = [str(self.function_name or "<unknown>")]
        if self.function_id:
            parts.append(f"id={self.function_id}")

        if self.function_name == "inspect_video":
            parts.extend(self._inspect_video_log_parts())
        elif self.parameters:
            parts.append(f"params={json.dumps(self._parameter_summary(), ensure_ascii=False)}")

        return " | ".join(parts)

    def log_details(self) -> str:
        """Return a readable multi-line summary for verbose logs."""
        lines = [self.log_summary()]
        if self.function_name == "inspect_video":
            ranges = self.parameters.get("ranges")
            if isinstance(ranges, list):
                for idx, item in enumerate(ranges, start=1):
                    if not isinstance(item, dict):
                        lines.append(f"  range {idx}: <invalid range item>")
                        continue
                    start = item.get("start", "?")
                    end = item.get("end", "?")
                    mode = inspect_mode_display_name(
                        item.get("mode", DETAIL_MODE)
                    )
                    query = self._summarize_value(item.get("query", ""), max_text=120)
                    lines.append(
                        f"  range {idx}: {start}-{end}s | mode={mode} | query={query}"
                    )
        return "\n".join(lines)

    def _parameter_summary(self) -> Dict[str, Any]:
        """Return a concise, log-friendly summary of action parameters."""
        if not self.parameters:
            return {}

        if self.function_name == "inspect_video":
            return self._inspect_video_parameter_summary()

        return {key: self._summarize_value(value) for key, value in self.parameters.items()}

    def _inspect_video_parameter_summary(self) -> Dict[str, Any]:
        summary: Dict[str, Any] = {}
        ranges = self.parameters.get("ranges")

        if isinstance(ranges, list):
            summary["ranges_count"] = len(ranges)
            spans = []
            for item in ranges[:5]:
                if not isinstance(item, dict):
                    continue
                start = item.get("start")
                end = item.get("end")
                if start is not None and end is not None:
                    spans.append(f"{start}-{end}s")
            if spans:
                if len(ranges) > len(spans):
                    spans.append(f"+{len(ranges) - len(spans)} more")
                summary["ranges"] = spans
            modes = [
                inspect_mode_display_name(item.get("mode", DETAIL_MODE))
                for item in ranges
                if isinstance(item, dict)
            ]
            if modes:
                summary["modes"] = modes[:5]
                if len(modes) > 5:
                    summary["modes"].append(f"+{len(modes) - 5} more")

        if "query" in self.parameters:
            summary["query"] = self._summarize_value(self.parameters["query"])

        return summary

    def _inspect_video_log_parts(self) -> list[str]:
        parts: list[str] = []
        ranges = self.parameters.get("ranges")
        if isinstance(ranges, list):
            parts.append(f"ranges={len(ranges)}")
            spans = []
            modes = []
            for item in ranges[:5]:
                if isinstance(item, dict) and item.get("start") is not None and item.get("end") is not None:
                    spans.append(f"{item['start']}-{item['end']}s")
                    modes.append(
                        inspect_mode_display_name(
                            item.get("mode", DETAIL_MODE)
                        )
                    )
            if spans:
                if len(ranges) > len(spans):
                    spans.append(f"+{len(ranges) - len(spans)} more")
                parts.append(f"spans={', '.join(spans)}")
            if modes:
                mode_set = sorted(set(modes))
                parts.append(f"modes={', '.join(mode_set)}")
        return parts

    @staticmethod
    def _summarize_value(value: Any, *, max_items: int = 5, max_text: int = 160) -> Any:
        if isinstance(value, str):
            text = " ".join(value.split())
            if len(text) > max_text:
                return f"{text[:max_text]}..."
            return text
        if isinstance(value, list):
            summary: Dict[str, Any] = {"count": len(value)}
            if value:
                summary["sample"] = [
                    Action._summarize_value(item, max_items=max_items, max_text=max_text)
                    for item in value[:max_items]
                ]
                if len(value) > max_items:
                    summary["truncated"] = len(value) - max_items
            return summary
        if isinstance(value, dict):
            items = list(value.items())
            summary = {
                str(key): Action._summarize_value(item, max_items=max_items, max_text=max_text)
                for key, item in items[:max_items]
            }
            if len(items) > max_items:
                summary["..."] = f"+{len(items) - max_items} more keys"
            return summary
        return value
