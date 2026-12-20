import { DEFAULT_SETTINGS } from './settings.ts';
import type { Settings } from './settings.ts';
import { validateSamplingResolution, validateSamplingVisionDetail } from './sampling.ts';

export const API_KEY_FIELDS = ['api_key', 'main_agent_api_key', 'sub_agent_api_key'] as const;
export type ApiKeyField = typeof API_KEY_FIELDS[number];
export type CredentialRefs = Partial<Record<ApiKeyField, string>>;
export type ApiProfile = { id: string; name: string; settings: Settings; credentials?: CredentialRefs };
export type ProfileStore = { version: 2; activeId: string; profiles: ApiProfile[]; pendingCredentialDeletes?: string[] };
export const PROFILES_KEY = 'videopus:profiles:v2';

export type StorageAccess = Pick<Storage, 'getItem' | 'setItem'>;
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const validReference = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
export const credentialReferences = (value: unknown): CredentialRefs => object(value) ? Object.fromEntries(API_KEY_FIELDS.filter(key => validReference(value[key])).map(key => [key, value[key]])) : {};
const safeSettings = (settings: Settings) => Object.fromEntries(Object.entries(settings).filter(([key]) => key in DEFAULT_SETTINGS && !key.endsWith('api_key') && !key.includes('extra_body') && key !== 'api_extra_headers'));

export function createProfile(name = 'New Configuration', settings: Settings = DEFAULT_SETTINGS): ApiProfile {
  return { id: crypto.randomUUID(), name, settings: structuredClone(settings) };
}

export function loadProfiles(storage: StorageAccess = localStorage): ProfileStore {
  try {
    const data: unknown = JSON.parse(storage.getItem(PROFILES_KEY) || 'null');
    if (object(data) && data.version === 2 && Array.isArray(data.profiles)) {
      const ids = new Set<string>();
      const profiles: ApiProfile[] = data.profiles.flatMap(value => {
        if (!object(value) || typeof value.id !== 'string' || !value.id || ids.has(value.id) || typeof value.name !== 'string' || !object(value.settings)) return [];
        ids.add(value.id);
        const settings = { ...DEFAULT_SETTINGS, ...safeSettings(value.settings) };
        settings.agent_model_name = typeof settings.agent_model_name === 'string' ? settings.agent_model_name.trim() : '';
        return [{ id: value.id, name: value.name.trim() || 'Untitled Configuration', settings, credentials: credentialReferences(value.credentials) }];
      });
      return { version: 2, profiles, activeId: profiles.some(p => p.id === data.activeId) ? String(data.activeId) : profiles[0]?.id || '',
        ...(Array.isArray(data.pendingCredentialDeletes) && data.pendingCredentialDeletes.length ? { pendingCredentialDeletes: data.pendingCredentialDeletes.filter(validReference) } : {}) };
    }
  } catch { /* Recover from an unavailable or malformed profile store. */ }
  const profile = createProfile('Default');
  return { version: 2, activeId: profile.id, profiles: [profile] };
}

export function saveProfiles(store: ProfileStore, storage: StorageAccess = localStorage): void {
  storage.setItem(PROFILES_KEY, JSON.stringify({ version: 2, activeId: store.activeId,
    pendingCredentialDeletes: store.pendingCredentialDeletes?.filter(validReference),
    profiles: store.profiles.map(profile => ({ id: profile.id, name: profile.name,
      settings: safeSettings(profile.settings), credentials: credentialReferences(profile.credentials) })) }));
}

export function selectProfile(store: ProfileStore, profileId: string): ProfileStore {
  if (!store.profiles.some(item => item.id === profileId)) return store;
  return { ...store, activeId: profileId };
}

export function removeProfile<T extends ApiProfile>(store: { version: 2; activeId: string; profiles: T[] }, id: string) {
  const profiles = store.profiles.filter(profile => profile.id !== id);
  return { ...store, profiles, activeId: store.activeId === id ? profiles[0]?.id || '' : store.activeId };
}

export function validateProfile(profile: ApiProfile): { key: string; message: string } | null {
  if (!profile.name.trim()) return { key: 'profile_name', message: 'Enter a configuration name.' };
  for (const key of ['api_base_url', 'main_agent_api_base_url', 'sub_agent_api_base_url']) {
    const value = profile.settings[key];
    if (!value) continue;
    try {
      const url = new URL(value);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error();
    } catch { return { key, message: 'Enter an HTTP(S) Base URL without credentials, query parameters, or fragments.' }; }
  }
  const workers = profile.settings.inspect_video_max_workers;
  if (!Number.isInteger(workers) || workers < 1) return { key: 'inspect_video_max_workers', message: 'Enter a positive whole number.' };
  const bounds: Record<string, [number, number]> = {
    main_agent_max_steps: [1, 64], main_agent_max_tool_calls: [1, 256],
    inspect_video_max_ranges: [1, 64], overview_num_frames: [1, 2048], focus_num_frames: [2, 256],
    skim_num_frames: [12, 512], api_request_timeout_seconds: [1, 7200], api_max_retries: [0, 20],
    agent_max_output_tokens: [1, 262144], main_agent_max_output_tokens: [1, 262144], sub_agent_max_output_tokens: [1, 262144],
  };
  for (const [key, [min, max]] of Object.entries(bounds)) {
    const value = profile.settings[key];
    if (value == null && (key === 'main_agent_max_output_tokens' || key === 'sub_agent_max_output_tokens')) continue;
    if (!Number.isInteger(value) || value < min || value > max) return { key, message: `Enter a whole number between ${min} and ${max}.` };
  }
  return validateSamplingResolution(profile.settings) || validateSamplingVisionDetail(profile.settings);
}
