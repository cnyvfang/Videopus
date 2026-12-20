// Web sampling uses the fixed layouts in videopus/resources/general.yaml.
// The API and saved configurations continue to store canonical frame budgets.
export const SAMPLING_FIELDS = [
  { key: 'overview_num_frames', prefix: 'overview', name: 'Global Sampling', label: 'Global Sampling Images', rows: 3, cols: 2, min: 1, max: 341 },
  { key: 'skim_num_frames', prefix: 'skim', name: 'Coverage', label: 'Coverage Images', rows: 2, cols: 2, min: 3, max: 128 },
  { key: 'focus_num_frames', prefix: 'focus', name: 'Detail', label: 'Detail Images', rows: 1, cols: 1, min: 2, max: 256 },
] as const;
export type SamplingField = typeof SAMPLING_FIELDS[number];
export type SamplingKey = SamplingField['key'];
export type SamplingDraft = Record<SamplingKey, string>;
export const SAMPLING_RESOLUTION_LIMITS = { min: 64, max: 8192 } as const;

export function canConfigureVisionDetail(provider: unknown): boolean {
  // Model and deployment IDs are opaque, including aliases used by API gateways.
  // This allows configuration; the endpoint determines which levels it supports.
  return ['openai', 'azure_openai'].includes(String(provider).trim().toLowerCase());
}

export function validateSamplingVisionDetail(settings: Record<string, unknown>) {
  for (const field of SAMPLING_FIELDS) {
    const key = `${field.prefix}_vision_detail`;
    if (settings[key] !== null && typeof settings[key] !== 'string') {
      return { key, message: `${field.name}: enter a visual detail string or leave it empty.` };
    }
  }
  return null;
}

export function validateSamplingResolution(settings: Record<string, unknown>) {
  const { min, max } = SAMPLING_RESOLUTION_LIMITS;
  for (const field of SAMPLING_FIELDS) {
    for (const side of ['long', 'short']) {
      const key = `${field.prefix}_grid_max_${side}_side`;
      const value = settings[key];
      if (typeof value !== 'number' || !Number.isInteger(value) || value < min || value > max) {
        return { key, message: `${field.name} ${side} edge: enter a whole number between ${min} and ${max} pixels.` };
      }
    }
    if (Number(settings[`${field.prefix}_grid_max_short_side`]) > Number(settings[`${field.prefix}_grid_max_long_side`])) {
      return { key: `${field.prefix}_grid_max_short_side`, message: `${field.name}: the short edge cannot exceed the long edge.` };
    }
  }
  return null;
}

// Estimate full-grid cell dimensions for a sufficiently large 16:9 source.
// The runtime preserves aspect ratio and only downsizes, so small source frames
// and grids reduced for short videos can have different output dimensions.
export function samplingCellResolution(settings: Record<string, unknown>, field: SamplingField) {
  const long = settings[`${field.prefix}_grid_max_long_side`];
  const short = settings[`${field.prefix}_grid_max_short_side`];
  const { min, max } = SAMPLING_RESOLUTION_LIMITS;
  if (typeof long !== 'number' || typeof short !== 'number' || !Number.isInteger(long) || !Number.isInteger(short)
    || long < min || long > max || short < min || short > long) return null;
  const width = 16 * field.cols, height = 9 * field.rows;
  const scale = Math.min(long / Math.max(width, height), short / Math.min(width, height));
  return { width: Math.round(Math.round(width * scale) / field.cols), height: Math.round(Math.round(height * scale) / field.rows) };
}

export function samplingImageCount(frames: unknown, field: SamplingField): string {
  if (typeof frames !== 'number' || !Number.isFinite(frames) || frames <= 0) return '';
  const images = frames / (field.rows * field.cols);
  // Overview uses complete grids; Coverage pads the final partial grid.
  return String(Math.max(1, field.key === 'overview_num_frames' ? Math.floor(images) : Math.ceil(images)));
}

export function samplingDraft(settings: Record<string, unknown>): SamplingDraft {
  return Object.fromEntries(SAMPLING_FIELDS.map(field => [field.key, samplingImageCount(settings[field.key], field)])) as SamplingDraft;
}

export function samplingFrames(images: string, field: SamplingField): number | null {
  const count = images.trim() ? Number(images) : NaN;
  if (!Number.isInteger(count) || count < field.min || count > field.max) return null;
  return count * field.rows * field.cols;
}

export function validateSamplingDraft(draft: SamplingDraft) {
  for (const field of SAMPLING_FIELDS) {
    if (samplingFrames(draft[field.key], field) === null) {
      return { key: field.key, message: `${field.label}: enter a whole number between ${field.min} and ${field.max}.` };
    }
  }
  return null;
}
