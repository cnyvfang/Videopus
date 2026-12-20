# Videopus Web Workspace

An English, local video-question answering interface for the existing Videopus
runtime. The flow uses the supplied reference site's original `comparison.css`,
its disclosure structure, image decks, evidence galleries, and per-round decisions.

## Run

Follow the [Python installation instructions](../README.md#-installation) and the
[FFmpeg setup guide](../docs/guide.md#install-ffmpeg). With Node.js 22.18+ and npm
installed, run these commands from the repository root.

```bash
npm --prefix frontend ci
npm --prefix frontend run build
python -m videopus.web.server
```

Open **http://127.0.0.1:8765/**. The server binds only to loopback.
The reference website on port 4173 is independent and remains untouched.

In **API Settings**, add named configurations using **+**. Each configuration
keeps its own connection, shared model, agent overrides, and execution settings.
Select a configuration to rename or edit it. The remove button marks it for
removal; **Undo** restores it before saving. Closing the dialog discards unsaved
changes. **Save Settings** saves all configurations and activates the selected one.

In **Connection**, set the shared provider, protocol, Base URL, and API key
(or use the server's `OPENAI_API_KEY`). vLLM can run without a key.
Switching Provider selects **Chat Completions** for vLLM and **Responses** for
OpenAI Compatible or Azure OpenAI. You can then change **API Protocol** manually.
New configurations default to **Responses** and the **TorchCodec** video decoder.
The runtime uses the standard flat Responses tool format for OpenAI, Azure OpenAI,
and vLLM, with `strict` at the tool's top level.
vLLM presets default to **Chat Completions**. With **Responses**, the client
requests server-side response storage by default. The bundled startup scripts
inherit the server environment. Set `VLLM_ENABLE_RESPONSES_API_STORE=1` before
starting vLLM to use storage. In that mode, Continue Context needs the same
server process and does not survive its restart.
Shared/per-agent JSON request parameters apply to both vLLM protocols; nonzero
`min_p` requires Chat Completions. vLLM reasoning returned
in `reasoning.content` appears in live results, saved trajectories and exported
canvases without requesting an OpenAI reasoning summary.
Trajectory records and live events use `reasoning_content` for returned reasoning
from every provider. The workspace and exported canvas label it **Reasoning** and
continue to read historical `reasoning_summary` records.

Under **Agents → Shared Model Settings**, **Prompt Mode** sets the vocabulary for
both agents. **Legacy** (default) uses Main Agent, sub-agent, `skim`, and `focus`.
**Latest** uses Orchestrator, Executor, `coverage`, and `detail`. Each configuration
saves its own mode. Start a new task to use a changed configuration.

In **Agents → Shared Model Settings**, **Return Reasoning** requests
reasoning summaries from both agents. It defaults to off and is saved separately
for each configuration. The switch is hidden for vLLM and disabled for Chat
Completions; choose **Responses** to use it. Enabling sets `reasoning.summary`
to `detailed`; disabling omits the summary parameter and leaves Reasoning Effort
unchanged. Summary availability depends on the selected model and provider.
In **Agents → Shared Model**, enter the model or deployment ID.
Set shared generation parameters once for both
agents. Optional Orchestrator and Executor cards show the effective model and
whether settings are shared or customized. Expand a card to override individual
fields; empty fields inherit shared values. **Use Shared Settings** clears that
agent's overrides. **Reset** edits the draft; changes apply only on **Save Settings**.
Repository presets, independent main/sub-agent connections,
reasoning effort, output limits, timeout, retries, parallelism, frame budgets,
decoder selection, and JSON request overrides are supported.

In **Connection**, **Constrain Final Answer Format** appears only for the vLLM
provider and defaults to on for every model and served alias. The preference is
saved per configuration, persists after refresh, and can be turned off. Other
providers ignore it. With either Chat Completions or Responses, finalization requests send vLLM
`<answer>[^<>\r\n]+</answer>` as a structured-output regex, without a character limit.
Ordinary tool-loop and Executor requests do not automatically include this regex.
An answer without a complete `<answer>...</answer>` tag triggers finalization;
an already tagged answer is accepted directly.
Saved changes apply to new tasks; existing conversations keep their configuration snapshot.

The composer's configuration button opens a single list of saved configurations.
Selecting one activates its complete setup without changing its models or other
parameters. Model names are shown as a read-only summary; edit them in **Agents**.
**Manage Configurations** opens API Settings.
Each configuration's settings and current selection persist across refreshes.
Choose a configuration before sending the first message in **New Task**. The
conversation then locks that complete setup, including models, connection, and
execution settings. Follow-ups, **Fresh Context**, and **Retry** keep it; switching
tasks or refreshing restores the conversation's configuration name and lock.
Editing or deleting the reusable profile only affects future new tasks. Existing
conversations retain an encrypted snapshot on the server. Older conversations
without a snapshot capture the currently selected configuration when reopened
and save it with their next accepted message or retry.
API keys (shared, Orchestrator, and Executor) are encrypted by the local server
when you click **Save Settings**. The browser stores only opaque references;
saved keys are never sent back to the page. A saved key's empty password field
means **keep the saved key**. Enter a replacement or use **Remove Saved Key**,
then save. Removing a configuration, resetting it, or using **Use Shared Settings**
also removes its affected saved keys when you save; closing without saving keeps them.
Changing a saved key's provider or Base URL requires re-entering or removing that
key. Headers and extra request bodies are not stored in browser profiles; accepted
conversations retain them only inside their encrypted configuration snapshot.
Videopus sends no custom headers by default. If your service requires a session
identifier, include `{session_id}` in a value under **Extra Headers**. Both
agents share that ID across follow-ups, retries, and **Fresh Context**.
**New Task** starts a new session.

In **Execution → Video Sampling**, set image budgets instead of frame counts.
Global Sampling uses 3 × 2 grids (6 frames per image), Coverage uses 2 × 2 grids
(4 frames per image) per inspection interval, and Detail uses one frame per image.
The default image counts are 64, 16, and 16 respectively. Editing an image count
automatically updates the displayed frame budget and the canonical frame setting
sent to the API. Short videos and sampling-rate limits can produce fewer images.
Existing frame settings are preserved until that sampling field is edited.
Each mode also has **Max Long Edge (px)** and **Max Short Edge (px)** controls
(64–8192 pixels). These limit the complete grid image, or the individual frame
for Detail, and preserve the source aspect ratio without upscaling. The smaller
text updates the estimated cell resolution for a 16:9 video as you edit. Actual
dimensions depend on the source aspect ratio, source resolution, and whether a
short video needs a reduced grid. Resolution limits are saved per configuration
and sent to the runtime with the image budgets.
**Visual Detail** is a free-text field for OpenAI-compatible and Azure
connections, regardless of model name or deployment alias. Enter a value supported
by the endpoint (for example `low`, `high`, `original`, or `auto`), or leave it
empty to omit the parameter and use the service default. Defaults
match `videopus/resources/general.yaml`: Low for Global Sampling, High for
Coverage and Detail. Each mode retains its own choice in the configuration.
Global Sampling sends the selection to the Orchestrator; Coverage and Detail
also send it to the Executor, with selected evidence returning to the Orchestrator.
The runtime passes the selected image `detail` through to compatible endpoints;
supported levels depend on the model and service, especially Original. With vLLM,
the fields are disabled: Responses displays and sends `auto`, while Chat
Completions displays an empty value and omits image `detail`. Switching back to a
compatible provider restores the editable values. Image counts and edge limits
remain configurable for all providers.
Image preprocessing behavior depends on the model; see the
[OpenAI vision guide](https://developers.openai.com/api/docs/guides/images-vision).

In **New Task**, attach a video (up to 2 GB) with **Add video**, enter a question, then use the upward
arrow (**Start Analysis**) or press Enter. Shift+Enter adds a new line. Drop a
video onto the composer to attach it; click an attachment to preview it.
The server performs real video decoding and calls the configured model services.
Every question uses the same **Tools: Auto / Disabled / Force** selector, in both
**Fresh Context** and **Continue Context**. Auto is the default and lets the model
decide whether to inspect more video. Disabled is recommended for whole-video
summaries using sampled frames or existing context without additional inspections.
Force requires a tool call on the first step of the question, then lets the model decide how to proceed; use it
for precise details or verification. Hover or focus each option for usage advice;
the selected advice also appears in the empty input. Switching modes retains the
typed draft. A nonempty question is required in every mode.
The selector is disabled while the displayed task is starting or running.
Tool mode is saved with each request, and retries use the original selection.
After an answer completes or a completed conversation is reopened, the next
question defaults to Auto. Tool mode is controlled only in the message input;
API Settings has no first-step tool switch.
Completed tasks retain their video in the composer, including tasks reopened from
History or a run URL. Ask another question without uploading the video again.
Before submission, video attachments can be replaced or removed. Once a task
starts, the conversation keeps that video, displayed by filename and available
for preview. The attachment picker and removal button are hidden, and dropping
another video cannot replace it, including in Fresh Context. Use **New Task** to
start with a different video.
**Continue Context** is the default for follow-up questions after an answer
completes or a completed conversation is reopened. It resumes the actual API
conversation: Responses uses the last
`previous_response_id` (plus vLLM reasoning/tool-call items missing from its stored
response conversion); vLLM configurations explicitly disabling response-ID
chaining instead resume their saved complete Responses history. Chat Completions appends the new user prompt to the saved
complete message history. Existing global frames are reused across the conversation.
New tasks and Fresh Context always sample global frames. Continued questions
reuse the existing API context without sampling those frames again.
Disabled controls tools through request settings and an execution guard, without
appending forced-answer user instructions. Continued questions send the user's
question without additional tool-policy text. Shared system instructions and
prompt templates are unchanged by these controls.
An expired response ID or unavailable provider persistence produces an error;
the workspace never silently falls back to a fresh request. Changing provider,
protocol, endpoint, or model requires **Fresh Context**. Older imported records
without API session state support **Fresh Context** only.
New tasks start with **Fresh Context** because they have
no prior conversation to continue. After the answer completes, the next question
defaults to **Continue Context**. Choose **Fresh Context** explicitly to ask
independently; retrying a question preserves that question's original mode.
**Continue Context** appends to the same conversation, with
one History entry and one shared Canvas containing every question and its execution trace.
**Fresh Context** starts a new conversation using the same video and API session ID,
without inherited messages or a `previous_response_id`.
Starting fresh breaks the inherited context chain. History deletion, restoration,
and permanent deletion apply to all turns of the selected conversation. Each run
retains its own video and context snapshot for portable canvas exports.
The workspace starts with a welcome heading and an empty question.
The welcome heading collapses when a conversation opens, with reduced motion
support. The results area appears only after
starting an analysis or opening a saved run from History, beginning with Initial
Input. The composer is centered in a new task and stays below the independently
scrollable execution area once a run starts. There is no top bar.

## Live execution and saved results

Server-sent events deliver Global Sampling, scheduled ranges, input images, individual
Executor results, aggregated evidence, and final answer as they become available.
Each Executor's result is published independently; the UI does not wait for the
whole batch or the whole run. Model output itself is returned per API response,
not streamed token by token. Details stay collapsed initially, as in the reference.
**Returned Key Visuals** appear when that inspection batch finishes preparing
the images handed to the Orchestrator, while it is still aggregating evidence.
Live events and the final result use the same saved image bytes; displaying them
does not wait for the final answer or canvas export.
Each round has a collapsed **Orchestrator → Reasoning Summary** above its
Executors. **Final Reasoning Summary** appears above the answer, including direct
answers without inspections. Expand either to read the API-returned content;
missing summaries show an explicit notice. Live runs and saved history use the
same per-round and final-answer summaries.

**Stop Analysis** opens three choices: **Stop completely** terminates the isolated
run process immediately without an answer; **Answer using previous evidence** stops
the current round and answers from the last fully completed inspection round,
excluding all partial results from the interrupted round; **Answer after this Aggregate** lets the current inspection
batch finish, aggregates its evidence, and requests a final answer without further
inspections. An in-flight Aggregate may finish normally; any new tool calls it proposes
are skipped with explicit tool outputs before finalization. The same API session and
response chain are retained. The requested state survives refresh and switching tasks,
and **Stop completely** remains available while waiting. Answering from previous
evidence becomes available after the initial video context is ready; if no inspection
round has completed, it uses that initial context. Uploads can only be cancelled.
Stopping completely leaves received evidence visible. The run URL contains `?run=<id>`; refreshing replays its events. Completed
run URLs and canvas files can also be opened after restarting the server.

Error messages stay visible until manually dismissed, a new message is sent,
or the task is retried. Editing the input, changing modes, progress updates,
and completion do not clear them. Switching tasks or opening **New Task** clears
the previous workspace's error so it does not appear in another conversation.

**New Task** and sidebar conversations remain available during uploads and analysis.
Switching tasks leaves the previous task running in the background; select it in
the sidebar to restore its progress or results. Uploading and starting tasks stay
in the sidebar until the server records them, and failed starts can be reopened
and retried. These pending uploads require the current browser page to stay open;
accepted analyses continue on the local server even after a page refresh.
**Stop Analysis** affects only the selected task. The server permits two analyses
at once; starting a third reports the existing capacity limit.

**Retry** appears after a failed or stopped run and below a completed answer.
It reuses that question, video, original context boundary, and the conversation's
fixed API configuration; an unsent composer draft stays untouched. Continue
retries resume the prior successful API state without repeating global sampling.
A successful regeneration replaces the latest turn in the same History entry and
Canvas. Until it succeeds, the previous successful answer remains available in
History. Retrying an older turn after the conversation advances is rejected.
Failed and stopped runs can also be retried from their run URL after a refresh
or server restart. Old attempt files remain part of the conversation's deletion
and permanent cleanup.

Runs are saved from startup in `output/web/runs/<id>/`; result and canvas files are added on completion:

- `trajectory.json`: native Videopus trajectory.
- `trajectory.html`: the existing interactive pan/zoom trajectory canvas.
- `result.json`: trajectory plus portable display images for the workspace.
- `video.<extension>`: a hard link to the uploaded video, or a copy when linking
  is unavailable, for playback from the canvas.
- `events.ndjson` and `artifacts/`: execution events and saved visual evidence.
- `history.json`: a compact summary added when the run completes.
- `source.json`: the managed upload basename used to clean up unshared uploads.
- `request.json`: the original question, start time, and configuration label for history and retry; contains no API settings or keys.
- `configuration.enc`: the complete encrypted configuration snapshot, including
  credentials, headers, and request overrides. It is never served to the browser
  and is deleted with the conversation.
- `context.json`: the selected context mode and inherited questions, answers,
  and inspection observations; also embedded in the native trajectory/canvas.
- `session-state.json`: the last Responses ID and any vLLM supplemental output items, or the
  full message history for stateless vLLM Responses or Chat Completions,
  including the original visual inputs. API keys are never stored here.

The collapsible left sidebar includes **New Task**, text-only **History**, saved
analyses, and **API Settings**. Select a saved question to restore the original
flow in the current page; the adjacent canvas button opens its saved canvas.
The **History** dialog lists conversations as soon as an analysis starts, newest first, and supports
searching questions or answer snippets. Choose **Open Trajectory Canvas** or
**View Run** in this dialog to reopen an entry in a new tab.
History reads local saved files, so older runs and runs from previous server
sessions remain available. **Refresh** reloads the list, including newly completed
analyses. Running entries show their status and can be reopened to resume live updates.
Failed, stopped, and interrupted runs remain in History after a refresh or server
restart. Completion updates the same entry and makes its trajectory canvas available.
Follow-up questions and retries keep one entry per conversation.

Use the trash button beside a sidebar entry, or **Delete** in the History dialog,
to remove a finished, failed, or stopped analysis. All of its turn folders (including the shared canvas
and evidence) moves to `output/web/trash/<id>/`; the original upload is retained.
**Undo** restores the last deletion. **History → Trash → Restore** also works after
refreshing the page while the server remains running and restores the original
run/canvas URLs. Deleting the currently displayed run clears that view. Active
runs cannot be deleted.

**History → Trash → Delete permanently** asks for confirmation, then removes all
local conversation directories: trajectory JSON, canvas HTML, images, event logs,
metadata, and the run's video copy. Its managed source upload is removed too when
no other saved, trashed, or active run references it. This cannot be undone.

Stopping the server automatically empties Trash using the same file cleanup.
Normal shutdown, Ctrl+C, SIGTERM, and SIGHUP are handled. A forced kill or power
loss cannot execute cleanup; the next successful server startup clears any trash
left behind. A failed launch on an occupied port does not clear Trash. Closing a
browser tab alone does not stop the Python server or empty Trash.

**Open Trajectory Canvas** opens the saved canvas in a new tab. Video playback
depends on browser codec support (for example, H.264 MP4); other formats can still
be decoded for analysis by the configured local decoder. Historical records
without embedded or saved images display an explicit missing-image label.

Uploads live under `output/web/uploads/`; uploads unrelated to permanently deleted
analyses remain there. Use `--data-dir /path/to/folder` to choose another location.
Ordinary settings and credential references are saved in localStorage. API keys
are stored under `<data-dir>/.credentials/` using authenticated encryption
([cryptography Fernet](https://cryptography.io/en/latest/fernet/)). Ciphertext files
and the randomly generated `master.key` have mode `0600`; the directory has mode
`0700`. Keep this directory across server restarts, and protect the master key:
someone who can read both it and the ciphertext can decrypt the API keys. This
protects against plaintext credential storage, not compromise of your OS account.
There is no key-retrieval endpoint. New tasks resolve profile key references;
follow-ups and retries use the conversation's encrypted `configuration.enc`
snapshot, protected by the same master key. Keys reach the worker via stdin and
are never written in plaintext configuration files or command-line arguments.
Deleting a reusable profile retires its key references; an existing conversation's
encrypted copy remains until that conversation is permanently deleted.
A failed credential save leaves
the dialog open; failed retirement of old keys is retried on the next save.

## Development

Run the Python server, then `npm run dev` in this directory. Vite uses
http://127.0.0.1:5173 and proxies `/api` to port 8765. `npm run build` performs
TypeScript checks and creates the production bundle. No new Python web framework
dependency is needed.

Run the frontend tests from the repository root.

```bash
npm --prefix frontend test
```

## Source reference

`src/reference-flow.css` is copied verbatim from the supplied local
`videopus-site/dist/comparison.css`. The original logo, local font, disclosure
layout, and image controls are reused. The workspace renders actual execution
records without a reference-example mode. `src/workbench-theme.css` extends the
same design tokens to settings and live-status controls. `src/chat-shell.css`
provides the ChatGPT-style sidebar and composer without changing the existing
execution or result components.
