export type ContextMode = 'fresh' | 'continue';
export const DEFAULT_CONTEXT_MODE: ContextMode = 'continue';
export type TaskVideo = { runId: string; name: string; size: number; url: string };

export function questionSource(uploadId: string | null, video: TaskVideo | null, mode: ContextMode, name?: string) {
  // A replacement video always starts fresh, even if a prior task was continued.
  if (uploadId) return { upload_id: uploadId, video_name: name, context_mode: 'fresh' as const };
  if (!video) throw new Error('Please select a video first.');
  return { source_run_id: video.runId, context_mode: mode };
}
