// types 领域模块：sources（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。

export type SourceHealth = 'connected' | 'needs_key' | 'failed' | 'not_configured';

export interface SourceItem {
  id: string; name: string; platform: string; tier: string; method: string; status: string;
  last_checked: string | null; detail: string;
  // v0.2 health fields (optional; normalized from legacy status when absent)
  health_status?: SourceHealth; last_success_at?: string | null; last_count?: number | null;
  ttl_minutes?: number | null; is_demo?: boolean;
  // 健康矩阵字段（/api/sources 真探活：最近延迟/最近错误/数据时间）
  last_latency_ms?: number | null; last_error?: string | null;
  last_ok_at?: string | null; data_time?: string | null;
  probe_checked_at?: string | null; probe_ok?: boolean | null;
  truth_tier_label?: string;
}

export function normalizeSourceHealth(s: SourceItem): SourceHealth {
  if (s.health_status) return s.health_status;
  const map: Record<string, SourceHealth> = { ok: 'connected', connected: 'connected', available: 'connected', needs_key: 'needs_key', needs_login: 'needs_key', not_configured: 'not_configured', disabled: 'not_configured', error: 'failed', failed: 'failed' };
  return map[s.status] ?? 'not_configured';
}
