// refactor-rb 三域接口封装（库存/客户/营销）：统一分页口径与友好错误。
// 错误一律抛 Error(中文业务文案)，页面经 friendlyError 展示，禁止原始异常上屏。
import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from './api';

async function rbFetch<T>(path: string, init?: RequestInit): Promise<T> {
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

const qs = (params: Record<string, string | number | boolean | undefined>) => {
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

export interface ExportRecord {
  id: string;
  domain: string;
  filename: string;
  rows: number;
  filter_desc: string;
  created_at: string;
  download_path: string;
  notice?: string;
}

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
    rbFetch<ExportRecord>(`/api/customers/exports${qs(params)}`, { method: 'POST' }),
  exportHistory: () => rbFetch<{ items: ExportRecord[]; total: number }>('/api/customers/exports'),
};

// ---------------------------------------------------------------- 库存
export interface Sku {
  id: string; sku_code: string; product_name: string; spec: string;
  quantity: number; alert_threshold: number; warehouse: string; channel: string;
  source: string; created_at: string; updated_at: string;
  low_stock: boolean; shortage_to_threshold: number;
  on_hand: number; available: number; committed: number; in_transit: number;
  sales_qty_30d: number; daily_avg_30d: number;
  sellable_days: number | null; sellable_note: string | null;
}
export interface InventoryList extends Paged<Sku> {
  low_stock_count: number; total_quantity: number; total_available: number;
  total_in_transit: number; channels: string[]; layer_basis: string; data_as_of: string;
}
export interface SkuTimelineEvent {
  at: string | null; type: string; type_label: string;
  qty_before: number | null; qty_after: number | null; qty_delta: number | null;
  note: string; ref: string;
}
export interface SkuDetail {
  sku: Sku; layer_basis: string; timeline: SkuTimelineEvent[];
  turnover: {
    ready: boolean; sales_qty_window: number; daily_avg: number;
    sellable_days: number | null; safety_stock?: number; target_stock?: number;
    missing?: string[]; basis: string;
  };
  restock: { status: string; suggested_reorder_qty: number | null; next_action: string };
  data_as_of: string;
}
export interface ForecastItem {
  sku_id: string; sku_code: string; product_name: string; spec: string; channel: string;
  quantity: number; alert_threshold: number; sales_qty_window: number; daily_avg: number;
  turnover_days: number | null; safety_stock: number; target_stock: number;
  suggested_reorder_qty: number; projected_stockout_date: string | null; status: string;
}
export interface ForecastResult {
  ready: boolean; notice: string | null; missing: string[]; basis: string;
  params: { days: number; lead_time_days: number; review_days: number };
  items: ForecastItem[]; order_count_window?: number;
  unmatched_sales_lines?: number; unmatched_sales_qty?: number;
}
export interface Supplier {
  id: string; name: string; contact: string; categories: string;
  payment_terms: string; note: string; purchase_count: number;
}
export interface Purchase {
  id: string; supplier_id: string | null; supplier_name: string; sku_id: string;
  sku_code: string; product_name: string; quantity: number; unit_price: number | null;
  total_amount: number | null; status: string; status_label: string; source: string;
  note: string; created_at: string; ordered_at: string | null; received_at: string | null;
}
export interface StocktakeItem {
  id: number; sku_id: string; sku_code: string; product_name: string;
  book_qty: number; counted_qty: number | null; diff: number | null;
}
export interface Stocktake {
  id: string; status: string; note: string; created_at: string;
  completed_at: string | null; items: StocktakeItem[];
  counted_count: number; total_items: number;
  summary?: { adjusted_skus: number; surplus_qty: number; shortage_qty: number; uncounted_skus: number };
}
export interface Transfer {
  id: string; sku_code: string; product_name: string; quantity: number;
  from_channel: string; to_channel: string; note: string; created_at: string;
}
export interface Shipment {
  id: string; order_id: string; carrier: string; tracking_no: string;
  shipped_at: string | null; status: string | null; product_name: string;
  sku_code: string; quantity: number | null; source: string;
}
export interface DeductResult {
  ready: boolean; dry_run: boolean; notice: string | null;
  deducted: Record<string, unknown>[]; unmatched: Record<string, unknown>[];
  already_deducted: Record<string, unknown>[];
}

export const inventoryApi = {
  list: (params: { q?: string; low_only?: boolean; channel?: string; page?: number; page_size?: number; sort?: string }) =>
    rbFetch<InventoryList>(`/api/inventory${qs(params)}`),
  detail: (id: string) => rbFetch<SkuDetail>(`/api/inventory/${encodeURIComponent(id)}/detail`),
  create: (body: Record<string, unknown>) => rbFetch<Sku>('/api/inventory', { method: 'POST', body: JSON.stringify(body) }),
  update: (id: string, body: Record<string, unknown>) =>
    rbFetch<Sku>(`/api/inventory/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  bulkThreshold: (skuIds: string[], threshold: number) =>
    rbFetch<{ updated: number; failed: { id: string; reason: string }[]; notice: string }>(
      '/api/inventory/bulk-threshold', { method: 'POST', body: JSON.stringify({ sku_ids: skuIds, threshold }) }),
  importCsv: (csvText: string) =>
    rbFetch<{ imported: number; updated: number; deduped: number; failed: { line: number; reason: string }[]; total_rows: number }>(
      '/api/inventory/import', { method: 'POST', body: JSON.stringify({ csv_text: csvText, source: 'csv_import' }) }),
  forecast: (days: number, lead: number, review: number) =>
    rbFetch<ForecastResult>(`/api/inventory/forecast${qs({ days, lead_time_days: lead, review_days: review })}`),
  forecastDraft: (skuId: string, quantity?: number) =>
    rbFetch<Purchase>('/api/inventory/forecast/purchase-draft', {
      method: 'POST', body: JSON.stringify({ sku_id: skuId, quantity }),
    }),
  suppliers: () => rbFetch<{ items: Supplier[]; total: number }>('/api/inventory/suppliers'),
  createSupplier: (body: Record<string, unknown>) =>
    rbFetch<Supplier>('/api/inventory/suppliers', { method: 'POST', body: JSON.stringify(body) }),
  deleteSupplier: (id: string) =>
    rbFetch<{ removed: boolean }>(`/api/inventory/suppliers/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  purchases: (status = '') =>
    rbFetch<{ items: Purchase[]; total: number; status_counts: Record<string, number> }>(`/api/inventory/purchases${qs({ status })}`),
  createPurchase: (body: Record<string, unknown>) =>
    rbFetch<Purchase>('/api/inventory/purchases', { method: 'POST', body: JSON.stringify(body) }),
  updatePurchase: (id: string, body: Record<string, unknown>) =>
    rbFetch<Purchase>(`/api/inventory/purchases/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  receivePurchase: (id: string) =>
    rbFetch<Purchase>(`/api/inventory/purchases/${encodeURIComponent(id)}/receive`, { method: 'POST' }),
  stocktakes: () => rbFetch<{ items: Stocktake[]; total: number }>('/api/inventory/stocktakes'),
  createStocktake: (note = '') =>
    rbFetch<Stocktake>('/api/inventory/stocktakes', { method: 'POST', body: JSON.stringify({ note }) }),
  stocktake: (id: string) => rbFetch<Stocktake>(`/api/inventory/stocktakes/${encodeURIComponent(id)}`),
  setCounted: (id: string, skuId: string, countedQty: number) =>
    rbFetch<Stocktake>(`/api/inventory/stocktakes/${encodeURIComponent(id)}/counted`, {
      method: 'PUT', body: JSON.stringify({ sku_id: skuId, counted_qty: countedQty }),
    }),
  completeStocktake: (id: string) =>
    rbFetch<Stocktake>(`/api/inventory/stocktakes/${encodeURIComponent(id)}/complete`, { method: 'POST' }),
  transfers: () => rbFetch<{ items: Transfer[]; total: number; channels: string[]; notice: string | null }>('/api/inventory/transfers'),
  createTransfer: (skuId: string, quantity: number, toChannel: string, note = '') =>
    rbFetch<Transfer>('/api/inventory/transfers', {
      method: 'POST', body: JSON.stringify({ sku_id: skuId, quantity, to_channel: toChannel, note }),
    }),
  shipments: () => rbFetch<{ ready: boolean; notice: string | null; items: Shipment[]; total: number }>('/api/inventory/shipments'),
  deduct: (dryRun: boolean) =>
    rbFetch<DeductResult>('/api/inventory/deduct-by-order', { method: 'POST', body: JSON.stringify({ dry_run: dryRun }) }),
  exportCsv: (params: { q?: string; low_only?: boolean; channel?: string }) =>
    rbFetch<ExportRecord>(`/api/inventory/exports${qs(params)}`, { method: 'POST' }),
  exportHistory: () => rbFetch<{ items: ExportRecord[]; total: number }>('/api/inventory/exports'),
};

// ---------------------------------------------------------------- 营销
export interface EffectSummary {
  has_order_data: boolean; order_count: number | null; sales_cny: number | null;
  discount_cost_cny: number | null; gross_profit_cny: number | null;
  gross_partial?: boolean | null; note: string | null;
}
export interface Campaign {
  id: string; name: string; platform: string; start_date: string; end_date: string;
  campaign_type: string; campaign_type_label: string;
  target_gmv_cny: number | null; target_orders: number | null;
  status: string; status_label: string; note: string | null;
  created_at: string; updated_at: string;
  effect?: EffectSummary; plans?: PlanSummary[]; effect_review?: EffectReview;
}
export interface CampaignsList extends Paged<Campaign> {
  status_counts: Record<string, number>;
  campaign_types: Record<string, string>; campaign_statuses: Record<string, string>;
  effect_basis: string;
}
export interface EffectReview {
  campaign_id: string; campaign_name: string; platform: string;
  start_date: string; end_date: string; status: string;
  target_gmv_cny: number | null; target_orders: number | null;
  has_order_data: boolean; window: string; data_as_of: string;
  aggregates: {
    order_count: number; sales_cny: number; units: number;
    avg_order_value_cny: number | null; basis: string;
  } | null;
  discount: {
    estimable: boolean; discount_cost_cny: number | null;
    triggered_orders: number | null; scheme_labels?: string[]; basis: string;
  } | null;
  gross: {
    available: boolean; partial: boolean; gross_profit_cny: number | null;
    gross_margin_rate: number | null; product_cost_cny: number | null;
    cost_coverage_rate: number; missing_products: { product: string; orders: number }[];
    margin_impact_cny: number | null; basis: string; next_action: string | null;
  } | null;
  attainment: { gmv_rate: number | null; orders_rate: number | null } | null;
  note: string; next_action?: string;
}
export interface SchemeResult {
  key: string; label: string; triggered: boolean;
  received_cny: number; unit_profit: number; margin_rate: number;
  warnings: string[]; notes: string[];
}
export interface CalcResult {
  status: string; price_cny: number; quantity: number; order_total_cny: number;
  cost_note: string | null; assumptions_missing: string[]; missing_items: string[];
  baseline: SchemeResult | null; schemes: SchemeResult[]; combined: SchemeResult | null;
  warnings: string[]; note: string;
  agent_advice?: { basis_label: string; summary: string; recommended: string | null; risks: string[]; actions: string[] };
}
export interface PlanSummary {
  id: string; name: string; campaign_id: string | null; campaign_name: string | null;
  status: string | null; cost_note: string | null; created_at: string;
  summary: { baseline_margin_rate: number | null; schemes: { label: string; margin_rate: number }[]; combined_margin_rate: number | null };
}
export interface RefNode {
  key: string; name: string; window: string; platforms: string[]; tip: string; is_reference: boolean;
}
export interface AdsDiagnosis {
  status: string; has_data: boolean; note: string;
  overall: Record<string, number | null> | null;
  benchmark: { category: string | null; reference: Record<string, { low: number; high: number }> | null; note: string };
  plans: {
    plan_name: string; platform: string | null; category: string | null;
    funnel: Record<string, number | null>;
    benchmark_compare: Record<string, string | null> | null;
    actions: { level: string; plan: string; issue: string; suggestion: string }[];
  }[];
  actions: { level: string; plan: string; issue: string; suggestion: string }[];
  action_counts: Record<string, number>;
}

export const marketingApi = {
  campaigns: (params: { status?: string; platform?: string; campaign_type?: string; q?: string; page?: number; page_size?: number; sort?: string }) =>
    rbFetch<CampaignsList>(`/api/marketing/campaigns${qs(params)}`),
  campaign: (id: string) => rbFetch<Campaign>(`/api/marketing/campaigns/${encodeURIComponent(id)}`),
  createCampaign: (body: Record<string, unknown>) =>
    rbFetch<Campaign>('/api/marketing/campaigns', { method: 'POST', body: JSON.stringify(body) }),
  updateCampaign: (id: string, body: Record<string, unknown>) =>
    rbFetch<Campaign>(`/api/marketing/campaigns/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteCampaign: (id: string) =>
    rbFetch<{ deleted: boolean }>(`/api/marketing/campaigns/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  effectReview: (id: string) =>
    rbFetch<EffectReview>(`/api/marketing/campaigns/${encodeURIComponent(id)}/effect-review`),
  referenceCalendar: () =>
    rbFetch<{ items: RefNode[]; total: number; note: string }>('/api/marketing/reference-calendar'),
  calcPromo: (body: Record<string, unknown>) =>
    rbFetch<CalcResult>('/api/marketing/promo/calc', { method: 'POST', body: JSON.stringify(body) }),
  savePlan: (name: string, input: Record<string, unknown>, campaignId?: string) =>
    rbFetch<PlanSummary>('/api/marketing/promo/plans', {
      method: 'POST', body: JSON.stringify({ name, input, campaign_id: campaignId || null }),
    }),
  plans: (campaignId = '') =>
    rbFetch<{ items: PlanSummary[]; total: number }>(`/api/marketing/promo/plans${qs({ campaign_id: campaignId })}`),
  deletePlan: (id: string) =>
    rbFetch<{ deleted: boolean }>(`/api/marketing/promo/plans/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  importAds: (csvText: string) =>
    rbFetch<{ imported: number; skipped: number; errors: { row: number; error: string }[] }>(
      '/api/marketing/ads/import', { method: 'POST', body: JSON.stringify({ csv_text: csvText }) }),
  adsDiagnosis: () => rbFetch<AdsDiagnosis>('/api/marketing/ads/diagnosis'),
};
