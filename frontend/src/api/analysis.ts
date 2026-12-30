// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../api';

export async function analysisRawFetch(path: string, init?: RequestInit): Promise<Response> {
  return fetch(`${API_BASE}${path}`, { credentials: 'include', ...init });
}

export async function chainFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, { credentials: 'include', ...init });
  } catch (error) {
    console.warn('[analysis-chain] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!resp.ok) {
    let msg = '';
    try {
      const data = (await resp.json()) as { error?: { message?: string } };
      msg = data.error?.message ?? '';
    } catch { /* 非 JSON 响应走状态映射 */ }
    if (!msg || !isUserFacingMessage(msg)) {
      console.warn('[analysis-chain] error detail suppressed for user:', path, resp.status, msg);
      msg = statusFriendlyMessage(resp.status);
    }
    throw new Error(msg.trim());
  }
  return (await resp.json()) as T;
}

export async function loopFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, { credentials: 'include', ...init });
  if (!resp.ok) {
    let msg = '自主循环服务暂不可用，请稍后重试';
    try {
      const data = (await resp.json()) as { error?: { message?: string } };
      if (data.error?.message) msg = data.error.message;
    } catch { /* 非 JSON 响应走友好兜底 */ }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}
