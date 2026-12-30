// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../api';

export async function listingFetch<T>(path: string, init?: RequestInit, timeoutMs = 30000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      signal: ctrl.signal,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
    if (!response.ok) {
      let message = '';
      try {
        const body = (await response.json()) as { error?: { message?: string }; detail?: string };
        message = body?.error?.message ?? body?.detail ?? '';
      } catch { /* 非 JSON 错误走状态映射 */ }
      if (!message || !isUserFacingMessage(message)) {
        console.warn('[listing] error detail suppressed for user:', path, response.status, message);
        message = statusFriendlyMessage(response.status);
      }
      throw new Error(message.trim());
    }
    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('请求超时，请稍后重试');
    if (error instanceof Error && isUserFacingMessage(error.message)) throw error;
    console.warn('[listing] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  } finally {
    clearTimeout(timer);
  }
}
