// 商品 API（原 api-ra 商品段）：与 orders.ts 共用 raFetch / RaError 口径。
import { downloadExportCsv, raFetch } from './orders';
import type { ExportRecord, ViewCount } from './orders';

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
    return downloadExportCsv(`/api/products/export/${encodeURIComponent(id)}/download`, filename);
  },
  pricingSuggest(body: Record<string, unknown>): Promise<Record<string, any>> {
    return raFetch('/api/marketing/pricing/suggest', {
      method: 'POST', body: JSON.stringify(body),
    });
  },
};
