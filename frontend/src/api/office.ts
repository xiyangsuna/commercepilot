// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../api';

export async function officeFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: init?.body instanceof FormData ? undefined : { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!resp.ok) {
    let msg = statusFriendlyMessage(resp.status);
    try {
      const data = (await resp.clone().json()) as { error?: { message?: string } };
      const m = data.error?.message;
      if (m && isUserFacingMessage(m)) msg = m;
    } catch { /* 非 JSON 错误走状态映射 */ }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}
