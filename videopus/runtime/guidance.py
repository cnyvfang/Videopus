import copy

from ..prompting import format_prompt_template
from ..tools.answer import build_force_answer_guidance
from ..tools.overview import build_overview_input_content


class GuidanceRuntimeMixin:
    def _build_instructions(self) -> str:
        return self.messages[0]["content"]

    def _turn_guidance_text(
        self,
        *,
        final_answer_required: bool = False,
    ) -> str:
        return self._force_answer_guidance().strip() if final_answer_required else ""

    def _empty_response_guidance(self, force_answer: bool) -> str:
        if force_answer:
            return (
                "No final answer text was produced. Return the final answer directly "
                "in XML using exactly one <answer>...</answer> tag, and do not inspect more."
            )
        return (
            "No final answer or tool call was produced. Return XML with exactly one "
            f"<answer>...</answer> tag if evidence is sufficient; otherwise {self._tool_prompt_hint()}."
        )

    def _input_with_turn_guidance(
        self,
        input_items: list,
        turn_type: str | None,
        *,
        final_answer_required: bool = False,
    ) -> list:
        request_input = copy.deepcopy(input_items or [])
        guidance_text = self._turn_guidance_text(
            final_answer_required=final_answer_required,
        )
        if not guidance_text:
            return request_input
        for item in reversed(request_input):
            if not isinstance(item, dict) or item.get("type") != "function_call_output":
                continue
            output = item["output"]
            if isinstance(output, str):
                item["output"] = f"{output}\n\n{guidance_text}"
            elif isinstance(output, list):
                output.append({"type": "input_text", "text": guidance_text})
            else:
                raise TypeError("function_call_output.output must be text or a content list.")
            return request_input
        if turn_type == "first" and self._append_text_to_user_prompt(
            request_input,
            guidance_text,
        ):
            return request_input
        self._append_user_guidance_message(request_input, guidance_text)
        return request_input

    def _user_guidance_message(self, text: str) -> dict:
        return {
            "role": "user",
            "content": [
                {
                    "type": "input_text",
                    "text": text,
                }
            ],
        }

    def _append_user_guidance_message(self, request_input: list, text: str) -> None:
        if not text:
            return
        request_input.append(self._user_guidance_message(text))

    def _append_text_to_user_prompt(self, request_input: list, text: str) -> bool:
        if not text:
            return True
        for item in reversed(request_input):
            if not isinstance(item, dict) or item.get("role") != "user":
                continue
            content = item.get("content")
            if isinstance(content, str):
                item["content"] = f"{content.rstrip()}\n\n{text}"
                return True
            if isinstance(content, list):
                for part in reversed(content):
                    if (
                        isinstance(part, dict)
                        and part.get("type") in {"input_text", "text"}
                        and isinstance(part.get("text"), str)
                    ):
                        part["text"] = f"{part['text'].rstrip()}\n\n{text}"
                        return True
                return False
        return False

    def _force_answer_guidance(self) -> str:
        return build_force_answer_guidance(self.config)

    def _tool_prompt_hint(self) -> str:
        if self.api_mode == "responses":
            tool_names = [tool["name"] for tool in self._active_response_tools()]
        else:
            tool_names = [
                tool_name
                for tool_name in (self._tool_schema_name(tool) for tool in self._active_tools())
                if tool_name
            ]
        if not tool_names:
            return "return a direct XML final answer"
        if len(tool_names) == 1:
            return f"call `{tool_names[0]}`"
        return "call " + " or ".join(f"`{tool_name}`" for tool_name in tool_names)

    def _build_initial_input_content(self, question: str, subtitles_str: str) -> list[dict]:
        """
        Build the question text for the first user turn.
        """
        key = "WITH_SUBTITLE" if self.subtitles else "WITHOUT_SUBTITLE"
        prompt_text = format_prompt_template(
            self.config,
            f"MAIN_AGENT.{key}.INSTRUCT_PROMPT_TEMPLATE",
            subtitles=subtitles_str if self.subtitles else "",
            question=question,
        )
        return [{"type": "input_text", "text": prompt_text}]

    @staticmethod
    def _compose_initial_user_content(
        overview_content: list[dict],
        question_content: list[dict],
    ) -> list[dict]:
        """Keep the overview before the single question/subtitle text block."""
        return [*(overview_content or []), *(question_content or [])]

    def _build_overview_input_content(self, question: str) -> tuple[list[dict], dict]:
        prepared = getattr(self, "_prefetched_overview_input", None)
        if prepared is not None:
            self._prefetched_overview_input = None
            return prepared
        return build_overview_input_content(
            config=self.config,
            parameters={
                "vr": self.vr,
                "question": question,
            },
        )

    def _overview_record(self) -> dict:
        metadata = getattr(self, "overview_metadata", {}) or {}
        image_previews = metadata.get("image_previews") or []
        if not image_previews:
            return {}
        record = {
            "source": metadata.get("source", "overview_input"),
            "attached_frame_count": metadata.get("attached_frame_count"),
            "attached_image_count": metadata.get("attached_image_count"),
            "sample_offset": metadata.get("sample_offset"),
            "sampled_fps": metadata.get("sampled_fps"),
            "grid_rows": metadata.get("grid_rows"),
            "grid_cols": metadata.get("grid_cols"),
            "grid_selection": copy.deepcopy(metadata.get("grid_selection")),
            "effective_frame_width": metadata.get("effective_frame_width"),
            "effective_frame_height": metadata.get("effective_frame_height"),
            "image_previews": image_previews,
        }
        return record


__all__ = ["GuidanceRuntimeMixin"]
