import type { ApiProfile } from './profiles.ts';
import { DEFAULT_SETTINGS } from './settings.ts';

export type RunConfiguration = { id: string; name: string; profile?: ApiProfile };

export function captureConfiguration(profile?: ApiProfile): RunConfiguration {
  const snapshot = structuredClone(profile || { id: '', name: 'Configuration', settings: DEFAULT_SETTINGS });
  return { id: snapshot.id, name: snapshot.name, profile: snapshot };
}

export function restoreConfiguration(value: unknown, fallback: RunConfiguration): RunConfiguration {
  if (!value || typeof value !== 'object' || !('id' in value) || typeof value.id !== 'string'
    || !('name' in value) || typeof value.name !== 'string') return fallback;
  return { id: value.id, name: value.name };
}

export function configurationRequest(configuration: RunConfiguration) {
  // Accepted runs resolve their encrypted snapshot on the server. Until a
  // snapshot exists, requests carry the captured profile.
  return configuration.profile ? {
    configuration: { id: configuration.id, name: configuration.name },
    settings: configuration.profile.settings, credential_refs: configuration.profile.credentials,
  } : {};
}
