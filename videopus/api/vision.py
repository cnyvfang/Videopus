"""Adapt image detail to the provider and API's input schema."""
from __future__ import annotations

from ..config import normalize_optional_config


def image_detail_for_provider(
    value, client_type: str = "openai", *, api_mode: str = "chat_completions",
):
    provider = str(client_type).strip().lower()
    # Model/deployment IDs may be arbitrary aliases. Let compatible endpoints
    # validate the selected level instead of silently dropping it based on a name.
    allows_detail = provider in {"openai", "azure_openai"}
    vllm_responses = provider == "vllm" and api_mode == "responses"

    def adapt_detail(item):
        if isinstance(item, list):
            return [adapt_detail(part) for part in item]
        if not isinstance(item, dict):
            return item
        clean = {key: adapt_detail(part) for key, part in item.items()}
        is_responses_image = item.get("type") == "input_image"
        image = clean if is_responses_image else clean.get("image_url") if item.get("type") == "image_url" else None
        if isinstance(image, dict):
            detail = normalize_optional_config(image.get("detail")) if allows_detail else None
            if is_responses_image and vllm_responses:
                # Responses image validation requires this field even though
                # vLLM does not implement OpenAI's image-detail controls.
                detail = "auto"
            if detail is None:
                image.pop("detail", None)
            else:
                image["detail"] = detail
        return clean

    # Work on copies so adapting a request never changes stored evidence.
    return adapt_detail(value)
