import { API_BASE, friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../../api';

/**
 * 治理控制台 API 层（deep2-governance）。错误口径与全站一致：
 * 后端友好中文直显，其余映射友好提示，绝不外抛异常原文。
 */
export class GovError extends Error {
  status?: number;
  code?: string;
  constructor(message: string, status?: number, code?: string) {
    super(message);
    this.name = 'GovError';
    this.status = status;
    this.code = code;
  }
}

async function govFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch {
    throw new GovError('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let detail = '';
    let code = '';
    try {
      const data = (await response.json()) as {
        detail?: unknown; error?: { message?: unknown; code?: unknown } | string;
      };
      const nested = data.error && typeof data.error === 'object'
        ? (data.error as { message?: unknown }).message : undefined;
      code = data.error && typeof data.error === 'object'
        ? String((data.error as { code?: unknown }).code ?? '') : '';
      detail = String(nested ?? data.detail ?? (typeof data.error === 'string' ? data.error : ''));
    } catch { /* 非 JSON 走状态映射 */ }
    if (detail && isUserFacingMessage(detail)) {
      throw new GovError(detail.trim(), response.status, code);
    }
    console.warn('[gov] error detail suppressed for user:', path, response.status, detail);
    throw new GovError(statusFriendlyMessage(response.status), response.status, code);
  }
  return (await response.json()) as T;
}

export { friendlyError };

/** 敏感操作：先弹确认框，用户确认后带 confirm=true 重发。 */
export async function withConfirm<T>(label: string, fn: (confirm: boolean) => Promise<T>): Promise<T | null> {
  if (!window.confirm(`「${label}」为敏感操作，确认继续？该操作会写入审计日志。`)) return null;
  return fn(true);
}

export function downloadCsv(path: string) {
  window.open(`${API_BASE}${path}`, '_blank');
}

// ---- 类型（与后端 governance_router 响应对齐） ----

export interface GovOverview {
  metrics: {
    user_count: number; active_user_count: number; today_calls: number;
    today_tokens: number; today_cost_cny: number; month_calls: number;
    month_cost_cny: number; pending_governance: number;
    active_sessions: number; anomaly_alerts: number;
  };
  pending_items: { kind: string; level: string; title: string; route: string }[];
  today: string; basis: string;
}

export interface GovUserDetail {
  user: { id: number; username: string; email?: string; role: string; is_active: boolean; created_at?: string };
  membership: { dept_name: string; custom_role: string; data_scope_label: string } | null;
  login_history: { items: { action: string; ip: string; created_at: string; reason: string }[]; total: number };
  usage_month: UsageAgg; usage_today: UsageAgg;
  sessions: TerminalItem[];
  permission_points: string[];
}

export interface UsageAgg {
  calls: number; tokens_in: number; tokens_out: number; tokens: number;
  cost_cny: number; cost_usd: number;
}

export interface TerminalItem {
  session_id: string; user_id: number; username: string; role: string;
  ip: string; ip_source: string; device: string; created_at: string;
  expires_at: string; last_seen_at: string; last_login_at: string;
  flagged: boolean; flag_note: string;
}

export interface SecurityPolicyResp {
  policy: {
    login_fail_limit: number; login_lock_seconds: number;
    password_min_length: number; password_require_letter_digit: boolean;
    session_ttl_hours: number; ip_whitelist_enabled: boolean;
    ip_whitelist: string[]; anomaly_alert_enabled: boolean;
    anomaly_fail_threshold: number; sensitive_confirm_enabled: boolean;
  };
  is_default: boolean; updated_by?: string | null; updated_at?: string | null;
  effective: { login_fail_limit: number; login_lock_seconds: number; session_ttl_hours: number; ip_whitelist: string; note: string };
  sensitive_actions: { key: string; label: string }[];
}

export interface OrgResp {
  overview: { org_name: string; boundary: string; departments: DeptItem[]; total_users: number; unassigned_count: number; dept_count: number };
  members: { items: MemberItem[]; total: number };
  matrix: {
    points: { key: string; label: string }[];
    builtin_roles: { name: string; label: string; builtin: boolean; locked?: boolean; permissions: string[]; note?: string }[];
    custom_roles: { id: number; name: string; permissions: string[]; created_by: string; created_at: string; builtin: boolean }[];
    boundary: string;
  };
}

export interface DeptItem { id: number; name: string; parent_id: number; member_count: number; created_at: string }
export interface MemberItem {
  user_id: number; username: string; role: string; is_active: boolean;
  dept_id: number; dept_name: string; custom_role: string;
  data_scope: string; data_scope_label: string; created_at?: string;
}

export interface EmployeeItem {
  id: string; name: string; role: string; responsibilities: string;
  capabilities: string[]; skills: string[]; model: string; model_mode: string;
  tools: string[]; tool_count: number; enabled: boolean; work_status: string;
  performance: { trace_events: number; llm_calls: number; tokens: number; cost_cny: number; cost_usd: number };
  config_version?: number;
}

export interface AssetItem {
  key: string; kind: string; kind_label: string; name: string;
  version: string; status: string; refs: string[]; updated_at: string;
}

export interface PublicationItem {
  id: number; slug: string; kind: string; kind_label: string; title: string;
  status: string; expired: boolean; expires_at: string; views: number;
  created_by: string; created_at: string; share_path: string;
}

export interface QuotaItem {
  scope_type: string; scope_id: string; monthly_calls?: number | null;
  monthly_tokens?: number | null; monthly_cost_cny?: number | null;
  over_action: string; over_action_label: string; used: UsageAgg;
  exceeded: boolean; near_limit: boolean; exceeded_dims: string[];
  bridge_disabled: boolean; throttled: boolean;
}

export interface AuditItem {
  id: number; actor: string; role: string; action: string;
  target_type: string; target_id: string; detail: Record<string, unknown>;
  ip: string; request_id: string; created_at: string; sensitive: boolean;
}

export const govApi = {
  overview: () => govFetch<GovOverview>('/api/governance/overview'),
  userDetail: (id: number) => govFetch<GovUserDetail>(`/api/governance/users/${id}/detail`),
  prefs: () => govFetch<{ prefs: Record<string, unknown>; is_default: boolean; options: { themes: string[]; languages: string[]; timezones: string[]; channels: string[] } }>('/api/governance/prefs'),
  putPrefs: (prefs: Record<string, unknown>) => govFetch('/api/governance/prefs', { method: 'PUT', body: JSON.stringify(prefs) }),
  brand: () => govFetch<{ brand: { site_name: string; logo_text: string; theme_color: string; slogan: string }; is_default: boolean }>('/api/governance/brand'),
  putBrand: (brand: Record<string, unknown>) => govFetch('/api/governance/brand', { method: 'PUT', body: JSON.stringify(brand) }),
  org: () => govFetch<OrgResp>('/api/governance/org'),
  createDept: (name: string, parent_id: number) => govFetch('/api/governance/org/departments', { method: 'POST', body: JSON.stringify({ name, parent_id }) }),
  deleteDept: (id: number) => govFetch(`/api/governance/org/departments/${id}`, { method: 'DELETE' }),
  assignMember: (userId: number, body: Record<string, unknown>) => govFetch(`/api/governance/org/members/${userId}`, { method: 'PUT', body: JSON.stringify(body) }),
  createRole: (name: string, permissions: string[]) => govFetch('/api/governance/org/roles', { method: 'POST', body: JSON.stringify({ name, permissions }) }),
  updateRole: (id: number, permissions: string[], confirm: boolean) => govFetch(`/api/governance/org/roles/${id}`, { method: 'PUT', body: JSON.stringify({ permissions, confirm }) }),
  deleteRole: (id: number) => govFetch(`/api/governance/org/roles/${id}`, { method: 'DELETE' }),
  policy: () => govFetch<SecurityPolicyResp>('/api/governance/security/policy'),
  putPolicy: (policy: Record<string, unknown>, confirm: boolean) => govFetch<SecurityPolicyResp>('/api/governance/security/policy', { method: 'PUT', body: JSON.stringify({ policy, confirm }) }),
  alerts: () => govFetch<{ items: { kind: string; level: string; actor: string; ip: string; count: number; detail: string }[]; enabled: boolean; total: number }>('/api/governance/security/alerts'),
  terminals: () => govFetch<{ items: TerminalItem[]; total: number; flagged_count: number; note: string }>('/api/governance/terminals'),
  kick: (sid: string, confirm: boolean) => govFetch(`/api/governance/terminals/${sid}/kick`, { method: 'POST', body: JSON.stringify({ confirm }) }),
  flag: (sid: string, flagged: boolean, note: string) => govFetch(`/api/governance/terminals/${sid}/flag`, { method: 'POST', body: JSON.stringify({ flagged, note }) }),
  employees: () => govFetch<{ items: EmployeeItem[]; total: number; team_performance: { total_runs: number; completed_runs: number; pass_rate: number | null }; basis: string }>('/api/governance/employees'),
  toggleEmployee: (id: string, enabled: boolean, confirm: boolean) => govFetch(`/api/governance/employees/${id}/toggle`, { method: 'POST', body: JSON.stringify({ enabled, confirm }) }),
  assets: () => govFetch<{ items: AssetItem[]; total: number; kinds: Record<string, number>; online_count: number; basis: string }>('/api/governance/assets'),
  assetStatus: (key: string, status: string, confirm: boolean) => govFetch(`/api/governance/assets/${encodeURIComponent(key)}/status`, { method: 'POST', body: JSON.stringify({ status, confirm }) }),
  publishList: () => govFetch<{ items: PublicationItem[]; total: number; note: string }>('/api/governance/publish'),
  publish: (kind: string, title: string, expires_days: number) => govFetch<PublicationItem & { sanitized_hits: number }>('/api/governance/publish', { method: 'POST', body: JSON.stringify({ kind, title, expires_days }) }),
  publishStatus: (id: number, status: string, confirm: boolean) => govFetch(`/api/governance/publish/${id}/status`, { method: 'POST', body: JSON.stringify({ status, confirm }) }),
  usage: (period: string) => govFetch<{ total: UsageAgg; today: UsageAgg; by_user: (UsageAgg & { username: string })[]; by_dept: (UsageAgg & { dept: string })[]; by_agent: (UsageAgg & { agent: string })[]; by_model: (UsageAgg & { model: string })[]; basis: string; attributed_ratio: number }>(`/api/governance/usage/summary?period=${period}`),
  quotas: () => govFetch<{ items: QuotaItem[]; total: number; month_total: UsageAgg; note: string }>('/api/governance/usage/quotas'),
  putQuota: (body: Record<string, unknown>) => govFetch('/api/governance/usage/quotas', { method: 'PUT', body: JSON.stringify(body) }),
  deleteQuota: (scope_type: string, scope_id: string) => govFetch(`/api/governance/usage/quotas?scope_type=${scope_type}&scope_id=${encodeURIComponent(scope_id)}`, { method: 'DELETE' }),
  stats: (days: number) => govFetch<{ days: number; active_users: number; total_users: number; total_runs: number; feature_usage: { action: string; count: number }[]; series: { date: string; cost_cny: number; calls: number; runs: number; analyses: number }[]; basis: string }>(`/api/governance/stats?days=${days}`),
  auditSearch: (params: Record<string, string>) => govFetch<{ items: AuditItem[]; total: number; sensitive_count: number }>(`/api/governance/audit/search?${new URLSearchParams(params).toString()}`),
  openplatform: () => govFetch<{ tokens: { items: Record<string, unknown>[] }; webhooks: { items: Record<string, unknown>[]; events: string[] }; docs: { title: string; auth: string; endpoints: { method: string; path: string; desc: string; example: string }[]; webhook_signature: string }; token_scopes: string[]; note: string }>('/api/governance/openplatform'),
  createWebhook: (name: string, event: string, url: string) => govFetch<{ id: number; signing_secret_once: string; note: string }>('/api/governance/webhooks', { method: 'POST', body: JSON.stringify({ name, event, url }) }),
  toggleWebhook: (id: number, enabled: boolean) => govFetch(`/api/governance/webhooks/${id}/toggle`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  testWebhook: (id: number) => govFetch<{ ok: boolean; status: string }>(`/api/governance/webhooks/${id}/test`, { method: 'POST' }),
  deleteWebhook: (id: number, confirm: boolean) => govFetch(`/api/governance/webhooks/${id}/delete`, { method: 'POST', body: JSON.stringify({ confirm }) }),
  integrations: () => govFetch<{ items: { id: string; name: string; platform: string; kind: string; status: string; config_entry: string; sync_record: string }[]; total: number; note: string }>('/api/governance/integrations'),
};
