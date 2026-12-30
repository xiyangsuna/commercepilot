// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE } from '../api';

export async function suFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init, credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let msg = '请求失败，请稍后重试';
    try {
      const data = (await resp.json()) as { error?: { message?: string } };
      msg = data.error?.message ?? msg;
    } catch { /* keep default */ }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}

/** 运营端自我更新摘要原始响应（摘要卡用，静默降级口径在调用方）。 */
export async function selfUpdateSummaryResponse(): Promise<Response> {
  return fetch(`${API_BASE}/api/self-update/summary`, { credentials: 'include' });
}
