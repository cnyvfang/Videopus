# Videopus Web Workspace

Ask questions about a local video, inspect the frames behind each answer, and revisit the full conversation on an interactive canvas. Videopus decodes the video locally and sends your question and sampled images to the configured model service.

[Quick start](#quick-start) · [Questions and evidence](#questions-and-evidence) · [API settings](#api-settings) · [History and files](#history-and-files) · [Development](#development)

## Quick start

Install [Videopus](../README.md#-installation), [FFmpeg](../docs/guide.md#install-ffmpeg), and [Node.js 22.18+ with npm](https://nodejs.org/en/download). Activate your Python environment and run these commands from the repository root.

```bash
npm --prefix frontend ci
npm --prefix frontend run build
python -m videopus.web.server
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). The server listens on loopback only. For later sessions, run just the Python command.

1. Open **API Settings** in the sidebar. Under **Connection**, choose a provider and enter the Base URL and API key. For OpenAI, use `https://api.openai.com/v1`. If no key is saved or entered, the server uses `OPENAI_API_KEY` when set.
2. Under **Agents**, enter the model or deployment ID in **Shared Model**. Choose a model that supports images and tool calls. Click **Save Settings**.
3. Select **New Task** and check the configuration next to **Add Video**. Attach a video or drop it into the message box. Click the filename to preview it.
4. Enter a question and press Enter or click **Start Analysis**. Use Shift+Enter for a new line.

The workspace accepts MP4, MOV, WebM, MKV, AVI, and M4V files up to 2 GB. See the [illustrated walkthrough](../docs/guide.md#web-workspace) for a complete example.

[![New Task with a question about the first throw-in, a saved configuration, and Auto selected.](../docs/figures/workspace-task.png)](../docs/figures/workspace-task.png)

## Questions and evidence

### Choose a tool mode

The **Tools** setting applies to one question. Each new question defaults to Auto.

| Mode | When to use it | What happens |
| --- | --- | --- |
| Auto | Most questions | The Orchestrator decides whether to inspect specific intervals. |
| Disabled | Whole-video summaries or questions about existing evidence | The model answers from the overview or conversation without further inspections. |
| Force | Precise details, such as a jersey number | The first step must use the inspection tool. The model decides whether to inspect again. |

### Review the evidence

Expand **Initial Input** to see the question and sampled frames. Each Executor's result appears as it finishes. Open **Details** to check its time range, instructions, images, and findings. **Returned Key Visuals** shows the images the Executor sent back to the Orchestrator.

Expand **Reasoning** to read any reasoning the model returned. After the answer appears, select **Open Trajectory Canvas** to [compare evidence across rounds](../docs/guide.md#trajectory-canvas).

### Ask a follow-up

Once you submit the first question, the task keeps its video and configuration. Editing or deleting a saved configuration affects only new tasks.

| Action | What carries over |
| --- | --- |
| Continue Context | The default after an answer. Reuses the conversation and global frames. All turns share one History entry and canvas. |
| Fresh Context | Keeps the video, configuration, and session ID. Samples the video again and starts a separate conversation without earlier messages. |
| New Task | Starts a new session. Choose a different video, model, endpoint, or configuration here. |

Chat Completions reuses the saved message history. Responses normally resumes from `previous_response_id`. With response ID reuse disabled, vLLM replays the saved history. If an ID expires or a saved run lacks resumable state, choose **Fresh Context** to ask independently.

### Stop or retry an analysis

Keep the page open until the upload finishes and the server accepts the task. You can then refresh or switch conversations while it runs. The server accepts up to two simultaneous analyses, one per conversation.

**Stop Analysis** affects only the selected task. During upload, only **Cancel Upload** is available.

| Stop option | Result |
| --- | --- |
| Stop Completely | Ends the run without an answer. Evidence already received stays visible. |
| Answer Using Previous Evidence | Discards the unfinished round and answers from completed rounds, or from the initial overview if no round has finished. Available once the overview is ready. |
| Answer After This Aggregate | Finishes the current round, combines its evidence, and answers without starting another inspection. |

Use **Retry** on the latest question after a failure, a stop, or a completed answer. It reuses the original question, configuration, context mode, and tool mode. A successful retry replaces the latest answer in History and on the canvas. Until then, the previous answer remains available.

## API settings

Use **Add Configuration** (+) to keep separate setups for different models or services. Give each a unique name. **Save Settings** saves all configurations and activates the selected one. Closing the dialog discards unsaved changes.

### Connection

Selecting a provider sets the initial API protocol. You can change it under **API Protocol**.

| Provider | Default protocol | Connection details |
| --- | --- | --- |
| OpenAI Compatible | Responses | Enter the service's API root, including any version path such as `/v1`. |
| [Azure OpenAI](../docs/guide.md#azure-deployments) | Responses | Use the Azure endpoint and set Shared Model to the deployment name. Azure API Version applies only to Chat Completions. |
| [vLLM](../docs/guide.md#local-models-with-vllm) | Chat Completions | Enter the server URL and served model ID, or use Load A Model Preset. A key is optional for servers without authentication. |

Use **Extra Headers** for shared JSON headers. A header value can include `{session_id}` to identify the session across both agents, follow-ups, and retries.

For vLLM Responses with response ID reuse, set `VLLM_ENABLE_RESPONSES_API_STORE=1` before starting vLLM. Continued requests need the same server process. The vLLM-only **Constrain Final Answer Format** option is on by default. It requires a nonempty, single-line answer in `<answer>...</answer>` tags during finalization.

### Agents

Both roles inherit the shared model, reasoning effort, and output limit. Expand **Orchestrator** or **Executor** to override individual values, including the endpoint and key. The provider and protocol stay shared. **Use Shared Settings** clears that agent's overrides.

- **Prompt Mode** defaults to Legacy (`Main Agent`, `sub-agent`, `skim`, `focus`). Latest uses `Orchestrator`, `Executor`, `coverage`, and `detail`. See [prompt modes](../docs/guide.md#prompt-modes).
- **Return Reasoning** is off by default. Enable it with OpenAI Compatible or Azure Responses to request detailed summaries from both agents. vLLM reasoning appears automatically when returned.
- **Extra Request Parameters** applies to Chat Completions and vLLM Responses. Leave an agent's field blank to inherit shared parameters, enter a JSON object to replace them, or use `{}` to clear them. Nonzero `min_p` requires Chat Completions.

### Execution

Under **Execution Budget**, adjust reasoning rounds, tool calls, intervals per call, timeouts, and retries. Reduce **Parallel Executors** if your service limits concurrent requests. The default [video decoder](../docs/guide.md#video-decoding) is TorchCodec.

Under **Video Sampling**, set the image count for the full video or each inspection interval. The workspace calculates the frame budget from the grid layout.

| Sampling mode | Default images | Layout per image | Frame budget | Visual detail |
| --- | ---: | --- | ---: | --- |
| Global Sampling | 64 | 3 × 2 grid | 384 | `low` |
| Coverage | 16 | 2 × 2 grid | 64 | `high` |
| Detail | 16 | Single frame | 16 | `high` |

Short videos and sampling-rate limits can yield fewer images. The long and short edge limits (64–8192 px) apply to the whole grid or a single Detail frame. The workspace estimates cell sizes for 16:9 video. Videopus preserves the aspect ratio and never enlarges source frames.

For OpenAI Compatible and Azure, enter a **Visual Detail** value your model supports or leave it blank for the service default. vLLM Responses uses `auto`, and vLLM Chat Completions omits the field.

## History and files

Open **History** to search questions and answers. Choose **View Run** to reopen a conversation or **Open Trajectory Canvas** to explore a completed run. You can also reopen a run from its `?run=<id>` URL after restarting the server.

### Saved results

The server stores uploads in `output/web/uploads/` and each run in `output/web/runs/<id>/`. Set `--data-dir /path/to/folder` when starting the server to change the storage root.

| Files in a run | Contents |
| --- | --- |
| `trajectory.html`, `video.<extension>` | Interactive canvas and its video for playback. |
| `trajectory.json`, `result.json` | Native trajectory and the workspace result with image previews. |
| `events.ndjson`, `artifacts/` | Execution events and visual evidence. |
| `request.json`, `source.json`, `history.json` | Question, tool mode, source video reference, and History summary. |
| `context.json`, `session-state.json` | Conversation context and the response ID or message history needed to continue. |
| `configuration.enc` | Encrypted configuration for follow-ups and retries. |

To move a canvas, copy `trajectory.html` and its adjacent video together from the latest completed turn. Keep the filenames unchanged. Playback depends on the browser's codec support.

### Trash

**Delete** moves the entire conversation, including retries, to Trash. Stop active runs before deleting them. Use **Undo** or open **Trash** in History and select **Restore**.

> **Stopping the Python server empties Trash permanently.** Closing a browser tab leaves the server running. After an unexpected shutdown, the next successful startup clears any remaining trash.

**Delete Permanently** removes the conversation files immediately after confirmation. The server also removes the uploaded video when no other run references it.

### Saved API keys

The browser stores settings and key references in local storage. The server encrypts saved keys under `<data-dir>/.credentials/`. Keep `master.key` private and preserve it when moving the data directory. The server needs it to read saved keys and run configurations.

Leave a saved key field blank to keep it. Enter a replacement or choose **Remove Saved Key**, then save. Changing the provider or Base URL requires replacing or removing the associated key.

Extra headers and request parameters are omitted from browser storage. Each accepted run keeps an encrypted copy of its configuration, including supplied keys and overrides, until you permanently delete the conversation.

## Development

Run these commands from the repository root. For live development, keep the Python server running on port 8765 in a separate terminal.

| Command | Purpose |
| --- | --- |
| `npm --prefix frontend run dev` | Start [Vite](http://127.0.0.1:5173/) with `/api` proxied to the Python server. |
| `npm --prefix frontend test` | Run the frontend tests, including checks against [the Python defaults](../videopus/resources/general.yaml). |
| `npm --prefix frontend run build` | Type-check the frontend and rebuild `frontend/dist/` for the Python server. |

Start with [App.tsx](src/App.tsx) for task state, [components/](src/components/) for the interface, and [lib/](src/lib/) for utilities and tests. The [Python server](../videopus/web/server.py) handles uploads, analysis, and history.

The main stylesheets cover the [execution trace](src/reference-flow.css), [workspace theme](src/workbench-theme.css), and [sidebar and message box](src/chat-shell.css).
