import type {
  AnalysisResult,
  AuditLogItem,
  AutomationLog,
  BackendUser,
  BackupItem,
  Brand,
  BrandDetail,
  Candidate,
  ConnectorStatus,
  EvalReport,
  EvalTrendPoint,
  EvolutionProposal,
  Health,
  Hotspot,
  ListingMaterial,
  LlmCosts,
  LlmStatus,
  MerchantCostConfig,
  MerchantCostImportResult,
  PipelineRun,
  Playbook,
  ProductParamsInput,
  ProfitInput,
  ProfitResult,
  RunListItem,
  Scores,
  Sla,
  SourceItem,
  Summary,
  TeamRun,
  Ticket,
  TraceEvent,
  TriageResult,
} from './types';
import {
  normalizeAnalysis,
  normalizeAutomationLogs,
  normalizeConnectorStatus,
  normalizeEvalReport,
  normalizeEvalTrends,
  normalizePipeline,
  normalizePlaybook,
  normalizeProposals,
  normalizeTeamRun,
  normalizeTrace,
  normalizeTraceEvent,
} from './types';

/** 后端选品结论状态：ok 可下结论；insufficient_data 拒绝结论；offline_seed 显式离线种子模式。 */
export type SelectionStatus = 'ok' | 'insufficient_data' | 'offline_seed';

export interface SelectionSearchResult {
  candidates: Candidate[];
  selection_status: SelectionStatus;
  missing_items: string[];
  fallback_demo: boolean;
  use_real: boolean;
  data_status: string;
  notice: string;
  insufficient_note?: string;
  data_notes: string[];
  real_count: number;
  seed_count: number;
  priced_total: number;
  sample_total: number;
}

const BASE: string = (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE ?? 'http://localhost:8000';
export const API_BASE = BASE;
export let liveMode = false;
export let healthInfo: Health | null = null;

export class ApiError extends Error {
  status?: number;

  constructor(message: string, status?: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function requireLive() {
  if (!liveMode) {
    throw new ApiError(`后端未连接（${BASE}）。请启动后端服务后重试，页面不会展示本地样本数据。`);
  }
}

async function readError(response: Response): Promise<string> {
  const fallback = `HTTP ${response.status}`;
  try {
    const data = (await response.clone().json()) as { detail?: unknown; message?: unknown; error?: unknown };
    // 后端统一错误体：{ error: { code, message } }
    const nested = data.error && typeof data.error === 'object' ? (data.error as { message?: unknown }).message : undefined;
    const detail = nested ?? data.detail ?? data.message ?? (typeof data.error === 'string' ? data.error : undefined);
    if (typeof detail === 'string' && detail.trim()) return `${fallback}：${detail}`;
    if (detail && typeof detail === 'object') return `${fallback}：${JSON.stringify(detail)}`;
  } catch {
    // 非 JSON 错误响应使用状态码兜底。
  }
  return fallback;
}

/** 会话失效（后端 401）时通知应用壳清除本地会话并回到登录页。 */
export const UNAUTHORIZED_EVENT = 'cp:unauthorized';

function notifyUnauthorized() {
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
}

// GET 短时缓存（30s stale-while-revalidate）：慢连接下路由切换先渲染缓存、后台静默刷新。
const GET_CACHE_TTL_MS = 30000;
const getCache = new Map<string, { at: number; data: unknown }>();
const getInflight = new Map<string, Promise<unknown>>();

async function req<T>(path: string, init?: RequestInit, timeoutMs = 8000): Promise<T> {
  const isGet = !init?.method || init.method.toUpperCase() === 'GET';
  if (isGet) {
    const hit = getCache.get(path);
    if (hit && Date.now() - hit.at < GET_CACHE_TTL_MS) {
      // 后台刷新，不阻塞渲染。
      if (!getInflight.has(path)) {
        const refresh = reqRaw<T>(path, init, timeoutMs)
          .then((data) => { getCache.set(path, { at: Date.now(), data }); return data; })
          .catch(() => hit.data as T)
          .finally(() => getInflight.delete(path));
        getInflight.set(path, refresh);
      }
      return hit.data as T;
    }
    const inflight = getInflight.get(path);
    if (inflight) return inflight as Promise<T>;
    const promise = reqRaw<T>(path, init, timeoutMs)
      .then((data) => { getCache.set(path, { at: Date.now(), data }); return data; })
      .finally(() => getInflight.delete(path));
    getInflight.set(path, promise);
    return promise;
  }
  return reqRaw<T>(path, init, timeoutMs);
}

async function reqRaw<T>(path: string, init?: RequestInit, timeoutMs = 8000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${BASE}${path}`, {
      ...init,
      signal: ctrl.signal,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
    if (!response.ok) {
      if (response.status === 401) notifyUnauthorized();
      throw new ApiError(await readError(response), response.status);
    }
    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError(`请求超时：${path}`);
    }
    throw new ApiError(error instanceof Error ? error.message : `请求失败：${path}`);
  } finally {
    clearTimeout(timer);
  }
}

async function reqText(path: string, timeoutMs = 15000): Promise<string> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${BASE}${path}`, { signal: ctrl.signal, credentials: 'include' });
    if (!response.ok) {
      if (response.status === 401) notifyUnauthorized();
      throw new ApiError(await readError(response), response.status);
    }
    const contentType = response.headers.get('content-type') ?? '';
    if (contentType.includes('application/json')) {
      const data = (await response.json()) as { markdown?: string; content?: string };
      return data.markdown ?? data.content ?? JSON.stringify(data, null, 2);
    }
    return response.text();
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === 'AbortError') throw new ApiError(`请求超时：${path}`);
    throw new ApiError(error instanceof Error ? error.message : `请求失败：${path}`);
  } finally {
    clearTimeout(timer);
  }
}

export async function probeHealth(): Promise<boolean> {
  try {
    healthInfo = await req<Health>('/api/health', undefined, 2500);
    liveMode = true;
  } catch {
    liveMode = false;
    healthInfo = null;
  }
  return liveMode;
}

const marketParam = (market: string) => (market === 'both' ? '' : market);

export function isRealCandidate(candidate: Candidate): boolean {
  const provenance = candidate.provenance as unknown;
  const source = provenance && typeof provenance === 'object' ? String((provenance as { source?: unknown }).source ?? '') : '';
  return !candidate.is_demo && !candidate.fallback_demo && source !== 'demo_seed' && source !== 'seed_offline';
}

function numOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** 把后端候选归一化为前端 Candidate：null 分数/价格原样保留，后端 price_band 映射到 price_band_stats。 */
function normalizeCandidate(raw: Record<string, unknown>): Candidate {
  const scoresRaw = (raw.scores ?? {}) as Record<string, unknown>;
  const profitRaw = (raw.profit ?? {}) as Record<string, unknown>;
  const band = raw.price_band_stats ?? raw.price_band;
  const verdict = ['go', 'watch', 'no_go', 'insufficient_data'].includes(String(raw.verdict))
    ? (raw.verdict as Candidate['verdict'])
    : 'insufficient_data';
  return {
    ...(raw as unknown as Candidate),
    price_cny: numOrNull(raw.price_cny),
    cost_cny: numOrNull(raw.cost_cny),
    total_score: numOrNull(raw.total_score),
    scores: {
      demand: numOrNull(scoresRaw.demand),
      competition: numOrNull(scoresRaw.competition),
      margin: numOrNull(scoresRaw.margin),
      trend: numOrNull(scoresRaw.trend),
      risk: numOrNull(scoresRaw.risk),
    },
    profit: {
      unit_profit: numOrNull(profitRaw.unit_profit),
      margin_rate: numOrNull(profitRaw.margin_rate),
      breakeven_units: numOrNull(profitRaw.breakeven_units),
      assumptions_missing: Array.isArray(profitRaw.assumptions_missing) ? (profitRaw.assumptions_missing as string[]) : [],
    },
    verdict,
    confidence: numOrNull(raw.confidence) ?? undefined,
    missing_signals: Array.isArray(raw.missing_signals) ? (raw.missing_signals as string[]) : [],
    priced_count: numOrNull(raw.priced_count) ?? undefined,
    shop_count: numOrNull(raw.shop_count) ?? undefined,
    price_band_stats: band && typeof band === 'object' ? (band as Candidate['price_band_stats']) : null,
  };
}

function selectionResult(raw: Record<string, unknown>): SelectionSearchResult {
  const candidates = (Array.isArray(raw.candidates) ? raw.candidates : []).map((item) => normalizeCandidate(item as Record<string, unknown>));
  const statusRaw = String(raw.selection_status ?? '');
  const selectionStatus: SelectionStatus = statusRaw === 'ok' || statusRaw === 'offline_seed' ? statusRaw : 'insufficient_data';
  const missingItems = Array.isArray(raw.missing_items) ? (raw.missing_items as string[]) : [];
  const realCount = candidates.filter(isRealCandidate).length;
  const pricedTotal = candidates.reduce((sum, candidate) => sum + (candidate.priced_count ?? 0), 0);
  const sampleTotal = candidates.reduce((sum, candidate) => sum + (candidate.sample_count ?? 0), 0);
  const notice =
    selectionStatus === 'ok'
      ? `真实商品聚类 ${candidates.length} 个候选（样本 ${sampleTotal} 条、带价 ${pricedTotal} 条），可进入利润测算与选品结论。`
      : selectionStatus === 'offline_seed'
        ? '离线种子模式（use_real=false）：候选来自演示品类库，仅供评估确定性，不能作为下单结论。'
        : (typeof raw.insufficient_note === 'string' && raw.insufficient_note)
          || `真实数据不足以支撑选品结论，缺失：${missingItems.join('、') || '关键信号'}。补齐后重跑分析。`;
  return {
    candidates,
    selection_status: selectionStatus,
    missing_items: missingItems,
    fallback_demo: raw.fallback_demo === true,
    use_real: raw.use_real !== false,
    data_status: String(raw.data_status ?? ''),
    notice,
    insufficient_note: typeof raw.insufficient_note === 'string' ? raw.insufficient_note : undefined,
    data_notes: Array.isArray(raw.data_notes) ? (raw.data_notes as string[]) : [],
    real_count: realCount,
    seed_count: candidates.length - realCount,
    priced_total: pricedTotal,
    sample_total: sampleTotal,
  };
}

export const api = {
  /** 首屏聚合：summary+tickets+runs+hotspots 一次请求（慢连接优化）。 */
  async overviewBootstrap(market: string): Promise<{
    summary: Summary;
    tickets: { items: Ticket[]; sla: Sla };
    runs: { items: RunListItem[]; total: number };
    hotspots: { items: Hotspot[]; total: number; page: number; page_size: number };
  }> {
    requireLive();
    return req(`/api/overview/bootstrap?market=${marketParam(market)}`, undefined, 30000);
  },

  /** 状态聚合（首屏后空闲加载）：proposals + connectors/sources（operator 为 null）。 */
  async overviewStatus(): Promise<{
    proposals: EvolutionProposal[];
    connectors: ConnectorStatus | null;
    sources: { items: SourceItem[] } | null;
  }> {
    requireLive();
    const raw = await req<{ proposals: unknown; connectors: unknown; sources: { items: SourceItem[] } | null }>('/api/overview/status', undefined, 30000);
    return {
      proposals: normalizeProposals(raw.proposals),
      connectors: raw.connectors ? normalizeConnectorStatus(raw.connectors) : null,
      sources: raw.sources,
    };
  },

  async summary(market: string): Promise<Summary> {
    requireLive();
    return req(`/api/dashboard/summary?market=${marketParam(market)}`);
  },

  async hotspots(market: string, page = 1, pageSize = 100): Promise<{ items: Hotspot[]; total: number; page: number; page_size: number }> {
    requireLive();
    return req(`/api/hotspots?market=${marketParam(market)}&page=${page}&page_size=${pageSize}`);
  },

  async brands(market: string): Promise<{ items: Brand[]; total: number }> {
    requireLive();
    return req(`/api/brands?market=${marketParam(market)}`);
  },

  async brandDetail(name: string): Promise<BrandDetail> {
    requireLive();
    return req(`/api/brands/${encodeURIComponent(name)}`);
  },

  async analyze(keyword: string, market: string, budget: number, weights?: Partial<Scores>): Promise<SelectionSearchResult> {
    requireLive();
    const raw = await req<Record<string, unknown>>('/api/selection/analyze', {
      method: 'POST',
      body: JSON.stringify({ keyword, market, budget_cny: budget, weights }),
    }, 60000);
    return selectionResult(raw);
  },

  async selectionSearch(keyword: string, market: string, budget = 10000, weights?: Partial<Scores>): Promise<SelectionSearchResult> {
    return api.analyze(keyword, market, budget, weights);
  },

  async profit(input: ProfitInput): Promise<ProfitResult> {
    requireLive();
    return req('/api/selection/profit', { method: 'POST', body: JSON.stringify(input) });
  },

  async tickets(): Promise<{ items: Ticket[]; sla: Sla }> {
    requireLive();
    return req('/api/support/tickets');
  },

  async triage(text: string): Promise<TriageResult> {
    requireLive();
    return req('/api/support/triage', { method: 'POST', body: JSON.stringify({ text }) });
  },

  async approveTicket(id: string, approver: string, ok: boolean): Promise<unknown> {
    requireLive();
    return req(`/api/support/tickets/${encodeURIComponent(id)}/${ok ? 'approve' : 'reject'}`, {
      method: 'POST',
      body: JSON.stringify({ approver }),
    });
  },

  async sources(): Promise<{ items: SourceItem[] }> {
    requireLive();
    return req('/api/sources');
  },

  async connectorsStatus(): Promise<ConnectorStatus> {
    requireLive();
    return normalizeConnectorStatus(await req('/api/connectors/status'));
  },

  async importSource(sourceName: string, records: unknown): Promise<{ imported: number; errors: string[] }> {
    requireLive();
    return req('/api/sources/import', { method: 'POST', body: JSON.stringify({ source_name: sourceName, records }) });
  },

  async refreshSources(): Promise<{ results: { source: string; ok: boolean; count: number; error: string | null }[] }> {
    requireLive();
    return req('/api/sources/refresh', { method: 'POST', body: '{}' }, 60000);
  },

  async refreshSource(id: string): Promise<{ ok: boolean; count: number; error: string | null }> {
    requireLive();
    try {
      return await req(`/api/sources/${encodeURIComponent(id)}/refresh`, { method: 'POST', body: '{}' }, 30000);
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        const result = await api.refreshSources();
        const hit = result.results[0];
        return hit ? { ok: hit.ok, count: hit.count, error: hit.error } : { ok: false, count: 0, error: '后端未返回刷新结果' };
      }
      throw error;
    }
  },

  async runTeam(goal: string, market: string): Promise<TeamRun> {
    requireLive();
    return normalizeTeamRun(await req('/api/team/run', { method: 'POST', body: JSON.stringify({ goal, market }) }, 120000));
  },

  async resumeRun(id: string, decision: 'approve' | 'reject'): Promise<unknown> {
    requireLive();
    return req(`/api/team/runs/${encodeURIComponent(id)}/resume`, { method: 'POST', body: JSON.stringify({ decision }) });
  },

  async runs(): Promise<{ items: RunListItem[]; total: number }> {
    requireLive();
    return req('/api/team/runs');
  },

  async runDetail(id: string): Promise<TeamRun> {
    requireLive();
    return normalizeTeamRun(await req(`/api/team/runs/${encodeURIComponent(id)}`));
  },

  async dailyReport(): Promise<{ date: string; markdown: string }> {
    requireLive();
    return req('/api/reports/daily');
  },

  async startAnalysis(question: string, market: string): Promise<AnalysisResult> {
    requireLive();
    const raw = await req<Record<string, unknown>>('/api/analysis/start', {
      method: 'POST',
      body: JSON.stringify({ question, market }),
    }, 180000);
    const result = normalizeAnalysis(raw, question);
    if (!result.claims.length && result.id) {
      try {
        return normalizeAnalysis(await req(`/api/analysis/${encodeURIComponent(result.id)}`), question);
      } catch {
        return result;
      }
    }
    return result;
  },

  async getAnalysis(id: string): Promise<AnalysisResult> {
    requireLive();
    return normalizeAnalysis(await req(`/api/analysis/${encodeURIComponent(id)}`));
  },

  async getTrace(id: string): Promise<TraceEvent[]> {
    requireLive();
    return normalizeTrace(await req(`/api/analysis/${encodeURIComponent(id)}/trace`));
  },

  async followupAnalysis(id: string, question: string, current: AnalysisResult): Promise<{ result: AnalysisResult; trace: TraceEvent[] }> {
    requireLive();
    const raw = await req<Record<string, unknown>>(`/api/analysis/${encodeURIComponent(id)}/followup`, {
      method: 'POST',
      body: JSON.stringify({ question }),
    }, 180000);
    const result = normalizeAnalysis(raw, current.question);
    const trace = await api.getTrace(id).catch(() => [] as TraceEvent[]);
    return { result: result.claims.length ? result : current, trace };
  },

  async startPipeline(category: string, market: string, budget: number): Promise<PipelineRun> {
    requireLive();
    return normalizePipeline(await req('/api/pipeline/start', {
      method: 'POST',
      body: JSON.stringify({ category, market, budget_cny: budget }),
    }, 180000));
  },

  async getPipeline(id: string): Promise<PipelineRun> {
    requireLive();
    return normalizePipeline(await req(`/api/pipeline/${encodeURIComponent(id)}`));
  },

  async advancePipeline(id: string): Promise<PipelineRun> {
    requireLive();
    return normalizePipeline(await req(`/api/pipeline/${encodeURIComponent(id)}/advance`, { method: 'POST', body: '{}' }, 180000));
  },

  async approvePipeline(id: string, gateKey: string, ok: boolean, reason: string): Promise<PipelineRun> {
    requireLive();
    return normalizePipeline(await req(`/api/pipeline/${encodeURIComponent(id)}/approve`, {
      method: 'POST',
      body: JSON.stringify({ gate: gateKey, gate_key: gateKey, decision: ok ? 'approve' : 'reject', approved: ok, reason }),
    }, 60000));
  },

  async exportPipeline(id: string): Promise<string> {
    requireLive();
    return reqText(`/api/pipeline/${encodeURIComponent(id)}/export`);
  },

  async playbooks(q: string, scene: string, market: string): Promise<{ items: Playbook[]; total: number }> {
    requireLive();
    const qs = new URLSearchParams();
    if (q) qs.set('q', q);
    if (scene && scene !== '全部') qs.set('scene', scene);
    if (market && market !== 'both') qs.set('market', market);
    const raw = await req<Record<string, unknown>>(`/api/knowledge/playbooks?${qs.toString()}`);
    const list = (Array.isArray(raw.items) ? raw.items : Array.isArray(raw) ? raw : []) as unknown[];
    const items = list.map((item, index) => normalizePlaybook(item, index));
    return { items, total: typeof raw.total === 'number' ? raw.total : items.length };
  },

  async importPlaybook(input: { url?: string; text?: string; title?: string; scene: string; market: string }): Promise<Playbook> {
    requireLive();
    return normalizePlaybook(await req('/api/knowledge/import', { method: 'POST', body: JSON.stringify(input) }, 60000));
  },

  async evalReport(): Promise<EvalReport> {
    requireLive();
    return normalizeEvalReport(await req('/api/eval/report', undefined, 30000));
  },

  async evalTrends(): Promise<EvalTrendPoint[]> {
    requireLive();
    return normalizeEvalTrends(await req('/api/eval/trends', undefined, 30000));
  },

  async automationLogs(): Promise<AutomationLog[]> {
    requireLive();
    return normalizeAutomationLogs(await req('/api/automation/logs', undefined, 30000));
  },

  async automationProposals(): Promise<EvolutionProposal[]> {
    requireLive();
    return normalizeProposals(await req('/api/automation/proposals', undefined, 30000));
  },

  async decideProposal(id: string, decision: 'approve' | 'reject'): Promise<EvolutionProposal[]> {
    requireLive();
    await req(`/api/automation/proposals/${encodeURIComponent(id)}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }, 30000);
    return api.automationProposals();
  },

  // ---- 商家成本配置（管理端，admin-only）----
  async merchantCosts(platform = '', category = ''): Promise<{ items: MerchantCostConfig[] }> {
    requireLive();
    const qs = new URLSearchParams();
    if (platform) qs.set('platform', platform);
    if (category) qs.set('category', category);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return req(`/api/merchant/costs${suffix}`);
  },

  async upsertMerchantCost(input: Partial<MerchantCostConfig> & { platform: string; category: string }): Promise<MerchantCostConfig> {
    requireLive();
    return req('/api/merchant/costs', { method: 'POST', body: JSON.stringify(input) });
  },

  async deleteMerchantCost(id: string): Promise<{ deleted: boolean; id: string }> {
    requireLive();
    return req(`/api/merchant/costs/${encodeURIComponent(id)}`, { method: 'DELETE' });
  },

  async importMerchantCosts(csvText: string, defaultPlatform = '', defaultCategory = ''): Promise<MerchantCostImportResult> {
    requireLive();
    return req('/api/merchant/costs/import', {
      method: 'POST',
      body: JSON.stringify({ csv_text: csvText, default_platform: defaultPlatform, default_category: defaultCategory }),
    }, 30000);
  },

  // ---- 用户管理（管理端，admin-only）----
  async users(): Promise<{ items: BackendUser[] }> {
    requireLive();
    return req('/api/auth/users');
  },

  async createUser(username: string, password: string, role: 'admin' | 'operator'): Promise<{ id: number; username: string; role: string }> {
    requireLive();
    return req('/api/auth/users', { method: 'POST', body: JSON.stringify({ username, password, role }) });
  },

  // ---- 审计日志与备份（管理端，admin-only）----
  async auditLogs(action = '', actor = '', limit = 200): Promise<{ items: AuditLogItem[]; total: number }> {
    requireLive();
    const qs = new URLSearchParams({ limit: String(limit) });
    if (action) qs.set('action', action);
    if (actor) qs.set('actor', actor);
    return req(`/api/audit/logs?${qs.toString()}`);
  },

  async backups(): Promise<{ items: BackupItem[]; keep: number }> {
    requireLive();
    return req('/api/admin/backups');
  },

  async createBackup(): Promise<BackupItem> {
    requireLive();
    return req('/api/admin/backups', { method: 'POST', body: '{}' }, 60000);
  },

  async restoreBackup(filename: string): Promise<Record<string, unknown>> {
    requireLive();
    return req('/api/admin/backups/restore', { method: 'POST', body: JSON.stringify({ filename }) }, 60000);
  },

  // ---- LLM 状态与成本台账（/api/llm/* 为 admin-only，operator 调用 403）----
  async llmStatus(): Promise<LlmStatus> {
    requireLive();
    return req('/api/llm/status');
  },

  async llmCosts(limit = 200): Promise<LlmCosts> {
    requireLive();
    return req(`/api/llm/costs?limit=${limit}`);
  },

  // ---- 上架物料（运营端）----
  async createListingMaterial(params: ProductParamsInput): Promise<ListingMaterial> {
    requireLive();
    // 后端 ProductParams.price_cny 为 float（默认 None 但不接受显式 null），空价时省略字段。
    const body = { ...params } as Record<string, unknown>;
    if (body.price_cny == null) delete body.price_cny;
    return req('/api/listing/materials', { method: 'POST', body: JSON.stringify({ params: body }) }, 180000);
  },

  async createListingFromSelection(
    params: ProductParamsInput,
    candidate?: Record<string, unknown> | null,
    evidence: unknown[] = [],
    brandNames: string[] = [],
  ): Promise<ListingMaterial> {
    requireLive();
    const body = { ...params } as Record<string, unknown>;
    if (body.price_cny == null) delete body.price_cny;
    return req('/api/listing/materials/from-selection', {
      method: 'POST',
      body: JSON.stringify({ params: body, candidate: candidate ?? null, evidence, brand_names: brandNames }),
    }, 180000);
  },

  async getListingMaterial(id: string): Promise<ListingMaterial> {
    requireLive();
    return req(`/api/listing/materials/${encodeURIComponent(id)}`);
  },

  async updateListingMaterial(id: string, edits: Record<string, unknown>): Promise<ListingMaterial> {
    requireLive();
    return req(`/api/listing/materials/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(edits) }, 60000);
  },

  async exportListingMaterial(id: string, format: 'md' | 'txt'): Promise<string> {
    requireLive();
    return reqText(`/api/listing/materials/${encodeURIComponent(id)}/export?format=${format}`);
  },
};

export function subscribeAnalysisEvents(
  id: string,
  handlers: { onEvent: (event: TraceEvent) => void; onOpen?: () => void; onFallback: (reason: string) => void },
): () => void {
  let closed = false;
  let errors = 0;
  let gotEvent = false;
  let fallbackFired = false;
  const fireFallback = (reason: string) => {
    if (!closed && !fallbackFired) {
      fallbackFired = true;
      handlers.onFallback(reason);
    }
  };
  let source: EventSource | null = null;
  try {
    source = new EventSource(`${BASE}/api/analysis/${encodeURIComponent(id)}/events`, { withCredentials: true });
  } catch {
    fireFallback('浏览器不支持 EventSource');
    return () => undefined;
  }
  const noEventTimer = setTimeout(() => {
    if (!gotEvent) fireFallback('SSE 长时间无事件');
  }, 15000);
  source.addEventListener('open', () => {
    errors = 0;
    handlers.onOpen?.();
  });
  const onTraceMessage = (message: Event) => {
    gotEvent = true;
    errors = 0;
    try {
      const raw = JSON.parse((message as MessageEvent).data as string) as unknown;
      const seqHint = Number((message as MessageEvent).lastEventId);
      handlers.onEvent(normalizeTraceEvent(raw, 0, Number.isFinite(seqHint) && seqHint > 0 ? seqHint : undefined));
    } catch {
      // 单条坏事件忽略，不中断流。
    }
  };
  for (const type of ['trace', 'plan', 'tool_call', 'judgment', 'critic_challenge', 'response', 'replan', 'decision', 'tool_audit', 'skill_loaded', 'context_assembled']) {
    source.addEventListener(type, onTraceMessage);
  }
  source.onmessage = onTraceMessage;
  source.addEventListener('error', () => {
    errors += 1;
    if (errors >= 3) fireFallback('SSE 连接连续失败');
  });
  return () => {
    closed = true;
    clearTimeout(noEventTimer);
    source?.close();
  };
}
