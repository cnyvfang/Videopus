import assert from 'node:assert/strict';
import test from 'node:test';
import { restoreToolMode } from './toolMode.ts';

test('saved tool selection restores for any question and retry', () => {
  for (const mode of ['auto', 'disabled', 'forced'] as const) assert.equal(restoreToolMode(mode), mode);
  for (const value of [undefined, null, '', 'global', 'required', 'unknown']) assert.equal(restoreToolMode(value), 'auto');
});
