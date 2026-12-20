"""Responses API input chaining, output replay, and tool result delivery."""

from __future__ import annotations

import copy
import time

from ..api.client import call_responses_api
from ..api.vllm_responses import responses_extra_body
from ..content import (
    extract_responses_output_text,
    extract_responses_reasoning_summary,
    to_plain_dict,
)
from ..core import Trajectory
from . import final_answer
from .turn import MainTurn


class ResponsesRunnerMixin:
    def _prepare_responses_input(self, input_items: list) -> list:
        if not self.use_previous_response_id:
            return copy.deepcopy([*self.responses_history, *input_items])
        if self.client_type == "vllm":
            return copy.deepcopy([*self.responses_output_replay, *input_items])
        return input_items

    def _update_responses_history(self, turn: MainTurn) -> None:
        if not self.use_previous_response_id:
            self.responses_history = copy.deepcopy([*turn.request, *turn.output_items])
        elif self.client_type == "vllm":
            # vLLM 0.26 non-Harmony storage restores message text only.
            self.responses_output_replay = []
            if self.config.get("vllm_responses_replay_output_items_enabled", True):
                self.responses_output_replay = copy.deepcopy(
                    [
                        item
                        for item in turn.output_items
                        if item.get("type") in {"reasoning", "function_call"}
                    ]
                )
        self.previous_response_id = turn.response_id

    def _responses_turn(
        self,
        step_id: int,
        *,
        force_answer: bool,
        finalizing: bool = False,
    ) -> MainTurn:
        if finalizing:
            prepare_started = time.perf_counter()
        tools = [] if force_answer else self._active_response_tools()
        tool_choice = "none" if force_answer else self._tool_choice(step_id, tools)
        previous_id = self.previous_response_id if self.use_previous_response_id else None
        turn_type = "final" if force_answer else ("first" if step_id == 1 else "followup")
        instructions = self._build_instructions()
        items = self._input_with_turn_guidance(
            self.next_response_input,
            turn_type,
            final_answer_required=force_answer,
        )
        if finalizing:
            self._record_timing(
                step_id,
                "finalization_prepare_input",
                time.perf_counter() - prepare_started,
            )
        request = self._prepare_responses_input(items)

        started = time.perf_counter()
        options = {}
        if finalizing or self.client_type == "vllm":
            options["extra_body"] = responses_extra_body(
                self.config, "main_agent", final=finalizing
            )
        response = call_responses_api(
            input=request,
            instructions=instructions,
            **options,
            **self._main_connection(),
            max_output_tokens=self.max_tokens,
            reasoning_effort=self.reasoning_effort,
            reasoning_summary=self.reasoning_summary,
            tools=tools,
            tool_choice=tool_choice,
            max_tool_calls=1 if tools else None,
            parallel_tool_calls=False if tools else None,
            previous_response_id=previous_id,
            prompt_cache_key=self._prompt_cache_key("main_agent"),
            prompt_cache_retention=self._prompt_cache_retention(),
            store=self.use_previous_response_id if self.client_type == "vllm" else True,
            **self._request_limits(),
        )
        self._record_main_call(
            step_id,
            started,
            finalizing=finalizing,
            tool_choice=tool_choice,
            previous_response_id=previous_id,
        )

        parse_started = time.perf_counter()
        payload = to_plain_dict(response)
        output_items = payload.get("output") or []
        turn = MainTurn(
            step_id=step_id,
            request=request,
            instructions=instructions,
            text=extract_responses_output_text(response),
            reasoning=extract_responses_reasoning_summary(
                {"output": output_items}, include_content=self.client_type == "vllm"
            ),
            response_id=payload.get("id") or getattr(response, "id", None),
            usage=to_plain_dict(payload.get("usage")),
            previous_response_id=previous_id,
            output_items=output_items,
        )
        if not finalizing:
            self._record_turn(turn, finalizing=False)
        turn.actions = self._actions_from_response_output(output_items)
        if not finalizing:
            turn.actions = [self._repair_action_parameters(action) for action in turn.actions]
        self._record_parse(turn, parse_started, finalizing=finalizing)
        return turn

    def _run_responses(self, question: str) -> Trajectory:
        run_started = self._start_run(question)
        for step_id in range(1, self.max_steps + 1):
            if self._final_answer_requested():
                break
            force_answer = self._should_force_answer_for_tool_budget()
            turn = self._responses_turn(step_id, force_answer=force_answer)
            if turn.actions:
                if self._final_answer_requested():
                    # Preserve the response chain even for calls skipped by an early stop.
                    self.next_response_input = [
                        {
                            "type": "function_call_output",
                            "call_id": item["call_id"],
                            "output": final_answer.SKIPPED_TOOL_OUTPUT,
                        }
                        for item in turn.output_items
                        if item.get("type") == "function_call"
                    ]
                    break
                self._execute_tools(turn)
                continue

            if not turn.text.strip():
                self.next_response_input = [
                    self._user_guidance_message(self._empty_response_guidance(force_answer))
                ]
                continue
            if final_answer.response_needs_finalization(self.config, turn.text):
                guidance = self._user_guidance_message(final_answer.FINAL_ANSWER_REFORMAT_PROMPT)
                self.next_response_input = (
                    [guidance]
                    if self.use_previous_response_id or self.client_type == "vllm"
                    else [*turn.request, {"role": "assistant", "content": turn.text}, guidance]
                )
                break
            self._accept_answer(turn, finalizing=False)
            return self._finish_run(question, run_started)

        return self._finalize_responses(question, run_started)

    def _finalize_responses(self, question: str, run_started: float) -> Trajectory:
        if self.final_answer is not None:
            return self._finish_run(question, run_started, reason=None)
        turn = self._responses_turn(self.max_steps + 1, force_answer=True, finalizing=True)
        self._accept_answer(turn, finalizing=True)
        return self._finish_run(question, run_started, reason="reach_max_steps")
