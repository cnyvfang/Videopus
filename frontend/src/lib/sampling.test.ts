import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { SAMPLING_FIELDS, canConfigureVisionDetail, samplingCellResolution, samplingDraft, samplingFrames, validateSamplingDraft } from './sampling.ts';
import { DEFAULT_SETTINGS } from './settings.ts';
import { createProfile, loadProfiles, saveProfiles, validateProfile } from './profiles.ts';
import { captureConfiguration, configurationRequest } from './runConfiguration.ts';

test('sampling images convert through the runtime grid layouts', () => {
  const runtime = readFileSync(new URL('../../../videopus/resources/general.yaml', import.meta.url), 'utf8');
  for (const field of SAMPLING_FIELDS) {
    const prefix = field.key.replace('_num_frames', '');
    assert.equal(Number(runtime.match(new RegExp(`^${prefix}_grid_rows: (\\d+)`, 'm'))?.[1]), field.rows);
    assert.equal(Number(runtime.match(new RegExp(`^${prefix}_grid_cols: (\\d+)`, 'm'))?.[1]), field.cols);
    assert.match(runtime, new RegExp(`^${prefix}_grid_aspect_aware: false`, 'm'));
    assert.equal(DEFAULT_SETTINGS[`${prefix}_vision_detail`], runtime.match(new RegExp(`^${prefix}_vision_detail: (\\w+)`, 'm'))?.[1]);
    for (const side of ['long', 'short']) {
      const key = `${prefix}_grid_max_${side}_side`;
      assert.equal(DEFAULT_SETTINGS[key], Number(runtime.match(new RegExp(`^${key}: (\\d+)`, 'm'))?.[1]));
    }
  }
  const draft = samplingDraft(DEFAULT_SETTINGS);
  assert.deepEqual(draft, { overview_num_frames: '64', skim_num_frames: '16', focus_num_frames: '16' });
  assert.equal(validateSamplingDraft(draft), null);
  assert.deepEqual(SAMPLING_FIELDS.map(field => samplingFrames(draft[field.key], field)), [384, 64, 16]);
  assert.deepEqual(SAMPLING_FIELDS.map(field => samplingFrames('10', field)), [60, 40, 10]);
});

test('image budgets reject blanks, fractions and out-of-range counts before conversion', () => {
  for (const field of SAMPLING_FIELDS) {
    for (const input of ['', ' ', '1.5', 'NaN', 'Infinity', '-1', String(field.min - 1), String(field.max + 1)]) {
      assert.equal(samplingFrames(input, field), null, `${field.label}: ${input}`);
      const issue = validateSamplingDraft({ ...samplingDraft(DEFAULT_SETTINGS), [field.key]: input });
      assert.equal(issue?.key, field.key);
      assert.match(issue!.message, /Images: enter a whole number/);
    }
    const min = samplingFrames(String(field.min), field)!;
    const max = samplingFrames(String(field.max), field)!;
    assert.equal(validateProfile(createProfile('Minimum', { ...DEFAULT_SETTINGS, [field.key]: min })), null);
    assert.equal(validateProfile(createProfile('Maximum', { ...DEFAULT_SETTINGS, [field.key]: max })), null);
  }
});

test('opening frame budgets preserves partial grids and frame settings', () => {
  const settings = { ...DEFAULT_SETTINGS, overview_num_frames: 2048, skim_num_frames: 65, focus_num_frames: 3 };
  const original = structuredClone(settings);
  const draft = samplingDraft(settings);
  assert.deepEqual(draft, { overview_num_frames: '341', skim_num_frames: '17', focus_num_frames: '3' });
  assert.equal(validateSamplingDraft(draft), null);
  assert.deepEqual(settings, original);
  assert.equal(samplingDraft({ ...settings, overview_num_frames: 1 }).overview_num_frames, '1');
});

test('edited image budgets persist as frame settings and reopen as image counts', () => {
  const items = new Map<string, string>();
  const storage = { getItem: (key: string) => items.get(key) ?? null, setItem: (key: string, value: string) => items.set(key, value), removeItem: (key: string) => items.delete(key) };
  const settings = { ...DEFAULT_SETTINGS, ...Object.fromEntries(SAMPLING_FIELDS.map(field => [field.key, samplingFrames('10', field)])) };
  const profile = createProfile('Sampling', settings);
  saveProfiles({ version: 2, activeId: profile.id, profiles: [profile] }, storage);
  const restored = loadProfiles(storage).profiles[0].settings;
  assert.deepEqual(SAMPLING_FIELDS.map(field => restored[field.key]), [60, 40, 10]);
  assert.deepEqual(samplingDraft(restored), { overview_num_frames: '10', skim_num_frames: '10', focus_num_frames: '10' });
});

test('cell previews fit both grid edge limits and follow each mode layout', () => {
  assert.deepEqual(SAMPLING_FIELDS.map(field => samplingCellResolution(DEFAULT_SETTINGS, field)), [
    { width: 256, height: 144 }, { width: 455, height: 256 }, { width: 910, height: 512 },
  ]);
  const edited = { ...DEFAULT_SETTINGS, overview_grid_max_long_side: 1024, overview_grid_max_short_side: 768,
    skim_grid_max_long_side: 1536, skim_grid_max_short_side: 1024, focus_grid_max_long_side: 1280, focus_grid_max_short_side: 720 };
  assert.deepEqual(SAMPLING_FIELDS.map(field => samplingCellResolution(edited, field)), [
    { width: 455, height: 256 }, { width: 768, height: 432 }, { width: 1280, height: 720 },
  ]);
});

test('invalid resolution values and inverted edges cannot be saved or previewed', () => {
  for (const field of SAMPLING_FIELDS) {
    for (const side of ['long', 'short']) {
      const key = `${field.prefix}_grid_max_${side}_side`;
      for (const value of [null, '', '512', 0, 63, 8193, 512.5, NaN, Infinity]) {
        const settings = { ...DEFAULT_SETTINGS, [key]: value };
        assert.equal(validateProfile(createProfile('Invalid', settings))?.key, key);
        assert.equal(samplingCellResolution(settings, field), null);
      }
    }
    const shortKey = `${field.prefix}_grid_max_short_side`;
    const settings = { ...DEFAULT_SETTINGS, [`${field.prefix}_grid_max_long_side`]: 512, [shortKey]: 1024 };
    assert.equal(validateProfile(createProfile('Invalid', settings))?.key, shortKey);
    assert.equal(samplingCellResolution(settings, field), null);
  }
});

test('resolution settings survive storage and enter the immutable run configuration', () => {
  const items = new Map<string, string>();
  const storage = { getItem: (key: string) => items.get(key) ?? null, setItem: (key: string, value: string) => items.set(key, value), removeItem: (key: string) => items.delete(key) };
  const settings = { ...DEFAULT_SETTINGS, overview_grid_max_long_side: 1024, overview_grid_max_short_side: 768,
    skim_grid_max_long_side: 1536, skim_grid_max_short_side: 1024, focus_grid_max_long_side: 1280, focus_grid_max_short_side: 720 };
  const profile = createProfile('Resolution', settings);
  saveProfiles({ version: 2, activeId: profile.id, profiles: [profile] }, storage);
  const restored = loadProfiles(storage).profiles[0];
  assert.equal(validateProfile(restored), null);
  const request = configurationRequest(captureConfiguration(restored));
  for (const field of SAMPLING_FIELDS) for (const side of ['long', 'short']) {
    const key = `${field.prefix}_grid_max_${side}_side`;
    assert.equal(restored.settings[key], settings[key]);
    assert.equal(request.settings?.[key], settings[key]);
  }
});

test('profiles with missing resolution settings acquire the runtime defaults', () => {
  const settings = Object.fromEntries(Object.entries(DEFAULT_SETTINGS).filter(([key]) => !key.includes('_grid_max_')));
  const profile = createProfile('Legacy', settings);
  const storage = { getItem: () => JSON.stringify({ version: 2, activeId: profile.id, profiles: [profile] }), setItem: () => {}, removeItem: () => {} };
  const restored = loadProfiles(storage).profiles[0];
  assert.equal(validateProfile(restored), null);
  for (const field of SAMPLING_FIELDS) for (const side of ['long', 'short']) {
    const key = `${field.prefix}_grid_max_${side}_side`;
    assert.equal(restored.settings[key], DEFAULT_SETTINGS[key]);
  }
});

test('visual detail strings and empty values persist per mode and enter run snapshots', () => {
  const items = new Map<string, string>();
  const storage = { getItem: (key: string) => items.get(key) ?? null, setItem: (key: string, value: string) => items.set(key, value), removeItem: (key: string) => items.delete(key) };
  for (const field of SAMPLING_FIELDS) for (const detail of ['low', 'high', 'original', 'auto', 'provider-Custom', '', null]) {
    const key = `${field.prefix}_vision_detail`;
    const profile = createProfile('Vision', { ...DEFAULT_SETTINGS, [key]: detail });
    assert.equal(validateProfile(profile), null);
    saveProfiles({ version: 2, activeId: profile.id, profiles: [profile] }, storage);
    const restored = loadProfiles(storage).profiles[0];
    assert.equal(restored.settings[key], detail);
    assert.equal(configurationRequest(captureConfiguration(restored)).settings?.[key], detail);
    for (const other of SAMPLING_FIELDS.filter(item => item !== field)) {
      assert.equal(restored.settings[`${other.prefix}_vision_detail`], DEFAULT_SETTINGS[`${other.prefix}_vision_detail`]);
    }
  }
});

test('non-string visual detail values cannot be saved', () => {
  for (const field of SAMPLING_FIELDS) for (const detail of [undefined, true, 1, {}, []]) {
    const key = `${field.prefix}_vision_detail`;
    assert.equal(validateProfile(createProfile('Invalid', { ...DEFAULT_SETTINGS, [key]: detail }))?.key, key);
  }
});

test('visual detail configuration follows the connection, without guessing model identity', () => {
  for (const provider of ['openai', 'azure_openai', ' OpenAI ', 'AZURE_OPENAI']) {
    assert.equal(canConfigureVisionDetail(provider), true, provider);
  }
  for (const provider of ['vllm', ' VLLM ', '', null, undefined, 'unknown']) {
    assert.equal(canConfigureVisionDetail(provider), false, String(provider));
  }
});
