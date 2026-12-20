import assert from 'node:assert/strict';
import test from 'node:test';
import { persistProfileCredentials } from './credentials.ts';
import { createProfile, loadProfiles, saveProfiles, PROFILES_KEY } from './profiles.ts';
import type { ProfileStore } from './profiles.ts';
import { DEFAULT_SETTINGS } from './settings.ts';

const reference = 'a'.repeat(64), replacement = 'b'.repeat(64);
const memory = () => {
  const data = new Map<string, string>();
  return { getItem: (key: string) => data.get(key) ?? null, setItem: (key: string, value: string) => { data.set(key, value); }, removeItem: (key: string) => { data.delete(key); } };
};
const store = (): ProfileStore => {
  const profile = createProfile('Cloud', { ...DEFAULT_SETTINGS, api_base_url: 'https://example.test/v1', api_key: 'test-only-secret' });
  return { version: 2, activeId: profile.id, profiles: [profile] };
};

test('saving replaces plaintext keys with persistent references and retains each profile', async () => {
  const storage = memory(), next = store();
  const second = createProfile('Other', { ...DEFAULT_SETTINGS, main_agent_api_key: 'other-test-secret' });
  next.profiles.push(second);
  const saved = await persistProfileCredentials(next, { ...next, profiles: [] }, storage, async (_path, options) => {
    assert.equal(options.method, 'POST');
    const body = JSON.parse(String(options.body));
    assert.equal(body.profiles[0].settings.api_key, 'test-only-secret');
    assert.equal(body.profiles[1].settings.main_agent_api_key, 'other-test-secret');
    return { credentials: { [next.activeId]: { api_key: reference }, [second.id]: { main_agent_api_key: replacement } } };
  });
  assert.equal(saved.profiles[0].settings.api_key, '');
  assert.equal(saved.profiles[1].settings.main_agent_api_key, null);
  assert.equal(storage.getItem(PROFILES_KEY)!.includes('secret'), false);
  const restored = loadProfiles(storage);
  assert.equal(restored.profiles[0].credentials?.api_key, reference);
  assert.equal(restored.profiles[1].credentials?.main_agent_api_key, replacement);
  assert.equal(next.profiles[0].settings.api_key, 'test-only-secret');
});

test('replacement deletes the old key only after the browser has saved the new reference', async () => {
  const storage = memory(), previous = store();
  previous.profiles[0].credentials = { api_key: reference };
  saveProfiles(previous, storage);
  const saved = await persistProfileCredentials(previous, previous, storage, async (_path, options) => {
    if (options.method === 'POST') return { credentials: { [previous.activeId]: { api_key: replacement } } };
    assert.equal(loadProfiles(storage).profiles[0].credentials?.api_key, replacement);
    assert.deepEqual(JSON.parse(String(options.body)).references, [reference]);
    return {};
  });
  assert.equal(saved.pendingCredentialDeletes, undefined);
});

test('browser save failure retains old references and only cleans newly created keys', async () => {
  const storage = memory(), previous = store();
  previous.profiles[0].credentials = { api_key: reference };
  saveProfiles(previous, storage);
  const removed: string[] = [];
  await assert.rejects(persistProfileCredentials(previous, previous, { ...storage, setItem: () => { throw new Error('quota'); } }, async (_path, options) => {
    if (options.method === 'POST') return { credentials: { [previous.activeId]: { api_key: replacement } } };
    removed.push(...JSON.parse(String(options.body)).references);
    return {};
  }), /Could not save configurations/);
  assert.deepEqual(removed, [replacement]);
  assert.equal(loadProfiles(storage).profiles[0].credentials?.api_key, reference);
});

test('server save failure leaves browser data and the draft key unchanged', async () => {
  const storage = memory(), next = store();
  saveProfiles(next, storage);
  const before = storage.getItem(PROFILES_KEY);
  await assert.rejects(persistProfileCredentials(next, next, storage, async () => { throw new Error('offline'); }), /offline/);
  assert.equal(storage.getItem(PROFILES_KEY), before);
  assert.equal(next.profiles[0].settings.api_key, 'test-only-secret');
});

test('removing a configuration queues failed key deletion and retries on the next save', async () => {
  const storage = memory(), previous = store();
  previous.profiles[0].credentials = { api_key: reference };
  const next: ProfileStore = { version: 2, activeId: '', profiles: [] };
  const saved = await persistProfileCredentials(next, previous, storage, async (_path, options) => {
    assert.equal(options.method, 'DELETE');
    throw new Error('offline');
  });
  assert.deepEqual(saved.pendingCredentialDeletes, [reference]);
  assert.deepEqual(loadProfiles(storage).pendingCredentialDeletes, [reference]);
  const retried = await persistProfileCredentials(saved, saved, storage, async (_path, options) => {
    assert.deepEqual(JSON.parse(String(options.body)).references, [reference]);
    return {};
  });
  assert.equal(retried.pendingCredentialDeletes, undefined);
  assert.deepEqual(loadProfiles(storage).profiles, []);
});

test('stored metadata only loads valid credential references', () => {
  const storage = memory(), next = store();
  storage.setItem(PROFILES_KEY, JSON.stringify({ ...next, profiles: [{ ...next.profiles[0], credentials: {
    api_key: reference, main_agent_api_key: 'plaintext-secret', other: replacement,
  } }] }));
  assert.deepEqual(loadProfiles(storage).profiles[0].credentials, { api_key: reference });
  assert.equal(loadProfiles(storage).profiles[0].settings.api_key, '');
});

test('an incomplete credential response cannot silently discard saved keys', async () => {
  const storage = memory(), next = store();
  next.profiles[0].credentials = { api_key: reference };
  saveProfiles(next, storage);
  await assert.rejects(persistProfileCredentials(next, next, storage, async () => ({ credentials: {} })), /did not confirm/);
  assert.equal(loadProfiles(storage).profiles[0].credentials?.api_key, reference);
});
