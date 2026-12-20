// The CLI has historical trajectory variants. Normalize only display fields;
// imported records are never interpreted as executable markup or file paths.
export type RecordData = Record<string, any>;
export type Preview = { image_url?: string; timestamps?: unknown[]; start?: string | number; end?: string | number; reference?: string; frame_grid?: string; reconstructed?: boolean; range_index?: number };
export type RangeView = {
  id: string; callId: string; index: number; start: number; end: number; mode: string;
  query: string; output: string; reasoning: string; inputs: Preview[]; evidence: Preview[];
  status: 'queued' | 'running' | 'completed'; summary?: string;
};
export type RoundView = { id: number; ranges: RangeView[]; reasoning: string; decision: string; decisionText: string; notice?: string };
export type ResultView = {
  answerNowReady?: boolean; answerNowRequested?: boolean;
  question: string; overview: Preview[]; overviewFrames?: number;
  overviewStatus: 'waiting' | 'running' | 'completed' | 'reused';
  rounds: RoundView[]; answer: string; finalReasoning: string; finishReason?: string; tokens?: number; calls?: number;
  inputTokens?: number; outputTokens?: number; cachedInputTokens?: number; cacheHitRate?: number;
  durationSeconds?: number; apiSeconds?: number; localSeconds?: number;
  previousTurns?: { question: string; answer: string }[];
};
export const emptyResult = (question = ''): ResultView => ({ question, overview: [], overviewStatus: 'waiting', rounds: [], answer: '', finalReasoning: '' });
const array = (v: unknown): any[] => Array.isArray(v) ? v : [];
const text = (v: unknown) => typeof v === 'string' ? v : v == null ? '' : JSON.stringify(v, null, 2);
const numeric = (v: unknown) => Number.isFinite(Number(v)) ? Number(v) : 0;
const metric = (v: unknown): number | undefined => typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : undefined;
function reasoningContent(record?: RecordData): string {
  // Older Chat Completions records retain reasoning only in the API message.
  const explicit = [record?.reasoning_content, record?.reasoning_summary, record?.message?.reasoning_content, record?.message?.reasoning]
    .find((value): value is string => typeof value === 'string' && !!value.trim())?.trim();
  if (explicit) return explicit;
  return array(record?.output_items || record?.output).filter(item => item?.type === 'reasoning').flatMap(item => {
    const summaries = array(item.summary).map(part => text(part?.text).trim()).filter(Boolean);
    return summaries.length ? summaries : array(item.content).filter(part => part?.type === 'reasoning_text').map(part => text(part.text).trim()).filter(Boolean);
  }).join('\n\n');
}
export const flatten = (v: unknown): unknown[] => Array.isArray(v) ? v.flat(Infinity) : v == null ? [] : [v];
export const timeLabel = (seconds: unknown) => {
  const value = Number(seconds);
  if (!Number.isFinite(value)) return 'Unknown time';
  return `${value.toFixed(2).replace(/\.?0+$/, '') || '0'} s`;
};
export const spanLabel = (range: { start: number; end: number }) => `${range.start}–${range.end} s`;
export function safeImageUrl(value: unknown): string | undefined {
  if (typeof value !== 'string') return;
  if (/^data:image\/(png|jpeg|webp|gif);base64,[a-zA-Z0-9+/=\s]+$/.test(value)) return value;
  if (/^\/example\/images\/[a-zA-Z0-9_/.-]+\.(jpg|png|webp)$/.test(value) && !value.includes('..')) return value;
  return undefined;
}
function previewKey(p: RecordData) {
  return `${p.frame_grid || ''}|${flatten(p.timestamps).map(t => numeric(t).toFixed(4)).join(',')}|${flatten(p.frame_refs).join(',')}`;
}
function previews(items: unknown, inputMap: RecordData = {}): Preview[] {
  return array(items).filter(p => p && typeof p === 'object').map(p => ({
    ...p, image_url: safeImageUrl(p.image_url || inputMap[previewKey(p)]?.image_url),
    reconstructed: Boolean(p.reconstructed || inputMap[previewKey(p)]?.reconstructed),
  }));
}
function rangesForStep(step: RecordData, stepIndex: number, envelope: RecordData): RangeView[] {
  const action = step.action || {};
  const callId = String(action.id || `step-${stepIndex}`);
  const params = action.parameters || {};
  const responses = array(step.sub_agent?.response?.per_range);
  const requests = array(step.sub_agent?.request?.per_range);
  const requested = array(params.ranges);
  const source = responses.length ? responses : requested;
  return source.map((r, index) => {
    const req = requests[index] || requested[index] || {};
    const span = r.range || req.range || r;
    return {
      id: `${callId}-${index + 1}`, callId, index: index + 1,
      start: numeric(span.start), end: numeric(span.end),
      mode: (r.mode || req.mode) === 'skim' ? 'Coverage' : 'Detail',
      query: text(r.query || req.query), output: text(r.output_text || r.parsed_output),
      reasoning: reasoningContent(r),
      status: responses[index] ? 'completed' : 'queued',
      inputs: previews(r.image_previews || req.image_previews, envelope.input_previews),
      evidence: previews(array(envelope.evidence_previews?.[callId]).filter(p => p.range_index === index + 1)),
    };
  });
}

export function normalizeTrajectory(envelope: RecordData): ResultView {
  const trajectory = envelope?.trajectory || envelope;
  if (!trajectory || !Array.isArray(trajectory.steps) || typeof trajectory.question !== 'string' || trajectory.steps.some((s: unknown) => !s || typeof s !== 'object')) {
    throw new Error('Choose a Videopus trajectory JSON containing a question and a steps array.');
  }
  const result = emptyResult(trajectory.question);
  result.answerNowRequested = trajectory.finish_mode === 'answer-now';
  if (trajectory.global_sampling_reused) result.overviewStatus = 'reused';
  if (trajectory.conversation?.mode === 'continue') {
    result.previousTurns = array(trajectory.conversation.turns).map(turn => ({ question: text(turn.question), answer: text(turn.answer) }));
  }
  const initialOverview = trajectory.final_response_record?.overview;
  if (initialOverview?.image_previews?.length) {
    result.overview = previews(initialOverview.image_previews, envelope.input_previews);
    result.overviewFrames = initialOverview.attached_frame_count;
    result.overviewStatus = 'completed';
  }
  trajectory.steps.forEach((step: RecordData, i: number) => {
    const overview = step.main_agent?.overview;
    if (overview?.image_previews?.length) {
      result.overview = previews(overview.image_previews, envelope.input_previews);
      result.overviewFrames = overview.attached_frame_count;
      result.overviewStatus = 'completed';
    }
    if (step.action?.function === 'answer') return;
    const id = numeric(step.step_id) || i + 1;
    let round = result.rounds.find(r => r.id === id);
    if (!round) {
      round = { id, ranges: [], reasoning: '', decision: '', decisionText: '' };
      result.rounds.push(round);
    }
    round.reasoning ||= reasoningContent(step.main_agent) || reasoningContent(step)
      || reasoningContent(array(trajectory.main_response_history).find(record => numeric(record?.step_id) === id));
    const ranges = rangesForStep(step, i, envelope);
    if (ranges.length) round.ranges.push(...ranges);
    else round.notice = text(step.observation?.outcome || step.observation?.text || 'No visual inspection ranges were returned for this step.');
    if (step.sub_agent?.response?.range_limit_notice) round.notice = step.sub_agent.response.range_limit_notice;
  });
  for (let i = 0; i < result.rounds.length - 1; i++) {
    const round = result.rounds[i];
    round.decision = 'Refine';
    round.decisionText = `Inspect again at ${result.rounds[i + 1].ranges.map(spanLabel).join(', ')}.`;
  }
  result.answer = text(trajectory.final_answer);
  result.finalReasoning = reasoningContent(trajectory.final_response_record);
  result.finishReason = text(trajectory.finish_reason);
  const usage = trajectory.token_usage?.total;
  const latency = trajectory.latency_metrics;
  result.inputTokens = metric(usage?.input_tokens);
  result.outputTokens = metric(usage?.output_tokens);
  result.cachedInputTokens = metric(usage?.cached_input_tokens);
  result.tokens = metric(usage?.total_tokens) ?? (result.inputTokens != null && result.outputTokens != null ? result.inputTokens + result.outputTokens : undefined);
  if (result.inputTokens != null && result.inputTokens > 0 && result.cachedInputTokens != null && result.cachedInputTokens <= result.inputTokens) {
    result.cacheHitRate = result.cachedInputTokens / result.inputTokens;
  }
  result.durationSeconds = metric(latency?.run_wall_seconds);
  result.apiSeconds = metric(latency?.api_wall_seconds);
  result.localSeconds = metric(latency?.local_wall_seconds);
  result.calls = metric(latency?.api_call_count) ?? metric(usage?.requests);
  return result;
}

export function applyRunEvent(previous: ResultView, event: RecordData): ResultView {
  const state: ResultView = { ...previous, rounds: previous.rounds.map(r => ({ ...r, ranges: r.ranges.map(item => ({ ...item })) })) };
  if (event.type === 'answer_checkpoint') state.answerNowReady = true;
  if (event.type === 'answer_now_started') {
    state.answerNowReady = false;
    state.answerNowRequested = true;
    state.rounds = state.rounds.filter(round => round.id <= event.completed_round);
    const last = state.rounds.at(-1);
    if (last) { last.decision = ''; last.decisionText = ''; }
  }
  if (event.type === 'overview_started') state.overviewStatus = 'running';
  if (event.type === 'overview_completed') {
    state.overviewStatus = 'completed';
    state.overview = previews(event.overview?.image_previews);
    state.overviewFrames = event.overview?.attached_frame_count;
  }
  if (event.type === 'action_started') {
    const id = Number(event.round) || state.rounds.length + 1;
    if (!state.rounds.some(r => r.id === id)) {
      const last = state.rounds.at(-1);
      if (last) { last.decision = 'Refine'; last.decisionText = 'Start another round based on the returned evidence.'; }
      state.rounds.push({ id, ranges: [], reasoning: '', decision: '', decisionText: '' });
    }
    const round = state.rounds.find(r => r.id === id)!;
    round.reasoning ||= reasoningContent(event);
    const ranges = rangesForStep({ action: event.action }, id, {});
    if (!round.ranges.some(r => r.callId === event.action?.id)) round.ranges.push(...ranges);
  }
  if (event.type === 'inspection_started') {
    const round = state.rounds.find(r => r.ranges.some(item => item.callId === event.call_id));
    if (round) {
      const replacement = rangesForStep({ action: { id: event.call_id, parameters: { ranges: event.ranges } } }, round.id, {});
      round.ranges = [...round.ranges.filter(r => r.callId !== event.call_id), ...replacement];
      round.notice = event.notice;
    }
  }
  for (const round of state.rounds) {
    const range = round.ranges.find(r => r.callId === event.call_id && r.index === event.index);
    if (range && event.type === 'range_started') range.status = 'running';
    if (range && event.type === 'range_inputs') range.inputs = previews(event.image_previews);
    if (range && event.type === 'range_completed') {
      range.status = 'completed'; range.output = text(event.response?.output_text);
      range.reasoning = reasoningContent(event.response);
      range.inputs = previews(event.response?.image_previews);
      range.mode = event.response?.mode === 'skim' ? 'Coverage' : 'Detail';
      if (event.response?.range) { range.start = event.response.range.start; range.end = event.response.range.end; }
    }
  }
  if (event.type === 'action_completed') {
    const round = state.rounds.find(r => r.id === Number(event.step.step_id));
    if (round) {
      const callId = event.step.action.id;
      const ranges = rangesForStep(event.step, round.id, event);
      round.reasoning ||= reasoningContent(event.step.main_agent) || reasoningContent(event.step);
      round.ranges = [...round.ranges.filter(r => r.callId !== callId), ...ranges];
      round.decision = 'Aggregate'; round.decisionText = 'Evidence is ready. The Orchestrator is deciding what to do next.';
      if (!ranges.length) round.notice = text(event.step.observation?.outcome);
    }
  }
  if (event.type === 'answer') { state.answer = text(event.answer); state.finalReasoning = reasoningContent(event); state.finishReason = text(event.finish_reason); }
  return state;
}
