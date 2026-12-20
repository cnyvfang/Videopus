#!/usr/bin/env bash

set -euo pipefail

# Responses conversations use server-side previous_response_id chaining.
# export VLLM_ENABLE_RESPONSES_API_STORE="${VLLM_ENABLE_RESPONSES_API_STORE:-1}"

# Qwen3.6-27B's official vLLM recipe uses 8-way tensor parallelism and its
# native 262K context. Override these values when running on another topology.
MODEL_PATH="${MODEL_PATH:-./models/Qwen3.6-27B}"
SERVED_MODEL_NAME="${SERVED_MODEL_NAME:-${MODEL_NAME:-Qwen/Qwen3.6-27B}}"
VLLM_BIND_HOST="${VLLM_BIND_HOST:-0.0.0.0}"
VLLM_PORT="${VLLM_PORT:-21447}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-262144}"
TENSOR_PARALLEL_SIZE="${TENSOR_PARALLEL_SIZE:-8}"
GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.90}"

if ! command -v vllm >/dev/null 2>&1; then
  echo "Error: vllm was not found in PATH." >&2
  echo 'Install it with: uv pip install "vllm>=0.26.0" --torch-backend=auto' >&2
  exit 127
fi
if [[ ! -f "${MODEL_PATH}/config.json" ]]; then
  echo "Error: Qwen3.6-27B config not found: ${MODEL_PATH}/config.json" >&2
  exit 1
fi
if [[ ! -f "${MODEL_PATH}/model.safetensors.index.json" ]]; then
  echo "Error: Qwen3.6-27B weight index not found: ${MODEL_PATH}/model.safetensors.index.json" >&2
  exit 1
fi

echo "Starting Qwen3.6-27B with vLLM"
echo "  model path: ${MODEL_PATH}"
# echo "  responses storage: ${VLLM_ENABLE_RESPONSES_API_STORE}"
echo "  served model name: ${SERVED_MODEL_NAME}"
echo "  endpoint: http://${VLLM_BIND_HOST}:${VLLM_PORT}/v1"
echo "  tensor parallel size: ${TENSOR_PARALLEL_SIZE}"
echo "  max model length: ${MAX_MODEL_LEN}"

exec vllm serve "${MODEL_PATH}" \
  --served-model-name "${SERVED_MODEL_NAME}" \
  --host "${VLLM_BIND_HOST}" \
  --port "${VLLM_PORT}" \
  --tensor-parallel-size "${TENSOR_PARALLEL_SIZE}" \
  --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION}" \
  --max-model-len "${MAX_MODEL_LEN}" \
  --reasoning-parser qwen3 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --limit-mm-per-prompt.video 0 \
  "$@"
