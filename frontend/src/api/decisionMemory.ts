// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, ApiError } from '../api';

export async function decisionMemoryFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init, credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let msg = '请求失败，请稍后重试';
    try {
      const data = await resp.json();
      msg = data?.error?.message ?? msg;
    } catch { /* 保持友好文案 */ }
    throw new ApiError(msg, resp.status);
  }
  return (await resp.json()) as T;
}
