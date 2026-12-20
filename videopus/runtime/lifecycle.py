import copy
import random
import re
import time

from ..config import normalize_optional_config
from ..core import Action, TrajectoryStep
from ..prompting import build_prompt_cache_key, format_prompt_template
from ..tools.answer import build_answer_base_guidance
from ..tools.inspect_video import (
    build_inspect_video_base_guidance,
    build_inspect_video_tool,
)
from ..tools.inspect_video.visual_evidence import reset_returned_visual_state
from ..tools.schema import to_responses_tools
from .turn import MainTurn


class LifecycleRuntimeMixin:
    def _tool_schema_name(self, tool: dict) -> str | None:
        if not isinstance(tool, dict):
            return None
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            return tool["function"].get("name")
        return tool.get("name")

    def _configured_tool_names(self) -> list[str]:
        return ["inspect_video"] if self.config.get("inspect_video_enabled", True) else []

    def _active_tools(self) -> list[dict]:
        active_names = set(self._configured_tool_names())
        active_tools = []
        for tool in self.tools:
            tool_name = self._tool_schema_name(tool)
            if tool_name not in active_names:
                continue
            if tool_name == "inspect_video":
                active_tools.append(build_inspect_video_tool(self.config))
            else:
                active_tools.append(copy.deepcopy(tool))
        return active_tools

    def _active_response_tools(self) -> list[dict]:
        return to_responses_tools(self._active_tools(), self.config)

    def _log_section(self, title: str, content=None, marker: str = "=") -> None:
        if not self.verbose:
            return
        line = marker * 88
        print(f"\n{line}\n{title}\n{line}")
        if content is not None:
            print(content)

    def _record_timing(self, step_id: int | str, name: str, elapsed: float, **extra) -> None:
        record = {
            "step_id": step_id,
            "name": name,
            "elapsed_seconds": round(float(elapsed), 4),
        }
        for key, value in extra.items():
            if value is not None:
                record[key] = value
        self.timing_records.append(record)

    def _tool_call_limit(self) -> int | None:
        if self.max_tool_calls is None:
            return None
        try:
            return max(0, int(self.max_tool_calls))
        except (TypeError, ValueError):
            return None

    def _tool_calls_remaining(self) -> int | None:
        limit = self._tool_call_limit()
        if limit is None:
            return None
        return max(0, limit - self.tool_calls_used)

    def _should_force_answer_for_tool_budget(self) -> bool:
        remaining = self._tool_calls_remaining()
        return remaining is not None and remaining <= 0

    def _final_answer_requested(self) -> bool:
        callback = self.config.get("_final_answer_requested")
        return bool(callback and callback())

    def _save_answer_checkpoint(self) -> None:
        callback = self.config.get("_save_answer_checkpoint")
        if callback:
            callback(self)

    def _print_timing_summary(self) -> None:
        if not self.debug_timing or not self.timing_records:
            return
        self._log_section(
            "TIMING SUMMARY",
            "\n".join(self._format_timing_record(record) for record in self.timing_records),
        )

    def _format_timing_record(self, record: dict) -> str:
        step_id = record.get("step_id")
        name = record.get("name")
        elapsed = record.get("elapsed_seconds")
        extras = " ".join(
            f"{key}={value}"
            for key, value in record.items()
            if key not in {"step_id", "name", "elapsed_seconds"}
        )
        line = f"[timing] step={step_id} {name}: {elapsed:.4f}s"
        if extras:
            line += f" {extras}"
        return line

    def _actions_log_title(self, step: int, actions: list[Action]) -> str:
        inspect_ranges = sum(
            len(action.parameters.get("ranges"))
            for action in actions
            if action.function_name == "inspect_video"
            and isinstance(action.parameters.get("ranges"), list)
        )
        title = f"STEP {step}/{self.max_steps} | ACTIONS TO EXECUTE | tool_calls={len(actions)}"
        if inspect_ranges:
            title += f", inspect_ranges={inspect_ranges}"
        return title

    def _actions_log_body(self, actions: list[Action], *, details: bool = True) -> str:
        if not actions:
            return "[no actions]"
        lines = []
        for idx, action in enumerate(actions, start=1):
            action_text = action.log_details() if details else action.log_summary()
            action_lines = action_text.splitlines() or [str(action)]
            lines.append(f"{idx}. {action_lines[0]}")
            lines.extend(f"   {line}" for line in action_lines[1:])
        return "\n".join(lines)

    def _make_session_id(self) -> str:
        return f"{int(time.time() * 1000)}{random.randint(1000, 9999)}"

    def _set_session_id(self, session_id: str | None = None) -> str:
        self.session_id = str(session_id or self._make_session_id())
        self.extra_headers = self._format_session_headers(self.extra_headers_template)
        self.config["api_session_id"] = self.session_id
        self.config["api_extra_headers"] = self.extra_headers
        return self.session_id

    def _format_session_headers(self, headers: dict) -> dict:
        formatted = {}
        for key, value in dict(headers or {}).items():
            if isinstance(value, str):
                formatted[key] = value.replace("{session_id}", self.session_id)
            else:
                formatted[key] = value
        return formatted

    def _initialize_run_state(self) -> None:
        self.messages = self.construct_initial_messages()
        self.final_answer = None
        self.raw_final_answer = None
        self.question = None
        self.next_response_input: list[dict] = []
        self.responses_history: list[dict] = []
        self.responses_output_replay: list[dict] = []
        self.previous_response_id: str | None = None
        self.main_response_history: list[dict] = []
        self.trajectory_steps: list[TrajectoryStep] = []
        self.reasoning_summaries: list[dict] = []
        self.final_response_record: dict = {}
        self.timing_records: list[dict] = []
        self.tool_calls_used = 0

    def reset(self) -> None:
        """Start a fresh run with the original routing identity."""
        self._set_session_id(self.initial_session_id)
        self._initialize_run_state()
        self.overview_metadata = {}
        reset_returned_visual_state(self.config)

    def construct_initial_messages(self) -> list[dict]:
        """
        Build the initial system message.
        """
        return [
            {
                "role": "system",
                "content": format_prompt_template(
                    self.config,
                    "MAIN_AGENT.BASE_PROMPT",
                    **self._base_prompt_kwargs(),
                ),
            }
        ]

    def _base_prompt_kwargs(self) -> dict:
        return {
            "enabled_tools": "the tools provided in this request",
            "tool_guidance": build_inspect_video_base_guidance(self.config),
            "final_answer_guidance": build_answer_base_guidance(self.config),
        }

    def _prompt_cache_key(self, role: str) -> str | None:
        return build_prompt_cache_key(
            self.config,
            role,
            shard_source=self.video_path,
        )

    def _prompt_cache_retention(self) -> str | None:
        return normalize_optional_config(self.config.get("prompt_cache_retention"))

    def _extract_answer(self, text: str) -> str:
        """Extract the required XML answer, falling back to the raw text."""
        text = (text or "").strip()
        match = re.search(r"<answer>\s*(.*?)\s*</answer>", text, flags=re.DOTALL)
        return match.group(1).strip() if match else text

    def _log_run_start(self, question: str) -> None:
        video_id = self.video_path.split("/")[-1].split(".")[0]
        lines = [f"Video ID: {video_id}", f"Duration: {self.duration:.1f}s"]
        if self.api_mode == "chat_completions":
            lines.extend(["API mode: chat_completions", f"Client type: {self.client_type}"])
        lines.extend(
            [
                f"Main model: {self.main_model_name}",
                f"Sub model: {self.sub_model_name}",
                f"Max steps: {self.max_steps}",
                f"Max tool calls per run: {self.max_tool_calls}",
                f"Inspect ranges max workers: {self.inspect_video_max_workers}",
                f"Require initial tool: {self.require_initial_tool}",
                f"Question:\n{question}",
            ]
        )
        self._log_section("Videopus RUN START", "\n".join(lines))

    def _log_main_turn(self, turn: MainTurn) -> None:
        label = f"STEP {turn.step_id}/{self.max_steps} | MAIN_AGENT"
        self._log_section(f"{label} RESPONSE", turn.text or "[no final text; see tool calls below]")
        if turn.reasoning:
            self._log_section(f"{label} REASONING", turn.reasoning, marker="-")
        if turn.actions:
            self._log_section(
                f"{label} TOOL CALLS",
                self._actions_log_body(turn.actions, details=False),
                marker="-",
            )
            self._log_section(
                self._actions_log_title(turn.step_id, turn.actions),
                self._actions_log_body(turn.actions),
            )

    def _log_tool_result(self, step_id: int, action: Action, outcome: str, reasoning: str) -> None:
        label = f"STEP {step_id}/{self.max_steps} | SUB_AGENT"
        call = f"{action.function_name} | call_id={action.function_id}"
        self._log_section(f"{label} OUTPUT | {call}", outcome)
        if reasoning:
            self._log_section(f"{label} REASONING | {call}", reasoning, marker="-")

    def _log_answer(self, turn: MainTurn, *, finalizing: bool) -> None:
        label = f"STEP {turn.step_id}/{self.max_steps}"
        if finalizing and turn.reasoning:
            self._log_section(f"{label} | FINALIZATION REASONING", turn.reasoning, marker="-")
        self._log_section(
            f"{label} | FINAL ANSWER",
            f"Raw:\n{self.raw_final_answer}\n\nParsed:\n{self.final_answer}",
        )


__all__ = ["LifecycleRuntimeMixin"]
