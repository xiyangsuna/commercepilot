/**
 * refactor-re 前端 API 层：售后工单 / 买家画像 / 会话时间线 / 物料预填交接。
 * 协调者合并 api.ts 后可迁移为 api.* 方法（签名以本文件为准）。
 * 错误以 Error 抛出（携带后端中文 message），组件侧一律 friendlyError。
 */

import { notifyPendingChanged } from './api';
import { isUserFacingMessage, statusFriendlyMessage } from './api';

async function reFetch<T>(path: string, init?: RequestInit): Promise<T> {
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

// ---------------------------------------------------------------- 客服画像/时间线

export interface BuyerProfile {
  identified: boolean;
  buyer_label: string | null;
  missing_reason: string | null;
  level_label: string | null;
  level_basis: string | null;
  order_count: number | null;
  total_amount: number | null;
  recent_orders: {
    id: number; order_no: string; platform_label: string;
    product_name: string; amount: number; status_label: string; ordered_at: string;
  }[];
  recent_consultations: {
    ticket_id: string; category_label: string; status_label: string;
    text: string; created_at: string;
  }[];
  risk_flags: { kind: string; label: string; detail: string }[];
  linked_order: {
    id: number; order_no: string; platform_label: string;
    product_name: string; amount: number; status_label: string;
  } | null;
  demo_tickets_excluded: number;
}

export interface TicketTimelineEvent {
  at: string | null;
  kind: string;
  actor: string;
  text: string;
  status_label?: string;
  ticket_id?: string;
}

export interface TicketTimeline {
  ticket_id: string;
  events: TicketTimelineEvent[];
  buyer_reply_count: number;
}

export interface SupportDeepTicket {
  id: string;
  policy_names?: string[];
  policy_refs?: { id: string; title: string | null; version: number | null }[];
  predicted_category?: string;
  reuse_of?: { ticket_id: string; similarity: number } | null;
  escalation_level?: number;
  final_reply?: string | null;
  status_history?: { status: string; at: string; by: string | null; note: string | null }[];
  [key: string]: unknown;
}

export interface SupportOverview {
  pending_count: number;
  pending_approval_count: number;
  sent_count: number;
  demo_pending_count: number;
  demo_total: number;
  real_total: number;
  overdue: { ticket_id: string; status: string; category: string; age_minutes: number; level: number; already_escalated: boolean; is_demo: boolean }[];
  overdue_count: number;
  escalated_ticket_ids: string[];
  category_stats: {
    total_reviewed: number; correction_count: number; correct_count: number;
    accuracy: number | null;
    confusion_pairs: { original: string; corrected: string; count: number }[];
    per_category: Record<string, { predicted_reviewed: number; corrected_away: number; corrected_to: number; precision: number | null }>;
  };
  policies: { id: string; category: string; title: string; version: number; updated_by: string; updated_at: string }[];
  similarity_threshold: number;
}

export interface SimilarResult {
  recommendations: {
    ticket_id: string; similarity: number; category: string; status: string;
    source_text: string; reply_text: string; policy_ids: string[];
    policy_version: number | null; created_at: string; is_demo: boolean;
  }[];
  threshold: number; best_similarity: number; candidate_count: number;
}

export const supportReApi = {
  overview: () => reFetch<SupportOverview>('/api/support/deep/overview'),
  buyerProfile: (ticketId: string) =>
    reFetch<BuyerProfile>(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}/buyer-profile`),
  timeline: (ticketId: string) =>
    reFetch<TicketTimeline>(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}/timeline`),
  ticket: (ticketId: string) =>
    reFetch<SupportDeepTicket>(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}`),
  similar: (ticketId: string) =>
    reFetch<SimilarResult & { ticket_id: string }>(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}/similar`),
  reuse: (ticketId: string, sourceTicketId: string) =>
    reFetch<SupportDeepTicket>(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}/reuse`, {
      method: 'POST', body: JSON.stringify({ source_ticket_id: sourceTicketId }),
    }),
  batchDecide: (ticketIds: string[], decision: 'approve' | 'reject', finalText?: string) =>
    reFetch<{ decision: string; total: number; success_count: number; failure_count: number; results: { ticket_id: string; ok: boolean; status: string | null; error: string | null }[] }>(
      '/api/support/deep/batch-decide', {
        method: 'POST',
        body: JSON.stringify({ ticket_ids: ticketIds, decision, final_text: finalText ?? null }),
      }),
  recategorize: (ticketId: string, category: string) =>
    reFetch<{ ticket: SupportDeepTicket; correction: { is_correction: boolean } }>(
      `/api/support/deep/tickets/${encodeURIComponent(ticketId)}/recategorize`, {
        method: 'POST', body: JSON.stringify({ category, reason: '' }),
      }),
  scanEscalations: () =>
    reFetch<{ created: number; scanned_overdue: number; skipped_existing: number; notify: { any_sent: boolean; summary_status: string } }>(
      '/api/support/deep/escalations/scan', {
        method: 'POST', body: JSON.stringify({ timeout_minutes: 60, notify: true }),
      }),
  confirmSent: async (ticketId: string, sender: string) => {
    const result = await reFetch<Record<string, unknown>>(`/api/support/tickets/${encodeURIComponent(ticketId)}/confirm-sent`, {
      method: 'POST', body: JSON.stringify({ sender, channel: 'manual_copy' }),
    });
    notifyPendingChanged();
    return result;
  },
  resolve: async (ticketId: string, resolver: string) => {
    const result = await reFetch<Record<string, unknown>>(`/api/support/tickets/${encodeURIComponent(ticketId)}/resolve`, {
      method: 'POST', body: JSON.stringify({ resolver }),
    });
    notifyPendingChanged();
    return result;
  },
};

/** 政策展示名：优先后端 policy_names，其次政策引用标题，绝不外露编号。 */
export function policyDisplayNames(ticket: {
  policy_names?: string[];
  policy_refs?: { title?: string | null }[] | null;
  policy_ids?: string[];
}): string[] {
  if (ticket.policy_names?.length) return ticket.policy_names;
  const fromRefs = (ticket.policy_refs ?? [])
    .map((ref) => ref.title ?? '')
    .filter(Boolean);
  if (fromRefs.length) return [...new Set(fromRefs)];
  return ticket.policy_ids?.length ? ['店铺政策'] : [];
}

// ---------------------------------------------------------------- 物料预填交接

/** 预填交接 localStorage 键（商品中心读取由 R-A 实现）。 */
export const LISTING_PREFILL_KEY = 'cp_listing_prefill';
/** 物料草稿扩展字段（类目属性/运费/渠道）本地保存键，按物料 ID 索引。 */
export const LISTING_DRAFT_EXTRAS_KEY = 'cp_listing_draft_extras';

export type PrefillFieldSource = 'agent_generated' | 'merchant_input' | 'candidate';

export interface PrefillHighlight {
  source: PrefillFieldSource;
  /** 中文来源说明，商品页高亮时展示，如「智能生成 · 功能型版本」。 */
  label: string;
}

/**
 * 预填交接结构（与 R-A 商品新建表单约定一致）：
 * 顶层 title/category/price/skus/main_image_copy/generated_fields/source
 * 为商品页读取字段；generated_fields 列出智能生成字段名供高亮渲染。
 * 其余为扩展信息（卖点/详情/属性/运费/渠道/来源标注），商品页可选用。
 */
export interface ListingPrefill {
  title: string;
  category: string;
  price: number | null;
  skus: { spec: string; price: number | null; stock: number | null }[];
  main_image_copy: string;
  /** 智能生成的字段名列表（商品页据此高亮标注）。 */
  generated_fields: string[];
  source: 'listing_agent';
  // ---- 扩展信息 ----
  version: 1;
  material_id: string;
  /** 所选版本角度（functional/scenario/value），无版本时 null。 */
  angle: string | null;
  angle_label: string | null;
  created_at: string;
  title_en: string;
  brand: string;
  platform: string;
  selling_points: string[];
  detail_sections: { section: string; content: string }[];
  search_keywords: string[];
  pricing_script: string[];
  main_image: {
    main_title: string;
    subtitle: string;
    badge: string;
    selling_point_strip: string[];
  } | null;
  /** 类目属性（动态键值）。 */
  attributes: { name: string; value: string }[];
  /** 运费发货设置。 */
  shipping: { freight_mode: string; ship_within: string; ship_from: string };
  /** 渠道发布状态：渠道值 → 草稿/待发布。 */
  channels: Record<string, string>;
  /** 字段级来源标注：键为字段名，含生成/录入/选品带入区分。 */
  highlights: Record<string, PrefillHighlight>;
  quality: { overall: number; completeness: number; compliance: number; evidence_coverage: number } | null;
}

export function writeListingPrefill(prefill: ListingPrefill): void {
  localStorage.setItem(LISTING_PREFILL_KEY, JSON.stringify(prefill));
}

export function readListingPrefill(): ListingPrefill | null {
  try {
    const raw = localStorage.getItem(LISTING_PREFILL_KEY);
    return raw ? (JSON.parse(raw) as ListingPrefill) : null;
  } catch {
    return null;
  }
}

export interface ListingDraftExtras {
  attributes: { name: string; value: string }[];
  shipping: { freight_mode: string; ship_within: string; ship_from: string };
  channels: Record<string, string>;
}

export function saveDraftExtras(materialId: string, extras: ListingDraftExtras): void {
  try {
    const raw = localStorage.getItem(LISTING_DRAFT_EXTRAS_KEY);
    const all = raw ? (JSON.parse(raw) as Record<string, ListingDraftExtras>) : {};
    all[materialId] = extras;
    localStorage.setItem(LISTING_DRAFT_EXTRAS_KEY, JSON.stringify(all));
  } catch { /* 本地草稿保存失败不阻断主流程 */ }
}

export function loadDraftExtras(materialId: string): ListingDraftExtras | null {
  try {
    const raw = localStorage.getItem(LISTING_DRAFT_EXTRAS_KEY);
    if (!raw) return null;
    const all = JSON.parse(raw) as Record<string, ListingDraftExtras>;
    return all[materialId] ?? null;
  } catch {
    return null;
  }
}
