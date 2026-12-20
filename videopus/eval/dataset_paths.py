"""Resolve benchmark roots from the bundled dataset path configuration."""

from __future__ import annotations

import os
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml


@lru_cache(maxsize=1)
def load_dataset_path_config() -> dict[str, Any]:
    resource = files("videopus.resources").joinpath("datasets.yaml")
    with resource.open("r", encoding="utf-8") as stream:
        config = yaml.safe_load(stream) or {}
    if not isinstance(config, dict):
        raise ValueError("datasets.yaml must contain a top-level mapping.")

    datasets_root = config.get("datasets_root")
    datasets_root_env = config.get("datasets_root_env")
    benchmarks = config.get("benchmarks")
    if not isinstance(datasets_root, str) or not datasets_root:
        raise ValueError("datasets.yaml requires datasets_root.")
    if not isinstance(datasets_root_env, str) or not datasets_root_env:
        raise ValueError("datasets.yaml requires datasets_root_env.")
    if not isinstance(benchmarks, dict) or not benchmarks:
        raise ValueError("datasets.yaml requires a non-empty benchmarks mapping.")

    for name, spec in benchmarks.items():
        if not isinstance(spec, dict):
            raise ValueError(f"Dataset path config for {name} must be a mapping.")
        root_env = spec.get("root_env")
        relative_path = spec.get("relative_path")
        if not isinstance(root_env, str) or not root_env:
            raise ValueError(f"Dataset path config for {name} requires root_env.")
        if not isinstance(relative_path, str) or not relative_path:
            raise ValueError(
                f"Dataset path config for {name} requires relative_path."
            )
        path = Path(relative_path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(
                f"Dataset relative_path for {name} must stay under the shared root."
            )
    return config


def configured_benchmarks() -> tuple[str, ...]:
    return tuple(load_dataset_path_config()["benchmarks"])


def resolve_benchmark_root(name: str) -> Path:
    config = load_dataset_path_config()
    benchmarks = config["benchmarks"]
    if name not in benchmarks:
        raise ValueError(f"Unsupported benchmark: {name}")

    spec = benchmarks[name]
    root_env = spec["root_env"]
    explicit_root = os.environ.get(root_env)
    if explicit_root:
        return Path(explicit_root)

    datasets_root_env = config["datasets_root_env"]
    datasets_root = os.environ.get(datasets_root_env) or config["datasets_root"]
    return Path(datasets_root) / spec["relative_path"]


__all__ = [
    "configured_benchmarks",
    "load_dataset_path_config",
    "resolve_benchmark_root",
]
