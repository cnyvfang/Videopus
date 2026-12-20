import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_SETTINGS, effectiveAgentValue, hasAgentOverrides, inheritAgentDefaults } from './settings.ts';

test('agents inherit live shared values while explicit values and empty objects override them', () => {
  const settings = { ...DEFAULT_SETTINGS, agent_model_name: 'shared-model', agent_max_output_tokens: 8192,
    main_agent_max_output_tokens: 4096, main_agent_api_extra_body: {}, sub_agent_model_name: '  null  ' };
  assert.equal(effectiveAgentValue(settings, 'sub_agent', 'model_name'), 'shared-model');
  assert.equal(effectiveAgentValue({ ...settings, agent_model_name: 'new-model' }, 'sub_agent', 'model_name'), 'new-model');
  assert.equal(effectiveAgentValue(settings, 'main_agent', 'max_output_tokens'), 4096);
  assert.deepEqual(effectiveAgentValue(settings, 'main_agent', 'api_extra_body'), {});
  assert.equal(hasAgentOverrides(settings, 'main_agent'), true);
  assert.equal(hasAgentOverrides(settings, 'sub_agent'), false);
});

test('restoring one agent clears every override and preserves the other agent and shared settings', () => {
  const settings = { ...DEFAULT_SETTINGS, agent_model_name: 'shared', api_base_url: 'http://shared/v1',
    api_key: 'shared-key', sub_agent_model_name: 'executor',
    main_agent_model_name: 'planner', main_agent_api_base_url: 'http://planner/v1',
    main_agent_api_key: 'planner-key', main_agent_api_version: 'version',
    main_agent_reasoning_effort: 'high', main_agent_max_output_tokens: 100, main_agent_api_extra_body: {} };
  const inherited = inheritAgentDefaults(settings, 'main_agent');
  assert.equal(hasAgentOverrides(inherited, 'main_agent'), false);
  assert.equal(effectiveAgentValue(inherited, 'main_agent', 'model_name'), 'shared');
  assert.equal(effectiveAgentValue(inherited, 'main_agent', 'api_key'), 'shared-key');
  assert.equal(inherited.sub_agent_model_name, 'executor');
  assert.equal(inherited.main_agent_max_steps, settings.main_agent_max_steps);
  assert.equal(settings.main_agent_api_key, 'planner-key');
});
