import type { RecordData } from './trajectory';

export type Settings = RecordData;
export const DEFAULT_SETTINGS: Settings = {
  api_client_type: 'openai', api_mode: 'responses', api_base_url: '', api_key: '', api_version: null,
  agent_model_name: '', agent_reasoning_effort: null, prompt_mode: 'legacy',
  responses_reasoning_summary: null,
  agent_max_output_tokens: 32768, api_request_timeout_seconds: 300, api_max_retries: 3,
  main_agent_max_steps: 8, main_agent_max_tool_calls: 16,
  inspect_video_max_workers: 8, inspect_video_max_ranges: 12,
  overview_num_frames: 384, focus_num_frames: 16, skim_num_frames: 64,
  overview_grid_max_long_side: 512, overview_grid_max_short_side: 512,
  skim_grid_max_long_side: 1024, skim_grid_max_short_side: 512,
  focus_grid_max_long_side: 1024, focus_grid_max_short_side: 512,
  overview_vision_detail: 'low', skim_vision_detail: 'high', focus_vision_detail: 'high',
  video_reader_backend: 'torchcodec',
  main_agent_api_base_url: null, sub_agent_api_base_url: null,
  main_agent_model_name: null, sub_agent_model_name: null,
  main_agent_api_key: null, sub_agent_api_key: null,
  main_agent_api_version: null, sub_agent_api_version: null,
  main_agent_max_output_tokens: null, sub_agent_max_output_tokens: null,
  main_agent_reasoning_effort: null, sub_agent_reasoning_effort: null,
  api_extra_body: {}, main_agent_api_extra_body: null, sub_agent_api_extra_body: null,
  api_extra_headers: {}, responses_tool_strict_enabled: true,
  vllm_responses_replay_output_items_enabled: true, responses_previous_response_id_enabled: true,
  prompt_cache_key_enabled: false, prompt_cache_retention: null,
  vllm_final_answer_format_constraint_enabled: true,
};
export const configured = (settings: Settings) => Boolean(settings.api_base_url?.trim() && settings.agent_model_name?.trim());

export function presetDisplayName(preset: { name: string; settings: Settings }): string {
  const model = String(preset.settings.agent_model_name || '').trim();
  const checkpoint = model.split('/').at(-1) || model;
  const qwen = checkpoint.match(/^qwen(\d+(?:\.\d+)*)-(\d+(?:\.\d+)?[bm])$/i);
  if (qwen) return `Qwen${qwen[1]} · ${qwen[2].toUpperCase()}`;
  const gemma = checkpoint.match(/^gemma-(\d+(?:\.\d+)*)-(\d+(?:\.\d+)?[bm])(-it)?$/i);
  if (gemma) return `Gemma ${gemma[1]} · ${gemma[2].toUpperCase()}${gemma[3] ? ' Instruct' : ''}`;
  // Keep unknown model identifiers intact instead of guessing their version.
  return model || preset.name;
}

export type AgentRole = 'main_agent' | 'sub_agent';
const AGENT_FIELDS = ['model_name', 'api_base_url', 'api_key', 'api_version', 'reasoning_effort', 'max_output_tokens', 'api_extra_body'];

// Match the runtime's optional-value semantics for null and empty values.
export function isAgentOverride(value: unknown): boolean {
  return value !== null && value !== undefined && !(typeof value === 'string' && ['', 'none', 'null', '~'].includes(value.trim().toLowerCase()));
}

export function hasAgentOverrides(settings: Settings, agent: AgentRole): boolean {
  return AGENT_FIELDS.some(field => isAgentOverride(settings[`${agent}_${field}`]));
}

export function inheritAgentDefaults(settings: Settings, agent: AgentRole): Settings {
  return { ...settings, ...Object.fromEntries(AGENT_FIELDS.map(field => [`${agent}_${field}`, null])) };
}

export function effectiveAgentValue(settings: Settings, agent: AgentRole, field: string): unknown {
  const value = settings[`${agent}_${field}`];
  const sharedKey = field.startsWith('api_') ? field : `agent_${field}`;
  return isAgentOverride(value) ? value : settings[sharedKey];
}
