from __future__ import annotations

import hashlib

from .inspection_modes import prompt_terms
from .config import (
    config_bool,
    normalize_optional_config,
    resolve_agent_api_version,
    resolve_agent_model_name,
    videopus_prompts_config,
)


def _bounded_prompt_cache_key(value: str, max_bytes: int = 64) -> str:
    """Keep gateway cache keys deterministic and within the UTF-8 byte limit."""
    value = str(value)
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value

    digest = hashlib.sha256(encoded).hexdigest()[:16]
    suffix = f":{digest}"
    prefix_budget = max_bytes - len(suffix)
    prefix = encoded[:prefix_budget].decode("utf-8", errors="ignore")
    return f"{prefix}{suffix}"


def _prompt_cache_shard(
    config: dict,
    role: str,
    shard_source: str | None,
) -> tuple[int, int]:
    role_count_key = f"{role}_prompt_cache_key_shards"
    raw_count = config.get(
        role_count_key,
        config.get("prompt_cache_key_shards", 1),
    )
    try:
        shard_count = max(1, int(raw_count))
    except (TypeError, ValueError):
        shard_count = 1

    source = normalize_optional_config(shard_source)
    if source is None:
        source = normalize_optional_config(config.get("prompt_cache_shard_source"))
    if source is None:
        source = normalize_optional_config(config.get("api_session_id"))
    source = str(source or "default")
    digest = hashlib.sha256(source.encode("utf-8")).digest()
    shard = int.from_bytes(digest[:8], "big") % shard_count
    return shard, shard_count


def build_prompt_cache_key(
    config: dict,
    role: str,
    *,
    shard_source: str | None = None,
) -> str | None:
    if not config_bool(config.get("prompt_cache_key_enabled", False)):
        return None
    role_key = f"{role}_prompt_cache_key"
    value = normalize_optional_config(config.get(role_key))
    if value is None:
        prefix = str(config.get("prompt_cache_key_prefix") or "videopus")
        value = f"{prefix}:{role}:{{model_name}}"
    cache_shard, cache_shard_count = _prompt_cache_shard(
        config,
        role,
        shard_source,
    )
    try:
        role_model_name = resolve_agent_model_name(config, role)
        rendered = str(value).format(
            model_name=role_model_name,
            global_model_name=config.get("agent_model_name", ""),
            main_agent_model_name=resolve_agent_model_name(config, "main_agent"),
            sub_agent_model_name=resolve_agent_model_name(config, "sub_agent"),
            api_version=resolve_agent_api_version(config, role) or "",
            role=role,
            session_id=config.get("api_session_id", ""),
            prompt_version=config.get("prompt_cache_version", "v1"),
            cache_shard=cache_shard,
            cache_shard_count=cache_shard_count,
        )
    except (KeyError, ValueError):
        rendered = str(value)
    return _bounded_prompt_cache_key(rendered)


def format_prompt_template(
    config: dict,
    key: str,
    default: str | None = None,
    **kwargs,
) -> str:
    """
    Format a prompt template from config, then the embedded prompt resources.

    Supports both flat keys and dotted nested keys such as
    ``MAIN_AGENT.WITH_SUBTITLE.INSTRUCT_PROMPT_TEMPLATE``.
    """
    def resolve(source: dict) -> object:
        value = source.get(key)
        if value is not None or "." not in key:
            return value
        value = source
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    template = resolve(config)
    if not isinstance(template, str):
        template = resolve(videopus_prompts_config)
    if not isinstance(template, str):
        if default is None:
            raise KeyError(f"Missing prompt template: {key}")
        template = default
    terms = prompt_terms(config)
    try:
        return template.format_map({**terms, **kwargs})
    except (KeyError, ValueError) as exc:
        raise ValueError(
            f"Failed to format prompt template `{key}`. If the prompt contains "
            "literal JSON or braces, escape them as `{{` and `}}`."
        ) from exc
