from __future__ import annotations

import copy
import json
import time

from ..api.client import call_chat_completions_api
from ..config import config_bool, resolve_agent_config_value
from ..content import (
    extract_chat_message,
    extract_chat_reasoning,
    responses_content_to_chat_content,
    to_plain_dict,
)
from ..core import Action, Trajectory
from . import final_answer
from .turn import MainTurn


class ChatRunnerMixin:
    def _append_text_to_chat_user_message(self, messages: list[dict], text: str) -> bool:
        if not text:
            return True
        for message in reversed(messages):
            if not isinstance(message, dict) or message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str):
                message["content"] = f"{content.rstrip()}\n\n{text}"
                return True
            if isinstance(content, list):
                for part in reversed(content):
                    if (
                        isinstance(part, dict)
                        and part.get("type") == "text"
                        and isinstance(part.get("text"), str)
                    ):
                        part["text"] = f"{part['text'].rstrip()}\n\n{text}"
                        return True
                content.append({"type": "text", "text": text})
                return True
        return False

    def _chat_messages_with_guidance(
        self,
        messages: list[dict],
        guidance_text: str,
    ) -> list[dict]:
        request_messages = copy.deepcopy(messages or [])
        if not guidance_text:
            return request_messages
        if not self._append_text_to_chat_user_message(request_messages, guidance_text):
            request_messages.append(self._chat_user_text(guidance_text))
        return request_messages

    def _chat_messages_from_main_agent_input(self, input_items: list[dict]) -> list[dict]:
        messages = []
        for item in input_items or []:
            if not isinstance(item, dict):
                messages.append({"role": "user", "content": str(item)})
                continue
            role = item.get("role") or "user"
            if role not in {"system", "user", "assistant"}:
                role = "user"
            content = item.get("content", "")
            messages.append(
                {
                    "role": role,
                    "content": responses_content_to_chat_content(content),
                }
            )
        return messages

    def _chat_message_text(self, message: dict) -> str:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            chunks = []
            for part in content:
                if isinstance(part, dict) and part.get("text"):
                    chunks.append(str(part["text"]))
            return "\n".join(chunks).strip()
        return ""

    def _actions_from_chat_message(self, message: dict) -> list[Action]:
        actions: list[Action] = []
        for idx, tool_call in enumerate(message.get("tool_calls") or [], start=1):
            if not isinstance(tool_call, dict):
                continue
            if tool_call.get("type") not in {None, "function"}:
                continue
            function = tool_call.get("function") or {}
            actions.append(
                Action(
                    function_name=function.get("name"),
                    parameters=self._parse_action_arguments(function.get("arguments", "{}")),
                    function_id=tool_call.get("id") or f"call_{idx}",
                )
            )
        return actions

    def _chat_tool_call_from_action(self, action: Action) -> dict:
        return {
            "id": action.function_id,
            "type": "function",
            "function": {
                "name": action.function_name,
                "arguments": json.dumps(action.parameters or {}, ensure_ascii=False),
            },
        }

    def _chat_assistant_message(self, content: str, source_message: dict | None = None) -> dict:
        message = {"role": "assistant", "content": content or ""}
        extra_body = resolve_agent_config_value(self.config, "main_agent", "api_extra_body") or {}
        template_kwargs = extra_body.get("chat_template_kwargs") or {}
        if config_bool(template_kwargs.get("preserve_thinking")):
            source = source_message or {}
            reasoning = source.get("reasoning_content") or source.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                # Qwen's native template and vLLM versions use these two names.
                message["reasoning_content"] = reasoning
                message["reasoning"] = reasoning
        return message

    def _chat_assistant_tool_message(
        self,
        agent_response: str,
        actions: list[Action],
        source_message: dict | None = None,
    ) -> dict:
        return {
            **self._chat_assistant_message(agent_response, source_message),
            "tool_calls": [self._chat_tool_call_from_action(action) for action in actions],
        }

    def _chat_tool_result_message(self, action: Action, outcome: str) -> dict:
        content = "\n".join(
            [
                f"Tool: {action.function_name}",
                f"Call ID: {action.function_id}",
                "Arguments:",
                json.dumps(
                    self._model_visible_action_parameters(action),
                    ensure_ascii=False,
                ),
                "Output:",
                outcome,
            ]
        )
        return {
            "role": "tool",
            "tool_call_id": action.function_id,
            "content": content,
        }

    def _chat_turn(
        self,
        step_id: int,
        *,
        force_answer: bool,
        finalizing: bool = False,
    ) -> MainTurn:
        if finalizing:
            prepare_started = time.perf_counter()
        tools = [] if force_answer else self._active_tools()
        guidance = self._turn_guidance_text(final_answer_required=force_answer)
        messages = self._chat_messages_with_guidance(self.messages, guidance)
        if finalizing:
            self._record_timing(
                step_id,
                "finalization_prepare_input",
                time.perf_counter() - prepare_started,
            )

        started = time.perf_counter()
        if finalizing:
            extra_body = final_answer.build_final_extra_body(self.config)
            if self._final_answer_requested() and extra_body:
                tool_keys = {
                    "tools",
                    "tool_choice",
                    "functions",
                    "function_call",
                    "parallel_tool_calls",
                }
                extra_body = {
                    key: value for key, value in extra_body.items() if key not in tool_keys
                }
            tool_choice = "none" if self._final_answer_requested() else None
        else:
            extra_body = (
                resolve_agent_config_value(self.config, "main_agent", "api_extra_body") or None
            )
            tool_choice = self._tool_choice(step_id, tools)
        response = call_chat_completions_api(
            messages=messages,
            **self._main_connection(),
            max_tokens=self.max_tokens,
            reasoning_effort=self.reasoning_effort,
            tools=tools,
            tool_choice=tool_choice,
            parallel_tool_calls=False if tools else None,
            extra_body=extra_body,
            **self._request_limits(),
        )
        self._record_main_call(step_id, started, finalizing=finalizing, tool_choice=tool_choice)

        parse_started = time.perf_counter()
        payload = to_plain_dict(response)
        message = extract_chat_message(response)
        turn = MainTurn(
            step_id=step_id,
            request=messages,
            instructions=self.messages[0]["content"],
            text=self._chat_message_text(message),
            reasoning=extract_chat_reasoning(response),
            response_id=payload.get("id") or getattr(response, "id", None),
            usage=to_plain_dict(payload.get("usage")),
            message=message,
            actions=self._actions_from_chat_message(message),
        )
        if not finalizing:
            turn.actions = [self._repair_action_parameters(action) for action in turn.actions]
            self._record_turn(turn, finalizing=False)
        self._record_parse(turn, parse_started, finalizing=finalizing)
        return turn

    @staticmethod
    def _chat_user_text(text: str) -> dict:
        return {"role": "user", "content": [{"type": "text", "text": text}]}

    def _run_chat_completions(self, question: str) -> Trajectory:
        run_started = self._start_run(question)
        for step_id in range(1, self.max_steps + 1):
            if self._final_answer_requested():
                break
            force_answer = self._should_force_answer_for_tool_budget()
            turn = self._chat_turn(step_id, force_answer=force_answer)
            if turn.actions:
                self.messages.append(
                    self._chat_assistant_tool_message(turn.text, turn.actions, turn.message)
                )
                if self._final_answer_requested():
                    # Close calls proposed during an in-flight aggregation without running them.
                    self.messages.extend(
                        self._chat_tool_result_message(action, final_answer.SKIPPED_TOOL_OUTPUT)
                        for action in turn.actions
                    )
                    break
                self._execute_tools(turn)
                continue

            if not turn.text.strip():
                self.messages.append(
                    self._chat_user_text(self._empty_response_guidance(force_answer))
                )
                continue
            self.messages.append(self._chat_assistant_message(turn.text, turn.message))
            if final_answer.response_needs_finalization(self.config, turn.text):
                self.messages.append(
                    self._chat_user_text(final_answer.FINAL_ANSWER_REFORMAT_PROMPT)
                )
                if self.verbose:
                    self._log_section(
                        f"STEP {step_id}/{self.max_steps} | FINAL ANSWER REFORMAT",
                        "Model returned an untagged answer; requesting constrained final formatting.",
                    )
                break
            self._accept_answer(turn, finalizing=False)
            return self._finish_run(question, run_started)

        return self._finalize_chat_completions(question, run_started)

    def _finalize_chat_completions(self, question: str, run_started: float) -> Trajectory:
        if self.final_answer is not None:
            return self._finish_run(question, run_started, reason=None)
        turn = self._chat_turn(self.max_steps + 1, force_answer=True, finalizing=True)
        self._accept_answer(turn, finalizing=True)
        return self._finish_run(question, run_started, reason="reach_max_steps")
