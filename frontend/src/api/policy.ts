// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { isUserFacingMessage, statusFriendlyMessage } from '../api';

export interface Policy {
  id: string; category: string; title: string; text: string;
  version: number; status: string; created_by: string | null;
  updated_by: string | null; created_at: string; updated_at: string;
}

export interface PolicyVersion {
  policy_id: string; version: number; category: string; title: string;
  text: string; changed_by: string | null; change_note: string | null;
  created_at: string;
}


export async function policyFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[policies] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[policies] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

export const policyApi = {
  list: (includeArchived: boolean) => policyFetch<{ items: Policy[]; total: number }>(`/api/support/policies?include_archived=${includeArchived}`),
  create: (body: { id?: string; category: string; title: string; text: string; change_note?: string }) =>
    policyFetch<Policy>('/api/support/policies', { method: 'POST', body: JSON.stringify(body) }),
  update: (id: string, body: { category?: string; title?: string; text?: string; change_note?: string }) =>
    policyFetch<Policy>(`/api/support/policies/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  remove: (id: string) => policyFetch<{ deleted: boolean; id: string }>(`/api/support/policies/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  versions: (id: string) => policyFetch<{ items: PolicyVersion[]; total: number }>(`/api/support/policies/${encodeURIComponent(id)}/versions`),
};
