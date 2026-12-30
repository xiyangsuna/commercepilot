// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../api';

export class TeamFetchError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'TeamFetchError';
    this.status = status;
  }
}

export async function teamFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
      ...init,
    });
  } catch (error) {
    console.warn('[team] network error:', path, error);
    throw new TeamFetchError('网络连接不稳定，请检查网络后重试');
  }
  if (!resp.ok) {
    let msg = '';
    try {
      const data = (await resp.clone().json()) as { error?: { message?: string }; detail?: unknown; message?: unknown };
      const candidate = data.error?.message ?? (typeof data.detail === 'string' ? data.detail : undefined) ?? (typeof data.message === 'string' ? data.message : undefined);
      // 后端中文业务文案可直显；其余（英文/技术特征）走友好兜底（全站共用判定）。
      if (candidate && isUserFacingMessage(candidate)) {
        msg = candidate.trim();
      } else {
        console.warn('[team] error detail suppressed for user:', path, resp.status, candidate);
      }
    } catch {
      console.warn('[team] non-json error response:', path, resp.status);
    }
    throw new TeamFetchError(msg || statusFriendlyMessage(resp.status), resp.status);
  }
  return (await resp.json()) as T;
}

/** 旧团队汇总原始响应（团队状态条回退通道用）。 */
export async function teamOverviewResponse(): Promise<Response> {
  return fetch(`${API_BASE}/api/team/overview`, { credentials: 'include' });
}
