// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { isUserFacingMessage, statusFriendlyMessage } from '../api';

// ---- 经营告警本地接口封装：相对路径 + credentials。
// 协调者合并 api.ts 后可替换为 api.* 方法（签名见模块汇报）。
export interface AlertCenterItem {
  id: number; rule_code: string; rule_label: string;
  level: string; level_label: string; domain: string; domain_label: string;
  title: string; detail: string; evidence: Record<string, unknown>;
  suggested_action: string; entity_ref: string; status: string;
  status_label: string; todo_ref: string | null;
  created_at: string; updated_at: string;
}
export interface AlertCenterList {
  items: AlertCenterItem[];
  summary: {
    total: number; open_high: number;
    by_status: Record<string, number>; by_level: Record<string, number>;
    by_domain: Record<string, number>;
  };
  rules: { code: string; label: string; domain: string; domain_label: string }[];
  notice: string | null;
}
export interface RuleReport {
  rule_code: string; rule_label: string; status: string;
  hits: number; created: number; refreshed: number; note: string | null;
}
export interface ScanReport {
  scan_id: number; scanned_at: string; rules: RuleReport[];
  created: number; refreshed: number; notice: string;
}
export interface TodoResult {
  alert_id: number;
  todo: { title: string; detail: string; priority: string; domain: string };
  written_to: string | null; notice: string;
}

export async function alertsFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[alerts] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[alerts] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

export const alertsApi = {
  list: (status: string, level: string, domain: string) =>
    alertsFetch<AlertCenterList>(`/api/alerts?status=${status}&level=${level}&domain=${domain}`),
  scan: () => alertsFetch<ScanReport>('/api/alerts/scan', { method: 'POST', body: '{}' }),
  ack: (id: number, action: 'ack' | 'close') =>
    alertsFetch<AlertCenterItem>(`/api/alerts/${id}/ack`, { method: 'PUT', body: JSON.stringify({ action }) }),
  toTodo: (id: number) => alertsFetch<TodoResult>(`/api/alerts/${id}/to-todo`, { method: 'POST', body: '{}' }),
};
