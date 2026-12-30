// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { isUserFacingMessage, statusFriendlyMessage } from '../api';

export async function selectionDeepFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[selection-deep] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let detail = '';
    try {
      const data = (await response.json()) as { detail?: unknown; error?: { message?: unknown } };
      const raw = data.error?.message ?? data.detail;
      detail = typeof raw === 'string' ? raw : '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (detail && isUserFacingMessage(detail)) throw new Error(detail.trim());
    console.warn('[selection-deep] error detail suppressed for user:', path, response.status, detail);
    throw new Error(response.status === 404 ? '该功能暂时不可用，请稍后重试' : statusFriendlyMessage(response.status));
  }
  return (await response.json()) as T;
}
