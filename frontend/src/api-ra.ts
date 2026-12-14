import { API_BASE, isUserFacingMessage, statusFriendlyMessage } from './api';

/**
 * R-A 商品/订单真实商家工作流 API 层。
 * 错误口径：后端中文业务文案直显，其余映射友好提示；RaError 保留状态码，
 * 供页面区分无权限（403）横幅。页面展示一律再经 friendlyError。
 */
export class RaError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'RaError';
    this.status = status;
  }
}

// 状态映射与文案判定统一复用 api.ts 的 statusFriendlyMessage / isUserFacingMessage，
// 避免各 API 层自创口径。

async function raFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch {
    throw new RaError('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let detail = '';
    try {
      const data = (await response.json()) as {
        detail?: unknown; error?: { message?: unknown } | string;
      };
      const nested = data.error && typeof data.error === 'object'
        ? (data.error as { message?: unknown }).message : undefined;
      detail = String(nested ?? data.detail ?? (typeof data.error === 'string' ? data.error : ''));
    } catch { /* 非 JSON 走状态映射 */ }
    if (detail && isUserFacingMessage(detail)) {
      throw new RaError(detail.trim(), response.status);
    }
    console.warn('[api-ra] error detail suppressed for user:', path, response.status, detail);
    throw new RaError(statusFriendlyMessage(response.status), response.status);
  }
  return (await response.json()) as T;
}

async function downloadCsv(path: string, filename: string): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { credentials: 'include' });
  } catch {
    throw new RaError('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    throw new RaError(response.status === 404 ? '要找的内容不存在或已被删除' : '下载失败，请稍后重试', response.status);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// ---------------------------------------------------------------- 类型

export interface ViewCount { key: string; label: string; count: number }

export interface OrderItem {
  id: number;
  platform: string;
  platform_label: string;
  order_no: string;
  product_name: string;
  sku: string;
  quantity: number;
  amount: number;
  goods_amount: number | null;
  freight_amount: number | null;
  discount_amount: number | null;
  buyer_nick: string;
  buyer_masked: boolean;
  ordered_at: string;
  status: string;
  status_label: string;
  payment_status: string;
  payment_status_label: string;
  fulfillment_status: string;
  fulfillment_status_label: string;
  allowed_transitions: string[];
  province: string;
  city: string;
  source: string;
  import_batch_id: string;
  settlement_amount: number | null;
  settlement_status: string;
  settlement_status_label: string;
  reason_code: string;
  reason_label?: string;
  archived: boolean;
  ship_deadline_hours: number;
  ship_due_at: string | null;
  ship_hours_left: number | null;
  ship_overdue: boolean;
}

export interface OperationEvent {
  type: string;
  label: string;
  actor: string;
  note: string;
  created_at: string;
  internal: boolean;
}

export interface OrderDetail extends OrderItem {
  items: {
    product_name: string; sku: string; quantity: number;
    unit_price: number | null; line_amount: number; amount_basis: string;
  }[];
  amount_breakdown: {
    goods_amount: number | null; freight_amount: number | null;
    discount_amount: number | null; paid_amount: number;
    settlement_amount: number | null; missing: string[]; basis: string;
  };
  logistics: {
    shipments: { id: number; carrier: string; tracking_no: string; shipped_at: string }[];
    latest: { id: number; carrier: string; tracking_no: string; shipped_at: string } | null;
    note: string;
  };
  after_sales: {
    tickets: { id: string; category: string; status: string; created_at: string; text_excerpt: string }[];
    refund_reason_code: string; refund_reason_label: string; note: string;
  };
  operation_log: OperationEvent[];
  notes: { id: number; author: string; text: string; created_at: string }[];
  risks: { type: string; label: string; detail: string }[];
  tags: string[];
  shipments?: { id: number; carrier: string; tracking_no: string; shipped_at: string }[];
}

export interface OrdersListResult {
  items: OrderItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  views: ViewCount[];
  summary: {
    order_count: number; total_amount: number; goods_amount: number;
    goods_amount_coverage: number; settlement_amount: number;
    by_status: Record<string, number>;
    by_platform: { platform: string; platform_label: string; order_count: number; total_amount: number; settlement_amount: number }[];
    basis: string;
  };
}

export interface BatchShipResult {
  total: number; success_count: number; failed_count: number;
  results: { order_id: number; ok: boolean; order_no: string; error?: string; note?: string }[];
  duplicates: number[]; basis: string;
}

export interface ExportRecord {
  id: string; filename: string; row_count: number;
  filters: Record<string, string>; created_at: string; basis?: string;
}

export interface ProductItem {
  id: string;
  name: string;
  category: string;
  platform: string;
  platform_label: string;
  url: string;
  image_url: string;
  price_cny: number | null;
  cost_cny: number | null;
  stock: number | null;
  status: string;
  status_label: string;
  lifecycle: string;
  lifecycle_label: string;
  source: string;
  source_label: string;
  selection_id: string | null;
  listing_id: string | null;
  sales_30d: number;
  sellable_days: number | null;
  sellable_basis: string;
  created_at: string;
  updated_at: string;
}

export interface SkuItem {
  id: string; sku_code: string; spec: string;
  price_cny: number; cost_cny: number | null; stock: number | null;
}

export interface ProductDetail extends ProductItem {
  skus: SkuItem[];
  price_history: {
    old_price: number | null; new_price: number; source: string;
    source_label: string; sku_id: string | null; created_at: string;
  }[];
  operation_log: {
    type: string; label: string; actor: string; detail: string;
    created_at: string; internal: boolean;
  }[];
  readiness: {
    checks: { key: string; label: string; passed: boolean; detail: string }[];
    passed: number; total: number; ready: boolean;
  };
  missing_fields: string[];
}

export interface ProductsListResult {
  items: ProductItem[];
  total: number;
  total_all: number;
  page: number;
  page_size: number;
  total_pages: number;
  channels: { value: string; label: string; count: number }[];
  views: ViewCount[];
  summary: { by_status: Record<string, number>; basis: string };
}

export interface PriceProposal {
  id: string; product_id: string; product_name: string; channel_label: string;
  current_price: number; suggested_price: number; basis: string;
  evidence: {
    priced_count?: number; sample_source?: string;
    price_band?: { min: number; p25: number; median: number; p75: number; max: number } | null;
  };
  margin_impact: {
    status: string; margin_rate_now?: number | null;
    margin_rate_suggested?: number | null; note?: string;
  };
  status: string; created_at: string;
}

// ---------------------------------------------------------------- 订单 API

export interface OrdersListParams {
  view?: string; q?: string; platform?: string; status?: string;
  sort?: string; page?: number; pageSize?: number;
  dateFrom?: string; dateTo?: string;
}

export const ordersApi = {
  list(params: OrdersListParams): Promise<OrdersListResult> {
    const qs = new URLSearchParams();
    if (params.view && params.view !== 'all') qs.set('view', params.view);
    if (params.q) qs.set('q', params.q);
    if (params.platform) qs.set('platform', params.platform);
    if (params.status) qs.set('status', params.status);
    if (params.sort) qs.set('sort', params.sort);
    if (params.dateFrom) qs.set('date_from', params.dateFrom);
    if (params.dateTo) qs.set('date_to', params.dateTo);
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 20));
    return raFetch(`/api/orders?${qs.toString()}`);
  },
  detail(id: number): Promise<OrderDetail> {
    return raFetch(`/api/orders/${id}`);
  },
  create(body: Record<string, unknown>): Promise<OrderItem> {
    return raFetch('/api/orders', { method: 'POST', body: JSON.stringify(body) });
  },
  importCsv(csvText: string, platform = ''): Promise<Record<string, any>> {
    return raFetch('/api/orders/import', {
      method: 'POST', body: JSON.stringify({ csv_text: csvText, platform }),
    });
  },
  changeStatus(id: number, status: string): Promise<OrderItem> {
    return raFetch(`/api/orders/${id}/status`, {
      method: 'PUT', body: JSON.stringify({ status }),
    });
  },
  ship(id: number, carrier: string, trackingNo: string): Promise<OrderItem> {
    return raFetch(`/api/orders/${id}/ship`, {
      method: 'POST', body: JSON.stringify({ carrier, tracking_no: trackingNo }),
    });
  },
  batchShip(orderIds: number[], carrier: string, trackingMap: Record<string, string>): Promise<BatchShipResult> {
    return raFetch('/api/orders/batch-ship', {
      method: 'POST',
      body: JSON.stringify({ order_ids: orderIds, carrier, tracking_map: trackingMap }),
    });
  },
  batchArchive(orderIds: number[], archived: boolean): Promise<Record<string, any>> {
    return raFetch('/api/orders/batch-archive', {
      method: 'POST', body: JSON.stringify({ order_ids: orderIds, archived }),
    });
  },
  tagReason(id: number, code: string): Promise<OrderItem> {
    return raFetch(`/api/orders/${id}/reason`, {
      method: 'PUT', body: JSON.stringify({ reason_code: code }),
    });
  },
  addNote(id: number, text: string): Promise<Record<string, any>> {
    return raFetch(`/api/orders/${id}/notes`, {
      method: 'POST', body: JSON.stringify({ text, author: '商家' }),
    });
  },
  anomalyScan(overdueHours = 48): Promise<Record<string, any>> {
    return raFetch('/api/orders/anomaly-scan', {
      method: 'POST', body: JSON.stringify({ overdue_hours: overdueHours }),
    });
  },
  anomalyTicket(orderId: number, anomalyType: string): Promise<Record<string, any>> {
    return raFetch(`/api/orders/${orderId}/anomaly-ticket`, {
      method: 'POST', body: JSON.stringify({ anomaly_type: anomalyType }),
    });
  },
  reasonDictionary(): Promise<{ items: { code: string; label: string }[] }> {
    return raFetch('/api/orders/reason-dictionary');
  },
  reasonStats(): Promise<Record<string, any>> {
    return raFetch('/api/orders/reason-stats');
  },
  addReason(label: string): Promise<Record<string, any>> {
    return raFetch('/api/orders/reason-dictionary', {
      method: 'POST', body: JSON.stringify({ label }),
    });
  },
  adapters(): Promise<{ items: Record<string, any>[]; note: string }> {
    return raFetch('/api/orders/adapters');
  },
  exportOrders(filters: Record<string, string>): Promise<ExportRecord> {
    return raFetch('/api/orders/export', {
      method: 'POST', body: JSON.stringify(filters),
    });
  },
  exportHistory(): Promise<{ items: ExportRecord[]; total: number }> {
    return raFetch('/api/orders/export/history');
  },
  downloadExport(id: string, filename: string): Promise<void> {
    return downloadCsv(`/api/orders/export/${encodeURIComponent(id)}/download`, filename);
  },
};

// ---------------------------------------------------------------- 商品 API

export interface ProductsListParams {
  view?: string; q?: string; channel?: string; lifecycle?: string;
  sort?: string; page?: number; pageSize?: number;
}

export const productsApi = {
  list(params: ProductsListParams): Promise<ProductsListResult> {
    const qs = new URLSearchParams();
    if (params.view && params.view !== 'all') qs.set('view', params.view);
    if (params.q) qs.set('q', params.q);
    if (params.channel && params.channel !== 'all') qs.set('channel', params.channel);
    if (params.lifecycle && params.lifecycle !== 'all') qs.set('lifecycle', params.lifecycle);
    if (params.sort) qs.set('sort', params.sort);
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 20));
    return raFetch(`/api/products?${qs.toString()}`);
  },
  detail(id: string): Promise<ProductDetail> {
    return raFetch(`/api/products/${encodeURIComponent(id)}`);
  },
  create(body: Record<string, unknown>): Promise<{ product: ProductItem; deduplicated: boolean; dedupe_reason: string | null }> {
    return raFetch('/api/products', { method: 'POST', body: JSON.stringify(body) });
  },
  importCsv(csvText: string, defaultPlatform: string): Promise<Record<string, any>> {
    return raFetch('/api/products/import', {
      method: 'POST',
      body: JSON.stringify({ csv_text: csvText, default_platform: defaultPlatform }),
    });
  },
  selectionHistory(keyword: string): Promise<{ cases: Record<string, any>[] }> {
    return raFetch(`/api/selection/deep/history?keyword=${encodeURIComponent(keyword)}`);
  },
  fromSelection(body: Record<string, unknown>): Promise<Record<string, any>> {
    return raFetch('/api/products/from-selection', {
      method: 'POST', body: JSON.stringify(body),
    });
  },
  update(id: string, body: Record<string, unknown>): Promise<ProductDetail> {
    return raFetch(`/api/products/${encodeURIComponent(id)}`, {
      method: 'PUT', body: JSON.stringify(body),
    });
  },
  addSku(id: string, body: Record<string, unknown>): Promise<SkuItem> {
    return raFetch(`/api/products/${encodeURIComponent(id)}/skus`, {
      method: 'POST', body: JSON.stringify(body),
    });
  },
  updateSku(id: string, skuId: string, body: Record<string, unknown>): Promise<SkuItem> {
    return raFetch(`/api/products/${encodeURIComponent(id)}/skus/${encodeURIComponent(skuId)}`, {
      method: 'PUT', body: JSON.stringify(body),
    });
  },
  batchStatus(ids: string[], status: string): Promise<Record<string, any>> {
    return raFetch('/api/products/batch-status', {
      method: 'POST', body: JSON.stringify({ product_ids: ids, status }),
    });
  },
  batchPrice(items: { product_id: string; price_cny: number; cost_cny?: number | null }[]): Promise<Record<string, any>> {
    return raFetch('/api/products/batch-price', {
      method: 'POST', body: JSON.stringify({ items }),
    });
  },
  addNote(id: string, text: string): Promise<Record<string, any>> {
    return raFetch(`/api/products/${encodeURIComponent(id)}/notes`, {
      method: 'POST', body: JSON.stringify({ text, author: '商家' }),
    });
  },
  priceHistory(limit = 50): Promise<{ items: Record<string, any>[]; total: number }> {
    return raFetch(`/api/products/price-history?limit=${limit}`);
  },
  proposals(): Promise<{ items: PriceProposal[]; pending_count: number }> {
    return raFetch('/api/products/price-watch/proposals?status=pending');
  },
  scanPriceWatch(): Promise<Record<string, any>> {
    return raFetch('/api/products/price-watch/scan', {
      method: 'POST', body: JSON.stringify({}),
    });
  },
  decideProposal(id: string, approve: boolean): Promise<Record<string, any>> {
    return raFetch(`/api/products/price-watch/proposals/${encodeURIComponent(id)}/${approve ? 'approve' : 'reject'}`, {
      method: 'POST', body: JSON.stringify({ approver: '商家本人' }),
    });
  },
  adapters(): Promise<{ items: Record<string, any>[]; note: string }> {
    return raFetch('/api/products/adapters');
  },
  exportProducts(filters: Record<string, string>): Promise<ExportRecord> {
    return raFetch('/api/products/export', {
      method: 'POST', body: JSON.stringify(filters),
    });
  },
  exportHistory(): Promise<{ items: ExportRecord[]; total: number }> {
    return raFetch('/api/products/export/history');
  },
  downloadExport(id: string, filename: string): Promise<void> {
    return downloadCsv(`/api/products/export/${encodeURIComponent(id)}/download`, filename);
  },
  pricingSuggest(body: Record<string, unknown>): Promise<Record<string, any>> {
    return raFetch('/api/marketing/pricing/suggest', {
      method: 'POST', body: JSON.stringify(body),
    });
  },
};
