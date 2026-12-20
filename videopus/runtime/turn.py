"""The main agent's input and parsed reply for one step."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..content import to_plain_dict
from ..core import Action
from ..media.image import sanitize_image_payloads


@dataclass
class MainTurn:
    step_id: int
    request: list[dict]
    instructions: str
    text: str
    reasoning: str
    response_id: str | None
    usage: dict | None
    previous_response_id: str | None = None
    output_items: list[dict] = field(default_factory=list)
    message: dict | None = None
    actions: list[Action] = field(default_factory=list)

    def _output_record(self) -> dict:
        record = {"output_items": sanitize_image_payloads(self.output_items)}
        if self.message is not None:
            record["message"] = sanitize_image_payloads(self.message)
        return record

    def history_record(self, model: str, api_version: str | None, *, finalizing: bool) -> dict:
        return {
            "step_id": self.step_id,
            "phase": "planning",
            "model_name": model,
            "api_version": api_version,
            **({"api_mode": "chat_completions"} if self.message is not None else {}),
            "previous_response_id": self.previous_response_id,
            "response_id": self.response_id,
            "input_sent": sanitize_image_payloads(self.request),
            **self._output_record(),
            "usage": self.usage,
            "reasoning_content": self.reasoning,
            "final_answer_required": finalizing,
        }

    def trajectory_record(self, *, overview: dict | None, final: bool = False) -> dict:
        """Finalization requests have no overview field, even on the first step."""
        record = {
            "agent": "main_agent",
            "request": sanitize_image_payloads(self.request),
            "instructions": self.instructions,
            "response_text": self.text,
            "reasoning_content": self.reasoning,
        }
        if overview is not None:
            record["overview"] = overview
        record.update(self._output_record())
        if final:
            record["usage"] = to_plain_dict(self.usage)
        return record
