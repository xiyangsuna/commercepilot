// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, ApiError, statusFriendlyMessage } from '../api';

export async function knowledgeFetch<T>(path: string): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { credentials: 'include' });
  } catch (error) {
    console.warn('[knowledge-admin] network error:', path, error);
    throw new ApiError('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) throw new ApiError(statusFriendlyMessage(response.status), response.status);
  return (await response.json()) as T;
}
