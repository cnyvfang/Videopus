from __future__ import annotations

from .config import normalize_optional_config

def to_plain_dict(value):
    """
    Convert OpenAI SDK response objects to JSON-serializable dictionaries.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        return {
            key: to_plain_dict(item)
            for key, item in value.items()
            if item is not None
        }
    if isinstance(value, list):
        return [to_plain_dict(item) for item in value]
    if hasattr(value, "model_dump"):
        return to_plain_dict(value.model_dump(exclude_none=True))
    return value


def extract_responses_reasoning_summary(response, *, include_content: bool = False) -> str:
    """
    Extract returned summaries, optionally including vLLM reasoning text.
    """
    response_dict = to_plain_dict(response) or {}
    summaries = []
    for item in response_dict.get("output") or []:
        if item.get("type") != "reasoning":
            continue
        parts = item.get("summary") or []
        if include_content and not any(part.get("text", "").strip() for part in parts):
            parts = [part for part in item.get("content") or [] if part.get("type") == "reasoning_text"]
        for summary in parts:
            text = summary.get("text")
            if text:
                summaries.append(text.strip())
    return "\n\n".join(summaries).strip()


def extract_responses_output_text(response) -> str:
    """
    Extract assistant text from a Responses API response.
    """
    output_text = getattr(response, "output_text", None)
    if output_text:
        return output_text.strip()

    response_dict = to_plain_dict(response) or {}
    chunks = []
    for item in response_dict.get("output") or []:
        if item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if content.get("type") == "output_text" and content.get("text"):
                chunks.append(content["text"])
    return "\n".join(chunks).strip()


def extract_chat_message(response) -> dict:
    """
    Extract the first Chat Completions assistant message as a plain dictionary.
    """
    response_dict = to_plain_dict(response) or {}
    choices = response_dict.get("choices") or []
    if not choices:
        return {}
    message = choices[0].get("message") or {}
    return message if isinstance(message, dict) else {}


def extract_chat_reasoning(response) -> str:
    """Extract reasoning text explicitly returned by Chat Completions providers."""
    message = extract_chat_message(response)
    for field in ("reasoning_content", "reasoning"):
        value = message.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def extract_chat_output_text(response) -> str:
    message = extract_chat_message(response)
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        chunks = []
        for part in content:
            if isinstance(part, dict) and part.get("text"):
                chunks.append(str(part["text"]))
        return "\n".join(chunks).strip()
    return ""


def chat_content_to_responses_content(content: list[dict]) -> list[dict]:
    """
    Convert Chat Completions multimodal content parts into Responses API input parts.
    """
    responses_content = []
    for part in content:
        part_type = part.get("type")
        if part_type == "text":
            responses_content.append(
                {
                    "type": "input_text",
                    "text": part.get("text", ""),
                }
            )
        elif part_type == "image_url":
            image_url = part.get("image_url", {})
            detail = None
            if isinstance(image_url, dict):
                detail = image_url.get("detail")
                image_url = image_url.get("url", "")
            image_part = {
                "type": "input_image",
                "image_url": image_url,
            }
            detail = normalize_optional_config(detail)
            if detail is not None:
                image_part["detail"] = detail
            responses_content.append(image_part)
        else:
            responses_content.append(part)
    return responses_content


def responses_content_to_chat_content(content: list[dict] | str) -> list[dict] | str:
    """
    Convert Responses API multimodal content parts into Chat Completions parts.
    """
    if isinstance(content, str):
        return content
    chat_content = []
    for part in content or []:
        if not isinstance(part, dict):
            chat_content.append({"type": "text", "text": str(part)})
            continue
        part_type = part.get("type")
        if part_type in {"text", "image_url"}:
            chat_content.append(part)
        elif part_type in {"input_text", "output_text"}:
            chat_content.append({"type": "text", "text": part.get("text", "")})
        elif part_type == "input_image":
            image_url = part.get("image_url") or part.get("url") or ""
            if isinstance(image_url, dict):
                image_part = {"type": "image_url", "image_url": dict(image_url)}
            else:
                image_part = {"type": "image_url", "image_url": {"url": image_url}}
            detail = normalize_optional_config(part.get("detail"))
            if detail is not None:
                image_part["image_url"]["detail"] = detail
            chat_content.append(image_part)
        else:
            chat_content.append(part)
    return chat_content

def convert_to_free_form_text_representation(
    history: list[dict], content_type: str = "caption"
) -> str:
    """
    This function will form the textual representation for the entire video to be used for QA.
    It gives a good structured representation of the entire video.
    JSON types of representations are good for outputs, but free-form/ semi-structured should be better for input.
    """
    free_form_text_representation = ""
    if len(history) == 0:
        return f"No {content_type} found."
    for i in history:
        content = i.get(content_type)
        if content is None:
            continue
        x = ""
        start_time, end_time = i["start_time"], i["end_time"]
        x += f"**Timestamp**: {start_time}s - {end_time}s\n"
        x += f"**{content_type.capitalize()}**: {content}\n"

        free_form_text_representation += f"{x}\n"

    return free_form_text_representation
