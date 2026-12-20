import assert from 'node:assert/strict';
import test from 'node:test';
import { api } from './api.ts';

test('aborting the response body rejects instead of returning a malformed success', async t => {
  const cancelled = new DOMException('Cancelled while reading history', 'AbortError');
  t.mock.method(globalThis, 'fetch', async () => ({ ok: true, json: async () => { throw cancelled; } }));
  await assert.rejects(api('/runs'), error => error === cancelled);
});

test('an invalid successful response is reported as an error', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('<html>Unavailable</html>', { status: 200 }));
  await assert.rejects(api('/runs'), /did not return valid JSON/);
});
