import assert from 'node:assert/strict';
import test from 'node:test';
import { applyRunEvent, emptyResult, normalizeTrajectory, safeImageUrl } from './trajectory.ts';

test('answer now discards the entire current round, including partial executor results', () => {
  let state = emptyResult('Question');
  state = applyRunEvent(state, { type: 'answer_checkpoint', completed_round: 0 });
  assert.equal(state.answerNowReady, true);
  for (const round of [1, 2]) {
    state = applyRunEvent(state, { type: 'action_started', round,
      action: { id: `call-${round}`, parameters: { ranges: [{ start: 0, end: 2 }] } } });
    state = applyRunEvent(state, { type: 'range_completed', call_id: `call-${round}`, index: 1,
      response: { output_text: round === 1 ? 'Previous evidence' : 'Incomplete round evidence' } });
  }
  const previous = state;
  state = applyRunEvent(state, { type: 'answer_now_started', completed_round: 1 });
  assert.equal(state.answerNowReady, false);
  assert.equal(state.answerNowRequested, true);
  assert.deepEqual(state.rounds.map(round => round.id), [1]);
  assert.equal(state.rounds[0].ranges[0].output, 'Previous evidence');
  assert.equal(state.rounds[0].decision, '');
  assert.equal(previous.rounds.length, 2);
  state = applyRunEvent(state, { type: 'answer', answer: 'Earlier evidence answer' });
  assert.equal(state.answer, 'Earlier evidence answer');
});

test('parallel results arrive separately, without inventing an answer', () => {
  let state = emptyResult('What happens?');
  state = applyRunEvent(state, { type: 'action_started', round: 1, action: { id: 'a', parameters: { ranges: [{ start: 0, end: 2 }, { start: 2, end: 4 }] } } });
  assert.equal(state.rounds.length, 1);
  state = applyRunEvent(state, { type: 'range_started', call_id: 'a', index: 1 });
  state = applyRunEvent(state, { type: 'range_completed', call_id: 'a', index: 2, response: { output_text: 'Second executor finished first.', reasoning_content: 'Inspect the later frames.', range: { start: 2, end: 4 } } });
  assert.equal(state.rounds[0].ranges[0].status, 'running');
  assert.equal(state.rounds[0].ranges[1].status, 'completed');
  assert.equal(state.rounds[0].ranges[0].reasoning, '');
  assert.equal(state.rounds[0].ranges[1].reasoning, 'Inspect the later frames.');
  assert.equal(state.answer, '');
  state = applyRunEvent(state, { type: 'answer', answer: 'The observed answer.' });
  assert.equal(state.answer, 'The observed answer.');
});

test('returned key visuals are available during aggregation, before the final answer', () => {
  const action = { id: 'visuals', parameters: { ranges: [{ start: 0, end: 2 }] } };
  let state = applyRunEvent(emptyResult('Question'), { type: 'action_started', round: 1, action });
  state = applyRunEvent(state, { type: 'action_completed', step: { step_id: 1, action,
    sub_agent: { response: { per_range: [{ range: { start: 0, end: 2 }, output_text: 'Evidence' }] } } },
    evidence_previews: { visuals: [{ range_index: 1, timestamps: [1], image_url: 'data:image/png;base64,YQ==' }] } });
  assert.equal(state.answer, '');
  assert.equal(state.rounds[0].decision, 'Aggregate');
  assert.equal(state.rounds[0].ranges[0].evidence[0].image_url, 'data:image/png;base64,YQ==');
  state = applyRunEvent(state, { type: 'answer', answer: 'Done' });
  assert.equal(state.rounds[0].ranges[0].evidence[0].image_url, 'data:image/png;base64,YQ==');
});

test('saved and completed actions preserve each executor reasoning and tolerate missing API content', () => {
  const step = { step_id: 1, action: { id: 'a', parameters: { ranges: [{ start: 0, end: 1 }, { start: 1, end: 2 }, { start: 2, end: 3 }] } },
    sub_agent: { response: { per_range: [
      { range: { start: 0, end: 1 }, reasoning_content: '  Compare the sampled frames.\nCheck the object.  ', output_text: 'Evidence: A bell.' },
      { range: { start: 1, end: 2 }, reasoning_content: '  \n ', output_text: 'Evidence: No change.' },
      { range: { start: 2, end: 3 }, output_text: 'Evidence: The bell moves.' },
    ] } } };
  const saved = normalizeTrajectory({ question: 'What happens?', steps: [step] });
  let live = applyRunEvent(emptyResult('What happens?'), { type: 'action_started', round: 1, action: step.action });
  live = applyRunEvent(live, { type: 'action_completed', step });
  for (const result of [saved, live]) {
    assert.deepEqual(result.rounds[0].ranges.map(range => range.reasoning), ['Compare the sampled frames.\nCheck the object.', '', '']);
    assert.equal(result.rounds[0].ranges[0].output, 'Evidence: A bell.');
  }
});

test('multiple actions in a single round are grouped; real input maps resolve', () => {
  const result = normalizeTrajectory({ trajectory: { question: 'test', steps: [
    { step_id: 1, action: { id: 'a', parameters: { ranges: [{ start: 0, end: 1, mode: 'skim' }] } } },
    { step_id: 1, action: { id: 'b' }, sub_agent: { response: { per_range: [{ range: { start: 2, end: 3 }, mode: 'focus', output_text: 'Evidence', image_previews: [{ frame_grid: '1x1', timestamps: [[2]], frame_refs: [['F001']] }] }] } } },
  ] }, input_previews: { '1x1|2.0000|F001': { image_url: 'data:image/png;base64,YQ==' } } });
  assert.equal(result.rounds.length, 1);
  assert.equal(result.rounds[0].ranges.length, 2);
  assert.equal(result.rounds[0].ranges[1].inputs[0].image_url, 'data:image/png;base64,YQ==');
});

test('untrusted imports cannot trigger external requests or file reads', () => {
  for (const input of ['javascript:alert(1)', 'file:///etc/passwd', 'https://tracking.example/pixel', '/example/images/../../secret.jpg', 'data:image/svg+xml;base64,YQ==']) assert.equal(safeImageUrl(input), undefined);
  assert.throws(() => normalizeTrajectory({ question: 'test', steps: [null] }));
  assert.throws(() => normalizeTrajectory({ steps: [] }));
});

test('orchestrator summaries stay with their planning round and final answer', () => {
  const action = { id: 'a', parameters: { ranges: [{ start: 0, end: 2 }] } };
  const nextAction = { id: 'b', parameters: { ranges: [{ start: 2, end: 4 }] } };
  const first = { step_id: 1, action, main_agent: { reasoning_content: 'Inspect the doorway.' } };
  const next = { step_id: 2, action: nextAction, main_agent: { reasoning_content: 'Inspect the bell more closely.' } };
  const saved = normalizeTrajectory({ question: 'What happens?', steps: [first, { ...first, action: { ...action, id: 'parallel' } }, next],
    final_answer: 'A bell rings.', final_response_record: { reasoning_content: 'Both observations confirm the bell.' } });
  assert.deepEqual(saved.rounds.map(round => round.reasoning), ['Inspect the doorway.', 'Inspect the bell more closely.']);
  assert.equal(saved.finalReasoning, 'Both observations confirm the bell.');
  let live = applyRunEvent(emptyResult('What happens?'), { type: 'action_started', round: 1, action, reasoning_content: first.main_agent.reasoning_content });
  assert.equal(live.rounds[0].reasoning, 'Inspect the doorway.');
  live = applyRunEvent(live, { type: 'action_completed', step: first });
  live = applyRunEvent(live, { type: 'action_started', round: 2, action: nextAction, reasoning_content: next.main_agent.reasoning_content });
  live = applyRunEvent(live, { type: 'answer', answer: 'A bell rings.', reasoning_content: saved.finalReasoning });
  assert.deepEqual(live.rounds.map(round => round.reasoning), saved.rounds.map(round => round.reasoning));
  assert.equal(live.finalReasoning, saved.finalReasoning);
});

test('orchestrator summaries handle direct answers, older chat messages, and missing content', () => {
  for (const field of ['reasoning_content', 'reasoning']) {
    const result = normalizeTrajectory({ question: 'What happens?', steps: [
      { step_id: 1, action: { id: 'a' }, main_agent: { reasoning_summary: '', message: { [field]: '  Inspect the doorway.  ' } } },
      { step_id: 2, action: { id: 'b' }, reasoning_summary: 'Legacy step summary.' },
      { step_id: 3, action: { id: 'c' } },
    ], main_response_history: [{ step_id: 3, reasoning_summary: 'Summary from the response history.' }],
    final_response_record: { reasoning_summary: '', message: { [field]: 'Combine the evidence.' } }, final_answer: 'A bell.' });
    assert.deepEqual(result.rounds.map(round => round.reasoning), ['Inspect the doorway.', 'Legacy step summary.', 'Summary from the response history.']);
    assert.equal(result.finalReasoning, 'Combine the evidence.');
  }
  const direct = normalizeTrajectory({ question: 'What happens?', steps: [], final_answer: 'A bell.', final_response_record: { reasoning_summary: 'Answer from the overview.' } });
  assert.equal(direct.finalReasoning, 'Answer from the overview.');
  const missing = normalizeTrajectory({ question: 'What happens?', steps: [{ step_id: 1, action: { id: 'a' } }], final_answer: 'A bell.', final_response_record: { reasoning_summary: '  \n ' } });
  assert.equal(missing.rounds[0].reasoning, '');
  assert.equal(missing.finalReasoning, '');
});

test('API calls count individual parallel requests rather than aggregated batches', () => {
  const result = normalizeTrajectory({ question: 'test', steps: [],
    token_usage: { total: { requests: 3 } }, latency_metrics: { api_call_count: 4 } });
  assert.equal(result.calls, 4);
});

test('completed turn metrics include all agents and use input tokens as the cache denominator', () => {
  const result = normalizeTrajectory({ question: 'Follow-up', steps: [], global_sampling_reused: true,
    conversation: { mode: 'continue', turns: [{ question: 'Earlier', answer: 'Earlier answer' }] },
    token_usage: { total: { input_tokens: 54059, output_tokens: 22789, cached_input_tokens: 19328, total_tokens: 76848 }, main_agent: { total_tokens: 38147 } },
    latency_metrics: { run_wall_seconds: 596.2193, api_wall_seconds: 571.2843, local_wall_seconds: 24.935 } });
  assert.equal(result.tokens, 76848);
  assert.equal(result.cacheHitRate, 19328 / 54059);
  assert.equal(result.durationSeconds, 596.2193);
  assert.equal(result.apiSeconds, 571.2843);
  assert.equal(result.localSeconds, 24.935);
});

test('missing or invalid metrics stay unavailable; reported zero cache remains zero', () => {
  const normalize = (usage: unknown = {}, latency: unknown = {}) => normalizeTrajectory({ question: 'test', steps: [], token_usage: { total: usage }, latency_metrics: latency });
  const missing = normalize();
  assert.equal(missing.tokens, undefined);
  assert.equal(missing.durationSeconds, undefined);
  assert.equal(missing.cacheHitRate, undefined);
  const zeroCache = normalize({ input_tokens: 10, output_tokens: 5, cached_input_tokens: 0 }, { run_wall_seconds: 0 });
  assert.equal(zeroCache.tokens, 15);
  assert.equal(zeroCache.cacheHitRate, 0);
  assert.equal(zeroCache.durationSeconds, 0);
  for (const usage of [{ input_tokens: 0, cached_input_tokens: 0 }, { input_tokens: 10 }, { input_tokens: 10, cached_input_tokens: 20 }, { input_tokens: -1, cached_input_tokens: 0 }]) assert.equal(normalize(usage).cacheHitRate, undefined);
  assert.equal(normalize({}, { run_wall_seconds: NaN }).durationSeconds, undefined);
});


test('vLLM Responses reasoning renders in orchestrator, executor and direct final answer', () => {
  const record = (value: string) => ({ output_items: [{ type: 'reasoning', summary: [], content: [{ type: 'reasoning_text', text: value }] }] });
  const result = normalizeTrajectory({ question: 'Question', steps: [{ step_id: 1, action: { id: 'call', function: 'inspect_video' },
    main_agent: record('Plan'), sub_agent: { response: { per_range: [{ ...record('Evidence'), range: { start: 0, end: 1 } }] } } }],
    final_response_record: record('Conclusion'), final_answer: 'Answer' });
  assert.equal(result.rounds[0].reasoning, 'Plan');
  assert.equal(result.rounds[0].ranges[0].reasoning, 'Evidence');
  assert.equal(result.finalReasoning, 'Conclusion');
  assert.equal(normalizeTrajectory({ question: 'Question', steps: [], final_response_record: record('Direct') }).finalReasoning, 'Direct');
});

test('current reasoning fields take precedence and legacy executor events still render', () => {
  const action = { id: 'reasoning', parameters: { ranges: [{ start: 0, end: 2 }] } };
  const record = { reasoning_content: 'Current reasoning', reasoning_summary: 'Old reasoning' };
  const saved = normalizeTrajectory({ question: 'Question', steps: [{ step_id: 1, action,
    main_agent: record, sub_agent: { response: { per_range: [record] } } }], final_response_record: record });
  assert.equal(saved.rounds[0].reasoning, 'Current reasoning');
  assert.equal(saved.rounds[0].ranges[0].reasoning, 'Current reasoning');
  assert.equal(saved.finalReasoning, 'Current reasoning');
  for (const field of ['reasoning_content', 'reasoning_summary']) {
    let live = applyRunEvent(emptyResult('Question'), { type: 'action_started', round: 1, action });
    live = applyRunEvent(live, { type: 'range_completed', call_id: action.id, index: 1,
      response: { [field]: 'Executor reasoning' } });
    assert.equal(live.rounds[0].ranges[0].reasoning, 'Executor reasoning');
  }
});
