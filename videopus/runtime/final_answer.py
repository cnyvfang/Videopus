from __future__ import annotations

import copy
import re

from ..config import config_bool, resolve_agent_config_value

SKIPPED_TOOL_OUTPUT = "Not executed: the user requested a final answer using existing evidence."
FINAL_ANSWER_REGEX = r"<answer>[^<>\r\n]+</answer>"
FINAL_ANSWER_REFORMAT_PROMPT = (
    "The preceding answer is missing the required XML wrapper. "
    "Return the same final answer using exactly one "
    "<answer>...</answer> tag, with no other text."
)
_COMPLETE_ANSWER_TAG_PATTERN = re.compile(
    r"<answer>.*?</answer>",
    flags=re.IGNORECASE | re.DOTALL,
)


def final_answer_constraint_enabled(config: dict) -> bool:
    """Enable final-answer constraints by default for every vLLM model."""
    return str(config.get("api_client_type", "")).strip().casefold() == "vllm" and config_bool(
        config.get("vllm_final_answer_format_constraint_enabled"),
        default=True,
    )


def response_needs_finalization(
    config: dict,
    response_text: str,
) -> bool:
    return final_answer_constraint_enabled(config) and not _COMPLETE_ANSWER_TAG_PATTERN.search(
        response_text or ""
    )


def build_structured_output_extra_body(config: dict) -> dict | None:
    """Return vLLM's finalization fields for either API protocol."""
    if final_answer_constraint_enabled(config):
        return {"structured_outputs": {"regex": FINAL_ANSWER_REGEX}}
    return None


def build_final_extra_body(config: dict) -> dict | None:
    """Add the regex constraint only to the final Chat Completions call."""
    extra_body = copy.deepcopy(
        resolve_agent_config_value(config, "main_agent", "api_extra_body") or {}
    )
    extra_body.update(build_structured_output_extra_body(config) or {})
    return extra_body or None


__all__ = [
    "FINAL_ANSWER_REGEX",
    "FINAL_ANSWER_REFORMAT_PROMPT",
    "build_final_extra_body",
    "build_structured_output_extra_body",
    "final_answer_constraint_enabled",
    "response_needs_finalization",
]
