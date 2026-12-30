// 批 3a 接口层收编：原组件内 fetch 封装迁入 api/ 领域模块，经 api.ts 门面导出。
import { isUserFacingMessage, statusFriendlyMessage } from '../api';

export interface ReviewItem {
  id: number; platform: string; platform_label: string;
  product_name: string; product_id: string | null;
  rating: number | null; content: string; reviewed_at: string;
  buyer_nick: string; sentiment: string; sentiment_label: string;
  sentiment_basis: string; attribution: string; attribution_label: string;
  attribution_tags: { code: string; label: string; hits: string[] }[];
  status: string; status_label: string; created_at: string;
}
export interface Distribution { code: string; label: string; count: number; share?: number }
export interface ReviewList {
  items: ReviewItem[]; total: number;
  sentiment_distribution: Distribution[];
  attribution_distribution: Distribution[];
  status_distribution: Distribution[];
  avg_rating: number | null; notice: string | null;
}
export interface ImportReport {
  total_rows: number; created: number; deduped: number;
  failed: { line: number; reason: string }[];
  fields_mapped: Record<string, string>;
}
export interface ImproveAction { target: string; action: string; basis: string }
export interface ImproveResult {
  review_id: number; needs_improvement: boolean; actions: ImproveAction[];
  attribution_label?: string; product_name?: string; notice: string;
  todo: { improvement_id: number; title: string; detail: string; priority: string; written_to: string; notice: string | null } | null;
}
export interface Improvement {
  id: number; review_id: number; attribution: string; todo_title: string;
  todo_detail: string; status: string; created_at: string;
}

export async function reviewsFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[reviews] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[reviews] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

export const reviewsApi = {
  list: (q: { platform: string; sentiment: string; attribution: string; status: string; keyword: string }) =>
    reviewsFetch<ReviewList>(`/api/reviews?platform=${encodeURIComponent(q.platform)}&sentiment=${q.sentiment}&attribution=${q.attribution}&status=${q.status}&keyword=${encodeURIComponent(q.keyword)}`),
  importCsv: (csvText: string) =>
    reviewsFetch<ImportReport>('/api/reviews/import', { method: 'POST', body: JSON.stringify({ csv_text: csvText }) }),
  update: (id: number, body: Record<string, unknown>) =>
    reviewsFetch<ReviewItem>(`/api/reviews/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  improve: (id: number, createTodo: boolean) =>
    reviewsFetch<ImproveResult>(`/api/reviews/${id}/improve-suggestion`, { method: 'POST', body: JSON.stringify({ create_todo: createTodo }) }),
  improvements: () => reviewsFetch<{ items: Improvement[]; total: number }>('/api/reviews/improvements'),
};
