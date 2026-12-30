// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { isUserFacingMessage, statusFriendlyMessage } from '../api';

export interface VerificationCheck {
  metric: string; expected: number; actual: number; rule: string; passed: boolean;
}
export interface Hypothesis {
  id: number; source_type: string; source_type_label: string; source_id: string;
  product: string; conclusion: string;
  expected_margin_rate: number | null; expected_units: number | null;
  verify_deadline: string; status: string; status_label: string;
  actual_margin_rate: number | null; actual_units: number | null;
  actual_amount: number | null; overdue: boolean;
  verification: {
    checks: VerificationCheck[]; missing: string[];
    actuals: { basis: string; margin_basis?: string; cost_coverage?: number } | null;
  } | null;
  created_at: string; verified_at: string | null;
}
export interface HypothesisList {
  items: Hypothesis[]; total: number;
  summary: Record<string, number>; notice: string | null;
}
export interface SyncReport {
  created: number; skipped_existing: number; skipped_invalid: number;
  sources: { source: string; label: string; available: boolean; scanned: number; created: number; note: string }[];
}
export interface ReportObject {
  object_id: string; type: string; type_label: string; title: string;
  source: string; created_at: string; summary: string;
}
export interface ReportObjects {
  items: ReportObject[]; total: number;
  sources: { source: string; label: string; available: boolean; count: number; note?: string }[];
  notice: string;
}

export async function hypoFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[hypotheses] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[hypotheses] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

export const hypoApi = {
  list: (status: string) => hypoFetch<HypothesisList>(`/api/hypotheses?status=${status}`),
  create: (body: Record<string, unknown>) =>
    hypoFetch<Hypothesis>('/api/hypotheses', { method: 'POST', body: JSON.stringify(body) }),
  sync: () => hypoFetch<SyncReport>('/api/hypotheses/sync-conclusions', { method: 'POST', body: '{}' }),
  verify: (id: number) => hypoFetch<Hypothesis>(`/api/hypotheses/${id}/verify`, { method: 'POST', body: '{}' }),
  expectations: (id: number, body: Record<string, unknown>) =>
    hypoFetch<Hypothesis>(`/api/hypotheses/${id}/expectations`, { method: 'PUT', body: JSON.stringify(body) }),
  reportObjects: () => hypoFetch<ReportObjects>('/api/reports/objects'),
};
