/**
 * refactor-re 前端 API 层：售后工单 / 买家画像 / 会话时间线 / 物料预填交接。
 * 协调者合并 api.ts 后可迁移为 api.* 方法（签名以本文件为准）。
 * 错误以 Error 抛出（携带后端中文 message），组件侧一律 friendlyError。
 */

import { isUserFacingMessage, statusFriendlyMessage } from '../api';

export async function reFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[api-re] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[api-re] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    const err = new Error(message.trim()) as Error & { status?: number };
    err.status = response.status;
    throw err;
  }
  return (await response.json()) as T;
}

// ---------------------------------------------------------------- 售后工单

export type AftersaleStage = 'refund' | 'return' | 'negotiating';

export interface AftersaleCase {
  id: string;
  kind: 'order' | 'ticket';
  order_id: number | null;
  order_no: string | null;
  platform: string | null;
  platform_label: string | null;
  buyer_label: string;
  product_name: string | null;
  sku: string | null;
  amount: number | null;
  refund_amount: number | null;
  order_status: string | null;
  order_status_label: string | null;
  payment_status_label: string | null;
  fulfillment_status_label: string | null;
  stage: AftersaleStage;
  stage_label: string;
  ticket_ids: string[];
  ticket_count: number;
  open_ticket_count: number;
  latest_at: string | null;
  ordered_at: string | null;
  is_demo: boolean;
  reason_code: string;
  reason_label: string;
  reason_source: string;
  has_evidence: boolean;
  evidence: unknown[];
  evidence_note: string;
}

export interface AftersaleListResult {
  items: AftersaleCase[];
  total: number;
  views: Record<'all' | AftersaleStage, number>;
  stage_labels: Record<AftersaleStage, string>;
}

export interface AftersaleTimelineEvent {
  at: string | null;
  kind: string;
  actor: string;
  text: string;
  ticket_id?: string;
}

export interface AftersaleDetail extends AftersaleCase {
  order: Record<string, unknown> | null;
  timeline: AftersaleTimelineEvent[];
  available_actions: string[];
}

export interface AftersaleDecideResult {
  ok: boolean;
  decision: string;
  case: AftersaleCase | null;
  message: string;
  order_status?: string;
  ticket_id?: string;
  ticket_status?: string;
}

export const aftersaleApi = {
  list: (params: { stage?: string; keyword?: string; platform?: string; includeDemo?: boolean } = {}) => {
    const qs = new URLSearchParams();
    if (params.stage) qs.set('stage', params.stage);
    if (params.keyword) qs.set('keyword', params.keyword);
    if (params.platform) qs.set('platform', params.platform);
    if (params.includeDemo === false) qs.set('include_demo', 'false');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return reFetch<AftersaleListResult>(`/api/aftersale${suffix}`);
  },
  detail: (caseId: string) =>
    reFetch<AftersaleDetail>(`/api/aftersale/${encodeURIComponent(caseId)}`),
  decide: (caseId: string, decision: 'agree' | 'reject' | 'transfer', note = '') =>
    reFetch<AftersaleDecideResult>(`/api/aftersale/${encodeURIComponent(caseId)}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision, note }),
    }),
};
