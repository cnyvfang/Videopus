# Shared implementation sourced by the model-specific evaluation entrypoints.
# Callers provide REPO_ROOT, model defaults, OUTPUT_ROOT and EVAL_ONLY (empty
# for a selectable suite, or a fixed set for a single-benchmark entrypoint).
CALLER_DIR="$PWD"

source "${REPO_ROOT}/scripts/config/dataset_paths.sh"

VLLM_API_HOST="${VLLM_API_HOST:-127.0.0.1}"
API_BASE_URL="${API_BASE_URL:-http://${VLLM_API_HOST}:${VLLM_PORT}/v1}"
MAIN_AGENT_API_BASE_URL="${MAIN_AGENT_API_BASE_URL:-}"
SUB_AGENT_API_BASE_URL="${SUB_AGENT_API_BASE_URL:-}"
WORKERS="${WORKERS:-8}"
API_MODE="${API_MODE:-chat_completions}"
PYTHON_BIN="${PYTHON_BIN:-python}"

fail() {
  printf 'Error: %s\n' "$1" >&2
  exit "${2:-2}"
}

# Resolve dataset and output paths against the invocation directory.
absolute_path() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *)  printf '%s/%s\n' "${CALLER_DIR}" "$1" ;;
  esac
}
OUTPUT_ROOT="$(absolute_path "${OUTPUT_ROOT}")"
VIDEOMME_LONG_SAMPLES="${OUTPUT_ROOT}/inputs/videomme_long.csv"

ALL_EVAL_SETS=(lvbench longvideobench egoschema mlvu
  videomme-subtitles videomme-no-subtitles video-holmes)
DEFAULT_EVAL_SETS=(lvbench longvideobench egoschema mlvu
  videomme-no-subtitles video-holmes)
SELECTED_SETS=()
EXTRA_ARGS=()

# One definition per set is shared by listing, preflight checks and execution.
# SET_* fields describe the most recently configured set.
configure_set() {
  SET_BENCHMARK="$1"
  SET_SUBTITLES=none
  SET_ARGS=()
  SET_FILES=()
  SET_DIRS=()
  case "$1" in
    lvbench)
      SET_TITLE=LVBench; SET_ROOT="${LVBENCH_ROOT}"; SET_SPLIT=train
      SET_OUTPUT=lvbench_wo_subtitle; SET_SUBTITLES=off
      SET_FILES=(data/train-00000-of-00001.parquet)
      SET_DIRS=(video_chunks)
      ;;
    longvideobench)
      SET_TITLE=LongVideoBench; SET_ROOT="${LONGVIDEOBENCH_ROOT}"; SET_SPLIT=validation
      SET_OUTPUT=longvideobench_w_subtitle; SET_SUBTITLES=on
      SET_FILES=(validation-00000-of-00001.parquet)
      SET_DIRS=(videos subtitles)
      ;;
    egoschema)
      SET_TITLE=EgoSchema; SET_ROOT="${EGOSCHEMA_ROOT}"; SET_SPLIT=subset
      SET_OUTPUT=egoschema
      SET_FILES=(Subset/test-00000-of-00001.parquet)
      SET_DIRS=(videos)
      ;;
    mlvu)
      SET_TITLE=MLVU; SET_ROOT="${MLVU_ROOT}"; SET_SPLIT=dev_mcq
      SET_OUTPUT=mlvu_dev_mcq
      local task
      for task in 1_plotQA 2_needle 3_ego 4_count 5_order 6_anomaly_reco 7_topic_reasoning; do
        SET_FILES+=("json/${task}.json")
        SET_DIRS+=("video/${task}")
      done
      ;;
    videomme-subtitles|videomme-no-subtitles)
      SET_TITLE="Video-MME Long"; SET_ROOT="${VIDEOMME_ROOT}"; SET_SPLIT=test
      SET_BENCHMARK=videomme
      SET_OUTPUT=videomme_long_wo_subtitle; SET_SUBTITLES=off
      SET_FILES=(videomme/test-00000-of-00001.parquet)
      SET_DIRS=(data)
      SET_ARGS=(--sample_file "${VIDEOMME_LONG_SAMPLES}")
      if [[ "$1" == videomme-subtitles ]]; then
        SET_OUTPUT=videomme_long_w_subtitle; SET_SUBTITLES=on
        SET_DIRS+=(subtitle)
      fi
      ;;
    video-holmes)
      SET_TITLE=Video-Holmes; SET_ROOT="${VIDEO_HOLMES_ROOT}"; SET_SPLIT=test
      SET_BENCHMARK=video_holmes; SET_OUTPUT=video_holmes_test
      SET_FILES=(test_Video-Holmes.json)
      SET_DIRS=(videos_cropped)
      ;;
    *) fail "Unknown evaluation set: $1. Use --list-sets for valid names." ;;
  esac
  SET_ROOT="$(absolute_path "${SET_ROOT}")"
  case "${SET_SUBTITLES}" in
    on)  SET_TITLE+=" (with subtitles)"; SET_ARGS+=(--enable_subtitles) ;;
    off) SET_TITLE+=" (without subtitles)"; SET_ARGS+=(--disable_subtitles) ;;
  esac
  SET_LABEL="${SET_TITLE}"
  # LVBench's upstream split name is a storage label, not a training partition.
  if [[ "${SET_BENCHMARK}" != lvbench ]]; then
    SET_LABEL+=" [${SET_SPLIT}]"
  fi
}

print_sets() {
  local name
  echo "Available evaluation sets:"
  for name in "${ALL_EVAL_SETS[@]}"; do
    configure_set "${name}"
    printf '  %-24s %s\n' "${name}" "${SET_LABEL}"
  done
  echo "Aliases: videomme = videomme-no-subtitles; all = every set above."
}

usage() {
  if [[ -n "${EVAL_ONLY}" ]]; then
    cat <<EOF
Usage: ${0##*/} [--] [EVALUATOR_ARGS ...]

Evaluate LVBench without subtitles using ${MODEL_NAME}.
Use --limit, --sample_file and --resume to select samples or resume a run.
Dataset defaults: scripts/config/dataset_paths.sh (shared by all models).
Configure DATA_ROOT, LVBENCH_ROOT, OUTPUT_DIR, API_BASE_URL, MODEL_NAME, CONFIG_PATH,
WORKERS or PYTHON_BIN through the environment.
API_MODE defaults to chat_completions; set API_MODE=responses or pass --api_mode responses to override.
Mixed profiles also accept MAIN_AGENT_API_BASE_URL and SUB_AGENT_API_BASE_URL.

Example: ${0##*/} --limit 50
EOF
    return
  fi
  cat <<EOF
Usage: ${0##*/} [SET ...] [--sets SETS] [-- EVALUATOR_ARGS ...]

Select sets by name or --sets (repeatable; comma/whitespace separated).
Names are case-insensitive; underscores and hyphens are interchangeable.
Duplicates run once, in first-selected order. CLI selection overrides EVAL_SETS.
With neither supplied, six evaluations run, with Video-MME without subtitles.
Each set has a fixed split; Video-MME uses Long only. Select videomme-subtitles
to enable its subtitles, or --all to run all seven evaluations.

  -s, --sets SETS   Select evaluation sets
  -a, --all         Select every evaluation set
  -l, --list-sets   List evaluation sets and their fixed splits
  -h, --help        Show help

Place positional set names before evaluator options. --sets may appear anywhere
before --. Arguments after -- are passed verbatim to each evaluator.
Suite-owned options (benchmark/root, split, output_dir, dataset/video_dir) cannot
be overridden. Use *_ROOT and OUTPUT_ROOT to configure paths; splits are fixed.
--sample_file cannot replace the Video-MME Long selection; --enable_subtitles
and --disable_subtitles cannot override a set's subtitle mode.
Use videopus-eval for custom evaluations.

Environment:
  EVAL_SETS                  Default selection, e.g. "lvbench,mlvu"
  DATA_ROOT / *_ROOT         Shared or benchmark-specific dataset directory
  OUTPUT_ROOT               Parent directory for separate per-set results
  API_BASE_URL              Shared endpoint (main agent in mixed profiles)
  API_MODE                  API protocol (default: chat_completions; also responses)
  MAIN_AGENT_API_BASE_URL    Optional main-agent endpoint override
  SUB_AGENT_API_BASE_URL     Optional sub-agent endpoint override

Dataset defaults: scripts/config/dataset_paths.sh (shared by all models).

Examples:
  ${0##*/} lvbench
  ${0##*/} --sets lvbench,mlvu,video-holmes -- --limit 50
  ${0##*/} videomme
  ${0##*/} videomme-subtitles
  ${0##*/} videomme-no-subtitles -- --resume
  EVAL_SETS="egoschema longvideobench" ${0##*/}
EOF
  print_sets
}

append_set() {
  local selected
  # Bash 3.2 treats an empty array as unset under nounset.
  for selected in ${SELECTED_SETS[@]+"${SELECTED_SETS[@]}"}; do
    [[ "${selected}" != "$1" ]] || return 0
  done
  SELECTED_SETS+=("$1")
}

add_sets() {
  local expression="${1//,/ }" name
  local names=()
  expression="${expression//$'\n'/ }"
  expression="${expression//$'\r'/ }"
  read -r -a names <<<"${expression}"
  (( ${#names[@]} > 0 )) || fail "Selection requires at least one evaluation set."
  for name in "${names[@]}"; do
    name="$(printf '%s' "${name}" | LC_ALL=C tr '[:upper:]' '[:lower:]')"
    name="${name//_/-}"
    case "${name}" in
      all) for name in "${ALL_EVAL_SETS[@]}"; do append_set "${name}"; done ;;
      videomme|video-mme) append_set videomme-no-subtitles ;;
      lvbench|lv-bench) append_set lvbench ;;
      longvideobench|long-video-bench|longvideo) append_set longvideobench ;;
      egoschema|ego-schema|ego) append_set egoschema ;;
      mlvu) append_set mlvu ;;
      video-holmes|videoholmes|holmes) append_set video-holmes ;;
      videomme-subtitles|video-mme-subtitles|videomme-with-subtitles|video-mme-with-subtitles|videomme-sub)
        append_set videomme-subtitles ;;
      videomme-no-subtitles|video-mme-no-subtitles|videomme-without-subtitles|video-mme-without-subtitles|videomme-nosub)
        append_set videomme-no-subtitles ;;
      *) fail "Unknown evaluation set: ${name}. Use --list-sets for valid names." ;;
    esac
  done
}

evaluator_args_started=false
if [[ -n "${EVAL_ONLY}" ]]; then
  SELECTED_SETS=("${EVAL_ONLY}")
  [[ "${1:-}" != -- ]] || shift
  for arg in "$@"; do
    case "${arg}" in
      -h|--help) usage; exit 0 ;;
    esac
  done
  EXTRA_ARGS=("$@")
  set --
fi
while (( $# > 0 )); do
  case "$1" in
    -s|--sets)
      (( $# >= 2 )) || fail "$1 requires a value."
      add_sets "$2"; shift 2 ;;
    --sets=*) add_sets "${1#*=}"; shift ;;
    -a|--all) add_sets all; shift ;;
    -l|--list-sets) print_sets; exit 0 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; EXTRA_ARGS+=("$@"); break ;;
    -*) evaluator_args_started=true; EXTRA_ARGS+=("$1"); shift ;;
    *)
      if [[ "${evaluator_args_started}" == true ]]; then
        EXTRA_ARGS+=("$1")
      else
        add_sets "$1"
      fi
      shift ;;
  esac
done
if (( ${#SELECTED_SETS[@]} == 0 )); then
  add_sets "${EVAL_SETS:-${DEFAULT_EVAL_SETS[*]}}"
fi

# Match the evaluator's last-value-wins rule for its endpoint override, so the
# readiness check uses the same server as the evaluation (including after --).
for ((arg_index = 0; arg_index < ${#EXTRA_ARGS[@]}; arg_index += 1)); do
  arg="${EXTRA_ARGS[arg_index]}"
  option="${arg%%=*}"
  endpoint_variable=""
  if [[ "${option}" == --api_ba* && --api_base_url == "${option}"* ]]; then
    endpoint_variable=API_BASE_URL
  elif [[ "${option}" == --main_agent_api_b* && --main_agent_api_base_url == "${option}"* ]]; then
    endpoint_variable=MAIN_AGENT_API_BASE_URL
  elif [[ "${option}" == --sub_agent_api_b* && --sub_agent_api_base_url == "${option}"* ]]; then
    endpoint_variable=SUB_AGENT_API_BASE_URL
  fi
  if [[ -n "${endpoint_variable}" ]]; then
    if [[ "${arg}" == *=* ]]; then
      printf -v "${endpoint_variable}" '%s' "${arg#*=}"
    else
      (( arg_index + 1 < ${#EXTRA_ARGS[@]} )) || fail "${option} requires a URL."
      printf -v "${endpoint_variable}" '%s' "${EXTRA_ARGS[arg_index + 1]}"
    fi
  fi
done
# An explicit null restores shared-endpoint inheritance, matching config.py.
for endpoint_variable in MAIN_AGENT_API_BASE_URL SUB_AGENT_API_BASE_URL; do
  case "$(printf '%s' "${!endpoint_variable}" | LC_ALL=C tr '[:upper:]' '[:lower:]')" in
    null|none|~) printf -v "${endpoint_variable}" '%s' "${API_BASE_URL}" ;;
  esac
done

# Check even argparse's accepted abbreviations before dataset access or API calls.
validate_extra_args() {
  local arg option reserved
  for arg in ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}; do
    [[ "${arg}" == --* && "${arg}" != -- ]] || continue
    option="${arg%%=*}"
    for reserved in --benchmark --benchmark_root --split --output_dir --dataset --video_dir; do
      [[ "${reserved}" != "${option}"* ]] ||
        fail "${option} is controlled by the suite. Use environment overrides or videopus-eval."
    done
    if [[ "${SET_BENCHMARK}" == videomme && --sample_file == "${option}"* ]]; then
      fail "--sample_file cannot replace the Video-MME Long selection."
    fi
    if [[ "${SET_SUBTITLES}" == on && --disable_subtitles == "${option}"* ]]; then
      fail "--disable_subtitles conflicts with ${SET_TITLE}; select videomme-no-subtitles or use videopus-eval."
    fi
    if [[ "${SET_SUBTITLES}" == off && --enable_subtitles == "${option}"* ]]; then
      fail "--enable_subtitles conflicts with ${SET_TITLE}; select videomme-subtitles or use videopus-eval."
    fi
  done
}

prepare_videomme_long_samples() {
  mkdir -p "$(dirname -- "${VIDEOMME_LONG_SAMPLES}")"
  "${PYTHON_BIN}" - "$1" "${VIDEOMME_LONG_SAMPLES}" <<'PY'
import csv
import sys
from pathlib import Path

try:
    import pyarrow.parquet as pq
except ImportError as exc:
    raise SystemExit('Video-MME requires pyarrow; install with pip install ".[eval]".') from exc

source, target = map(Path, sys.argv[1:])
rows = pq.read_table(source, columns=["question_id", "videoID", "duration"]).to_pylist()
long_rows = [row for row in rows if str(row.get("duration") or "").strip().casefold() == "long"]
if not long_rows:
    raise SystemExit(f"No Long samples found in {source}")
with target.open("w", encoding="utf-8", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=["uid", "key"])
    writer.writeheader()
    writer.writerows({"uid": row["question_id"], "key": row["videoID"]} for row in long_rows)
print(f"Selected {len(long_rows)} Video-MME Long questions: {target}")
PY
}

# Validate every selection before starting any evaluation.
for eval_set in "${SELECTED_SETS[@]}"; do
  configure_set "${eval_set}"
  validate_extra_args
done
command -v "${PYTHON_BIN}" >/dev/null 2>&1 || fail "Python executable not found: ${PYTHON_BIN}" 127
videomme_annotations=""
for eval_set in "${SELECTED_SETS[@]}"; do
  configure_set "${eval_set}"
  for path in "${SET_FILES[@]}"; do
    [[ -f "${SET_ROOT}/${path}" ]] || fail "Required file not found: ${SET_ROOT}/${path}" 1
  done
  for path in "${SET_DIRS[@]}"; do
    [[ -d "${SET_ROOT}/${path}" ]] || fail "Required directory not found: ${SET_ROOT}/${path}" 1
  done
  if [[ "${SET_BENCHMARK}" == videomme ]]; then
    videomme_annotations="${SET_ROOT}/${SET_FILES[0]}"
  fi
done

if command -v curl >/dev/null 2>&1; then
  endpoint_urls=("${MAIN_AGENT_API_BASE_URL:-${API_BASE_URL}}")
  if [[ -n "${SUB_AGENT_API_BASE_URL}" && "${SUB_AGENT_API_BASE_URL%/}" != "${endpoint_urls[0]%/}" ]]; then
    endpoint_urls+=("${SUB_AGENT_API_BASE_URL}")
  fi
  for endpoint_url in "${endpoint_urls[@]}"; do
    curl --fail --silent --show-error --connect-timeout 5 --max-time 10 \
      "${endpoint_url%/}/models" >/dev/null ||
      fail "vLLM endpoint is not ready: ${endpoint_url}. Start the corresponding model server first." 1
  done
fi
if [[ -n "${videomme_annotations}" ]]; then
  prepare_videomme_long_samples "${videomme_annotations}"
fi

# Keep relative evaluator arguments relative to the invocation directory, while
# making the local package importable even when called from outside the repo.
export PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
COMMON_ARGS=(--config_path "${CONFIG_PATH}" --api_base_url "${API_BASE_URL}"
  --api_mode "${API_MODE}" --agent_model_name "${MODEL_NAME}" --workers "${WORKERS}" --output_suffix "${OUTPUT_SUFFIX}")
if [[ -n "${MAIN_AGENT_API_BASE_URL}" ]]; then
  COMMON_ARGS+=(--main_agent_api_base_url "${MAIN_AGENT_API_BASE_URL}")
fi
if [[ -n "${SUB_AGENT_API_BASE_URL}" ]]; then
  COMMON_ARGS+=(--sub_agent_api_base_url "${SUB_AGENT_API_BASE_URL}")
fi

echo "Evaluating selected benchmarks with Videopus + ${MODEL_NAME}"
echo "  sets: ${SELECTED_SETS[*]}"
echo "  model: ${MODEL_NAME}"
echo "  main endpoint: ${MAIN_AGENT_API_BASE_URL:-${API_BASE_URL}}"
if [[ -n "${SUB_AGENT_API_BASE_URL}" ]]; then
  echo "  sub-agent endpoint: ${SUB_AGENT_API_BASE_URL}"
fi
echo "  output root: ${OUTPUT_ROOT}"

index=0
for eval_set in "${SELECTED_SETS[@]}"; do
  configure_set "${eval_set}"
  ((index += 1))
  output_dir="${OUTPUT_ROOT}/${SET_OUTPUT}"
  if [[ -n "${EVAL_ONLY}" ]]; then
    output_dir="${OUTPUT_ROOT}"
  fi
  printf '\n[%s/%s] %s\n' "${index}" "${#SELECTED_SETS[@]}" "${SET_LABEL}"
  printf '  root: %s\n  output parent: %s\n' "${SET_ROOT}" "${output_dir}"
  "${PYTHON_BIN}" -m videopus.eval.cli \
    --benchmark "${SET_BENCHMARK}" --benchmark_root "${SET_ROOT}" --split "${SET_SPLIT}" \
    --output_dir "${output_dir}" \
    "${COMMON_ARGS[@]}" ${SET_ARGS[@]+"${SET_ARGS[@]}"} ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}
done
printf '\nCompleted %s evaluation(s). Results: %s\n' "${#SELECTED_SETS[@]}" "${OUTPUT_ROOT}"
