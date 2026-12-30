// 客户 API（原 api-rb 客户段）。
import { rbFetch, qs } from './commerce';
import type { Paged, CommerceExportRecord } from './commerce';

// ---------------------------------------------------------------- 客户
export interface RiskFlag { code: string; label: string; level: string; basis: string }
export interface CustomerItem {
  key: string; label: string; identified: boolean;
  purchase_count: number; purchase_amount: number; avg_order_amount: number | null;
  last_order_at: string | null; consultation_count: number;
  last_consultation_at: string | null; ticket_count: number;
  risk_level: string; risk_flags: RiskFlag[]; tags: string[];
  segments: string[]; segment_labels: string[];
}
export interface CustomersList extends Paged<CustomerItem> {
  notice: string | null; orders_ready: boolean; orders_notice: string | null;
  order_count: number; ticket_count: number; demo_tickets_excluded: number;
  segment_counts: Record<string, number>; segment_rules: string;
  segments_meta: Record<string, string>; unlinked_count: number; data_as_of: string;
}
export interface CustomerOrder {
  id: string; platform: string; amount: number | null; created_at: string | null;
  status: string | null; is_refund?: boolean;
  items: { product_name: string; sku_code: string; quantity: number }[];
}
export interface CustomerTicket {
  id: string; category: string; status: string; text: string;
  order_id: string | null; created_at: string; is_demo: boolean;
}
export interface TimelineEvent {
  type: 'order' | 'ticket' | 'note'; at: string | null; title: string;
  detail: string; author?: string; ref_id?: string;
}
export interface CustomerDetail extends CustomerItem {
  profile: {
    key: string; label: string; identified: boolean; sources: string[];
    source_desc: string; first_activity_at: string | null;
    last_activity_at: string | null; platforms: string[];
  };
  stats: {
    purchase_count: number; purchase_amount: number; avg_order_amount: number | null;
    last_purchase_at: string | null; first_purchase_at: string | null;
    refund_order_count: number; consultation_count: number; ticket_count: number;
    last_consultation_at: string | null; basis: string;
  };
  risk_rules: string; segment_rules: string;
  notes: { id: string; text: string; author: string; created_at: string }[];
  timeline: TimelineEvent[]; orders: CustomerOrder[]; tickets: CustomerTicket[];
  orders_ready: boolean; orders_notice: string | null; data_as_of: string;
}
export interface UnlinkedItem {
  ticket_id: string; category: string; status: string; text: string;
  order_id: string | null; created_at: string; is_demo: boolean;
  unlinked_reason: string;
}
export interface UnlinkedList extends Paged<UnlinkedItem> {
  notice: string; link_rule: string; data_as_of: string;
}

export const customersApi = {
  list: (params: { q?: string; page?: number; page_size?: number; sort?: string; risk?: string; segment?: string }) =>
    rbFetch<CustomersList>(`/api/customers${qs(params)}`),
  detail: (key: string) => rbFetch<CustomerDetail>(`/api/customers/${encodeURIComponent(key)}`),
  unlinked: (page = 1, pageSize = 20) =>
    rbFetch<UnlinkedList>(`/api/customers/unlinked-consultations${qs({ page, page_size: pageSize })}`),
  addTag: (key: string, tag: string) =>
    rbFetch<{ key: string; tags: string[] }>(`/api/customers/${encodeURIComponent(key)}/tags`, {
      method: 'POST', body: JSON.stringify({ tag }),
    }),
  removeTag: (key: string, tag: string) =>
    rbFetch<{ key: string; tags: string[] }>(`/api/customers/${encodeURIComponent(key)}/tags${qs({ tag })}`, { method: 'DELETE' }),
  addNote: (key: string, text: string) =>
    rbFetch<{ id: string; notes: CustomerDetail['notes'] }>(`/api/customers/${encodeURIComponent(key)}/notes`, {
      method: 'POST', body: JSON.stringify({ text }),
    }),
  exportCsv: (params: { q?: string; segment?: string; risk?: string }) =>
    rbFetch<CommerceExportRecord>(`/api/customers/exports${qs(params)}`, { method: 'POST' }),
  exportHistory: () => rbFetch<{ items: CommerceExportRecord[]; total: number }>('/api/customers/exports'),
};

