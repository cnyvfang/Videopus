import assert from 'node:assert/strict';
import test from 'node:test';
import { questionSource } from './conversation.ts';
import { normalizeTrajectory } from './trajectory.ts';

const video = { runId: 'a'.repeat(32), name: 'clip.mp4', size: 50, url: '/api/runs/video.mp4' };
test('follow-ups reuse the selected task and send the explicit context mode', () => {
  assert.deepEqual(questionSource(null, video, 'fresh'), { source_run_id: video.runId, context_mode: 'fresh' });
  assert.deepEqual(questionSource(null, video, 'continue'), { source_run_id: video.runId, context_mode: 'continue' });
  assert.throws(() => questionSource(null, null, 'continue'), /select a video/);
});
test('replacing the video cannot accidentally carry over context', () => {
  assert.deepEqual(questionSource('new-upload', video, 'continue', 'new.mp4'), {
    upload_id: 'new-upload', video_name: 'new.mp4', context_mode: 'fresh',
  });
});
test('saved continued context is visible without changing the new question', () => {
  const result = normalizeTrajectory({ question: 'Follow-up?', steps: [], conversation: {
    mode: 'continue', turns: [{ question: 'Earlier?', answer: 'Earlier answer', inspections: [{ output_text: 'Evidence' }] }],
  } });
  assert.equal(result.question, 'Follow-up?');
  assert.deepEqual(result.previousTurns, [{ question: 'Earlier?', answer: 'Earlier answer' }]);
});
