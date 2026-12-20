import test from 'node:test';
import assert from 'node:assert/strict';
import { captureConfiguration, configurationRequest, restoreConfiguration } from './runConfiguration.ts';
import { createProfile } from './profiles.ts';

test('a conversation captures configuration independently from later edits and selection', () => {
  const profile = createProfile('Original');
  profile.settings.agent_model_name = 'original-model';
  profile.settings.prompt_mode = 'latest';
  profile.settings.api_extra_body = { nested: { value: 1 } };
  profile.credentials = { api_key: 'a'.repeat(64) };
  const bound = captureConfiguration(profile);
  profile.name = 'Renamed';
  profile.settings.agent_model_name = 'edited-model';
  profile.settings.prompt_mode = 'legacy';
  profile.settings.api_extra_body.nested.value = 2;
  profile.credentials.api_key = 'b'.repeat(64);
  const request = configurationRequest(bound);
  assert.equal(bound.name, 'Original');
  assert.equal(request.settings?.agent_model_name, 'original-model');
  assert.equal(request.settings?.prompt_mode, 'latest');
  assert.deepEqual(request.settings?.api_extra_body, { nested: { value: 1 } });
  assert.equal(request.credential_refs?.api_key, 'a'.repeat(64));
});

test('restored conversations use the server snapshot without sending the active profile', () => {
  const fallback = captureConfiguration(createProfile('Different profile'));
  const restored = restoreConfiguration({ id: 'original', name: 'Original' }, fallback);
  assert.deepEqual(restored, { id: 'original', name: 'Original' });
  assert.deepEqual(configurationRequest(restored), {});
  assert.equal(restored.profile, undefined);
});

test('pending conversations retain their captured configuration until the server saves a snapshot', () => {
  const fallback = captureConfiguration(createProfile('Pending configuration'));
  assert.equal(restoreConfiguration(null, fallback), fallback);
  assert.equal(restoreConfiguration({}, fallback), fallback);
  assert.ok(configurationRequest(fallback).settings);
});
