"""Reproducible evaluation setup snapshots and resume validation."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from .. import __file__ as package_init_file
from ..config import CONFIG_NULL, videopus_general_config
from ..tools.inspect_video import build_inspect_video_tool
from ..tools.schema import to_responses_tools
from .benchmarks import BenchmarkData
from .selection import item_id, item_key


AGENT_NAME = "videopus"
SIGNATURE_FILENAME = "run_signature.json"
CODE_SNAPSHOT_IGNORE_NAMES = {
    "__pycache__",
    ".git",
    ".DS_Store",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}
SENSITIVE_KEY_RE = re.compile(
    r"(?:^|_)(?:api_key|authorization|access_token|secret|password)(?:$|_)"
)
SIGNATURE_ITEM_FIELDS = (
    "uid",
    "id",
    "qid",
    "key",
    "video_path",
    "subtitle_path",
    "subtitles",
    "question",
    "answer",
    "metric",
)


def _json_safe(value: Any, *, redact_secrets: bool = False) -> Any:
    if value is CONFIG_NULL:
        return None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            normalized_key = re.sub(
                r"[^a-z0-9]+",
                "_",
                str(key).lower(),
            ).strip("_")
            if redact_secrets and SENSITIVE_KEY_RE.search(normalized_key):
                result[key] = "<redacted>"
            else:
                result[key] = _json_safe(
                    item,
                    redact_secrets=redact_secrets,
                )
        return result
    if isinstance(value, (list, tuple)):
        return [
            _json_safe(item, redact_secrets=redact_secrets)
            for item in value
        ]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _digest_json(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _package_digest() -> str:
    package_root = Path(package_init_file).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(package_root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(package_root)
        if any(part in CODE_SNAPSHOT_IGNORE_NAMES for part in relative.parts):
            continue
        if path.suffix in {".pyc", ".pyo"}:
            continue
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def build_run_signature(
    benchmark: BenchmarkData,
    items: list[dict[str, Any]],
    config: dict[str, Any],
    *,
    subtitles_disabled: bool,
) -> dict[str, Any]:
    """Describe non-secret inputs that can change persisted results."""
    signature_items = [
        {
            **{field: item.get(field) for field in SIGNATURE_ITEM_FIELDS},
            "canonical_uid": item_id(item),
            "canonical_key": item_key(item),
        }
        for item in items
    ]
    # Scheduling changes do not change model inputs. Keep their effective
    # values in the setup snapshot without invalidating completed samples.
    inference_config = {
        key: value for key, value in config.items()
        if key not in {"prefetch_workers", "prefetch_buffer_size"}
    }
    redacted_config = _json_safe(inference_config, redact_secrets=True)
    return {
        "schema_version": 1,
        "benchmark": benchmark.name,
        "benchmark_split": benchmark.split,
        "benchmark_root": str(benchmark.root.resolve()),
        "item_count": len(items),
        "items_sha256": _digest_json(_json_safe(signature_items)),
        "config_sha256": _digest_json(redacted_config),
        "code_sha256": _package_digest(),
        "subtitles_disabled": bool(subtitles_disabled),
    }


def _active_tools_snapshot(config: dict[str, Any]) -> dict[str, Any]:
    chat_tools = []
    if config.get("inspect_video_enabled", True):
        chat_tools.append(build_inspect_video_tool(config))
    return {
        "tool_names": [
            str(tool.get("function", {}).get("name") or tool.get("name") or "")
            for tool in chat_tools
        ],
        "chat_tools": chat_tools,
        "responses_tools": to_responses_tools(chat_tools, config),
    }


def _copy_code_snapshot(destination: Path) -> list[dict[str, Any]]:
    destination.mkdir(parents=True, exist_ok=True)
    package_root = Path(package_init_file).resolve().parent
    package_destination = destination / "videopus"

    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {
            name
            for name in names
            if name in CODE_SNAPSHOT_IGNORE_NAMES
            or name.endswith((".pyc", ".pyo"))
        }

    shutil.copytree(
        package_root,
        package_destination,
        ignore=ignore,
        dirs_exist_ok=True,
    )
    manifest = [
        {
            "source": str(package_root),
            "snapshot_path": "code/videopus",
            "type": "directory",
        }
    ]
    project_root = Path(__file__).resolve().parents[2]
    for name in ("pyproject.toml", "README.md"):
        source = project_root / name
        if source.is_file():
            shutil.copy2(source, destination / name)
            manifest.append(
                {
                    "source": str(source),
                    "snapshot_path": f"code/{name}",
                    "type": "file",
                }
            )
    return manifest


def save_eval_setup_snapshot(
    output_dir: Path,
    args: argparse.Namespace,
    config: dict[str, Any],
    signature: dict[str, Any],
) -> None:
    setup_dir = output_dir / "eval_setup"
    agent_dir = setup_dir / AGENT_NAME
    agent_dir.mkdir(parents=True, exist_ok=True)
    (setup_dir / "args.json").write_text(
        json.dumps(
            _json_safe(vars(args), redact_secrets=True),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (setup_dir / SIGNATURE_FILENAME).write_text(
        json.dumps(signature, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    resources = files("videopus.resources")
    for name in ("general.yaml", "prompts.yaml", "datasets.yaml"):
        (agent_dir / name).write_text(
            resources.joinpath(name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    effective_general = {
        key: copy.deepcopy(config[key])
        for key in videopus_general_config
        if key in config
    }
    (agent_dir / "effective_general.redacted.yaml").write_text(
        yaml.safe_dump(
            _json_safe(effective_general, redact_secrets=True),
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (agent_dir / "effective_config.redacted.json").write_text(
        json.dumps(
            _json_safe(config, redact_secrets=True),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (agent_dir / "tools.json").write_text(
        json.dumps(
            _active_tools_snapshot(config),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    code_dir = agent_dir / "code"
    manifest = _copy_code_snapshot(code_dir)
    (code_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def validate_resume_signature(
    output_dir: Path,
    expected: dict[str, Any],
) -> None:
    path = output_dir / "eval_setup" / SIGNATURE_FILENAME
    if not path.is_file():
        raise ValueError(
            f"Cannot resume {output_dir}: the run signature is missing."
        )
    try:
        actual = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"Cannot resume {output_dir}: the run signature is invalid."
        ) from exc
    if actual == expected:
        return
    changed = sorted(
        key
        for key in set(actual) | set(expected)
        if actual.get(key) != expected.get(key)
    )
    raise ValueError(
        "Cannot resume with different evaluation inputs: "
        + ", ".join(changed)
    )


__all__ = [
    "build_run_signature",
    "save_eval_setup_snapshot",
    "validate_resume_signature",
]
