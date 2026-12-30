// 库存 API（原 api-rb 库存段）。
import { rbFetch, qs } from './commerce';
import type { Paged, CommerceExportRecord } from './commerce';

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
    rbFetch<CommerceExportRecord>(`/api/inventory/exports${qs(params)}`, { method: 'POST' }),
  exportHistory: () => rbFetch<{ items: CommerceExportRecord[]; total: number }>('/api/inventory/exports'),
};

