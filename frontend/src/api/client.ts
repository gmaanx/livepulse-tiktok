import type {
  AppConfig,
  ConfigBackupItem,
  DiagnosticsReport,
  EventLogEntry,
  OverviewSnapshot,
  Rule,
} from '../types';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const detail =
      typeof data === 'object' && data !== null && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export const api = {
  getOverview: () => request<OverviewSnapshot>('/api/overview'),
  getDiagnostics: () => request<DiagnosticsReport>('/api/diagnostics'),
  getConfig: () => request<AppConfig>('/api/config'),
  updateConfig: (config: AppConfig) =>
    request<AppConfig>('/api/config', { method: 'PUT', body: JSON.stringify(config) }),
  importConfig: (payload: unknown) =>
    request<AppConfig>('/api/config/import', { method: 'POST', body: JSON.stringify(payload) }),
  listBackups: () => request<ConfigBackupItem[]>('/api/config/backups'),
  createBackup: (label: string) =>
    request<ConfigBackupItem>('/api/config/backups', {
      method: 'POST',
      body: JSON.stringify({ label }),
    }),
  restoreBackup: (backupId: number) =>
    request<AppConfig>(`/api/config/restore/${backupId}`, { method: 'POST' }),

  connectTikTok: (username: string) =>
    request<{ status: string }>('/api/tiktok/connect', {
      method: 'POST',
      body: JSON.stringify({ username }),
    }),
  disconnectTikTok: () => request<{ status: string }>('/api/tiktok/disconnect', { method: 'POST' }),
  deviceHeartbeat: () => request('/api/device/heartbeat', { method: 'POST' }),

  manualMove: (
    channel: number,
    body: {
      target_angle: number;
      movement_duration_ms: number;
      hold_duration_ms?: number;
      return_angle?: number | null;
    }
  ) =>
    request<{ command_id: string; status: string }>(`/api/servos/${channel}/manual`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  emergencyStop: (reason = 'Operator triggered E-STOP from dashboard') =>
    request<{ emergency_stopped: boolean; pending_commands_cleared: number }>(
      '/api/safety/estop',
      { method: 'POST', body: JSON.stringify({ reason }) }
    ),
  resetEmergencyStop: (moveToSafe = true) =>
    request<{ emergency_stopped: boolean; safe_reset_commands_submitted: number }>(
      '/api/safety/reset',
      { method: 'POST', body: JSON.stringify({ move_to_safe: moveToSafe }) }
    ),

  listRules: () => request<Rule[]>('/api/rules'),
  saveRule: (rule: Rule) =>
    request<Rule>('/api/rules', { method: 'POST', body: JSON.stringify(rule) }),
  toggleRule: (id: string) => request<Rule>(`/api/rules/${encodeURIComponent(id)}/toggle`, { method: 'PATCH' }),
  deleteRule: (id: string) =>
    request<{ deleted: boolean }>(`/api/rules/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  validateRule: (rule: Rule) =>
    request<{ valid: boolean; errors: string[]; warnings: string[] }>('/api/rules/validate', {
      method: 'POST',
      body: JSON.stringify(rule),
    }),
  testRule: (rule: Rule, sample_event: Record<string, unknown>) =>
    request<{
      validation: { valid: boolean; errors: string[]; warnings: string[] };
      matched: boolean;
      actions: unknown[];
      skipped_reasons: Record<string, string>;
      evaluation_latency_ms: number;
      error?: string;
    }>('/api/rules/test', {
      method: 'POST',
      body: JSON.stringify({ rule, sample_event }),
    }),

  listEvents: (params: {
    limit?: number;
    event_type?: string;
    status?: string;
    channel?: string;
    search?: string;
  }) => {
    const q = new URLSearchParams();
    if (params.limit) q.set('limit', String(params.limit));
    if (params.event_type) q.set('event_type', params.event_type);
    if (params.status) q.set('status', params.status);
    if (params.channel) q.set('channel', params.channel);
    if (params.search) q.set('search', params.search);
    return request<EventLogEntry[]>(`/api/events?${q.toString()}`);
  },

  simEvent: (payload: Record<string, unknown>) =>
    request('/api/sim/event', { method: 'POST', body: JSON.stringify(payload) }),
  simStreak: (body: Record<string, unknown>) =>
    request('/api/sim/streak', { method: 'POST', body: JSON.stringify(body) }),
  simSimultaneous: () => request('/api/sim/simultaneous', { method: 'POST' }),
  simBurst: (body: { count: number; event_type: string; duplicate_ratio: number }) =>
    request('/api/sim/burst', { method: 'POST', body: JSON.stringify(body) }),
  simDuplicate: (payload: Record<string, unknown>, copies = 3) =>
    request('/api/sim/duplicate', { method: 'POST', body: JSON.stringify({ payload, copies }) }),
  simMcuFaults: (body: Record<string, unknown>) =>
    request('/api/sim/mcu-faults', { method: 'POST', body: JSON.stringify(body) }),
};
