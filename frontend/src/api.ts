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
// 去 Mock（enterprise-pg-demock B 线）：生产构建不注入任何模拟数据层，
// 全部请求走真实后端；后端不可达时由连接指引与真实空状态承接。

/** 后端选品结论状态：ok 可下结论；insufficient_data 拒绝结论；offline_seed 显式离线种子模式。 */
export type SelectionStatus = 'ok' | 'insufficient_data' | 'offline_seed';

export interface ChainHealthResult {
  checked_at: string;
  ok: boolean;
  checks: {
    bridge?: { ok: boolean; source_healthy?: boolean; latency_ms?: number | null; note?: string; error?: string | null };
    tools?: { ok: boolean; registered?: number; smoke?: { ok: boolean; latency_ms?: number; detail?: string } };
    last_run?: { ok: boolean; has_run?: boolean; status?: string; stop_reason?: string; steps?: number; created_at?: string; note?: string };
    llm?: { ok: boolean; mode_label?: string; executor?: string };
  };
}

// E1 观测面板（/api/observability/panel，admin-only）
export interface ObservabilityPanel {
  coverage: {
    total_terminal_codex_runs: number;
    observed_runs: number;
    unobserved_runs: number;
    coverage_rate: number | null;
    coverage_label: string;
    note: string;
  };
  five_metrics: {
    runs: number;
    success_rate?: number;
    hallucination_rate_approx?: number;
    latency_p50_ms?: number | null;
    latency_p95_ms?: number | null;
    credits_per_run_avg?: number;
    structured_validation_failure_rate?: number;
  };
  cost: {
    codex_runs: number;
    total_credits: number;
    verified_runs: number;
    credits_per_verified: number | null;
    cost_cny_estimate: number | null;
    cny_note: string;
    token_note: string;
  };
  evidence_freshness: {
    total: number;
    with_data_time: number;
    data_time_coverage: number | null;
    stale_hours: number;
    stale_count: number;
    stale_rate: number | null;
  };
  langfuse: {
    configured: boolean;
    connection_state: string;
    connection_label: string;
    host: string;
    traces_url: string;
  };
  poller: { running: boolean; enabled: boolean; interval_s: number; last_cycle_at: string | null };
  recent_runs: Array<{
    run_id: string;
    run_id_short: string;
    run_status: string;
    result_quality: string;
    trace_event_count: number;
    score_count: number;
    credits: number;
    evidence_count: number;
    langfuse_label: string;
    langfuse_trace_url: string | null;
    observed_at: string;
    error: string | null;
  }>;
}

// E4 失败归因（/api/observability/attribution，admin-only）
export interface AttributionItem {
  run_id: string;
  run_id_short: string;
  category: string;
  category_label: string;
  tags: string[];
  tag_labels: string[];
  confidence: number;
  basis: string;
  method: string;
  model_status: string;
  run_status: string;
  result_quality: string;
  candidate_generated: boolean;
  goal: string;
  updated_at: string | null;
}


export interface RealStoreTask {
  task_id: string; surface: string; task_type: string; title: string;
  product: string; baseline_snapshot: string; draft_text: string;
  final_text: string | null; status: string; grade: string | null;
  diff_ratio: number | null; baseline_minutes: number | null;
  review_seconds: number | null; credits: number | null;
  used_at: string | null; used_location: string | null;
  outcome_note: string | null; created_at: string;
  skip_reason?: string | null; decision_reason?: string | null;
  model_id?: string | null; prompt_version?: string | null;
  draft_hash?: string | null; platform?: string | null;
  external_id?: string | null; external_url?: string | null;
}
export interface RealStoreDashboard {
  thresholds: Record<string, number | string>;
  draft_tasks: number; approved_tasks: number; used_tasks: number;
  backfilled_tasks: number; direct_minor_rate: number | null;
  direct_minor_rate_by_surface: Record<string, number | null>;
  grade_counts: Record<string, number>;
  median_diff_ratio: number | null; saved_minutes_median: number | null;
  saved_sample: number; credits_median: number | null;
  credits_p90: number | null; credits_total: number; note: string;
  protocol?: {
    sample_definition: string; t0: string | null;
    d7_due: string | null; d14_due: string | null;
    window_started: boolean; skipped_tasks: number;
    used_with_evidence: number; backfill_rate: number | null;
    severe_escapes: number; exit_ready: boolean;
    exit_checks: Array<{ key: string; label: string;
      value: number | null; threshold: number; pass: boolean | null }>;
  };
}

export interface AttributionAggregate {
  total_attributed: number;
  terminal_codex_runs: number;
  coverage_note: string;
  distribution: Array<{ category: string; label: string; desc: string; count: number; rate: number | null }>;
  tag_counts: Array<{ tag: string; label: string; count: number }>;
  model: { state: string; label: string; enabled: boolean; has_key: boolean };
  items: AttributionItem[];
  items_total: number;
}

export interface AttributionDetail extends AttributionItem {
  signals: Record<string, unknown>;
  evidence_refs: Array<{ kind: string; value: unknown; note: string }>;
  replay: {
    timeline: Array<{ seq: number; event_type: string; agent: string; observation_type: string; duration_ms: number | null; created_at: string }>;
    timeline_count: number;
    scores: Record<string, { value: number; comment: string }>;
    note: string;
  };
}

export interface AttributionCandidate {
  candidate_id: string;
  source_run_id: string;
  category: string;
  category_label: string;
  goal: string;
  expected: string;
  basis: string;
  status: string;
  created_at: string;
}

export interface SelectionCacheMeta {
  hit: boolean;
  stale: boolean;
  refreshing: boolean;
  data_time: string;
  age_s: number;
}

export interface SelectionSourceStatus {
  source: string;
  status: string;
  items: number;
  detail?: string;
}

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
  cache?: SelectionCacheMeta;
  source_status?: SelectionSourceStatus[];
}

// API 基址运行时可配（enterprise-pg-demock B 线）：展示版（GitHub Pages 等
// 静态托管）由此连接真实后端，不再注入模拟数据。解析顺序：
//   1. 运行时注入 window.__CP_API_BASE__（部署方在页面脚本中设置）
//   2. 连接设置保存的 localStorage 项 cp_api_base（UI「连接设置」写入）
//   3. 构建期 VITE_API_BASE 兜底
//   4. 本地 dev 直连 http://localhost:8000；生产默认同源相对路径（经反代 /api）
// 禁止把 localhost:8000 烘进生产包：用户设备上的 localhost 指向其自身，会导致全站连不上后端。
export const API_BASE_STORAGE_KEY = 'cp_api_base';

function normalizeApiBase(value: string): string {
  return value.trim().replace(/\/+$/, '');
}

export function resolveApiBase(): string {
  try {
    const injected = (window as unknown as { __CP_API_BASE__?: unknown }).__CP_API_BASE__;
    if (typeof injected === 'string' && injected.trim()) return normalizeApiBase(injected);
  } catch { /* 非浏览器环境忽略 */ }
  try {
    const saved = localStorage.getItem(API_BASE_STORAGE_KEY);
    if (saved && saved.trim()) return normalizeApiBase(saved);
  } catch { /* 存储不可用时继续兜底 */ }
  const buildBase = (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE;
  if (buildBase && buildBase.trim()) return normalizeApiBase(buildBase);
  return import.meta.env.DEV ? 'http://localhost:8000' : '';
}

/** 当前生效的 API 基址（每次调用重新解析，连接设置保存后即时生效于本模块请求）。 */
export function getApiBase(): string {
  return resolveApiBase();
}

/** 保存连接设置中的后端地址（空串清除、恢复同源/构建期兜底）。保存后建议刷新页面使全站模块统一生效。 */
export function setApiBase(value: string): void {
  try {
    if (value.trim()) localStorage.setItem(API_BASE_STORAGE_KEY, normalizeApiBase(value));
    else localStorage.removeItem(API_BASE_STORAGE_KEY);
  } catch { /* 存储不可用时忽略 */ }
}

/** 基址来源说明（连接设置 UI 展示）：运行时注入 / 本机设置 / 构建期配置 / 同源。 */
export function apiBaseSource(): 'runtime' | 'saved' | 'build' | 'same-origin' {
  try {
    const injected = (window as unknown as { __CP_API_BASE__?: unknown }).__CP_API_BASE__;
    if (typeof injected === 'string' && injected.trim()) return 'runtime';
  } catch { /* 忽略 */ }
  try {
    const saved = localStorage.getItem(API_BASE_STORAGE_KEY);
    if (saved && saved.trim()) return 'saved';
  } catch { /* 忽略 */ }
  const buildBase = (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE;
  if (buildBase && buildBase.trim()) return 'build';
  return 'same-origin';
}

export const API_BASE = resolveApiBase();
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
    throw new ApiError('后端未连接：请先在连接设置中填写后端地址，并确认服务已启动');
  }
}

// 运营端错误口径：永远不把异常原文（状态码、路径、JSON、堆栈、英文报错）抛给用户。
// 后端业务文案（中文短句）可直接展示；其余一律映射为友好提示，细节只进控制台日志。
const STATUS_FRIENDLY: Record<number, string> = {
  400: '填写内容有误，请检查后重试',
  401: '登录已失效，请重新登录',
  403: '当前账号没有这个权限',
  404: '要找的内容不存在或已被删除',
  409: '操作冲突，请刷新后重试',
  422: '填写内容有误，请检查后重试',
  429: '操作太频繁，请稍后再试',
};

/** 按 HTTP 状态映射友好文案（全站直连 fetch 入口共用同一口径）。 */
export function statusFriendlyMessage(status: number): string {
  if (STATUS_FRIENDLY[status]) return STATUS_FRIENDLY[status];
  if (status >= 500) return '服务暂时不可用，请稍后重试';
  return '操作失败，请稍后重试';
}

function statusFriendly(status: number): string {
  return statusFriendlyMessage(status);
}

/**
 * 中文业务文案才直显：含汉字、长度适中，且不含技术痕迹
 * （状态码、路径、堆栈、JSON、环境变量名、内部接线措辞）。
 * 全站直连 fetch 入口共用此判定，避免各组件自创口径把技术细节抛给用户。
 */
export function isUserFacingMessage(text: string): boolean {
  const t = text.trim();
  if (!/[\u4e00-\u9fff]/.test(t) || t.length > 80) return false;
  if (/[{}<>]|Traceback|Error:|http|\/api\/|\[object|localhost|Failed to fetch|TypeError|NetworkError/i.test(t)) return false;
  if (/（\d{3}）|\(\d{3}\)|HTTP\s*\d|返回\s*\d{3}|未接线|未合并|端点|_router|接口尚未|接口未就绪/.test(t)) return false;
  if (/[A-Z][A-Z0-9_]*(_KEY|_SECRET|_TOKEN|_SK)\b/.test(t)) return false;
  return true;
}

async function readError(response: Response): Promise<string> {
  try {
    const data = (await response.clone().json()) as { detail?: unknown; message?: unknown; error?: unknown };
    // 后端统一错误体：{ error: { code, message } }
    const nested = data.error && typeof data.error === 'object' ? (data.error as { message?: unknown }).message : undefined;
    const detail = nested ?? data.detail ?? data.message ?? (typeof data.error === 'string' ? data.error : undefined);
    if (typeof detail === 'string' && isUserFacingMessage(detail.trim())) return detail.trim();
    console.warn('[api] error detail suppressed for user:', response.status, detail);
  } catch {
    // 非 JSON 错误响应走状态映射。
  }
  return statusFriendly(response.status);
}

/** 把任意异常转成可直接展示给运营用户的文案；原始细节只进控制台。 */
export function friendlyError(error: unknown, fallback = '操作失败，请稍后重试'): string {
  if (error instanceof ApiError) return error.message;
  // 后端中文业务文案直显（如登录失败原因）；含任何技术痕迹一律走友好兜底，
  // 与 readError 共用 isUserFacingMessage 判定，保证全站同一口径。
  if (error instanceof Error && isUserFacingMessage(error.message)) {
    return error.message.trim();
  }
  console.warn('[ui] unexpected error:', error);
  return fallback;
}

function networkFriendly(error: unknown): string {
  if (error instanceof DOMException && error.name === 'AbortError') return '请求超时，请稍后重试';
  console.warn('[api] network error:', error);
  return '网络连接不稳定，请检查网络后重试';
}

/** 会话失效（后端 401）时通知应用壳清除本地会话并回到登录页。 */
export const UNAUTHORIZED_EVENT = 'cp:unauthorized';
/** 待批准计数变化事件：审批动作成功后派发，各计数展示（角标/驻场卡/待办）监听重算。 */
export const PENDING_CHANGED_EVENT = 'cp:pending-changed';
export function notifyPendingChanged(): void { try { window.dispatchEvent(new CustomEvent(PENDING_CHANGED_EVENT)); } catch { /* 非浏览器环境忽略 */ } }

function notifyUnauthorized() {
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
}

// GET 缓存（stale-while-revalidate + localStorage 持久化）：打开页面先毫秒级渲染
// 上次真实数据，后台静默刷新替换。缓存只存真实接口响应，刷新失败保留旧数据并明示。
const GET_CACHE_FRESH_MS = 30000;
const GET_CACHE_STALE_MS = 10 * 60 * 1000;
const GET_CACHE_KEY = 'cp-get-cache-v1';
const getCache = new Map<string, { at: number; data: unknown }>();
const getInflight = new Map<string, Promise<unknown>>();

function persistGetCache() {
  try {
    const entries = [...getCache.entries()].slice(-40);
    localStorage.setItem(GET_CACHE_KEY, JSON.stringify(Object.fromEntries(entries)));
  } catch {
    // 存储不可用时仅内存缓存。
  }
}

function hydrateGetCache() {
  try {
    const raw = localStorage.getItem(GET_CACHE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw) as Record<string, { at: number; data: unknown }>;
    for (const [path, entry] of Object.entries(parsed)) {
      if (entry && typeof entry.at === 'number' && Date.now() - entry.at < GET_CACHE_STALE_MS) {
        getCache.set(path, entry);
      }
    }
    // 有上次真实数据缓存时乐观进入 live 态，首屏不等健康探针；探针与刷新会校正。
    if (getCache.size > 0) liveMode = true;
  } catch {
    // 缓存损坏忽略。
  }
}

hydrateGetCache();

// HTML 内嵌 bootstrap（/app-shell 登录态注入）：种入 GET 缓存且时间戳新鲜，
// 首屏 bootstrap 调用直接命中缓存，零额外网络请求。
function seedEmbeddedBootstrap() {
  try {
    const seeded = (window as unknown as { __CP_BOOTSTRAP__?: { path?: string; data?: unknown } }).__CP_BOOTSTRAP__;
    if (seeded && typeof seeded.path === 'string' && seeded.data) {
      getCache.set(seeded.path, { at: Date.now(), data: seeded.data });
      liveMode = true;
      persistGetCache();
    }
  } catch {
    // 注入数据异常时忽略，走正常请求路径。
  }
}

seedEmbeddedBootstrap();

export const CACHE_UPDATED_EVENT = 'cp:cache-updated';

function setGetCache(path: string, data: unknown) {
  getCache.set(path, { at: Date.now(), data });
  persistGetCache();
  window.dispatchEvent(new CustomEvent(CACHE_UPDATED_EVENT, { detail: path }));
}

export function hasCachedGet(path: string): boolean {
  return getCache.has(path);
}

async function req<T>(path: string, init?: RequestInit, timeoutMs = 8000): Promise<T> {
  const isGet = !init?.method || init.method.toUpperCase() === 'GET';
  if (isGet) {
    const hit = getCache.get(path);
    if (hit && Date.now() - hit.at < GET_CACHE_STALE_MS) {
      // 命中缓存立即返回（毫秒级渲染）；超过新鲜期则后台刷新并广播更新。
      if (Date.now() - hit.at >= GET_CACHE_FRESH_MS && !getInflight.has(path)) {
        const refresh = reqRaw<T>(path, init, timeoutMs)
          .then((data) => { setGetCache(path, data); return data; })
          .catch(() => hit.data as T)
          .finally(() => getInflight.delete(path));
        getInflight.set(path, refresh);
      }
      return hit.data as T;
    }
    const inflight = getInflight.get(path);
    if (inflight) return inflight as Promise<T>;
    const promise = reqRaw<T>(path, init, timeoutMs)
      .then((data) => { setGetCache(path, data); return data; })
      .finally(() => getInflight.delete(path));
    getInflight.set(path, promise);
    return promise;
  }
  return reqRaw<T>(path, init, timeoutMs);
}

interface JobHandle { task_id: string; status?: string; poll_url?: string }
interface JobStatus { status?: string; result?: unknown; error?: { message?: string } }

function isJobHandle(value: unknown): value is JobHandle {
  return Boolean(value && typeof value === 'object'
    && typeof (value as JobHandle).task_id === 'string'
    && ['queued', 'running'].includes(String((value as JobHandle).status ?? '')));
}

async function pollJobResult<T>(handle: JobHandle, deadline: number): Promise<T> {
  const pollPath = handle.poll_url?.startsWith('/api/') ? handle.poll_url : `/api/jobs/${encodeURIComponent(handle.task_id)}`;
  while (Date.now() < deadline) {
    await new Promise((resolve) => window.setTimeout(resolve, 1000));
    const job = await reqRaw<JobStatus>(pollPath, undefined, Math.max(1000, Math.min(8000, deadline - Date.now())));
    if (job.status === 'completed') return job.result as T;
    if (job.status === 'failed' || job.status === 'interrupted') {
      const message = job.error?.message;
      throw new ApiError(message && isUserFacingMessage(message) ? message : statusFriendly(500), 500);
    }
  }
  throw new ApiError('请求超时，请稍后重试');
}

async function reqRaw<T>(path: string, init?: RequestInit, timeoutMs = 8000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${getApiBase()}${path}`, {
      ...init,
      signal: ctrl.signal,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
    if (!response.ok) {
      if (response.status === 401) notifyUnauthorized();
      throw new ApiError(await readError(response), response.status);
    }
    const data = (await response.json()) as T;
    // 长任务软超时：后端 202 返回任务句柄，前端轮询到终态再交回业务结果。
    // 轮询预算独立于首请求超时（perf-2026-12-14）：拿到句柄后给足 120 秒，
    // 不再被首请求剩余时间误杀；超时仍给出明确错误而非无限转圈。
    if (response.status === 202 && isJobHandle(data)) {
      return pollJobResult<T>(data, Date.now() + 120_000);
    }
    return data;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(networkFriendly(error));
  } finally {
    clearTimeout(timer);
  }
}

async function reqText(path: string, timeoutMs = 15000): Promise<string> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${getApiBase()}${path}`, { signal: ctrl.signal, credentials: 'include' });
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
    throw new ApiError(networkFriendly(error));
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

/** 连接状态快照（连接指引横幅 / 连接设置 UI 展示）：基址、来源、是否连通、健康信息。 */
export function connectionSnapshot(): { base: string; source: ReturnType<typeof apiBaseSource>; live: boolean; health: Health | null } {
  return { base: getApiBase(), source: apiBaseSource(), live: liveMode, health: healthInfo };
}

/** 对指定基址做一次健康探活（连接设置「测试连接」用，不改动全局 live 状态）。 */
export async function testApiBase(base: string): Promise<{ ok: boolean; message: string }> {
  const target = normalizeApiBase(base);
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 4000);
  try {
    const response = await fetch(`${target}/api/health`, { signal: ctrl.signal, credentials: 'include' });
    if (response.ok) return { ok: true, message: '连接成功：后端健康接口正常响应' };
    return { ok: false, message: `后端返回异常（${response.status}），请确认地址指向 CommercePilot 后端` };
  } catch {
    return { ok: false, message: '连不上该地址：请确认后端已启动、地址可达，且跨域来源已被后端放行' };
  } finally {
    clearTimeout(timer);
  }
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
      assumptions: (() => {
        const a = (profitRaw.assumptions ?? {}) as Record<string, unknown>;
        return {
          shipping_cny: numOrNull(a.shipping_cny), platform_fee_rate: numOrNull(a.platform_fee_rate),
          ad_rate: numOrNull(a.ad_rate), return_rate: numOrNull(a.return_rate),
          return_loss_rate: numOrNull(a.return_loss_rate), fixed_cost_cny: numOrNull(a.fixed_cost_cny),
        };
      })(),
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
        ? '离线种子模式（use_real=false，仅开发环境）：候选来自离线种子品类库，仅供评估确定性，不能作为下单结论。'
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
    cache: (raw.cache && typeof raw.cache === 'object')
      ? (raw.cache as SelectionCacheMeta) : undefined,
    source_status: Array.isArray(raw.source_status)
      ? (raw.source_status as SelectionSourceStatus[]) : undefined,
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

  async analyze(keyword: string, market: string, budget: number, weights?: Partial<Scores>, forceRefresh = false): Promise<SelectionSearchResult> {
    requireLive();
    const raw = await req<Record<string, unknown>>('/api/selection/analyze', {
      method: 'POST',
      body: JSON.stringify({ keyword, market, budget_cny: budget, weights, force_refresh: forceRefresh }),
    }, 60000);
    return selectionResult(raw);
  },

  async selectionSearch(keyword: string, market: string, budget = 10000, weights?: Partial<Scores>, forceRefresh = false): Promise<SelectionSearchResult> {
    return api.analyze(keyword, market, budget, weights, forceRefresh);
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
    const result = await req(`/api/support/tickets/${encodeURIComponent(id)}/${ok ? 'approve' : 'reject'}`, {
      method: 'POST',
      body: JSON.stringify({ approver }),
    });
    notifyPendingChanged();
    return result;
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
        return hit ? { ok: hit.ok, count: hit.count, error: hit.error } : { ok: false, count: 0, error: '刷新结果暂未返回，请稍后重试' };
      }
      throw error;
    }
  },

  /**
   * 团队重跑（模型驱动 Harness 重构后旧 POST /api/team/run 已下线）：
   * 改走 POST /api/agent/tasks 异步受理，秒回 run_id 后由调用方跳转运行现场订阅事件流。
   */
  async runTeam(goal: string, market: string): Promise<{ run_id: string; task_id: string; status: string }> {
    requireLive();
    const created = await createAgentTask({
      instruction: goal,
      context: { domain: 'general', resource_ids: [], time_range: null, selection: market && market !== 'both' ? { market } : null },
      constraints: { allow_external_send: false, allow_purchase: false, allow_listing: false, forbidden_actions: ['external_send', 'purchase', 'listing_publish'] },
      budget: { max_steps: 12, max_tool_calls: 40, max_credits: 3, max_wall_seconds: 300 },
      expected_artifacts: [],
    });
    if (!created.run_id) throw new Error('任务受理回执缺少运行编号');
    return { run_id: created.run_id, task_id: created.task_id, status: created.status };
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
      body: JSON.stringify({ decision: decision === 'approve' ? 'approved' : 'rejected' }),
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

  // ---- 账号体系（deep2-accounts）：矩阵化用户管理与注册开关 ----
  async patchAccountUser(userId: string, body: { role?: string; is_active?: boolean }): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/accounts/users/${encodeURIComponent(userId)}`, { method: 'PATCH', body: JSON.stringify(body) }, 60000);
  },

  async resetUserPassword(userId: string, newPassword: string): Promise<{ reset: boolean; username: string; message: string }> {
    requireLive();
    return req(`/api/accounts/users/${encodeURIComponent(userId)}/reset-password`, { method: 'POST', body: JSON.stringify({ new_password: newPassword }) }, 60000);
  },

  async registrationSetting(): Promise<{ registration_enabled: boolean; source: string; updated_by?: string | null; updated_at?: string | null }> {
    requireLive();
    return req('/api/accounts/settings/registration');
  },

  async setRegistrationSetting(enabled: boolean): Promise<{ registration_enabled: boolean; source: string; updated_by?: string | null; updated_at?: string | null }> {
    requireLive();
    return req('/api/accounts/settings/registration', { method: 'PUT', body: JSON.stringify({ enabled }) }, 60000);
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

  // ---- 核心 Agent 链路自检（admin-only）----
  async chainHealth(): Promise<ChainHealthResult> {
    requireLive();
    return req('/api/observability/chain-health');
  },

  async runChainHealth(): Promise<ChainHealthResult> {
    requireLive();
    return req('/api/observability/chain-health/run', { method: 'POST' }, 30000);
  },

  // ---- E1 观测面板（admin-only；打开时后端同步追赶消费）----
  async observabilityPanel(limit = 20): Promise<ObservabilityPanel> {
    requireLive();
    return req(`/api/observability/panel?limit=${limit}`, {}, 60000);
  },

  // ---- E4 失败归因（admin-only；打开时后端同步追赶存量归因）----
  async attributionAggregate(limit = 50, category = ''): Promise<AttributionAggregate> {
    requireLive();
    const q = category ? `&category=${encodeURIComponent(category)}` : '';
    return req(`/api/observability/attribution?limit=${limit}${q}`, {}, 60000);
  },

  async attributionDetail(runId: string): Promise<AttributionDetail> {
    requireLive();
    return req(`/api/observability/attribution/${encodeURIComponent(runId)}`, {}, 60000);
  },

  async attributionCandidates(limit = 50): Promise<{ items: AttributionCandidate[]; total: number }> {
    requireLive();
    return req(`/api/observability/attribution/candidates?limit=${limit}`, {}, 60000);
  },

  async generateAttributionCandidates(runIds?: string[], limit = 20): Promise<{ added_count: number; existed_count: number; note: string }> {
    requireLive();
    return req('/api/observability/attribution/candidates', {
      method: 'POST',
      body: JSON.stringify({ run_ids: runIds ?? null, limit }),
    }, 60000);
  },

  // ---- 真实店铺最小闭环（admin-only；只写内部登记，不写外部店铺）----
  async realStoreDashboard(): Promise<RealStoreDashboard> {
    requireLive();
    return req('/api/real-store/dashboard', {}, 60000);
  },
  async realStoreTasks(): Promise<{ tasks: RealStoreTask[] }> {
    requireLive();
    return req('/api/real-store/tasks', {}, 60000);
  },
  async realStoreRegister(body: Record<string, unknown>): Promise<RealStoreTask> {
    requireLive();
    return req('/api/real-store/tasks', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async realStoreApprove(taskId: string, body: Record<string, unknown>): Promise<RealStoreTask> {
    requireLive();
    return req(`/api/real-store/tasks/${encodeURIComponent(taskId)}/approve`, { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async realStoreUse(taskId: string, usedLocation: string, evidence?: { platform?: string; external_id?: string; external_url?: string }): Promise<RealStoreTask> {
    requireLive();
    return req(`/api/real-store/tasks/${encodeURIComponent(taskId)}/use`, { method: 'POST', body: JSON.stringify({ used_location: usedLocation, ...(evidence ?? {}) }) }, 60000);
  },
  async realStoreSkip(taskId: string, reason: string): Promise<RealStoreTask> {
    requireLive();
    return req(`/api/real-store/tasks/${encodeURIComponent(taskId)}/skip`, { method: 'POST', body: JSON.stringify({ reason }) }, 60000);
  },
  async realStoreBackfill(taskId: string, note: string): Promise<RealStoreTask> {
    requireLive();
    return req(`/api/real-store/tasks/${encodeURIComponent(taskId)}/backfill`, { method: 'POST', body: JSON.stringify({ note }) }, 60000);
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

  // ---- 深度优化：选品深化（A）----
  async selectionDeepDistribution(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/selection/deep/distribution', { method: 'POST', body: JSON.stringify(body) }, 120000);
  },
  async selectionDeepCompare(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/selection/deep/compare', { method: 'POST', body: JSON.stringify(body) }, 120000);
  },
  async selectionDeepSensitivity(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/selection/deep/sensitivity', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async selectionDeepHistory(keyword = ''): Promise<Record<string, any>> {
    requireLive();
    const suffix = keyword ? `?keyword=${encodeURIComponent(keyword)}` : '';
    return req(`/api/selection/deep/history${suffix}`);
  },
  async selectionDeepBundle(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/selection/deep/bundle', { method: 'POST', body: JSON.stringify(body) }, 120000);
  },

  // ---- 深度优化：客服政策与深化（C）----
  async supportPolicies(category = '', includeArchived = false): Promise<Record<string, any>> {
    requireLive();
    const qs = new URLSearchParams();
    if (category) qs.set('category', category);
    if (includeArchived) qs.set('include_archived', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return req(`/api/support/policies${suffix}`);
  },
  async supportPolicy(id: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/support/policies/${encodeURIComponent(id)}`);
  },
  async createSupportPolicy(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/support/policies', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async updateSupportPolicy(id: string, body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/support/policies/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }, 60000);
  },
  async deleteSupportPolicy(id: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/support/policies/${encodeURIComponent(id)}`, { method: 'DELETE' }, 60000);
  },
  async supportPolicyVersions(id: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/support/policies/${encodeURIComponent(id)}/versions`);
  },
  async supportSimilar(ticketId: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}/similar`);
  },
  async supportBatchApprove(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/support/deep/batch-decide', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async supportEscalations(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/support/deep/overview');
  },
  async supportEscalationScan(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/support/deep/escalations/scan', { method: 'POST', body: '{}' }, 60000);
  },
  async supportRecategorize(ticketId: string, body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/support/deep/tickets/${encodeURIComponent(ticketId)}/recategorize`, { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async supportCategoryStats(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/support/deep/category-stats');
  },

  // ---- 深度优化：复盘深化（D）----
  async reviewAttribution(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/review/deep/attribution', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async reviewCategory(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/review/deep/category-review');
  },
  async reviewWeekly(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/review/deep/weekly');
  },
  async reviewDepositPlaybook(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/review/deep/conclusions/approve', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },

  // ---- 深度优化：分析深化（F）----
  async analysisTemplates(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/analysis/deep/templates');
  },
  async analysisTemplateApply(id: string, body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/analysis/deep/templates/${encodeURIComponent(id)}/apply`, { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async analysisDeepStart(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/analysis/deep/start', { method: 'POST', body: JSON.stringify(body) }, 180000);
  },
  async analysisEvidenceChain(aid: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/analysis/deep/${encodeURIComponent(aid)}/evidence-chain`);
  },
  async analysisSensitivityChart(aid: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/analysis/deep/${encodeURIComponent(aid)}/sensitivity-chart`);
  },

  // ---- 深度优化：平台底座（G）----
  async patchUser(userId: string, body: { role?: string; is_active?: boolean }): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/auth/users/${encodeURIComponent(userId)}`, { method: 'PATCH', body: JSON.stringify(body) }, 60000);
  },
  async healthDetail(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/health/detail');
  },
  async platformLimits(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/platform/limits');
  },

  // ---- 交易中心：订单管理 ----
  async ordersList(params: { platform?: string; status?: string; keyword?: string; date_from?: string; date_to?: string } = {}): Promise<Record<string, any>> {
    requireLive();
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v) qs.set(k, v);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return req(`/api/orders${suffix}`);
  },
  async ordersDetail(id: number | string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/orders/${encodeURIComponent(String(id))}`);
  },
  async ordersImport(csvText: string, platform = ''): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders/import', { method: 'POST', body: JSON.stringify({ csv_text: csvText, platform }) }, 120000);
  },
  async ordersCreate(body: Record<string, unknown>): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async ordersChangeStatus(id: number | string, status: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/orders/${encodeURIComponent(String(id))}/status`, { method: 'PUT', body: JSON.stringify({ status }) }, 60000);
  },
  async ordersShip(id: number | string, carrier: string, trackingNo: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/orders/${encodeURIComponent(String(id))}/ship`, { method: 'POST', body: JSON.stringify({ carrier, tracking_no: trackingNo }) }, 60000);
  },
  async ordersTagReason(id: number | string, code: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/orders/${encodeURIComponent(String(id))}/reason`, { method: 'PUT', body: JSON.stringify({ reason_code: code }) }, 60000);
  },
  async ordersReasonDictionary(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders/reason-dictionary');
  },
  async ordersReasonStats(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders/reason-stats');
  },
  async ordersAddReason(label: string): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders/reason-dictionary', { method: 'POST', body: JSON.stringify({ label }) }, 60000);
  },
  async ordersAdapters(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders/adapters');
  },
  async ordersAnomalyScan(body: Record<string, unknown> = {}): Promise<Record<string, any>> {
    requireLive();
    return req('/api/orders/anomaly-scan', { method: 'POST', body: JSON.stringify(body) }, 60000);
  },
  async ordersAnomalyTicket(orderId: number | string, anomalyType: string): Promise<Record<string, any>> {
    requireLive();
    return req(`/api/orders/${encodeURIComponent(String(orderId))}/anomaly-ticket`, { method: 'POST', body: JSON.stringify({ anomaly_type: anomalyType }) }, 60000);
  },

  // ---- Agent 团队中心 / 渠道 ----
  async teamChannels(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/team/channels');
  },
  async teamOverview(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/team/overview');
  },
  async teamApprovals(): Promise<{ groups: { class: string; class_label: string; count: number; expired_count: number; items: { id: string; title: string; detail: string; agent: string; created_at: string | null; age_days: number | null; expired: boolean }[] }[]; total: number; expired_total: number; expire_days: number }> {
    requireLive();
    return req('/api/team/approvals');
  },
  async teamRunning(): Promise<{ tasks: { kind: string; id: string; title: string; agent: string; current_stage: string; progress: string; started_at: string | null; elapsed_ms: number | null }[]; count: number }> {
    requireLive();
    return req('/api/team/running');
  },
  async approvalsBatchDecide(cls: string, ids: string[], decision: 'approve' | 'reject'): Promise<Record<string, any>> {
    requireLive();
    return req('/api/team/approvals/batch-decide', { method: 'POST', body: JSON.stringify({ class_: cls, ids, decision }) }, 60000);
  },
  async priceWatchScan(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/products/price-watch/scan', { method: 'POST', body: JSON.stringify({}) }, 60000);
  },
  async inventoryForecast(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/inventory/forecast');
  },
  async alertsScan(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/alerts/scan', { method: 'POST', body: JSON.stringify({}) }, 60000);
  },
  async alerts(): Promise<{ items: { id: string; title?: string; detail?: string; suggestion?: string; status?: string; created_at?: string }[] }> {
    requireLive();
    return req('/api/alerts');
  },
  async hotspotsList(): Promise<Record<string, any>> {
    requireLive();
    return req('/api/hotspots?page=1&page_size=20');
  },
};

// ============================================================
// Agent-first 统一任务 API（方案 §9 契约）
// 独立通道：不走 GET 缓存（运行快照必须新鲜），不走 202 长任务轮询
// （创建任务的 202 是受理回执而非 job 句柄）。错误保留 HTTP 状态，
// 409/412 由调用方按「内容已变化」口径处理，文案仍经友好映射。
// ============================================================

import type {
  AgentApproval,
  AgentArtifact,
  AgentEvidence,
  AgentPlan,
  AgentRunListItem,
  AgentTaskDetail,
  AgentWorkspaceData,
  ApprovalDecision,
  CreateAgentTaskRequest,
  CreateAgentTaskResponse,
  RunCommand,
  RunSnapshot,
} from './types';
import {
  normalizeAgentApproval,
  normalizeAgentArtifact,
  normalizeAgentEvidence,
  normalizeRunListItem,
  normalizeRunSnapshot,
  normalizeTaskDetail,
  normalizeWorkspace,
} from './types';

export function newIdempotencyKey(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }
}

async function agentFetch<T>(path: string, init?: RequestInit, timeoutMs = 15000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${getApiBase()}${path}`, {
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
    throw new ApiError(networkFriendly(error));
  } finally {
    clearTimeout(timer);
  }
}

const agentPost = <T,>(path: string, body: unknown, timeoutMs = 15000) =>
  agentFetch<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) }, timeoutMs);

export async function createAgentTask(body: CreateAgentTaskRequest): Promise<CreateAgentTaskResponse> {
  const raw = await agentPost<Record<string, unknown>>('/api/agent/tasks', {
    ...body,
    // D10：建 Run 必须登记触发源；本门面的调用方均为页面内交互，
    // 未显式登记者按 page 登记，链间交接（如热点→选品）显式传 loop_internal。
    trigger_source: body.trigger_source ?? 'page',
    idempotency_key: body.idempotency_key ?? newIdempotencyKey(),
  }, 20000);
  return {
    task_id: String(raw.task_id ?? ''),
    run_id: String(raw.run_id ?? ''),
    status: (String(raw.status ?? 'queued') as CreateAgentTaskResponse['status']),
    version: typeof raw.version === 'number' ? raw.version : 1,
    next_action: String(raw.next_action ?? 'wait_for_plan'),
  };
}

/**
 * 「问 Agent」抽屉专用：自由提问创建运行（POST /api/codex/runs，
 * engine: 'model_loop' 自编排路径——不走依赖 Codex app-server 二进制的
 * codex 引擎）。实时进度只走 live/ 的 useRunSubscription
 * （/api/agent/runs/{id}/events 单通道）；批 1 起冻结新增对
 * codex-workbench/event-stream.ts 的引用（openspec
 * 2026-12-30-frontend-design-refactor-b12），新壳不得再接第二条实时通道。
 */
export async function createAskTask(text: string): Promise<{ run_id: string }> {
  const raw = await req<Record<string, unknown>>('/api/codex/runs', {
    method: 'POST',
    body: JSON.stringify({ instruction: text, engine: 'model_loop', trigger_source: 'ask_agent' }),
  }, 20000);
  const runId = String(raw.run_id ?? '');
  if (!runId) throw new ApiError('这次提问没有创建成功，请稍后重试');
  return { run_id: runId };
}

export async function getRun(runId: string): Promise<RunSnapshot> {
  return normalizeRunSnapshot(await agentFetch(`/api/agent/runs/${encodeURIComponent(runId)}`));
}

export async function listRuns(params: { status?: string; limit?: number } = {}): Promise<{ items: AgentRunListItem[]; total: number }> {
  const qs = new URLSearchParams();
  if (params.status) qs.set('status', params.status);
  qs.set('limit', String(params.limit ?? 50));
  const raw = await agentFetch<Record<string, unknown>>(`/api/agent/runs?${qs.toString()}`);
  const list = Array.isArray(raw.items) ? raw.items : Array.isArray(raw) ? raw : [];
  const items = list.map(normalizeRunListItem).filter((x) => x.run_id);
  return { items, total: typeof raw.total === 'number' ? raw.total : items.length };
}

export async function getWorkspace(): Promise<AgentWorkspaceData> {
  return normalizeWorkspace(await agentFetch('/api/agent/workspace'));
}

export async function confirmPlan(runId: string, body: { expected_version: number; plan?: AgentPlan | null; idempotency_key?: string }): Promise<RunSnapshot> {
  const raw = await agentPost<Record<string, unknown>>(`/api/agent/runs/${encodeURIComponent(runId)}/plan/confirm`, {
    expected_version: body.expected_version,
    ...(body.plan ? { plan: body.plan } : {}),
    idempotency_key: body.idempotency_key ?? newIdempotencyKey(),
  });
  // 后端可返回完整快照或轻量确认体；轻量体时回拉快照保证调用方拿到真源。
  if (raw && (raw.run_id || raw.run_status || raw.status)) return normalizeRunSnapshot(raw);
  return getRun(runId);
}

export async function sendCommand(runId: string, command: RunCommand, opts: { expected_version?: number; reason?: string } = {}): Promise<RunSnapshot> {
  const raw = await agentPost<Record<string, unknown>>(`/api/agent/runs/${encodeURIComponent(runId)}/commands`, {
    command,
    ...(opts.expected_version != null ? { expected_version: opts.expected_version } : {}),
    ...(opts.reason ? { reason: opts.reason } : {}),
    idempotency_key: newIdempotencyKey(),
  });
  if (raw && (raw.run_id || raw.run_status || raw.status)) return normalizeRunSnapshot(raw);
  return getRun(runId);
}

export async function listEvidence(runId: string, params: { limit?: number; offset?: number } = {}): Promise<{ items: AgentEvidence[]; total: number }> {
  const qs = new URLSearchParams({ limit: String(params.limit ?? 50), offset: String(params.offset ?? 0) });
  const raw = await agentFetch<Record<string, unknown>>(`/api/agent/runs/${encodeURIComponent(runId)}/evidence?${qs.toString()}`);
  const list = Array.isArray(raw.items) ? raw.items : Array.isArray(raw) ? raw : [];
  const items = list.map(normalizeAgentEvidence).filter((x) => x.evidence_id);
  return { items, total: typeof raw.total === 'number' ? raw.total : items.length };
}

export async function listArtifacts(runId: string): Promise<{ items: AgentArtifact[] }> {
  const raw = await agentFetch<Record<string, unknown>>(`/api/agent/runs/${encodeURIComponent(runId)}/artifacts`);
  const list = Array.isArray(raw.items) ? raw.items : Array.isArray(raw) ? raw : [];
  return { items: list.map(normalizeAgentArtifact).filter((x) => x.artifact_id) };
}

export interface ApprovalDecisionResult {
  ok: boolean;
  approval?: AgentApproval;
  artifact?: AgentArtifact;
  snapshot?: RunSnapshot;
  raw: Record<string, unknown>;
}

export async function decideApproval(
  approvalId: string,
  body: {
    decision: ApprovalDecision;
    expected_artifact_version?: number | null;
    expected_artifact_hash?: string | null;
    edited_content?: unknown;
    reason?: string;
  },
): Promise<ApprovalDecisionResult> {
  const raw = await agentPost<Record<string, unknown>>(`/api/agent/approvals/${encodeURIComponent(approvalId)}/decision`, {
    decision: body.decision,
    ...(body.expected_artifact_version != null ? { expected_artifact_version: body.expected_artifact_version } : {}),
    ...(body.expected_artifact_hash ? { expected_artifact_hash: body.expected_artifact_hash } : {}),
    ...(body.edited_content !== undefined ? { edited_content: body.edited_content } : {}),
    ...(body.reason ? { reason: body.reason } : {}),
    idempotency_key: newIdempotencyKey(),
  });
  notifyPendingChanged();
  return {
    ok: raw.ok !== false,
    approval: raw.approval ? normalizeAgentApproval(raw.approval) : undefined,
    artifact: raw.artifact ? normalizeAgentArtifact(raw.artifact) : undefined,
    snapshot: raw.snapshot || raw.run ? normalizeRunSnapshot(raw.snapshot ?? raw.run) : undefined,
    raw,
  };
}

export async function sendTaskMessage(taskId: string, body: { text: string; attachment_ids?: string[] }): Promise<{ ok: boolean; message_version?: number }> {
  const raw = await agentPost<Record<string, unknown>>(`/api/agent/tasks/${encodeURIComponent(taskId)}/messages`, {
    text: body.text,
    attachment_ids: body.attachment_ids ?? [],
    idempotency_key: newIdempotencyKey(),
  });
  return { ok: raw.ok !== false, message_version: typeof raw.message_version === 'number' ? raw.message_version : undefined };
}

export async function getTaskDetail(taskId: string): Promise<AgentTaskDetail> {
  return normalizeTaskDetail(await agentFetch(`/api/taskcenter/tasks/${encodeURIComponent(taskId)}`));
}

/** 409/412 版本冲突判定（计划确认与审批共用口径）。 */
export function isVersionConflict(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 409 || error.status === 412);
}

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
    source = new EventSource(`${getApiBase()}/api/analysis/${encodeURIComponent(id)}/events`, { withCredentials: true });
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

// ---- 批 3a 接口层收编：api/ 领域模块经本门面统一再导出（唯一公开入口） ----
export * from './api/orders';
export * from './api/products';
export * from './api/commerce';
export * from './api/customers';
export * from './api/inventory';
export * from './api/marketing';
export * from './api/resident';
export * from './api/overview';
export * from './api/agentPlatform';
export * from './api/aftersale';
export * from './api/support';
export * from './api/listingPrefill';
export * from './api/agentAdmin';
export * from './api/memory';
export * from './api/threads';
export * from './api/gap';
export * from './api/governance';
export * from './api/modelProviders';
export * from './api/taskcenter';
export * from './api/alerts';
export * from './api/analysis';
export * from './api/automation';
export * from './api/businessReview';
export * from './api/connectors';
export * from './api/hotspot';
export * from './api/hypotheses';
export * from './api/knowledge';
export * from './api/listingMaterials';
export * from './api/office';
export * from './api/policy';
export * from './api/reviews';
export * from './api/selection';
export * from './api/selfUpdate';
export * from './api/team';
export * from './api/version';
export * from './api/decisionMemory';
