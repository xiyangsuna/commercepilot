// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, statusFriendlyMessage } from '../api';

export async function businessDeepFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!res.ok) {
    console.warn('[review-deep] request failed:', path, res.status);
    throw new Error(statusFriendlyMessage(res.status));
  }
  return (await res.json()) as T;
}

/** 复盘案例列表原始响应（全局搜索用）。 */
export async function reviewCasesResponse(limit = 100): Promise<Response> {
  return fetch(`${API_BASE}/api/review/cases?limit=${limit}`, { credentials: 'include' });
}
