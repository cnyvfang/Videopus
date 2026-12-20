export type ToolMode = 'auto' | 'disabled' | 'forced';

export const TOOL_MODES: { value: ToolMode; label: string; suggestion: string }[] = [
  { value: 'auto', label: 'Auto', suggestion: 'Recommended for most questions. Let the model decide whether to inspect more video.' },
  { value: 'disabled', label: 'Disabled', suggestion: 'Recommended for whole-video summaries. Answer from sampled frames or existing context without additional video inspections.' },
  { value: 'forced', label: 'Force', suggestion: 'For precise details or verification. Inspect the video with a tool before answering.' },
];

export function restoreToolMode(value: unknown): ToolMode {
  return value === 'disabled' || value === 'forced' ? value : 'auto';
}

export function toolModePlaceholder(mode: ToolMode, continuing: boolean): string {
  const introduction = continuing ? 'Ask a follow-up.' : 'Ask about your video.';
  return `${introduction} ${TOOL_MODES.find(option => option.value === mode)!.suggestion}`;
}
