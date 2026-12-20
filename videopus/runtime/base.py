"""Run lifecycle shared by the Chat Completions and Responses runners."""

from __future__ import annotations

import time

from ..api.account_region import resolve_blocked_account_regions
from ..api.client import api_timing_fields
from ..content import (
    convert_to_free_form_text_representation,
    responses_content_to_chat_content,
)
from ..core import Action, Observation, Trajectory, TrajectoryStep
from . import final_answer
from .actions import ActionRuntimeMixin
from .guidance import GuidanceRuntimeMixin
from .lifecycle import LifecycleRuntimeMixin
from .turn import MainTurn


class AgentRuntimeMixin(ActionRuntimeMixin, GuidanceRuntimeMixin, LifecycleRuntimeMixin):
    def _start_run(self, question: str) -> float:
        self.reset()
        run_started = time.perf_counter()
        self.config["_run_started_perf"] = run_started
        self.question = question
        setup_started = time.perf_counter()
        subtitles = convert_to_free_form_text_representation(
            self.subtitles, content_type="subtitle"
        )
        chat = self.api_mode == "chat_completions"
        tools = self._active_tools() if chat else self._active_response_tools()
        question_content = self._build_initial_input_content(question, subtitles)
        if chat:
            question_content = responses_content_to_chat_content(question_content)

        overview_started = time.perf_counter()
        overview, metadata = self._build_overview_input_content(question)
        if chat:
            overview = responses_content_to_chat_content(overview)
        self.overview_metadata = metadata
        content = self._compose_initial_user_content(overview, question_content)
        overview_elapsed = time.perf_counter() - overview_started
        initial_message = {"role": "user", "content": content}
        if chat:
            self.messages.append(initial_message)
        else:
            self.next_response_input = [initial_message]
        self._record_timing(
            "setup",
            "prepare_initial_input",
            time.perf_counter() - setup_started,
            subtitles=bool(self.subtitles),
            tools=len(tools),
            overview_input=bool(overview),
            overview_build_seconds=round(overview_elapsed, 4),
            overview_input_frames=metadata.get("attached_frame_count"),
            overview_input_images=metadata.get("attached_image_count"),
        )
        if self.verbose:
            self._log_run_start(question)
        self._save_answer_checkpoint()
        return run_started

    def _main_connection(self) -> dict:
        return {
            "model_name": self.main_model_name,
            "client_type": self.client_type,
            "api_base": self.api_base,
            "api_key": self.api_key,
            "api_version": self.main_api_version,
            "extra_headers": self.extra_headers,
        }

    def _request_limits(self) -> dict:
        return {
            "request_timeout": self.config.get("api_request_timeout_seconds"),
            "max_retries": self.config.get("api_max_retries", 3),
            "blocked_account_regions": resolve_blocked_account_regions(self.config),
        }

    def _tool_choice(self, step_id: int, tools: list[dict]) -> str | None:
        if not tools:
            return None
        return "required" if step_id == 1 and self.require_initial_tool else "auto"

    def _tool_budget_record(self) -> dict:
        return {
            "run_tool_calls_used": self.tool_calls_used,
            "run_tool_calls_remaining": self._tool_calls_remaining(),
        }

    def _record_main_call(
        self,
        step_id: int,
        started: float,
        *,
        finalizing: bool,
        tool_choice: str | None,
        previous_response_id: str | None = None,
    ) -> None:
        finished = time.perf_counter()
        protocol = (
            {"api_mode": "chat_completions"}
            if self.api_mode == "chat_completions"
            else {"prompt_cache_key": self._prompt_cache_key("main_agent")}
        )
        self._record_timing(
            step_id,
            "finalization_api" if finalizing else "main_agent_api",
            finished - started,
            tool_choice=None if finalizing else tool_choice,
            previous_response_id=bool(previous_response_id),
            model_name=self.main_model_name,
            api_version=self.main_api_version,
            **protocol,
            **({} if finalizing else self._tool_budget_record()),
            **api_timing_fields(self.config, started, finished),
        )

    def _record_turn(self, turn: MainTurn, *, finalizing: bool) -> None:
        self.main_response_history.append(
            turn.history_record(self.main_model_name, self.main_api_version, finalizing=finalizing)
        )
        if self.api_mode == "responses":
            self._update_responses_history(turn)
        if turn.reasoning:
            self.reasoning_summaries.append(
                {"step_id": turn.step_id, "agent": "main", "summary": turn.reasoning}
            )

    def _record_parse(self, turn: MainTurn, started: float, *, finalizing: bool) -> None:
        self._record_timing(
            turn.step_id,
            "finalization_parse" if finalizing else "main_agent_parse",
            time.perf_counter() - started,
            output_items=len(turn.output_items),
            actions=len(turn.actions),
            **({} if finalizing else self._tool_budget_record()),
        )
        if not finalizing and self.verbose:
            self._log_main_turn(turn)

    def _execute_tools(self, turn: MainTurn) -> None:
        """Record completed actions in request order before saving the checkpoint."""
        started = time.perf_counter()
        self.tool_calls_used += len(turn.actions)
        results = self._exec_actions_parallel(turn.actions)
        self._record_timing(
            turn.step_id,
            "tool_calls_wall",
            time.perf_counter() - started,
            tool_calls=len(turn.actions),
            **self._tool_budget_record(),
        )

        started = time.perf_counter()
        followup = []
        for action, result in zip(turn.actions, results):
            outcome = self._record_observation(turn, action, result)
            if self.api_mode == "chat_completions":
                # Chat requires all tool replies before any accompanying images.
                self.messages.append(self._chat_tool_result_message(action, outcome))
                followup.extend(
                    self._chat_messages_from_main_agent_input(self._tool_main_agent_input(result))
                )
            else:
                followup.extend(self._responses_tool_result_input(action, result, outcome))
        if self.api_mode == "chat_completions":
            self.messages.extend(followup)
        else:
            self.next_response_input = followup
        self._record_timing(
            turn.step_id,
            "postprocess_observations",
            time.perf_counter() - started,
            observations=len(results),
        )
        self._save_answer_checkpoint()

    def _record_observation(self, turn: MainTurn, action: Action, result: str | dict) -> str:
        self._record_tool_result_timing(turn.step_id, action, result)
        outcome, reasoning, usage = self._normalize_tool_result(result)
        request, response = self._tool_result_details(result)
        if self.verbose:
            self._log_tool_result(turn.step_id, action, outcome, reasoning)
        if reasoning:
            summary = {
                "step_id": turn.step_id,
                "agent": action.function_name,
                "call_id": action.function_id,
                "summary": reasoning,
            }
            if usage:
                summary["usage"] = usage
            self.reasoning_summaries.append(summary)
        self.trajectory_steps.append(
            TrajectoryStep(
                step_id=turn.step_id,
                thought=turn.text,
                action=action,
                observation=Observation(action=action, outcome=outcome),
                reasoning_content=turn.reasoning,
                subagent_reasoning_content=reasoning,
                subagent_usage=usage,
                main_agent=turn.trajectory_record(
                    overview=self._overview_record() if turn.step_id == 1 else {}
                ),
                sub_agent={
                    "agent": action.function_name,
                    "request": request,
                    "response": response,
                    "model_visible_output": outcome,
                    "reasoning_content": reasoning,
                    "usage": usage,
                },
            )
        )
        return outcome

    def _accept_answer(self, turn: MainTurn, *, finalizing: bool) -> None:
        if finalizing:
            if not turn.text.strip():
                raise RuntimeError(
                    "Finalization expected direct XML final answer text, but none was returned."
                )
            if final_answer.response_needs_finalization(self.config, turn.text):
                raise RuntimeError(
                    "Finalization did not return a complete <answer>...</answer> tag."
                )
        self.raw_final_answer = turn.text.strip()
        self.final_answer = self._extract_answer(turn.text)
        if finalizing:
            self._record_turn(turn, finalizing=True)
        overview = None if finalizing else (self._overview_record() if turn.step_id == 1 else {})
        self.final_response_record = turn.trajectory_record(overview=overview, final=True)
        if self.verbose:
            self._log_answer(turn, finalizing=finalizing)

    def _finish_run(
        self, question: str, run_started: float, reason: str | None = "stop"
    ) -> Trajectory:
        self._record_timing("run", "run_total", time.perf_counter() - run_started)
        self._print_timing_summary()
        if reason is not None and self._final_answer_requested():
            reason = "user_requested"
        return Trajectory(
            question=question,
            steps=self.trajectory_steps,
            final_answer=self.final_answer,
            raw_final_answer=self.raw_final_answer or "",
            finish_reason=reason or "stop",
            video_path=self.video_path,
            reasoning_summaries=self.reasoning_summaries,
            main_response_history=self.main_response_history,
            final_response_record=self.final_response_record,
            timing_records=self.timing_records,
        )


__all__ = ["AgentRuntimeMixin"]
