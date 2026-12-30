// 营销 API（原 api-rb 营销段）。
import { rbFetch, qs } from './commerce';
import type { Paged } from './commerce';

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
