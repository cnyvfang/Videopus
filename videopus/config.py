from __future__ import annotations

import argparse
import copy
import os
import re
from collections.abc import Collection
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from .inspection_modes import prompt_terms


CONFIG_NULL = object()


def reject_removed_extra_body_keys(keys: Collection[str | None]) -> None:
    """Explain removed names without translating or accepting them as aliases."""
    replacements = []
    for prefix in ("", "main_agent_", "sub_agent_"):
        old = f"{prefix}chat_completions_extra_body"
        if old in keys:
            replacements.append(f"{old} -> {prefix}api_extra_body")
    if replacements:
        raise ValueError("Removed configuration names; rename these keys: " + "; ".join(replacements))


def normalize_config(config: dict) -> dict:
    """Validate configuration names and copy one config layer."""
    reject_removed_extra_body_keys(config)
    prompt_terms(config)
    return dict(config)


def _load_yaml(name: str) -> dict:
    resource = files("videopus.resources").joinpath(name)
    with resource.open("r", encoding="utf-8") as stream:
        return yaml.safe_load(stream) or {}


def load_config_overrides(config_path: str | Path) -> dict:
    candidate = Path(config_path).expanduser()
    if candidate.is_file():
        source = candidate.resolve()
    elif candidate.parent == Path("."):
        source = files("videopus.resources").joinpath(
            "configs",
            candidate.name,
        )
        if not source.is_file():
            raise FileNotFoundError(f"Config file not found: {config_path}")
    else:
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with source.open("r", encoding="utf-8") as stream:
        overrides = yaml.safe_load(stream) or {}
    if not isinstance(overrides, dict):
        raise ValueError(
            f"Config file must contain a top-level mapping: {source}"
        )
    return overrides


def apply_config_overrides(
    config: dict,
    overrides: dict,
    *,
    source: str = "config file",
) -> dict:
    config = normalize_config(config)
    overrides = normalize_config(overrides)
    unknown_keys = sorted(set(overrides) - set(config))
    if unknown_keys:
        formatted = ", ".join(unknown_keys)
        raise ValueError(f"Unknown keys in {source}: {formatted}")
    merged = copy.deepcopy(config)
    merged.update(copy.deepcopy(overrides))
    return merged


def resolve_env_or_value(value):
    if not isinstance(value, str):
        return value
    env_value = os.getenv(value)
    if env_value is not None:
        return env_value
    if re.fullmatch(r"[A-Z_][A-Z0-9_]*", value):
        return None
    return value


def resolve_headers(headers: dict | None) -> dict:
    if not isinstance(headers, dict):
        return {}
    resolved = {}
    for key, value in headers.items():
        resolved_value = resolve_env_or_value(value)
        if resolved_value is not None:
            resolved[key] = resolved_value
    return resolved


def init_config(config: dict, args: argparse.Namespace) -> dict:
    config = copy.deepcopy(normalize_config(config))
    for key, value in normalize_config(vars(args)).items():
        if key not in config:
            continue
        if value is CONFIG_NULL:
            config[key] = None
        elif value is not None:
            config[key] = value

    for key in (
        "api_base_url",
        "api_key",
        "main_agent_api_base_url",
        "sub_agent_api_base_url",
        "main_agent_api_key",
        "sub_agent_api_key",
        "api_version",
        "main_agent_api_version",
        "sub_agent_api_version",
    ):
        if key in config:
            config[key] = resolve_env_or_value(config[key])
    config["api_extra_headers"] = resolve_headers(config.get("api_extra_headers"))
    return config


def parse_cli_config_value(value: str):
    try:
        parsed = yaml.safe_load(value)
    except yaml.YAMLError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    if parsed is None:
        return CONFIG_NULL
    return parsed


def parse_cli_config_string(value: str):
    if value.strip().lower() in {"null", "none", "~"}:
        return CONFIG_NULL
    return value


def parse_cli_bool(value: str) -> bool:
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y", "on"}:
        return True
    if text in {"false", "0", "no", "n", "off"}:
        return False
    raise argparse.ArgumentTypeError("Expected a boolean value: true or false.")


_COMMON_OPTION_HELP = {
    "agent_model_name": ("ID", "Shared model or deployment ID (default {default})."),
    "api_client_type": ("CLIENT", "Provider client (openai, azure_openai or vllm)."),
    "api_base_url": ("URL", "API root for the selected provider."),
    "api_mode": ("MODE", "responses or chat_completions (default {default})."),
    "prompt_mode": ("MODE", "legacy or latest (default {default})."),
    "video_reader_backend": ("BACKEND", "torchcodec, decord or pyav (default {default})."),
    "main_agent_max_steps": ("N", "Maximum search rounds before finalization (default {default})."),
    "inspect_video_max_workers": ("N", "Maximum parallel inspections per batch (default {default})."),
}


def add_config_cli_arguments(
    parser: argparse.ArgumentParser,
    config: dict,
    *,
    title: str = "Videopus configuration overrides",
) -> None:
    common = parser.add_argument_group("Model and search options")
    group = parser.add_argument_group(
        title,
        "Override individual YAML settings. Use true or false for boolean values.",
    )
    for key, default in config.items():
        option = f"--{key}"
        if option in parser._option_string_actions:
            continue
        if isinstance(default, bool):
            parse = parse_cli_bool
        elif isinstance(default, (int, float)):
            parse = type(default)
        elif isinstance(default, str):
            parse = parse_cli_config_string
        else:
            parse = parse_cli_config_value

        target = common if key in _COMMON_OPTION_HELP else group
        metavar, description = _COMMON_OPTION_HELP.get(key, ("VALUE", ""))
        target.add_argument(
            option, dest=key, type=parse, default=argparse.SUPPRESS,
            metavar=metavar, help=description.format(default=default),
        )


def parse_config_cli_arguments(parser: argparse.ArgumentParser, argv=None) -> argparse.Namespace:
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        try:
            reject_removed_extra_body_keys({
                value.split("=", 1)[0][2:] for value in unknown if value.startswith("--")
            })
        except ValueError as exc:
            parser.error(str(exc))
        parser.error("unrecognized arguments: " + " ".join(unknown))
    return args


def normalize_optional_config(value: Any) -> Any | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in {"", "none", "null", "~"}:
        return None
    return value


def config_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "1", "yes", "y", "on"}:
            return True
        if text in {"false", "0", "no", "n", "off"}:
            return False
    return bool(value)


def resolve_agent_config_value(
    config: dict,
    role: str,
    field: str,
    fallback_key: str | None = None,
):
    # This exported helper also accepts raw Python configs, outside the CLI.
    reject_removed_extra_body_keys(config)
    reject_removed_extra_body_keys((field, fallback_key))
    role = str(role or "").strip()
    if role:
        key = f"{role}_{field}"
        value = normalize_optional_config(config.get(key))
        if value is not None:
            return value
    return config.get(fallback_key or field)


def resolve_agent_model_name(config: dict, role: str) -> str:
    return str(
        resolve_agent_config_value(
            config,
            role,
            "model_name",
            "agent_model_name",
        )
    )


def resolve_agent_api_version(config: dict, role: str) -> str | None:
    if normalize_api_mode(config.get("api_mode")) != "chat_completions":
        return None
    value = resolve_agent_config_value(config, role, "api_version", "api_version")
    value = normalize_optional_config(value)
    return None if value is None else str(value)


def normalize_api_mode(value: Any) -> str:
    mode = str(value or "responses").strip().lower()
    if mode in {"responses", "chat_completions"}:
        return mode
    raise ValueError(
        f"Unsupported api_mode: {value!r}. Expected 'responses' or 'chat_completions'."
    )


videopus_general_config = _load_yaml("general.yaml")
videopus_prompts_config = _load_yaml("prompts.yaml")


__all__ = [
    "CONFIG_NULL",
    "add_config_cli_arguments",
    "apply_config_overrides",
    "config_bool",
    "init_config",
    "load_config_overrides",
    "normalize_api_mode",
    "normalize_config",
    "normalize_optional_config",
    "parse_config_cli_arguments",
    "reject_removed_extra_body_keys",
    "resolve_agent_api_version",
    "resolve_agent_config_value",
    "resolve_agent_model_name",
    "videopus_general_config",
    "videopus_prompts_config",
]
