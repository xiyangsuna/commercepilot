import { API_BASE, friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../../api';

/**
 * deep2-gap API 层：通知/导出/导入/店铺设置/备份/令牌/操作日志/接入状态。
 * 错误口径与全站一致：后端友好中文直显，其余映射友好提示，绝不外抛异常原文。
 */
export class GapError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'GapError';
    this.status = status;
  }
}

async function gapFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch {
    throw new GapError('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let detail = '';
    try {
      const data = (await response.json()) as {
        detail?: unknown; error?: { message?: unknown } | string;
      };
      const nested = data.error && typeof data.error === 'object'
        ? (data.error as { message?: unknown }).message : undefined;
      detail = String(nested ?? data.detail ?? (typeof data.error === 'string' ? data.error : ''));
    } catch { /* 非 JSON 走状态映射 */ }
    if (detail && isUserFacingMessage(detail)) {
      throw new GapError(detail.trim(), response.status);
    }
    console.warn('[gap] error detail suppressed for user:', path, response.status, detail);
    throw new GapError(statusFriendlyMessage(response.status), response.status);
  }
  return (await response.json()) as T;
}

export { friendlyError };

// ---- 类型 ----

export interface GapNotification {
  id: number; kind: string; title: string; body: string;
  domain: string; entity_ref: string; severity: string;
  created_at: string; read: boolean; read_at?: string | null;
}

export interface NotificationsResult {
  items: GapNotification[]; total: number; unread_count: number;
  kinds: { kind: string; n: number; unread: number }[];
  page: number; page_size: number; notice?: string | null;
}

export interface ExportJob {
  id: string; kind: string; kind_label: string; filename: string;
  row_count: number; status: string; created_by: string;
  created_at: string; downloaded_at?: string | null; download_count: number;
  filters: Record<string, string>;
}

export interface ExportsResult {
  items: ExportJob[]; total: number; notice?: string | null;
  kinds: { value: string; label: string }[];
}

export interface ImportPreview {
  target: string; target_label: string; headers: string[];
  mapping: Record<string, string>;
  fields: { field: string; label: string; required: boolean }[];
  total_rows: number; valid_rows: number; invalid_rows: number;
  preview: { row: number; mapped: Record<string, string>; errors: string[] }[];
  errors: { row: number; errors: string[] }[];
  unmapped_required: string[]; notice?: string | null;
}

export interface ImportCommitResult {
  batch_id: string; target: string; target_label: string;
  total_rows: number; valid_rows: number; invalid_rows: number;
  committed_rows: number; failed_rows: number;
  errors: { row: number; errors: string[] }[];
}

export interface ImportBatch {
  id: string; target: string; target_label: string; filename: string;
  total_rows: number; valid_rows: number; invalid_rows: number;
  committed_rows: number; created_by: string; created_at: string;
  errors: { row: number; errors: string[] }[];
}

export interface ShopSettings {
  settings: {
    shop_name: string; default_channel: string; timezone: string;
    currency: string; contact: string; announcement: string;
  };
  is_default: Record<string, boolean>;
  meta: Record<string, { updated_at?: string; updated_by?: string }>;
  options: { timezones: string[]; currencies: string[]; channels: string[] };
  notice?: string | null;
}

export interface ApiToken {
  id: number; name: string; masked: string; scopes: string;
  created_by: string; created_at: string; expires_at?: string | null;
  last_used_at?: string | null; status: string; status_label: string;
}

export interface BackupItem {
  id: number; filename: string; size_bytes: number; kind: string;
  created_at: string; note?: string;
}

export interface ActivityEvent {
  at: string; actor: string; action_label: string; detail: string; source: string;
}

export interface IntegrationItem {
  id: string; name: string; platform: string; status: string;
  impact: string; detail: string; config_entry: string; needs_key: boolean;
}

// ---- 时间口径：按店铺时区展示 ----

let cachedTimezone = 'Asia/Shanghai';

export function setShopTimezone(tz: string) {
  if (tz) cachedTimezone = tz;
}

export function formatShopTime(iso?: string | null): string {
  if (!iso) return '-';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat('zh-CN', {
      timeZone: cachedTimezone, year: 'numeric', month: '2-digit',
      day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(d);
  } catch {
    return d.toLocaleString('zh-CN');
  }
}

export function formatBytes(n?: number | null): string {
  if (n == null) return '-';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

// ---- 接口 ----

export const gapApi = {
  notifications: (params: { unread_only?: boolean; kind?: string; page?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.unread_only) q.set('unread_only', 'true');
    if (params.kind) q.set('kind', params.kind);
    q.set('page', String(params.page ?? 1));
    q.set('page_size', '30');
    return gapFetch<NotificationsResult>(`/api/gap/notifications?${q}`);
  },
  unreadCount: () => gapFetch<{ unread_count: number }>('/api/gap/notifications/unread-count'),
  markRead: (id: number) => gapFetch<{ changed: boolean }>(`/api/gap/notifications/${id}/read`, { method: 'POST' }),
  markAllRead: () => gapFetch<{ marked: number }>('/api/gap/notifications/read-all', { method: 'POST' }),

  exports: (kind = '') => gapFetch<ExportsResult>(`/api/gap/exports${kind ? `?kind=${kind}` : ''}`),
  createExport: (kind: string, filters: Record<string, string> = {}) =>
    gapFetch<{ id: string; filename: string; row_count: number; note?: string }>(
      '/api/gap/exports', { method: 'POST', body: JSON.stringify({ kind, filters }) }),
  downloadExport: async (id: string, filename: string) => {
    let response: Response;
    try {
      response = await fetch(`${API_BASE}/api/gap/exports/${id}/download`, { credentials: 'include' });
    } catch {
      throw new GapError('网络连接不稳定，请检查网络后重试');
    }
    if (!response.ok) throw new GapError(statusFriendlyMessage(response.status), response.status);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  },
  deleteExport: (id: string) => gapFetch(`/api/gap/exports/${id}`, { method: 'DELETE' }),

  importPreview: (target: string, csvText: string, mapping: Record<string, string> = {}) =>
    gapFetch<ImportPreview>('/api/gap/imports/preview', {
      method: 'POST', body: JSON.stringify({ target, csv_text: csvText, mapping }),
    }),
  importCommit: (target: string, csvText: string, mapping: Record<string, string>, filename: string) =>
    gapFetch<ImportCommitResult>('/api/gap/imports/commit', {
      method: 'POST', body: JSON.stringify({ target, csv_text: csvText, mapping, filename }),
    }),
  importBatches: () => gapFetch<{ items: ImportBatch[]; total: number; notice?: string | null; targets: { value: string; label: string }[] }>('/api/gap/imports/batches'),

  settings: () => gapFetch<ShopSettings>('/api/gap/settings'),
  updateSettings: (payload: Partial<ShopSettings['settings']>) =>
    gapFetch<ShopSettings>('/api/gap/settings', { method: 'PUT', body: JSON.stringify(payload) }),

  tokens: () => gapFetch<{ items: ApiToken[]; total: number; notice?: string | null }>('/api/gap/tokens'),
  createToken: (name: string, expiresDays: number) =>
    gapFetch<{ id: number; token: string; masked: string; expires_at: string; notice: string }>(
      '/api/gap/tokens', { method: 'POST', body: JSON.stringify({ name, expires_days: expiresDays }) }),
  revokeToken: (id: number) => gapFetch(`/api/gap/tokens/${id}`, { method: 'DELETE' }),

  backups: () => gapFetch<{ items: BackupItem[]; total: number; last_backup_at?: string | null; notice?: string | null }>('/api/gap/backups'),
  createBackup: () => gapFetch<BackupItem>('/api/gap/backups', { method: 'POST' }),
  restoreBackup: (filename: string, confirmFilename: string) =>
    gapFetch<{ restored: string; pre_restore_backup: string }>('/api/gap/backups/restore', {
      method: 'POST', body: JSON.stringify({ filename, confirm_filename: confirmFilename }),
    }),

  activity: (targetType: string, targetId = '', limit = 50) =>
    gapFetch<{ items: ActivityEvent[]; total: number; notice?: string | null; target_label: string }>(
      `/api/gap/activity?target_type=${targetType}&target_id=${encodeURIComponent(targetId)}&limit=${limit}`),

  integrations: () => gapFetch<{ items: IntegrationItem[]; total: number; needs_key_count: number; notice?: string | null }>('/api/gap/integrations/status'),
};
