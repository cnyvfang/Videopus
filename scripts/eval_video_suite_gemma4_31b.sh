#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

MODEL_NAME="${MODEL_NAME:-google/gemma-4-31B-it}"
VLLM_PORT="${VLLM_PORT:-21448}"
CONFIG_PATH="${CONFIG_PATH:-vllm_gemma4_31b.yaml}"
OUTPUT_ROOT="${OUTPUT_ROOT:-${REPO_ROOT}/eval/video_suite_gemma4_31b}"
OUTPUT_SUFFIX="${OUTPUT_SUFFIX:-gemma4_31b}"
EVAL_ONLY=""

source "${SCRIPT_DIR}/lib/eval_video_suite.sh"
