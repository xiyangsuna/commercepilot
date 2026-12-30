// refactor-rb 三域接口封装（库存/客户/营销）：统一分页口径与友好错误。
// 错误一律抛 Error(中文业务文案)，页面经 friendlyError 展示，禁止原始异常上屏。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../api';

export async function rbFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
      ...init,
    });
  } catch (error) {
    console.warn('[api-rb] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let detail = '';
    try {
      const data = (await response.json()) as { detail?: unknown; error?: { message?: string } };
      if (typeof data.detail === 'string') detail = data.detail;
      else if (data.error?.message) detail = data.error.message;
    } catch {
      // 非 JSON 错误走状态映射
    }
    if (detail && isUserFacingMessage(detail)) throw new Error(detail.trim());
    console.warn('[api-rb] error detail suppressed for user:', path, response.status, detail);
    throw new Error(statusFriendlyMessage(response.status));
  }
  return (await response.json()) as T;
}

export const qs = (params: Record<string, string | number | boolean | undefined>) => {
  const p = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== '') p.set(k, String(v));
  });
  const s = p.toString();
  return s ? `?${s}` : '';
};

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface CommerceExportRecord {
  id: string;
  domain: string;
  filename: string;
  rows: number;
  filter_desc: string;
  created_at: string;
  download_path: string;
  notice?: string;
}
