// 客服画像/时间线 API（原 api-re 客服段）。
import { reFetch } from './aftersale';
import { notifyPendingChanged } from '../api';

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

