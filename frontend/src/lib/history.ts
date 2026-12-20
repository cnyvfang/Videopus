export type SavedRun = {
  id: string; question: string; answer: string; completed_at: number | null;
  started_at: number; updated_at: number; status: 'running' | 'completed' | 'failed' | 'cancelled';
  tokens?: number; calls?: number; canvas_url: string; run_url: string;
  conversation_id?: string; turn_count?: number;
};

export const historyStatus = { running: 'Running', completed: 'Completed', failed: 'Failed', cancelled: 'Stopped' };
