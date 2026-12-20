import { api } from './api.ts';
import { API_KEY_FIELDS, credentialReferences, saveProfiles } from './profiles.ts';
import type { CredentialRefs, ProfileStore, StorageAccess } from './profiles.ts';

type Request = (path: string, options: RequestInit) => Promise<any>;
const allReferences = (store: ProfileStore) => store.profiles.flatMap(profile => Object.values(credentialReferences(profile.credentials)));
const connectionFields = ['api_client_type', 'api_base_url', 'main_agent_api_base_url', 'sub_agent_api_base_url', ...API_KEY_FIELDS];

// Persist new encrypted keys first, then browser references, then retire old keys.
// A failed browser save must never invalidate the previously saved credentials.
export async function persistProfileCredentials(next: ProfileStore, previous: ProfileStore, storage: StorageAccess = localStorage, request: Request = api): Promise<ProfileStore> {
  const profiles = next.profiles.map(profile => ({ id: profile.id, credentials: credentialReferences(profile.credentials),
    settings: Object.fromEntries(connectionFields.map(key => [key, profile.settings[key]])) }));
  let credentials: Record<string, CredentialRefs> = {};
  if (profiles.some(profile => Object.keys(profile.credentials).length || API_KEY_FIELDS.some(key => profile.settings[key]))) {
    const response = await request('/credentials', { method: 'POST', body: JSON.stringify({ profiles }) });
    credentials = response.credentials;
    if (!credentials || profiles.some(profile => API_KEY_FIELDS.some(key =>
      (profile.settings[key] || profile.credentials[key]) && !credentialReferences(credentials[profile.id])[key]
    ))) throw new Error('The server did not confirm saved API keys. Your previous configuration has been kept.');
  }
  const saved: ProfileStore = { ...next, profiles: next.profiles.map(profile => ({ ...profile,
    credentials: credentialReferences(credentials[profile.id]),
    settings: { ...profile.settings, api_key: '', main_agent_api_key: null, sub_agent_api_key: null },
  })) };
  const retained = new Set(allReferences(saved));
  const old = new Set(allReferences(previous));
  const pending = [...new Set([...(previous.pendingCredentialDeletes || []), ...old])].filter(ref => !retained.has(ref));
  if (pending.length) saved.pendingCredentialDeletes = pending;
  else delete saved.pendingCredentialDeletes;
  const remove = (references: string[]) => request('/credentials', { method: 'DELETE', body: JSON.stringify({ references }) });
  try { saveProfiles(saved, storage); }
  catch {
    const created = [...retained].filter(ref => !old.has(ref));
    if (created.length) await remove(created).catch(() => {});
    throw new Error('Could not save configurations in this browser. Free some local storage and retry.');
  }
  if (pending.length) {
    try {
      await remove(pending);
      const cleaned = { ...saved };
      delete cleaned.pendingCredentialDeletes;
      saveProfiles(cleaned, storage);
      return cleaned;
    } catch { /* Persist the cleanup queue so the next Save can retry. */ }
  }
  return saved;
}
