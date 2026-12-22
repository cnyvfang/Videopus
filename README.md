<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/figures/videopus-white.png">
    <img src="videopus/resources/videopus-logo.png" alt="Videopus" width="92">
  </picture>
</p>

<h2 align="center">
  Videopus: Parallel Multimodal Evidence Seeking<br>
  for Long-Horizon Video Understanding
</h2>

<p align="center">
  <a href="https://arxiv.org/pdf/2612.33620"><img src="https://img.shields.io/badge/Paper-ICLR%202027-B31B1B" alt="Paper on arXiv"></a>
  <a href="docs/guide.md"><img src="https://img.shields.io/badge/Read-the_Guide-405FA8" alt="User guide"></a>
  <a href="docs/guide.md#web-workspace"><img src="https://img.shields.io/badge/Try-Web_Workspace-37848A" alt="Web Workspace"></a>
</p>

> We used AI to refactor and organize our experimental code for open-source release and generate the documentation. If you encounter any issues, feel free to contact us. 📧 chengyufang.thu@gmail.com

## 📌 Overview

[*Which player took the first throw-in?*](docs/guide.md#a-worked-example) In a 100-minute match, finding the right play and reading the number on a moving player's jersey require different views of the video.

Videopus is a multi-agent framework for long-video understanding. Given a question and a visual overview of the video, an Orchestrator decides where to look and what to verify.

- **Parallel Task Spawn** lets independent Executors inspect several intervals at once. The Orchestrator chooses Coverage grids to track events or Detail frames to examine fine visual cues.
- **Multimodal Evidence Aggregation** pairs each Executor's findings with selected images. The Orchestrator compares the evidence and decides whether to answer or search again.

<p align="center">
  <img src="docs/figures/workflow.png" width="100%" alt="Videopus samples the full video, plans parallel inspections, and combines reports and selected images before answering or starting another round.">
</p>

## ⚙ Installation

Use Python 3.10–3.14 and [FFmpeg](docs/guide.md#install-ffmpeg). The recommended installation includes TorchCodec for video decoding and PyArrow for Parquet benchmarks.

```bash
git clone https://github.com/cnyvfang/Videopus.git
cd Videopus
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[torchcodec,eval]"
```

The [base package](pyproject.toml) includes the OpenAI SDK and core dependencies. The `eval` extra adds PyArrow. You can replace `torchcodec` with `decord` or install both with `all-video-backends`. All three decoder options include PyAV as a fallback. For [local model serving](docs/guide.md#local-models-with-vllm), run `uv pip install "vllm==0.26.0" packaging transformers --torch-backend=auto` in a separate GPU environment.

## 🛠️ Configuration

Videopus uses GPT-5 by default. You can choose another vision-language model or [assign different models to the Orchestrator and Executors](docs/guide.md#per-agent-settings). Both roles need image input, and the Orchestrator also needs tool calling.

- [`videopus/resources/general.yaml`](videopus/resources/general.yaml) sets the default model, prompt mode, decoder, sampling budgets, and search limits.
- [`scripts/config/dataset_paths.sh`](scripts/config/dataset_paths.sh) sets dataset paths for the evaluation shell scripts.

## 🔎 Inference

### Command Line

Videopus uses the OpenAI Responses API by default. Set your API key and replace the video path. For a compatible service, set `OPENAI_BASE_URL` to its API root.

```bash
export OPENAI_API_KEY="your-api-key"

videopus --video_path /path/to/match.mp4 \
  --user_query "What jersey number does the player taking the first throw-in wear?"
```

Videopus prints the answer and the run directory. For `match.mp4`, the default is `output/videopus/match_<timestamp>/` under the current working directory. Read the answer in `prediction.json`, open `trajectory.html` to explore the evidence, or use `trajectory.json` for analysis.

Only `--video_path` and `--user_query` are required. Run `videopus -h` for the full list of options.

| Option | Purpose |
| --- | --- |
| `--agent_model_name <id>` | Switch models on the current endpoint. |
| `--config_path <file>` | Load a [YAML profile](docs/guide.md#choose-a-profile). Explicit flags take precedence. |
| `--api_mode <mode>` | Choose `responses` (default) or `chat_completions`. |
| `--prompt_mode <mode>` | Choose `legacy` (default) or `latest`. |
| `--subtitle_path <file.srt>` | Optional. Include subtitles from a UTF-8 SRT file. |
| `--main_agent_max_steps <n>` | Limit search rounds (default 8). |
| `--inspect_video_max_workers <n>` | Limit parallel inspections (default 8). |
| `--output_dir <dir>` | Set the parent directory for new runs. |
| `--verbose` | Print step-by-step logs. |

To use a compatible open-source model, [connect Videopus to your vLLM server](docs/guide.md#local-models-with-vllm) using its API base URL and model ID. We provide example launch scripts and profiles for Qwen3.6-27B and Gemma 4 31B.

### Web Workspace

Videopus provides an intuitive web interface for asking questions about videos, exploring visual evidence, and following the reasoning process in real time.

<p align="center">
  <a href="docs/figures/workspace-task.png">
    <img src="docs/figures/workspace-task.png" width="100%" alt="Videopus Web Workspace home page with a new video question, model selector, and tool controls.">
  </a>
</p>

Install [Node.js 22.18+ with npm](https://nodejs.org/en/download), then build the [Web Workspace](docs/guide.md#web-workspace) from the repository root.


```bash
npm --prefix frontend ci
npm --prefix frontend run build
python -m videopus.web.server
```


Open [the workspace](http://127.0.0.1:8765/) and select API Settings. Enter the endpoint under Connection and the shared model ID under Agents. Save the settings, upload a video, and ask a question. The workspace saves uploads and runs under `output/web/`. Reopen conversations from History.



## 🧪 Evaluation

Download [LVBench](https://huggingface.co/datasets/lmms-eval/LVBench/tree/main) and extract the videos into the [expected folders](docs/guide.md#dataset-layouts). Set `--benchmark_root` to your LVBench directory. Start with one question, then remove `--limit 1` to evaluate the full set.

```bash
videopus-eval --benchmark lvbench --benchmark_root /path/to/LVBench \
  --disable_subtitles --limit 1
```

The evaluator prints the run directory. By default, it saves per-question predictions in `results.csv` and aggregate metrics in `summary.json` under `eval/<benchmark>/videopus_<benchmark>_<timestamp>/`. Use `--output_dir` to change the parent directory. Run `videopus-eval -h` for all options or see the [evaluation guide](docs/guide.md#benchmark-evaluation) for dataset layouts, sampling, and resuming runs.

## 🧩 Agent Skill

The [Videopus skill](skills/videopus/SKILL.md) lets your agent search local videos and answer with timestamps. It uses the harness's shell to decode frames and its vision model to inspect them. No separate API key is required.

If your agent has shell access, you can ask it to install the skill for you.

> Install the `videopus` skill from https://github.com/cnyvfang/Videopus for all my projects in this harness. Check that Git and `uv` are available and verify that the harness can find the skill.

To install manually, make sure you have [Node.js 22.20+](https://github.com/vercel-labs/skills#quick-start), Git and [uv](https://docs.astral.sh/uv/getting-started/installation/), then run the command for your harness. On first use, `uv` sets up Videopus in an isolated environment, so you can skip the Python installation above.

| Harness | Install for all your projects |
| --- | --- |
| Codex | `npx skills add cnyvfang/Videopus --skill videopus -g -a codex` |
| Claude Code | `npx skills add cnyvfang/Videopus --skill videopus -g -a claude-code` |
| OpenCode | `npx skills add cnyvfang/Videopus --skill videopus -g -a opencode` |
| OpenClaw | `npx skills add cnyvfang/Videopus --skill videopus -g -a openclaw` |

For [other harnesses](https://github.com/vercel-labs/skills/blob/main/docs/agents.md), change the ID after `-a` (e.g. `gemini-cli` or `cursor`). Omit `-g` for a project-only install. From a local checkout, run `npx skills add ./skills/videopus -g -a codex` at the repository root.

Start a new session and try this prompt, or invoke `$videopus` in Codex or `/videopus` in Claude Code.

> Use Videopus to find the first throw-in in `/path/to/match.mp4`. What number is on the player's jersey, and when is it visible?

For an interactive trajectory, request a [full Videopus run](#command-line) with the skill's `ask` command. This sends sampled frames, the question and any supplied subtitles to your configured model endpoint.

## 📎 Citation

If you use Videopus in your research, please cite our paper.

```bibtex

@misc{fang2026videopusparallelmultimodalevidence,
      title={Videopus: Parallel Multimodal Evidence Seeking for Long-Horizon Video Understanding},
      author={Chengyu Fang and Chunguang Qie and Zhihan Yin and Dongdong Yang and Chunming He and Xing Zhou and Xiu Li and Hengshuang Zhao},
      year={2026},
      eprint={2612.33620},
      archivePrefix={arXiv},
      primaryClass={cs.CV},
      url={https://arxiv.org/abs/2612.33620},
}

```

## 📄 License and Acknowledgements

Videopus is released under the [MIT License](LICENSE). We thank the authors of [VideoSeek](https://github.com/jylins/videoseek) for sharing their code, which we adapted for our tool registry, agent data structures, and utilities.
