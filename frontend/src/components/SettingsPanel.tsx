import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { DEFAULT_SETTINGS, effectiveAgentValue, hasAgentOverrides, inheritAgentDefaults, isAgentOverride, presetDisplayName } from '../lib/settings';
import type { AgentRole, Settings } from '../lib/settings';
import { createProfile, removeProfile, validateProfile } from '../lib/profiles';
import type { ApiKeyField, ApiProfile, ProfileStore } from '../lib/profiles';
import { api } from '../lib/api';
import { SAMPLING_FIELDS, SAMPLING_RESOLUTION_LIMITS, canConfigureVisionDetail, samplingCellResolution, samplingDraft, samplingFrames, validateSamplingDraft } from '../lib/sampling';
import type { SamplingDraft, SamplingField } from '../lib/sampling';
import Modal from './Modal';
import Icon from './Icon';
import '../settings.css';

type Props = { profiles: ProfileStore; onSave: (profiles: ProfileStore) => Promise<void>; onClose: () => void };
type DraftProfile = ApiProfile & { extra: string; agentExtra: Record<AgentRole, string>; headers: string; sampling: SamplingDraft };
const toDraft = (profile: ApiProfile): DraftProfile => ({ ...profile, settings: structuredClone(profile.settings), sampling: samplingDraft(profile.settings), extra: jsonText(profile.settings.api_extra_body), agentExtra: { main_agent: jsonText(profile.settings.main_agent_api_extra_body), sub_agent: jsonText(profile.settings.sub_agent_api_extra_body) }, headers: jsonText(profile.settings.api_extra_headers) });
const agents: { role: AgentRole; name: string; description: string }[] = [
  { role: 'main_agent', name: 'Orchestrator', description: 'Plans inspections and produces the answer.' },
  { role: 'sub_agent', name: 'Executor', description: 'Inspects video segments and returns evidence.' },
];
const efforts: [string, string][] = [['minimal', 'Minimal'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'XHigh']];
const jsonText = (value: unknown) => value == null ? '' : JSON.stringify(value, null, 2);

export default function SettingsPanel({ profiles, onSave, onClose }: Props) {
  const formRef = useRef<HTMLFormElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [drafts, setDrafts] = useState(() => profiles.profiles.map(toDraft));
  const [selectedId, setSelectedId] = useState(profiles.activeId);
  const profile = drafts.find(item => item.id === selectedId);
  const draft = profile?.settings || DEFAULT_SETTINGS;
  const visionDetailEnabled = canConfigureVisionDetail(draft.api_client_type);
  const extra = profile?.extra || '';
  const agentExtra = profile?.agentExtra || { main_agent: '', sub_agent: '' };
  const headers = profile?.headers || '';
  const [removed, setRemoved] = useState<{ profile: DraftProfile; index: number } | null>(null);
  const [tab, setTab] = useState('connection');
  const [error, setError] = useState<{ key: string; message: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [closing, setClosing] = useState(false);
  const [presets, setPresets] = useState<{ id: string; name: string; settings: Settings }[]>([]);
  const [presetId, setPresetId] = useState('');
  const updateProfile = (change: Partial<DraftProfile> | ((current: DraftProfile) => Partial<DraftProfile>)) => setDrafts(items => items.map(item => item.id === selectedId ? { ...item, ...(typeof change === 'function' ? change(item) : change) } : item));
  const setDraft = (change: Settings | ((settings: Settings) => Settings)) => updateProfile(current => ({ settings: typeof change === 'function' ? change(current.settings) : change }));
  const setExtra = (value: string) => updateProfile({ extra: value });
  const setHeaders = (value: string) => updateProfile({ headers: value });
  const setAgentExtra = (change: (current: Record<AgentRole, string>) => Record<AgentRole, string>) => updateProfile(current => ({ agentExtra: change(current.agentExtra) }));
  useEffect(() => { const abort = new AbortController(); api('/presets', { signal: abort.signal }).then(value => setPresets(value.presets)).catch(() => {}); return () => abort.abort(); }, []);
  const set = (key: string, value: unknown) => setDraft(prev => ({
    ...prev,
    [key]: value,
    ...(key === 'api_client_type' && value !== prev.api_client_type
      ? { api_mode: value === 'vllm' ? 'chat_completions' : 'responses' }
      : {}),
  }));
  function switchTab(next: string) {
    setTab(next);
    scrollRef.current?.scrollTo({ top: 0 });
  }
  useEffect(() => {
    if (!error) return;
    const control = formRef.current?.elements.namedItem(error.key);
    if (!(control instanceof HTMLElement)) return;
    for (let parent = control.parentElement; parent; parent = parent.parentElement) {
      if (parent instanceof HTMLDetailsElement) parent.open = true;
    }
    control.focus();
    control.scrollIntoView({ block: 'nearest' });
  }, [error]);
  function replaceDraft(next: Settings) {
    updateProfile({ settings: next, sampling: samplingDraft(next), credentials: {}, extra: jsonText(next.api_extra_body),
      agentExtra: { main_agent: jsonText(next.main_agent_api_extra_body), sub_agent: jsonText(next.sub_agent_api_extra_body) }, headers: jsonText(next.api_extra_headers) });
    setError(null);
  }
  function selectConfiguration(id: string) { setSelectedId(id); setPresetId(''); setError(null); switchTab('connection'); }
  function addConfiguration() {
    let number = 1;
    while (drafts.some(item => item.name === `Configuration ${number}`)) number++;
    const next = toDraft(createProfile(`Configuration ${number}`));
    setDrafts(items => [...items, next]); selectConfiguration(next.id);
    requestAnimationFrame(() => formRef.current?.querySelector<HTMLInputElement>('[name="profile_name"]')?.focus());
  }
  function removeConfiguration() {
    if (!profile) return;
    setRemoved({ profile, index: drafts.findIndex(item => item.id === selectedId) });
    const next = removeProfile({ version: 2, activeId: selectedId, profiles: drafts }, selectedId);
    setDrafts(next.profiles); selectConfiguration(next.activeId);
  }
  function undoRemove() {
    if (!removed) return;
    setDrafts(items => { const next = [...items]; next.splice(removed.index, 0, removed.profile); return next; });
    selectConfiguration(removed.profile.id); setRemoved(null);
  }
  function applyPreset(id: string) {
    const preset = presets.find(item => item.id === id);
    if (!preset) return;
    const next: Settings = {
      ...DEFAULT_SETTINGS, prompt_mode: draft.prompt_mode, ...preset.settings,
      video_reader_backend: draft.video_reader_backend,
    };
    replaceDraft(next); setPresetId(id);
  }
  async function save(event: FormEvent) {
    event.preventDefault(); setError(null);
    if (saving || closing) return;
    setSaving(true);
    let invalidKey = 'profile_name';
    let invalidProfile = selectedId;
    try {
      const names = new Set<string>();
      const saved = drafts.map(item => {
        invalidProfile = item.id;
        invalidKey = 'profile_name';
        const name = item.name.trim();
        if (names.has(name.toLowerCase())) throw new Error('Use a different name for each configuration.');
        names.add(name.toLowerCase());
        const samplingIssue = validateSamplingDraft(item.sampling);
        if (samplingIssue) { invalidKey = samplingIssue.key; throw new Error(samplingIssue.message); }
        const parse = (key: string, value: string, label: string, nullable = true) => {
          invalidKey = key;
          let object: unknown;
          try { object = JSON.parse(value.trim() || (nullable ? 'null' : '{}')); }
          catch { throw new Error(`${label} must be valid JSON.`); }
          if ((object === null && nullable) || (object !== null && typeof object === 'object' && !Array.isArray(object))) return object;
          throw new Error(`${label} must be a JSON object${nullable ? ' or null' : ''}.`);
        };
        const next: Settings = { ...item.settings,
          responses_reasoning_summary: isAgentOverride(item.settings.responses_reasoning_summary) ? 'detailed' : null,
          api_extra_body: parse('api_extra_body', item.extra, 'Shared Request Parameters', false),
          main_agent_api_extra_body: parse('main_agent_api_extra_body', item.agentExtra.main_agent, 'Orchestrator request parameters'),
          sub_agent_api_extra_body: parse('sub_agent_api_extra_body', item.agentExtra.sub_agent, 'Executor request parameters'),
          api_extra_headers: parse('api_extra_headers', item.headers, 'Extra Headers', false),
        };
        for (const key of ['api_base_url', 'agent_model_name', ...agents.flatMap(({ role }) => [`${role}_api_base_url`, `${role}_model_name`])]) next[key] = typeof next[key] === 'string' ? next[key].trim() || null : next[key];
        for (const key of Object.keys(next)) if (agents.some(({ role }) => key.startsWith(`${role}_`)) && !isAgentOverride(next[key])) next[key] = null;
        const value = { id: item.id, name, settings: next, credentials: item.credentials };
        const issue = validateProfile(value);
        if (issue) { invalidKey = issue.key; throw new Error(issue.message); }
        return value;
      });
      invalidProfile = selectedId; invalidKey = 'api_key';
      await onSave({ version: 2, activeId: saved.some(item => item.id === selectedId) ? selectedId : saved[0]?.id || '', profiles: saved });
      setClosing(true);
    } catch (e) {
      setSelectedId(invalidProfile);
      const connectionKeys = ['profile_name', 'api_base_url', 'api_key', 'api_version', 'api_extra_headers'];
      const runtimeKeys = ['main_agent_max_steps', 'main_agent_max_tool_calls', 'inspect_video_max_workers', 'inspect_video_max_ranges', 'overview_num_frames', 'focus_num_frames', 'skim_num_frames', 'api_request_timeout_seconds', 'api_max_retries'];
      setTab(connectionKeys.includes(invalidKey) ? 'connection' : runtimeKeys.includes(invalidKey) || SAMPLING_FIELDS.some(field => invalidKey.startsWith(`${field.prefix}_grid_max_`) || invalidKey === `${field.prefix}_vision_detail`) ? 'runtime' : 'agents');
      const name = drafts.find(item => item.id === invalidProfile)?.name;
      setError({ key: invalidKey, message: `${name ? `${name}: ` : ''}${e instanceof Error ? e.message : 'Check the configuration format.'}` });
    } finally { setSaving(false); }
  }
  const field = (key: string, label: string, options: { type?: string; placeholder?: string; min?: number; max?: number; step?: number | 'any'; required?: boolean; hint?: string } = {}) => <label className="field" key={key}>
    <span>{label}</span><input name={key} type={options.type || 'text'} value={draft[key] ?? ''} placeholder={options.placeholder} min={options.min} max={options.max} step={options.step} required={options.required} autoComplete={options.type === 'password' ? 'new-password' : 'off'} onChange={e => set(key, options.type === 'number' ? (e.target.value === '' ? null : Number(e.target.value)) : e.target.value || null)} />
    {options.hint && <small>{options.hint}</small>}
  </label>;
  const imageField = (sampling: SamplingField) => <label className="field" key={sampling.key}>
    <span>{sampling.label}</span>
    <input name={sampling.key} type="number" min={sampling.min} max={sampling.max} step={1} required
      value={profile?.sampling[sampling.key] ?? ''} aria-describedby={`${sampling.key}-hint`}
      onChange={event => {
        const images = event.target.value;
        updateProfile(current => ({
          sampling: { ...current.sampling, [sampling.key]: images },
          settings: { ...current.settings, [sampling.key]: samplingFrames(images, sampling) },
        }));
      }}/>
  </label>;
  const resolutionField = (sampling: SamplingField, side: 'long' | 'short') => {
    const key = `${sampling.prefix}_grid_max_${side}_side`;
    const label = `Max ${side === 'long' ? 'Long' : 'Short'} Edge (px)`;
    return <label className="field" key={key}>
      <span>{label}</span><input name={key} type="number" {...SAMPLING_RESOLUTION_LIMITS} step={1} required
        value={draft[key] ?? ''} aria-label={`${sampling.name} ${label}`} aria-describedby={`${sampling.prefix}-resolution-hint`}
        onChange={event => set(key, event.target.value === '' ? null : Number(event.target.value))}/>
    </label>;
  };
  const visionDetailField = (sampling: SamplingField) => {
    const key = `${sampling.prefix}_vision_detail`;
    return <label className="field">
      <span>Visual Detail</span><input name={key} type="text"
        value={visionDetailEnabled ? (draft[key] ?? '') : draft.api_mode === 'responses' ? 'auto' : ''} disabled={!visionDetailEnabled}
        aria-label={`${sampling.name} Visual Detail`} aria-describedby="vision-detail-hint"
        placeholder={visionDetailEnabled ? 'e.g. low, high, original, auto' : undefined}
        autoComplete="off" spellCheck={false} onChange={event => set(key, event.target.value)}/>
    </label>;
  };
  const select = (key: string, label: string, choices: [string, string][]) => <label className="field" key={key}><span>{label}</span><select name={key} value={isAgentOverride(draft[key]) ? draft[key] : ''} onChange={e => set(key, e.target.value || null)}>{choices.map(([value, title]) => <option key={value} value={value} disabled={key === 'agent_model_name' && value === ''}>{title}</option>)}</select></label>;
  const toggle = (key: string, label: string, note: string) => <label className="toggle-row" key={key}><span><strong>{label}</strong><small>{note}</small></span><input name={key} type="checkbox" role="switch" aria-label={label} checked={Boolean(draft[key])} onChange={e => set(key, e.target.checked)} /><span className="switch" aria-hidden="true" /></label>;
  const inherited = (key: string, fallback = 'Model Default') => `Shared: ${isAgentOverride(draft[key]) ? draft[key] : fallback}`;
  const keyField = (key: ApiKeyField, label: string, fallback: string) => <div className="credential-field">
    {field(key, label, { type: 'password', placeholder: profile?.credentials?.[key] ? 'Saved — enter a new key to replace' : fallback,
      hint: profile?.credentials?.[key] ? 'Saved encrypted on this computer. Leave blank to keep it.' : 'Encrypted on this computer when you save. Kept after refresh.' })}
    {profile?.credentials?.[key] && <button type="button" className="text-button" aria-label={`Remove Saved ${label}`} onClick={() => updateProfile(current => {
      const credentials = { ...current.credentials }; delete credentials[key];
      return { credentials, settings: { ...current.settings, [key]: null } };
    })}>Remove Saved Key</button>}
  </div>;
  return <Modal title="API Settings" onClose={onClose} onRequestClose={() => { if (!saving) setClosing(true); }} closing={closing} className="api-settings-modal">
    <div className="profile-settings-layout" inert={saving || closing} aria-busy={saving}>
      <nav className="profile-list" aria-label="API Configurations">
        <div className="profile-list-heading"><h3>Configurations</h3><button type="button" className="icon-button" onClick={addConfiguration} aria-label="Add Configuration" title="Add Configuration"><Icon name="plus" size={17}/></button></div>
        <div className="profile-list-items">{drafts.map(item => <button type="button" key={item.id} className={`profile-list-item ${item.id === selectedId ? 'selected' : ''}`} aria-pressed={item.id === selectedId} onClick={() => selectConfiguration(item.id)}><Icon name="configuration" size={16}/><span><strong>{item.name || 'Untitled Configuration'}</strong><small>{item.settings.api_client_type === 'vllm' ? 'vLLM' : item.settings.api_client_type === 'azure_openai' ? 'Azure OpenAI' : 'OpenAI Compatible'}</small></span></button>)}</div>
        <div className="profile-mobile-select"><select aria-label="Configuration" value={selectedId} onChange={event => selectConfiguration(event.target.value)}>{!drafts.length && <option value="">No Configurations</option>}{drafts.map(item => <option value={item.id} key={item.id}>{item.name || 'Untitled Configuration'}</option>)}</select></div>
        <p className="profile-list-note">Changes apply when you save.</p>
      </nav>
    <form ref={formRef} onSubmit={save} noValidate className="settings-form" onChange={event => {
      const control = event.target;
      if (error && (control instanceof HTMLInputElement || control instanceof HTMLSelectElement || control instanceof HTMLTextAreaElement) && control.name === error.key) setError(null);
    }}>
      {removed && <div className="profile-undo" role="status"><span>Removed {removed.profile.name}</span><button type="button" onClick={undoRemove}>Undo</button></div>}
      {profile && <nav className="settings-tabs" aria-label="Settings Sections">{[['connection', 'Connection'], ['agents', 'Agents'], ['runtime', 'Execution']].map(([key, name]) => <button type="button" key={key} className={key === tab ? 'active' : ''} onClick={() => switchTab(key)} aria-pressed={key === tab}>{name}</button>)}</nav>}
      <div ref={scrollRef} className="settings-scroll">
        {!profile ? <div className="profiles-empty"><h3>Add Your First Configuration</h3><p>Save a connection, agent models, and execution settings together.</p><button type="button" className="button" onClick={addConfiguration}><Icon name="plus" size={16}/>Add Configuration</button></div> : <div key={profile.id}>
        <section hidden={tab !== 'connection'} data-settings-tab="connection">
          <div className="profile-name-row"><label className="field"><span>Configuration Name</span><input name="profile_name" value={profile.name} maxLength={80} placeholder="e.g. Local vLLM" onChange={event => updateProfile({ name: event.target.value })}/></label><button type="button" className="icon-button profile-remove" onClick={removeConfiguration} aria-label={`Remove Configuration ${profile.name}`} title="Remove Configuration"><Icon name="trash" size={17}/></button></div>
          {presets.length > 0 && <details className="advanced profile-preset"><summary><span>Load A Model Preset</span><Icon name="chevron"/></summary><label className="field"><span>Model Preset</span><select value={presetId} onChange={e => applyPreset(e.target.value)}><option value="" disabled>Select A Preset…</option>{presets.map(p => <option key={p.id} value={p.id}>{presetDisplayName(p)}</option>)}</select><small>Replaces this configuration's connection, models, and execution settings. API keys are never loaded.</small></label></details>}
          <h3 className="section-label">Shared Connection</h3>
          <p className="helper">Both agents use this connection. Separate endpoints and keys are optional in Agents.</p>
          <div className="field-grid">{select('api_client_type', 'Provider', [['openai', 'OpenAI Compatible'], ['vllm', 'vLLM'], ['azure_openai', 'Azure OpenAI']])}{select('api_mode', 'API Protocol', [['responses', 'Responses'], ['chat_completions', 'Chat Completions']])}</div>
          {draft.api_client_type === 'vllm' && draft.api_mode === 'responses' && <p className="helper">Responses uses server response storage by default. Start vLLM with VLLM_ENABLE_RESPONSES_API_STORE=1; the bundled server scripts enable it.</p>}
          {draft.api_client_type === 'vllm' ? toggle('vllm_final_answer_format_constraint_enabled', 'Constrain Final Answer Format', 'Require a nonempty, single-line answer in <answer> tags during finalization. No character limit.') : null}
          {field('api_base_url', 'Base URL', { placeholder: 'http://127.0.0.1:8000/v1', hint: 'The base address of your model API.' })}
          {keyField('api_key', 'API Key', 'Use server OPENAI_API_KEY if empty')}
          {draft.api_client_type === 'azure_openai' && draft.api_mode === 'chat_completions' && field('api_version', 'Azure API Version', { placeholder: 'API version for your deployment' })}
          <details className="advanced"><summary><span>Extra Headers</span><Icon name="chevron" /></summary><label className="field"><span>Extra Headers (JSON)</span><textarea name="api_extra_headers" rows={3} value={headers} onChange={e => setHeaders(e.target.value)} spellCheck={false} /><small>Shared by both agents. Kept for this session only.</small></label></details>
          <button type="button" className="settings-next" onClick={() => switchTab('agents')}>Configure Models In Agents<Icon name="arrow" size={15} /></button>
        </section>
        <section hidden={tab !== 'agents'} data-settings-tab="agents">
          <h3 className="section-label">Shared Model Settings</h3>
          <p className="helper">Both agents use these settings unless customized below.</p>
          {field('agent_model_name', 'Shared Model', { placeholder: 'e.g. Qwen/Qwen3.6-27B', hint: 'Model or deployment ID. Both agents use it unless customized below.' })}
          <div className="field-grid">
            {select('agent_reasoning_effort', 'Reasoning Effort', [['', 'Model Default'], ...efforts])}
            {select('prompt_mode', 'Prompt Mode', [['legacy', 'Legacy'], ['latest', 'Latest']])}
          </div>
          <p className="helper">{draft.prompt_mode === 'latest'
            ? 'Prompts use Orchestrator, Executor, coverage, and detail.'
            : 'Prompts use Main Agent, sub-agent, skim, and focus.'}</p>
          {draft.api_client_type !== 'vllm' && <label className="toggle-row">
            <span><strong>Return Reasoning</strong><small>{draft.api_mode === 'responses' ? 'Request reasoning from both agents. Requires model support.' : 'Select Responses in Connection to request reasoning.'}</small></span>
            <input name="responses_reasoning_summary" type="checkbox" role="switch" aria-label="Return Reasoning" disabled={draft.api_mode !== 'responses'} checked={draft.api_mode === 'responses' && isAgentOverride(draft.responses_reasoning_summary)} onChange={e => set('responses_reasoning_summary', e.target.checked ? 'detailed' : null)} /><span className="switch" aria-hidden="true" />
          </label>}
          {field('agent_max_output_tokens', 'Max Output Tokens Per Request', { type: 'number', min: 1, max: 262144, required: true })}
          <details className="advanced"><summary><span>Extra Request Parameters</span><Icon name="chevron" /></summary><label className="field"><span>Shared Request Parameters (JSON)</span><textarea name="api_extra_body" rows={5} value={extra} onChange={e => setExtra(e.target.value)} spellCheck={false} /><small>{draft.api_client_type === 'vllm' ? 'vLLM sampling and chat-template parameters apply to both Responses and Chat Completions. Responses does not support nonzero min_p.' : 'Provider-specific Chat Completions parameters.'} Kept for this session only.</small></label></details>
          <div className="agent-overrides-heading"><h3 className="section-label">Per-Agent Customization</h3><span>Optional</span></div>
          <div className="agent-overrides">
            {agents.map(({ role, name, description }) => {
              const customized = hasAgentOverrides({ ...draft, [`${role}_api_extra_body`]: agentExtra[role].trim() }, role) || !!profile?.credentials?.[`${role}_api_key`];
              const model = String(effectiveAgentValue(draft, role, 'model_name') || 'No Shared Model Set');
              return <details className="agent-override" key={role}>
                <summary><span className="agent-summary"><strong>{name}</strong><span className="agent-model-summary" title={model}>{model}</span></span><span className={`agent-config-state ${customized ? 'custom' : ''}`}>{customized ? 'Customized' : 'Using Shared Settings'}</span><Icon name="chevron" size={16} /></summary>
                <div className="agent-override-body">
                  <p className="helper">{description} Empty fields inherit the shared settings.</p>
                  {field(`${role}_model_name`, `${name} Model`, { placeholder: inherited('agent_model_name', 'No Model Set') })}
                  {field(`${role}_max_output_tokens`, 'Max Output Tokens', { type: 'number', min: 1, max: 262144, placeholder: inherited('agent_max_output_tokens') })}
                  {select(`${role}_reasoning_effort`, 'Reasoning Effort', [['', `Inherit · ${isAgentOverride(draft.agent_reasoning_effort) ? draft.agent_reasoning_effort : 'Model Default'}`], ...efforts])}
                  <details className="advanced"><summary><span>Separate Connection</span><span className="agent-detail-status">{profile?.credentials?.[`${role}_api_key`] || ['api_base_url', 'api_key', 'api_version'].some(key => isAgentOverride(draft[`${role}_${key}`])) ? 'Customized' : 'Shared'}</span><Icon name="chevron" /></summary>
                    <p className="helper">Provider and protocol follow Connection. Each empty field uses its shared value.</p>
                    {field(`${role}_api_base_url`, `${name} Base URL`, { placeholder: inherited('api_base_url', 'No Base URL Set') })}
                    {keyField(`${role}_api_key`, `${name} API Key`, 'Use shared API key')}
                    {draft.api_client_type === 'azure_openai' && draft.api_mode === 'chat_completions' && field(`${role}_api_version`, `${name} Azure API Version`, { placeholder: inherited('api_version', 'Provider Default') })}
                  </details>
                  <details className="advanced"><summary><span>Extra Request Parameters</span><span className="agent-detail-status">{isAgentOverride(agentExtra[role].trim()) ? 'Customized' : 'Shared'}</span><Icon name="chevron" /></summary>
                    <label className="field"><span>{name} Request Parameters (JSON)</span><textarea name={`${role}_api_extra_body`} rows={4} value={agentExtra[role]} placeholder="Leave empty to use shared parameters" onChange={e => setAgentExtra(prev => ({ ...prev, [role]: e.target.value }))} spellCheck={false}/><small>Empty or null inherits shared parameters. An object replaces them, including an empty object. Kept for this session only.</small></label>
                  </details>
                  <button type="button" className="settings-inherit" disabled={!customized} onClick={e => {
                    updateProfile(current => {
                      const credentials = { ...current.credentials }; delete credentials[`${role}_api_key`];
                      return { settings: inheritAgentDefaults(current.settings, role), credentials };
                    });
                    setAgentExtra(prev => ({ ...prev, [role]: '' })); setError(null);
                    const details = e.currentTarget.closest('details')!;
                    details.open = false; details.querySelector('summary')?.focus();
                  }}><Icon name="reset" size={14} />Use Shared Settings</button>
                </div>
              </details>;
            })}
          </div>
        </section>
        <section hidden={tab !== 'runtime'} data-settings-tab="runtime">
          <h3 className="section-label">Execution Budget</h3><div className="field-grid">{field('main_agent_max_steps', 'Max Reasoning Rounds', { type: 'number', min: 1, max: 64, required: true })}{field('inspect_video_max_workers', 'Parallel Executors', { type: 'number', min: 1, required: true })}{field('api_request_timeout_seconds', 'Request Timeout (Seconds)', { type: 'number', min: 1, max: 7200, required: true })}{field('api_max_retries', 'Max Retries', { type: 'number', min: 0, max: 20, required: true })}{field('main_agent_max_tool_calls', 'Max Tool Calls', { type: 'number', min: 1, max: 256, required: true })}{field('inspect_video_max_ranges', 'Max Intervals Per Call', { type: 'number', min: 1, max: 64, required: true })}</div>
          <h3 className="section-label">Video Sampling</h3>
          <p className="helper">Set image budgets and resolution limits for each sampling mode. Edge limits apply to the whole grid, or to the individual frame in Detail.</p>
          {SAMPLING_FIELDS.map(sampling => {
            const resolution = samplingCellResolution(draft, sampling);
            return <div className="sampling-group" role="group" aria-label={`${sampling.name} Sampling`} key={sampling.key}>
              <div className="sampling-fields">{imageField(sampling)}{visionDetailField(sampling)}{resolutionField(sampling, 'long')}{resolutionField(sampling, 'short')}</div>
              <small className="sampling-budget-hint" id={`${sampling.key}-hint`}><span>{draft[sampling.key] != null ? `${draft[sampling.key]} frames · ` : ''}{sampling.rows * sampling.cols} {sampling.rows * sampling.cols === 1 ? 'frame' : 'frames'} per image</span>{sampling.rows * sampling.cols > 1 && <> <span>({sampling.rows} × {sampling.cols} grid)</span></>}</small>
              <small className="sampling-resolution-hint" id={`${sampling.prefix}-resolution-hint`}>{resolution ? `${sampling.rows * sampling.cols === 1 ? 'Frame' : 'Grid cell'}: ≈ ${resolution.width} × ${resolution.height} px at 16:9.` : 'Enter valid edge limits to preview the frame resolution.'}</small>
            </div>;
          })}
          <p className="helper" id="vision-detail-hint">{visionDetailEnabled
            ? 'Enter a detail value supported by your model and service, such as low, high, original, or auto. Leave empty to use the service default.'
            : draft.api_mode === 'responses'
              ? 'vLLM Responses uses a fixed auto value for Visual Detail.'
              : 'vLLM Chat Completions leaves Visual Detail empty and does not send it.'}</p>
          <p className="helper">Sizes are estimates for 16:9 video. Other aspect ratios and reduced grids change the cell size; smaller source frames are never enlarged. Short videos or sampling-rate limits may produce fewer images.</p>
          {select('video_reader_backend', 'Video Decoder', [['torchcodec', 'TorchCodec'], ['pyav', 'PyAV'], ['decord', 'Decord']])}
          <p className="helper">Choose an installed decoder. The workbench defaults to TorchCodec.</p>
        </section>
        </div>}
      </div>
      {error && <p role="alert" className="form-error">{error.message}</p>}
      <footer className="modal-footer"><button type="button" className="button" disabled={!profile || saving} title="Reset This Configuration" onClick={() => { replaceDraft({ ...DEFAULT_SETTINGS }); setPresetId(''); switchTab('connection'); }}><Icon name="reset"/>Reset</button><button type="submit" className="button primary" disabled={saving}><Icon name="check"/>{saving ? 'Saving…' : 'Save Settings'}</button></footer>
    </form>
    </div>
  </Modal>;
}
