import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_SETTINGS } from './settings.ts';
import { createProfile, loadProfiles, saveProfiles, selectProfile, removeProfile, validateProfile, PROFILES_KEY } from './profiles.ts';

const memory = () => {
  const items = new Map<string, string>();
  return { getItem: (key: string) => items.get(key) ?? null, setItem: (key: string, value: string) => { items.set(key, value); }, removeItem: (key: string) => { items.delete(key); } };
};
test('loads a saved configuration without restoring plaintext credentials or unknown fields', () => {
  const storage = memory();
  storage.setItem(PROFILES_KEY, JSON.stringify({ version: 2, activeId: 'local', profiles: [{ id: 'local', name: 'Local', settings: {
    api_base_url: 'http://local/v1', agent_model_name: 'shared-model', api_key: 'secret', main_agent_model_name: 'planner', main_agent_max_steps: 5, unsupported_setting: true,
  } }] }));
  const value = loadProfiles(storage);
  assert.equal(value.profiles[0].settings.api_base_url, 'http://local/v1');
  assert.equal(value.profiles[0].settings.agent_model_name, 'shared-model');
  assert.equal(value.profiles[0].settings.prompt_mode, 'legacy');
  assert.equal(value.profiles[0].settings.main_agent_model_name, 'planner');
  assert.equal(value.profiles[0].settings.main_agent_max_steps, 5);
  assert.equal('unsupported_setting' in value.profiles[0].settings, false);
  assert.equal(value.profiles[0].settings.api_key, '');
  saveProfiles(value, storage);
  assert.equal(storage.getItem(PROFILES_KEY)!.includes('unsupported_setting'), false);
  assert.equal(loadProfiles(storage).activeId, value.activeId);
});
test('prompt mode defaults to legacy and persists separately for each configuration', () => {
  const storage = memory();
  const first = createProfile('First');
  const second = createProfile('Second');
  second.settings.prompt_mode = 'latest';
  saveProfiles({ version: 2, activeId: second.id, profiles: [first, second] }, storage);
  const restored = loadProfiles(storage);
  assert.deepEqual(restored.profiles.map(p => p.settings.prompt_mode), ['legacy', 'latest']);
});
test('switching configurations applies the saved setup without changing any model or parameter', () => {
  const first = createProfile('Local', { ...DEFAULT_SETTINGS, api_key: 'local-key', api_base_url: 'http://local/v1', agent_model_name: 'first', main_agent_model_name: 'planner' });
  const second = createProfile('Cloud', { ...DEFAULT_SETTINGS, api_key: 'cloud-key', api_base_url: 'https://cloud/v1', agent_model_name: 'cloud-model' });
  const original = { version: 2 as const, activeId: second.id, profiles: [first, second] };
  const changed = selectProfile(original, first.id);
  assert.equal(changed.activeId, first.id);
  assert.equal(changed.profiles[0].settings.agent_model_name, 'first');
  assert.equal(changed.profiles[0].settings.main_agent_model_name, 'planner');
  assert.equal(changed.profiles[0].settings.api_key, 'local-key');
  assert.equal(changed.profiles[1], second);
  assert.equal(original.profiles[0].settings.agent_model_name, 'first');
  assert.equal(changed.profiles[0], first);
  assert.equal(changed.profiles, original.profiles);
  assert.equal(selectProfile(original, 'missing'), original);
});
test('persists models and ordinary settings while omitting all secret-bearing fields', () => {
  const storage = memory();
  const profile = createProfile('Local', { ...DEFAULT_SETTINGS, api_key: 'secret', main_agent_api_key: 'main-secret', sub_agent_api_key: 'sub-secret', api_extra_headers: { Authorization: 'header-secret' }, api_extra_body: { token: 'body-secret' }, main_agent_api_extra_body: { token: 'main-body-secret' }, agent_model_name: 'first', responses_reasoning_summary: 'detailed' });
  saveProfiles({ version: 2, activeId: profile.id, profiles: [profile] }, storage);
  const text = storage.getItem(PROFILES_KEY)!;
  assert.equal(text.includes('secret'), false);
  const restored = loadProfiles(storage);
  assert.equal(restored.profiles[0].settings.agent_model_name, 'first');
  assert.equal(restored.profiles[0].settings.api_key, '');
  assert.equal(profile.settings.api_key, 'secret');
  assert.equal(restored.profiles[0].settings.responses_reasoning_summary, 'detailed');
  restored.profiles[0].settings.responses_reasoning_summary = null;
  saveProfiles(restored, storage);
  assert.equal(loadProfiles(storage).profiles[0].settings.responses_reasoning_summary, null);
});

test('clearing the shared model persists across reloads', () => {
  const storage = memory();
  const profile = createProfile('Local', { ...DEFAULT_SETTINGS, agent_model_name: 'old-model' });
  profile.settings.agent_model_name = null;
  saveProfiles({ version: 2, activeId: profile.id, profiles: [profile] }, storage);
  const restored = loadProfiles(storage).profiles[0];
  assert.equal(restored.settings.agent_model_name, '');
});
test('execution flags persist while obsolete first-step tool settings are discarded', () => {
  const storage = memory();
  const automatic = createProfile('Automatic');
  const required = createProfile('Required', { ...DEFAULT_SETTINGS, main_agent_initial_tool_required: true, vllm_final_answer_format_constraint_enabled: false });
  const store = { version: 2 as const, activeId: required.id, profiles: [automatic, required] };
  saveProfiles(store, storage);
  const restored = loadProfiles(storage);
  assert.equal('main_agent_initial_tool_required' in restored.profiles[0].settings, false);
  assert.equal('main_agent_initial_tool_required' in restored.profiles[1].settings, false);
  assert.equal(restored.profiles[0].settings.vllm_final_answer_format_constraint_enabled, true);
  assert.equal(restored.profiles[1].settings.vllm_final_answer_format_constraint_enabled, false);
  restored.profiles[1].settings.vllm_final_answer_format_constraint_enabled = true;
  saveProfiles(restored, storage);
  assert.equal('main_agent_initial_tool_required' in loadProfiles(storage).profiles[1].settings, false);
  assert.equal(loadProfiles(storage).profiles[1].settings.vllm_final_answer_format_constraint_enabled, true);
});
test('removal selects a surviving configuration and does not resurrect the last removed profile', () => {
  const storage = memory();
  const a = createProfile('A'), b = createProfile('B');
  const value = removeProfile({ version: 2, activeId: a.id, profiles: [a, b] }, a.id);
  assert.equal(value.activeId, b.id);
  saveProfiles(value, storage);
  assert.deepEqual(loadProfiles(storage).profiles.map(item => item.id), [b.id]);
  saveProfiles(removeProfile(value, b.id), storage);
  assert.deepEqual(loadProfiles(storage), { version: 2, activeId: '', profiles: [] });
});
test('invalid saved profile values and stale selection are handled predictably', () => {
  const profile = createProfile('Local');
  assert.equal(validateProfile(profile), null);
  assert.equal(validateProfile({ ...profile, settings: { ...profile.settings, inspect_video_max_workers: 64 } }), null);
  for (const value of [null, true, '64', 0, -1, 1.5, Infinity, NaN]) {
    assert.equal(validateProfile({ ...profile, settings: { ...profile.settings, inspect_video_max_workers: value } })?.key, 'inspect_video_max_workers');
  }
  assert.equal(validateProfile({ ...profile, settings: { ...profile.settings, api_base_url: 'file:///tmp/model' } })?.key, 'api_base_url');
  assert.equal(validateProfile({ ...profile, settings: { ...profile.settings, main_agent_max_steps: 0 } })?.key, 'main_agent_max_steps');
  const storage = memory();
  storage.setItem(PROFILES_KEY, JSON.stringify({ version: 2, activeId: 'missing', profiles: [profile, profile, { bad: true }] }));
  const restored = loadProfiles(storage);
  assert.equal(restored.profiles.length, 1);
  assert.equal(restored.activeId, profile.id);
});
