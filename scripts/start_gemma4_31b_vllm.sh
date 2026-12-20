#!/usr/bin/env bash

set -euo pipefail

# Responses conversations use server-side previous_response_id chaining.
# export VLLM_ENABLE_RESPONSES_API_STORE="${VLLM_ENABLE_RESPONSES_API_STORE:-1}"

# Defaults follow the Gemma checkpoint/server setup.
MODEL_PATH="${MODEL_PATH:-./models/gemma-4-31B-it}"
SERVED_MODEL_NAME="${SERVED_MODEL_NAME:-${MODEL_NAME:-google/gemma-4-31B-it}}"
VLLM_BIND_HOST="${VLLM_BIND_HOST:-0.0.0.0}"
VLLM_PORT="${VLLM_PORT:-21448}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-262144}"
TENSOR_PARALLEL_SIZE="${TENSOR_PARALLEL_SIZE:-8}"
GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.92}"
MODEL_IMPL="${MODEL_IMPL:-auto}"
MIN_VLLM_VERSION="${MIN_VLLM_VERSION:-0.26.0}"
ATTENTION_BACKEND="${ATTENTION_BACKEND:-}"
PYTHON_BIN="${PYTHON_BIN:-python}"
MAX_NUM_SEQS="${MAX_NUM_SEQS:-8}"
MAX_IMAGES_PER_PROMPT="${MAX_IMAGES_PER_PROMPT:-256}"

if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  echo "Error: Python executable not found: ${PYTHON_BIN}" >&2
  exit 127
fi
for file in config.json model.safetensors.index.json chat_template.jinja; do
  if [[ ! -f "${MODEL_PATH}/${file}" ]]; then
    echo "Error: required Gemma 4 checkpoint file not found: ${MODEL_PATH}/${file}" >&2
    exit 1
  fi
done

# Check the selected interpreter, which is also used to start vLLM.
"${PYTHON_BIN}" - "${MODEL_PATH}" "${MIN_VLLM_VERSION}" <<'PY'
import sys
from importlib.metadata import PackageNotFoundError, version

try:
    from packaging.version import Version
    installed = version("vllm")
except (ImportError, PackageNotFoundError) as exc:
    raise SystemExit("Gemma 4 requires vLLM and packaging in the selected Python environment.") from exc
if Version(installed) < Version(sys.argv[2]):
    raise SystemExit(f"Gemma 4 requires vLLM >= {sys.argv[2]}; found {installed}.")

try:
    from transformers import AutoConfig
    config = AutoConfig.from_pretrained(sys.argv[1], trust_remote_code=True)
except Exception as exc:
    raise SystemExit(f"Cannot load Gemma 4 architecture with this Transformers build: {exc}") from exc
if config.model_type != "gemma4":
    raise SystemExit(f"Expected a Gemma 4 checkpoint, found model_type={config.model_type!r}.")
PY

EXTRA_SERVER_ARGS=()
if [[ -n "${ATTENTION_BACKEND}" ]]; then
  EXTRA_SERVER_ARGS+=(--attention-backend "${ATTENTION_BACKEND}")
fi

echo "Starting Gemma 4 31B IT with vLLM"
echo "  model path: ${MODEL_PATH}"
# echo "  responses storage: ${VLLM_ENABLE_RESPONSES_API_STORE}"
echo "  served model name: ${SERVED_MODEL_NAME}"
echo "  endpoint: http://${VLLM_BIND_HOST}:${VLLM_PORT}/v1"
echo "  tensor parallel size: ${TENSOR_PARALLEL_SIZE}"
echo "  max model length: ${MAX_MODEL_LEN}"
echo "  attention backend: ${ATTENTION_BACKEND:-auto}"

exec "${PYTHON_BIN}" -m vllm.entrypoints.cli.main serve "${MODEL_PATH}" \
  --served-model-name "${SERVED_MODEL_NAME}" \
  --host "${VLLM_BIND_HOST}" \
  --port "${VLLM_PORT}" \
  --tensor-parallel-size "${TENSOR_PARALLEL_SIZE}" \
  --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION}" \
  --max-model-len "${MAX_MODEL_LEN}" \
  --max-num-seqs "${MAX_NUM_SEQS}" \
  --model-impl "${MODEL_IMPL}" \
  --trust-remote-code \
  --chat-template "${MODEL_PATH}/chat_template.jinja" \
  --enable-auto-tool-choice \
  --reasoning-parser gemma4 \
  --tool-call-parser gemma4 \
  --mm-processor-kwargs '{"max_soft_tokens": 280}' \
  --limit-mm-per-prompt "{\"image\": ${MAX_IMAGES_PER_PROMPT}, \"video\": 0}" \
  ${EXTRA_SERVER_ARGS[@]+"${EXTRA_SERVER_ARGS[@]}"} \
  "$@"
