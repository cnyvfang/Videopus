#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

MODEL_NAME="${MODEL_NAME:-Qwen/Qwen3.6-27B}"
VLLM_PORT="${VLLM_PORT:-21447}"
CONFIG_PATH="${CONFIG_PATH:-vllm_qwen3_6.yaml}"
OUTPUT_ROOT="${OUTPUT_ROOT:-${REPO_ROOT}/eval/video_suite_qwen3_6_27b}"
OUTPUT_SUFFIX="${OUTPUT_SUFFIX:-qwen3_6_27b}"
EVAL_ONLY=""

source "${SCRIPT_DIR}/lib/eval_video_suite.sh"
