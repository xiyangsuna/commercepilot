// types 领域模块：admin（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。

export interface BackendUser { id: number; username: string; email?: string; role: 'owner' | 'admin' | 'operator'; is_active: boolean; is_superuser?: boolean; created_at: string; }

export interface AuditLogItem {
  id: number; actor: string; role: string; action: string; target_type: string; target_id: string;
  detail: Record<string, unknown>; ip: string; request_id: string; created_at: string;
}

export interface BackupItem { id: number; filename: string; size_bytes: number; kind: string; created_at: string; note: string; exists: boolean; }

/** LLM 模式状态（GET /api/llm/status，admin-only；operator 403 时前端回退健康接口口径）。 */

export interface LlmStatus {
  enabled: boolean; mode: 'llm' | 'rule'; mode_label: string;
  provider: string | null; model: string | null; base_url?: string | null;
  max_cost_cny_per_run?: number; timeout_s?: number; max_retries?: number;
  gateway?: string; fallbacks?: string[]; missing?: string[]; note?: string;
}

export interface LlmCostBucket { prompt_tokens: number; completion_tokens: number; cost_cny: number; calls: number; }

export interface LlmCostEntry {
  run_id: string; agent: string; model: string; prompt_tokens: number; completion_tokens: number;
  cost_usd: number; cost_cny: number; duration_ms: number | null; created_at: string;
  degraded?: boolean; fallback_used?: string | null;
}

export interface LlmCosts {
  run_id: string | null;
  total: { prompt_tokens: number; completion_tokens: number; cost_usd: number; cost_cny: number; calls: number };
  by_agent: Record<string, LlmCostBucket>;
  by_model: Record<string, LlmCostBucket>;
  entries: LlmCostEntry[];
}

/** 上架物料产品参数（商家录入的事实来源）。 */
