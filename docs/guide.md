# Videopus User Guide

[Project Overview](../README.md) · [Model Configuration](#model-configuration) · [Web Workspace Reference](../frontend/README.md)

Videopus answers questions about long videos and saves the evidence behind each answer. For a first run, [ask a question from the terminal](#ask-a-question) or [open the Web Workspace](#web-workspace). To score a dataset, start with [one LVBench question](#prepare-lvbench).

## Contents

1. **[Installation](#installation)**
   - [Install FFmpeg](#install-ffmpeg) · [Verify Video Decoding](#verify-video-decoding)
2. **[First Run](#first-run)**
   - [Ask A Question](#ask-a-question) · [Include Subtitles](#include-subtitles) · [Read The Result](#read-the-result) · [Python API](#python-api)
3. **[Web Workspace](#web-workspace)**
   - [Start The Server](#start-the-server) · [Configure A Model](#configure-a-model) · [Submit A Question](#submit-a-question)
   - [Review The Evidence](#review-the-evidence) · [Trajectory Canvas](#trajectory-canvas) · [Ask A Follow-Up](#ask-a-follow-up)
4. **[How Videopus Finds Evidence](#how-videopus-finds-evidence)**
   - [Worked Example](#a-worked-example) · [Parallel Inspections](#what-runs-in-parallel) · [Sampling Budgets](#sampling-budgets)
5. **[Model Configuration](#model-configuration)**
   - [Profiles](#choose-a-profile) · [API Protocols](#responses-and-chat-completions) · [Per-Agent Settings](#per-agent-settings)
   - [Azure](#azure-deployments) · [Local Models With vLLM](#local-models-with-vllm)
6. **[Search Settings](#search-settings)**
   - [Prompt Modes](#prompt-modes) · [Search Limits](#adjust-the-search) · [Video Decoding](#video-decoding)
7. **[Benchmark Evaluation](#benchmark-evaluation)**
   - [Prepare LVBench](#prepare-lvbench) · [Dataset Layouts](#dataset-layouts) · [Run And Resume](#run-and-resume)
   - [Outputs](#interpret-the-outputs) · [Protocols](#evaluation-protocols) · [Local Models](#evaluate-local-models) · [Resource Use](#control-resource-use)
8. **[Troubleshooting](#troubleshooting)**
   - [Setup And Requests](#setup-and-requests) · [Runs And Evaluation](#runs-and-evaluation)

## Installation

Use Python 3.10–3.14 on Linux or macOS. Follow the [README](../README.md#-installation) to clone the repository and install the Python packages. The recommended setup includes TorchCodec for video decoding, PyAV for fallback, and PyArrow for Parquet datasets.

### Install FFmpeg

[TorchCodec](https://github.com/meta-pytorch/torchcodec#installing-torchcodec) loads FFmpeg's shared libraries. A static executable alone can pass `ffmpeg -version` while video decoding still fails. Choose the command for your environment.

| Environment | Command |
| --- | --- |
| Ubuntu or Debian | `sudo apt-get update && sudo apt-get install -y ffmpeg fonts-dejavu-core` |
| macOS with [Homebrew](https://formulae.brew.sh/formula/ffmpeg) | `brew install ffmpeg` |
| Conda on Linux or macOS | `conda install -c conda-forge "ffmpeg=7" -y` in the active Videopus environment |

### Verify Video Decoding

Replace the path with a local video. This reads one frame without contacting a model or using an API key.

```bash
ffmpeg -version
python - /path/to/video.mp4 <<'PY'
import sys
from torchcodec.decoders import VideoDecoder

decoder = VideoDecoder(sys.argv[1], device="cpu")
print("First frame shape", tuple(decoder[0].shape))
PY
```

If decoding fails, consult the [PyTorch and TorchCodec compatibility table](https://github.com/meta-pytorch/torchcodec#compatibility-with-torch-versions) and confirm the active environment can load the FFmpeg libraries. See [video decoding](#video-decoding) for other backends.

[↑ Back To Contents](#contents)

## First Run

Run the examples from the repository root with your Python environment active. The examples use GPT-5 over the OpenAI Responses API. You can [choose another model](#choose-a-profile) or [serve one locally with vLLM](#local-models-with-vllm).

### Ask A Question

Replace the API key and video path below. The same question appears in the [Web Workspace](#submit-a-question) example.

```bash
export OPENAI_API_KEY="your-api-key"

videopus --video_path /path/to/match.mp4 \
  --user_query "What jersey number does the player taking the first throw-in wear?" \
  --output_dir output/matches --verbose
```

Videopus decodes the video locally and sends the question, sampled images, and any supplied subtitle text to the selected model service. The agents may make several requests for one question. Add `--inspect_video_enabled false` to answer from the overview alone.

### Include Subtitles

Supply a UTF-8 SRT file with at least one nonempty entry. The Orchestrator receives the full subtitle text after the overview. Executors inspect the video without the subtitle track.

```bash
videopus --video_path /path/to/talk.mp4 --subtitle_path /path/to/talk.srt \
  --user_query "Which diagram is on screen when the speaker introduces the second experiment?"
```

Use `--disable_subtitles` to ignore a supplied file. Videopus does not transcribe audio.

### Read The Result

The [match example](#ask-a-question) writes to `output/matches/match_<timestamp>/`. Without `--output_dir`, the parent directory is `output/videopus/`. Add `--output_suffix trial1` to label a run.

| File | What It Contains |
| --- | --- |
| `prediction.json` | The extracted answer in `prediction` and the model's final text in `raw_prediction`. `videopus_mode` is `with_subtitles` when subtitles are used and `normal` otherwise. |
| `trajectory.html` | An interactive canvas. Expand a round to compare the sampled inputs with the images returned to the Orchestrator. |
| `trajectory.json` | Tool actions and observations in `steps`, Orchestrator calls in `main_response_history`, and usage and timing in `token_usage` and `latency_metrics`. |

To save individual images, add `--image_previews_save_enabled true --visual_handoff_save_artifacts_enabled true`. Keep the source video available to rebuild previews. Review frames, subtitles, questions, and local paths before sharing a trajectory.

### Python API

Use the CLI parser to load the same settings, prompt templates, and environment variables. The example below returns a `Trajectory` in memory and exports a canvas.

```python
from videopus import VideopusAgent
from videopus.cli import build_agent_config, parse_args
from videopus.presentation import write_trajectory_html

args = parse_args([
    "--video_path", "/path/to/match.mp4",
    "--user_query", "What jersey number does the player taking the first throw-in wear?",
])
agent = VideopusAgent(config=build_agent_config(args), video_path=args.video_path)
try:
    trajectory = agent.run(args.user_query)
    print(trajectory.final_answer)
    print(trajectory.token_usage_summary()["total"])
    write_trajectory_html(trajectory.to_dict(), "trajectory.html", reader_config=agent.config)
finally:
    agent.vr.close()
```

Use `trajectory.to_dict()` for further analysis. Passing `agent.config` to the exporter preserves the decoder settings used for the run.

[↑ Back To Contents](#contents)

## Web Workspace

### Start The Server

After [installation](#installation), install [Node.js 22.18 or later with npm](https://nodejs.org/en/download). If you use Conda, run `conda install -c conda-forge "nodejs>=22.18,<23" -y`. With nvm, run `nvm install 22` and `nvm use 22`.

Build the interface once from the repository root. Rebuild it after frontend changes.

```bash
npm --prefix frontend ci
npm --prefix frontend run build
python -m videopus.web.server
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). For later sessions, activate the same Python environment and run only the last command.

### Configure A Model

Open **API Settings** at the bottom of the sidebar. The workspace saves its own configurations. To match the [command-line example](#ask-a-question), name the configuration GPT-5 and fill in the three tabs below.

| Tab | Settings |
| --- | --- |
| **Connection** | Choose **OpenAI Compatible** and **Responses**. Set **Base URL** to `https://api.openai.com/v1`. Leave **API Key** blank to use `OPENAI_API_KEY` from the server environment. |
| **Agents** | Set **Shared Model** to `gpt-5-2025-08-07`. Both agents use this model by default. Choose **Legacy** or **Latest** under [Prompt Mode](#prompt-modes). |
| **Execution** | Keep **Video Decoder** set to **TorchCodec**. Adjust **Parallel Executors** if your endpoint limits concurrent requests. |

<p align="center">
  <a href="figures/workspace-connection.png"><img src="figures/workspace-connection.png" width="48%" alt="Connection tab with OpenAI Compatible, Responses, and the public API URL."></a>
  <a href="figures/workspace-agents.png"><img src="figures/workspace-agents.png" width="48%" alt="Agents tab with the shared GPT-5 model and Legacy prompt mode selected."></a>
</p>

For [local inference](#local-models-with-vllm), choose vLLM on the Connection tab and enter your server's base URL. On the Agents tab, set Shared Model to the ID your server exposes. You can also start from an example with Load A Model Preset. Click **Save Settings** to activate the configuration.

### Submit A Question

Select **New Task**, choose the saved configuration next to **Add Video**, and enter your question. Attach a local video and select the arrow to submit.

[![New Task with a question about the first throw-in, the GPT-5 configuration, and Auto selected.](figures/workspace-task.png)](figures/workspace-task.png)

| Tools Setting | When To Choose It |
| --- | --- |
| **Auto** | Start here. The Orchestrator decides whether to inspect specific intervals. |
| **Disabled** | Ask for a broad summary from the overview or use evidence already in the conversation. |
| **Force** | Require an initial inspection for a detail such as a jersey number. |

### Review The Evidence

Open **Initial Input** to see the question and global sample. In each round, select **Details** on an Executor row to examine its time range, inputs, and report.

The screenshot below shows a saved [multiple-choice example](#a-worked-example). In **Round 01**, the agents search two intervals. In **Round 02**, a closer look at 96–112 seconds identifies player 4, which corresponds to option **B**.

<p align="center">
  <a href="figures/workspace-rounds.png"><img src="figures/workspace-rounds.png" width="740" alt="Saved trajectory with two parallel Coverage inspections, a Detail inspection from 96 to 112 seconds, answer B, and the Open Trajectory Canvas button."></a>
</p>

### Trajectory Canvas

Select **Open Trajectory Canvas** below the answer, or open `trajectory.html` from a [CLI run](#read-the-result). Switch to **Horizontal** to follow the search from left to right. Drag the canvas to move between steps and use **+** or **−** to zoom.

In the first round below, one **Tool Call** sends two ranges to separate Executors. Follow the arrows to **Aggregation** to see why the Orchestrator revisits the earlier throw-in. The first report places it at 99.20 seconds, but the jersey number is still unclear.

[![Horizontal Trajectory Canvas showing the two parallel Coverage inspections and their reports converging at Step 2.](figures/workspace-canvas.png)](figures/workspace-canvas.png)

### Ask A Follow-Up

| Action | What Carries Over |
| --- | --- |
| **Continue Context** | Reuses the video, conversation, and global sample. Ask what evidence supports the previous answer. |
| **Fresh Context** | Keeps the video and model configuration, samples the video again, and starts an independent conversation. |
| **New Task** | Lets you select a different video or configuration. Changes to a saved configuration apply to new tasks. |

Use **History** to reopen a conversation. The server listens on localhost and stores uploads, runs, and conversation state under `output/web/`. The selected model service still receives the sampled inputs. See the [Web Workspace Reference](../frontend/README.md) for stopping, retrying, exporting, and managing saved keys.

[↑ Back To Contents](#contents)

## How Videopus Finds Evidence

### A Worked Example

*Which player took the first throw-in?* The [paper](https://openreview.net/pdf?id=zfQ3A1YLCN) follows this question through a 100-minute match. The important word is **first**. A clear view of a later throw-in could give a convincing but incorrect answer.

| Stage | What The Agents Inspect | What The Orchestrator Learns |
| --- | --- | --- |
| Global sampling | Timestamped grids spanning the match | The opening minutes are a useful place to start. |
| Round 1 · Coverage | One Executor searches 0–250 s while a second searches 250–480 s. | The first finds a throw-in around 99–107 s. The second finds one near 349 s. The earlier player's number is still unclear. |
| Round 2 · Detail | An Executor revisits 96–112 s in individual frames. | The player in white holds the ball over his head. The number **4** is visible on his back. |

The [saved run](#review-the-evidence) returns `<answer>B</answer>` because option B is player 4. The [open-ended version](#ask-a-question) asks for the jersey number directly.

[![Two parallel searches followed by a closer look at the earlier throw-in. The final selected frames show jersey number 4.](figures/throw-in.png)](figures/throw-in.png)

### What Runs In Parallel

The **Orchestrator** keeps the question, global overview, and evidence from earlier rounds. It can assign several independent intervals in one `inspect_video` call. Each interval has a start and end time in seconds, an inspection mode, and a question. A simplified first call for the match uses the [default prompt vocabulary](#prompt-modes).

```json
{
  "ranges": [
    {"start": 0, "end": 250, "mode": "skim", "query": "Find the earliest throw-in and check the thrower's jersey number."},
    {"start": 250, "end": 480, "mode": "skim", "query": "Find the first throw-in in this interval and identify the thrower."}
  ]
}
```

Each **Executor** sees its own objective and sampled images. It reports what it found, any visibility or sampling limitations, and the IDs of supporting images. IDs restart for each inspection.

| Mode | Example Reference | What Comes Back |
| --- | --- | --- |
| Coverage | `G002/F006` | Grid 2, with frame 6 marked as the point of interest |
| Detail | `F006` | A single frame |

When the batch finishes, the Orchestrator receives the reports in time order. Each interval can contribute up to three images by default, or just a text report if no frame supports the finding. Videopus removes duplicate selections across rounds. The Orchestrator can mix both modes in a batch, inspect again, or answer.

### Sampling Budgets

Global sampling locates scenes across the full video. Coverage tracks events and their order. Detail helps read text or identify small objects. The limits for Coverage and Detail apply to **each interval**.

| Budget | Global | Coverage | Detail |
| --- | ---: | ---: | ---: |
| Source frames | 384 | 64 | 16 |
| Frame rate cap | 1 fps | 8 fps | 8 fps |
| Frames per image | 3 × 2 grid | 2 × 2 grid | 1 |
| Images sent to the model | 64 | 16 | 16 |
| Long edge | 512 px | 1024 px | 1024 px |
| Short edge | 512 px | 512 px | 512 px |

The model receives each grid as one image. Edge limits apply to the complete image. Actual counts depend on clip length and available frames.

By default, Videopus expands short requests toward two seconds within the video bounds and switches Detail requests longer than 16 seconds to Coverage. A short Coverage request stays in Coverage.

[↑ Back To Contents](#contents)

## Model Configuration

### Choose A Profile

Videopus defaults to `gpt-5-2025-08-07`. To switch models on the same endpoint, pass `--agent_model_name <model-id>`. Both roles need a model that accepts images. The Orchestrator also needs function calling and enough context for the overview and returned evidence.

Use `--config_path` with your own YAML file or a bundled profile. For a bare filename, Videopus checks the working directory before the bundled profiles. Explicit CLI flags override the selected profile, which overrides [general.yaml](../videopus/resources/general.yaml).

The CLI and evaluator read `OPENAI_API_KEY` and `OPENAI_BASE_URL` from the environment. Leave `OPENAI_BASE_URL` unset to use the OpenAI SDK's default endpoint, or set it to your service's API root. Custom headers are empty by default.

For open-source models, [configure your own vLLM endpoint](#local-models-with-vllm). The two bundled profiles illustrate how to pair a model with its server and generation settings.

| Example Profile | Model And Endpoint | Default Protocol |
| --- | --- | --- |
| [`vllm_qwen3_6.yaml`](../videopus/resources/configs/vllm_qwen3_6.yaml) | `Qwen/Qwen3.6-27B` at `http://127.0.0.1:21447/v1` | Chat Completions |
| [`vllm_gemma4_31b.yaml`](../videopus/resources/configs/vllm_gemma4_31b.yaml) | `google/gemma-4-31B-it` at `http://127.0.0.1:21448/v1` | Chat Completions |

### Responses And Chat Completions

`api_client_type` selects the SDK connection. `api_mode` selects the request format. Switch the OpenAI example to Chat Completions with one flag.

```bash
videopus --api_mode chat_completions \
  --video_path /path/to/match.mp4 \
  --user_query "What happens just before the first throw-in?"
```

| Behavior | `responses` | `chat_completions` |
| --- | --- | --- |
| Orchestrator context | Chains turns with `previous_response_id` by default | Sends the message history each turn |
| Tool definitions | Flat function fields with top-level `strict` | Nested `function` definition |
| Evidence delivery | Text and images in `function_call_output` | Tool message followed by a user message for returned images |

If a Responses endpoint cannot reuse IDs, set `--responses_previous_response_id_enabled false` to replay the complete history. OpenAI and Azure Orchestrator requests still set `store=true`.

For other OpenAI-compatible services, adjust the fields your endpoint requires.

- **Address and model.** Pass the API root to `--api_base_url` and the served model ID to `--agent_model_name`.
- **Reasoning effort.** Omit the field with `--agent_reasoning_effort null`.
- **Caching.** Disable cache options with `--prompt_cache_key_enabled false --prompt_cache_retention null`.

### Per-Agent Settings

Use `main_agent_*` for the Orchestrator and `sub_agent_*` for Executors. Both inherit the shared model, endpoint, key, reasoning effort, and output budget unless overridden. For example, add these entries to a copy of your profile to give Executors a smaller output budget and a separate connection.

```yaml
sub_agent_api_base_url: EXECUTOR_BASE_URL
sub_agent_api_key: EXECUTOR_API_KEY
sub_agent_model_name: my-vision-model
sub_agent_max_output_tokens: 4096
```

Set the named environment variables before running. The provider and protocol are shared. In Chat Completions and vLLM Responses, `api_extra_body` supplies provider-specific request fields. A per-agent mapping replaces that body in full. Use `null` to inherit or `{}` to clear it.

### Azure Deployments

The `azure_openai` client passes the base URL as the SDK's `azure_endpoint`. For a versioned Azure Chat Completions endpoint, set the three `AZURE_OPENAI_*` environment variables shown below and save this example as `azure.yaml`.

```yaml
api_client_type: azure_openai
api_mode: chat_completions
api_base_url: AZURE_OPENAI_ENDPOINT
api_key: AZURE_OPENAI_API_KEY
api_version: AZURE_OPENAI_API_VERSION
api_extra_headers: {}
agent_model_name: my-gpt-5-deployment
video_reader_backend: torchcodec
```

Replace `my-gpt-5-deployment` with the deployment name and pass `--config_path azure.yaml`. In Responses mode, the Videopus Azure client uses the SDK's Azure routing without an `api-version` query parameter. Check that your gateway exposes that route before switching protocols. For an [Azure v1 endpoint](https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle?view=foundry-classic), use `api_client_type: openai` with the full `/openai/v1/` base URL and the corresponding key.

### Local Models With vLLM

You can use a compatible vision-language model served by vLLM on your own machine or a remote GPU host. The endpoint must accept images and support tool calling for the Orchestrator. Choose a chat template and tool parser that match the model.

#### Connect Your Own Model

If you already have a server, save the following as `my-vllm.yaml`. Replace the example URL and `your-model-id` with the API base URL and model ID exposed by your server. Set `VLLM_API_KEY` in the environment if your server requires authentication.

```yaml
api_client_type: vllm
api_mode: chat_completions
api_base_url: http://127.0.0.1:8000/v1
api_key: VLLM_API_KEY
api_extra_headers: {}
agent_model_name: your-model-id
agent_reasoning_effort: null
```

```bash
videopus --config_path my-vllm.yaml \
  --video_path /path/to/match.mp4 \
  --user_query "Which player took the first throw-in?"
```

Set `agent_max_output_tokens` to leave room for the sampled images and conversation within your model's context window. Add model-specific sampling or chat template options under `api_extra_body` only if your server supports them.

#### Example Deployments

The repository includes launch scripts and matching client profiles for [Qwen3.6-27B](https://huggingface.co/Qwen/Qwen3.6-27B) and [Gemma 4 31B](https://huggingface.co/google/gemma-4-31B-it). To try either example, install vLLM in a separate environment on a [supported GPU host](https://docs.vllm.ai/en/stable/getting_started/installation/gpu/) using the [README instructions](../README.md#-installation) and download the corresponding checkpoint.

The launchers look for checkpoints in `./models/Qwen3.6-27B` and `./models/gemma-4-31B-it`. Set `MODEL_PATH` to use a different directory. Both launchers default to eight-way tensor parallelism and a context length of 262,144 tokens. Adjust `TENSOR_PARALLEL_SIZE` and `MAX_MODEL_LEN` to fit your hardware. These examples bind the server to localhost.

```bash
# Qwen3.6-27B
MODEL_PATH=/path/to/Qwen3.6-27B VLLM_BIND_HOST=127.0.0.1 \
  ./scripts/start_qwen3_6_27b_vllm.sh

# Or Gemma 4 31B
MODEL_PATH=/path/to/gemma-4-31B-it VLLM_BIND_HOST=127.0.0.1 \
  ./scripts/start_gemma4_31b_vllm.sh
```

The example launchers target vLLM 0.26 and expect `config.json` and `model.safetensors.index.json`. The Gemma launcher checks for version 0.26.0 or newer and a Transformers build that recognizes Gemma 4. It also needs `chat_template.jinja` and enables remote model code, so use a trusted checkpoint.

In a second terminal, activate the Videopus environment and use the matching profile.

```bash
videopus --config_path vllm_qwen3_6.yaml \
  --video_path /path/to/match.mp4 \
  --user_query "Which player took the first throw-in?"
```

For Gemma, substitute `vllm_gemma4_31b.yaml`. Override `--api_base_url` for a remote server and `--agent_model_name` for a custom alias. Both example profiles enable thinking through the chat template. The Qwen profile sets the output limit to 81,920 tokens per request and the Gemma profile sets it to 32,768.

<details>
<summary>Optional vLLM Responses Settings</summary>

Use `--api_mode responses`. For a server without response storage, also set `--responses_previous_response_id_enabled false`. To chain stored responses, set `VLLM_ENABLE_RESPONSES_API_STORE=1` before launching vLLM and route the conversation to the same API process. The Orchestrator requests storage and independent Executors use `store=false`. A server restart discards stored contexts.

The client can replay reasoning and function-call items omitted by the vLLM 0.26 non-Harmony history conversion. Set `--vllm_responses_replay_output_items_enabled false` on servers that restore all items. Use Chat Completions for nonzero `min_p`.

</details>

Both vLLM modes accept a complete `<answer>...</answer>` response directly. If the tag is missing, the client requests a single-line tagged answer during finalization. Disable the format constraint with `--vllm_final_answer_format_constraint_enabled false`.

[↑ Back To Contents](#contents)

## Search Settings

### Prompt Modes

Videopus uses `legacy` by default. To switch, pass `--prompt_mode latest` or set `prompt_mode: latest` in YAML. In the Web Workspace, open the Agents tab in API Settings and set Prompt Mode to **Latest**. This changes the [prompts](../videopus/resources/prompts.yaml), tool mode names, and returned labels.

| Term | `legacy` (Default) | `latest` |
| --- | --- | --- |
| Planning role | Main Agent | Orchestrator |
| Inspection role | sub-agent | Executor |
| Coverage | `skim` | `coverage` |
| Detail | `focus` | `detail` |

Both modes use the same sampling logic and `skim_*` / `focus_*` configuration keys. Choose the [API protocol](#responses-and-chat-completions) independently.

### Adjust The Search

To reduce simultaneous requests without changing the [frame budgets](#sampling-budgets), lower `--inspect_video_max_workers`. To limit the number of intervals in a single call, lower `--inspect_video_max_ranges`.

The following excerpt groups the [default settings](../videopus/resources/general.yaml) by what they control. Copy the keys you want to change into your YAML profile.

```yaml
# Per Question
main_agent_max_steps: 8
main_agent_max_tool_calls: 16
overview_num_frames: 384

# Per Inspection Call
inspect_video_max_ranges: 12
inspect_video_max_workers: 8

# Per Interval
skim_num_frames: 64
focus_num_frames: 16
inspect_mode_duration_threshold_seconds: 16
visual_handoff_max_skim_collages_per_range: 3
visual_handoff_max_focus_frames_per_range: 3
```

- **Per question** — The Orchestrator starts with the overview. If the step limit leaves pending evidence, a final request asks for an answer with tools disabled.
- **Per inspection call** — Videopus sorts intervals by start time before applying the range limit. The worker limit controls how many Executors can run at once.
- **Per interval** — The frame counts control what an Executor sees. The duration threshold sets the longest interval eligible for Detail. The two handoff limits cap how many Coverage grids or Detail frames reach the Orchestrator.

The single-video CLI lets the model answer from the overview. Evaluation requires an initial tool call by default. Set `--main_agent_initial_tool_required true` or `false` to align them. For an overview-only evaluation, use `--inspect_video_enabled false`.

### Video Decoding

**TorchCodec** is the recommended default for inference, the Web Workspace, and evaluation. Videopus uses CPU decoding, exact seeking, and one FFmpeg thread per decoder. You can [verify decoding](#verify-video-decoding) before starting a run.

Both `.[torchcodec]` and `.[decord]` [install PyAV](../README.md#-installation) automatically. If the selected decoder fails to open a video or read frames, Videopus falls back to PyAV. To select a decoder, set `--video_reader_backend` to `torchcodec`, `decord`, or `pyav`. In the Web Workspace, open the Execution tab in API Settings and select a Video Decoder.

[↑ Back To Contents](#contents)

## Benchmark Evaluation

### Prepare LVBench

1. Download the [Parquet annotations](https://huggingface.co/datasets/lmms-eval/LVBench/tree/main/data) and [video archives](https://huggingface.co/datasets/lmms-eval/LVBench/tree/main/video_chunks).
2. Extract the archives so the MP4 files sit directly under `video_chunks/`. Set `--benchmark_root` to the directory containing both `data/` and `video_chunks/`.
3. Set `OPENAI_API_KEY` as in the [first run](#ask-a-question), or use your own [model profile](#choose-a-profile). Run one question to check the setup.

```bash
videopus-eval --benchmark lvbench --benchmark_root /path/to/LVBench \
  --disable_subtitles --limit 1
```

LVBench labels the annotation split `train`. The evaluator runs inference only. For a partial download, see [video validation](#runs-and-evaluation).

For a custom LVBench layout, pass the Parquet, JSON, or JSONL annotation file to `--dataset` and the video folder to `--video_dir`. Each row needs a unique `uid`, a video `key`, the full `question` including options, and the correct `answer` letter.

### Dataset Layouts

Choose a dataset with `--benchmark` and set `--benchmark_root` to the folder containing the files below. Each [dataset adapter](../videopus/eval/benchmarks.py) uses the first listed split by default. Use `--split` to select another split.

| Benchmark And Split | Annotations And Media Under The Dataset Root |
| --- | --- |
| `lvbench`<br>`train` | `data/train-00000-of-00001.parquet`<br>`video_chunks/<key>.mp4` |
| `longvideobench`<br>`validation` | `validation-00000-of-00001.parquet`<br>`videos/`, `subtitles/` (JSON) |
| `egoschema`<br>`subset` | `Subset/test-00000-of-00001.parquet`<br>`videos/<video_idx>.mp4` |
| `video_holmes`<br>`test`, `train` | `<split>_Video-Holmes.json`<br>`videos_cropped/<video ID>.mp4` |
| `mlvu`<br>`mcq` | `test-ground-truth/test_mcq_gt.json`<br>`MLVU_Test/video/` |
| `mlvu`<br>`dev_mcq` | `json/<task>.json`<br>`video/<task>/` |
| `videomme`<br>`test` | `videomme/test-00000-of-00001.parquet`<br>`data/<videoID>.mp4`, optional `subtitle/<videoID>.srt` |
| `charades_sta`<br>`test` | `data/test-00000-of-00001.parquet`<br>`Charades_v1_480/` |

The CLI and shell scripts look for datasets under `./datasets` in the current working directory. To change the shared root, set `VIDEOPUS_DATASETS_ROOT` for the CLI or `DATA_ROOT` for the scripts. A benchmark-specific variable such as `LVBENCH_ROOT` takes precedence over either shared root. The CLI checks `--benchmark_root` first and uses [datasets.yaml](../videopus/resources/datasets.yaml) for its default subdirectories.

### Run And Resume

Remove `--limit` to process the full split. To run a reproducible subset, the example below selects ten evenly spaced questions in annotation order and processes two at a time.

```bash
videopus-eval --benchmark lvbench --benchmark_root /path/to/LVBench \
  --disable_subtitles --limit 10 --sample_strategy uniform \
  --workers 2 --output_dir eval/lvbench
```

#### Select Questions

For a specific set, pass `--uids` or `--keys` with a comma-separated list, or provide `--sample_file` with a CSV containing `uid` and optionally `key`. Retain the CSV when reporting a subset result. A uniform sample and a stratified sample can contain different questions even at the same size.

#### Resume An Interrupted Run

Repeat the original command with `--resume`. Set `--output_dir` to the exact run directory printed after `Results:` to select it explicitly. A parent directory selects its latest matching run. Videopus checks the dataset, ordered selection, subtitle policy, inference configuration, and code before reusing completed samples. Start a new run when changing the selection, including when removing `--limit`.

### Interpret The Outputs

Open the directory printed after `Results:`. The evaluator updates the CSV and summary as samples finish.

| Path | What To Check |
| --- | --- |
| `summary.json` | `accuracy` is `correct / scored`. Each labeled sample counts once after retries. Final errors count as incorrect and remain in `errors`. Pending and unlabeled samples are excluded. |
| `results.csv` | Join predictions to annotations by question ID to calculate scores by task or duration. |
| `videopus/` | Each sample has a prediction and trajectory. Use `--no_html` to skip canvas generation. |
| `eval_setup/` | Inspect the arguments, run signature, redacted configuration, tool schemas, and source snapshot when comparing runs. |

### Evaluation Protocols

The paper's main experiments use `gpt-5-2025-08-07` for both roles through Azure Responses, eight concurrent Executors, and the default [sampling budgets](#sampling-budgets). The `legacy` prompt mode uses the original vocabulary. The examples above use the public OpenAI endpoint.

| Benchmark | Evaluation Details |
| --- | --- |
| LVBench | Use the full split without subtitles. |
| LongVideoBench | Use validation with native subtitles when available. Videopus adjusts their timestamps to the clip. |
| EgoSchema | Use the labeled subset without subtitles. |
| Video-Holmes | Report overall multiple-choice accuracy on the test split without subtitles. |
| MLVU | The CLI defaults to test `mcq`. The vLLM suite uses `dev_mcq`. For M-Avg, report the split and average the per-task accuracies equally, without subtitles. |
| Video-MME | The CLI covers all durations. The paper averages the three duration accuracies without subtitles. The vLLM suite uses **Long only**. Use `--enable_subtitles` for a separate run with SRT files. |
| Charades-STA | This additional adapter scores `[start, end]` intervals in seconds. It reports mean temporal IoU and recall at IoU thresholds of 0.3, 0.5, and 0.7. |

### Evaluate Local Models

Use the [same vLLM profile](#connect-your-own-model) for inference and evaluation. For example, test one LVBench question with your own model.

```bash
videopus-eval --config_path my-vllm.yaml \
  --benchmark lvbench --benchmark_root /path/to/LVBench \
  --disable_subtitles --limit 1
```

For the [Qwen and Gemma examples](#example-deployments), the repository also provides evaluation scripts with their own [dataset paths](../scripts/config/dataset_paths.sh). Set `DATA_ROOT` or override individual folders with variables such as `LVBENCH_ROOT` and `MLVU_ROOT`.

```bash
./scripts/eval_video_suite_qwen3_6_27b.sh --list-sets

LVBENCH_ROOT=/path/to/LVBench MLVU_ROOT=/path/to/MLVU_Dev/MLVU \
  ./scripts/eval_video_suite_qwen3_6_27b.sh --sets lvbench,mlvu -- --limit 10

LVBENCH_ROOT=/path/to/LVBench \
  ./scripts/eval_lvbench_gemma4_31b.sh --limit 10
```

With no selection, the suite evaluates six benchmarks. Use `videomme-subtitles` for Video-MME Long with subtitles, or `--all` for both Video-MME settings alongside the other five benchmarks. Pass common evaluator flags after `--`. The wrappers accept `API_BASE_URL`, `MODEL_NAME`, `API_MODE`, and `WORKERS`. Use `OUTPUT_ROOT` for suite results or `OUTPUT_DIR` for an LVBench-only run.

### Control Resource Use

- **Model requests.** `--workers` controls simultaneous questions (one by default on the CLI, eight in the wrappers). Each question can launch multiple Executors. Lower either `--workers` or `--inspect_video_max_workers` if the endpoint is saturated.
- **Video preparation.** Evaluation can overlap decoding and overview creation with model requests. `--prefetch_workers` and `--prefetch_buffer_size` both default to 8. Buffered samples keep readers and encoded images in memory. Use `--prefetch_workers 0` to disable prefetching. Compare total elapsed evaluation time when assessing throughput.
- **Retries.** `--api_max_retries 3` allows up to three retries after a failed request. Whole-sample retries have separate budgets. `--gateway_error_requeue_attempts` and `--refusal_requeue_attempts` each default to 3. Refusals and missing answer tags share the latter budget. Set a budget to 0 to disable those retries.

[↑ Back To Contents](#contents)

## Troubleshooting

### Setup And Requests

| Symptom | What To Check |
| --- | --- |
| TorchCodec cannot decode a video | Run the [one-frame check](#verify-video-decoding). Confirm FFmpeg shared libraries are available in the active environment. |
| The first request goes to an unexpected host | Check `--api_client_type`, `--api_base_url`, and any per-agent URLs in your [profile](#choose-a-profile). In the Web Workspace, check the Base URL on the Connection tab. |
| The endpoint rejects a request | Check the [API protocol](#responses-and-chat-completions), served model or deployment name, image inputs, and function calling. Disable unsupported reasoning or caching fields. |

### Runs And Evaluation

| Symptom | What To Check |
| --- | --- |
| A follow-up cannot find a response ID | Verify that the server still holds the conversation. Choose **Fresh Context** for a new question, or use [full-history replay](#responses-and-chat-completions) on a new run. |
| The canvas has no inspections | The model may have answered from the overview. Use `--main_agent_initial_tool_required true` or **Force** in the [Web Workspace](#submit-a-question) to require a first inspection. |
| A limited evaluation reports missing videos | The evaluator validates the full split before sampling. For partial downloads, pass `--skip_video_validation` only if all selected videos are present. |

[Back To Contents](#contents) · [Project Overview](../README.md) · [Configuration Defaults](../videopus/resources/general.yaml) · [Prompt Templates](../videopus/resources/prompts.yaml) · [Web Workspace Reference](../frontend/README.md)
