// Codex 式工作台线程 API（后端线并行实现，按契约对接）：
// GET/POST /api/agent/threads、GET /api/agent/threads/{id}、
// POST /api/agent/threads/{id}/turns、POST /api/agent/runs/{id}/steer、
// GET/POST/DELETE /api/agent/threads/{id}/grants[/{tool_name}]。
// 归一化防御式容忍别名与缺失；接口未就绪（404/405/501）抛 ThreadApiUnavailable，
// 调用方回退到既有 runs/tasks 真实数据并明示，不造假数据。
import { getApiBase, isUserFacingMessage, statusFriendlyMessage } from '../api';
import { normalizeRunStatus, type RunStatus } from '../types';

export class ThreadApiError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'ThreadApiError';
    this.status = status;
  }
}

export function isThreadApiUnavailable(err: unknown): boolean {
  return err instanceof ThreadApiError && (err.status === 404 || err.status === 405 || err.status === 501);
}

async function threadFetch<T>(path: string, init?: RequestInit, timeoutMs = 15000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const resp = await fetch(`${getApiBase()}${path}`, {
      ...init,
      signal: ctrl.signal,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
    if (!resp.ok) {
      let msg = '';
      try {
        const data = (await resp.clone().json()) as { error?: { message?: string }; detail?: unknown };
        const candidate = data.error?.message ?? (typeof data.detail === 'string' ? data.detail : '');
        if (candidate && isUserFacingMessage(candidate)) msg = candidate.trim();
        else console.warn('[workbench] error detail suppressed:', path, resp.status);
      } catch {
        console.warn('[workbench] non-json error:', path, resp.status);
      }
      throw new ThreadApiError(msg || statusFriendlyMessage(resp.status), resp.status);
    }
    if (resp.status === 204) return undefined as T;
    return (await resp.json()) as T;
  } catch (err) {
    if (err instanceof ThreadApiError) throw err;
    console.warn('[workbench] network error:', path, err);
    throw new ThreadApiError('网络连接不稳定，请检查网络后重试');
  } finally {
    clearTimeout(timer);
  }
}

const post = <T,>(path: string, body: unknown, timeoutMs = 15000) =>
  threadFetch<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) }, timeoutMs);

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));
const strArr = (v: unknown): string[] => (Array.isArray(v) ? v.map(str).filter(Boolean) : []);
type Raw = Record<string, unknown>;

export interface AgentThread {
  threadId: string;
  title: string;
  status: RunStatus;
  activeRunId: string;
  runIds: string[];
  domain: string;
  turnCount: number;
  createdAt: string | null;
  updatedAt: string | null;
  /** true 表示由既有运行列表派生（线程服务未就绪时的真实回退）。 */
  derivedFromRun?: boolean;
}

export interface ThreadTurn {
  turnId: string;
  runId: string;
  role: string;
  text: string;
  createdAt: string | null;
}

export interface ThreadDetail {
  thread: AgentThread;
  turns: ThreadTurn[];
}

export interface SessionGrant {
  toolName: string;
  scope: string;
  status: string;
  grantedAt: string | null;
  expiresAt: string | null;
  usedCount: number | null;
}

export function normalizeThread(rawIn: unknown): AgentThread {
  const r = (rawIn ?? {}) as Raw;
  const runIds = strArr(r.run_ids ?? r.runs);
  const activeRunId = str(r.active_run_id ?? r.latest_run_id ?? r.run_id) || runIds[runIds.length - 1] || '';
  return {
    threadId: str(r.thread_id ?? r.id ?? r.task_id),
    title: str(r.title ?? r.goal ?? r.instruction ?? r.name) || '未命名任务',
    status: normalizeRunStatus(r.status ?? r.run_status),
    activeRunId,
    runIds: runIds.length ? runIds : (activeRunId ? [activeRunId] : []),
    domain: str(r.domain),
    turnCount: typeof r.turn_count === 'number' ? r.turn_count : (Array.isArray(r.turns) ? r.turns.length : runIds.length),
    createdAt: str(r.created_at) || null,
    updatedAt: str(r.updated_at ?? r.last_activity_at ?? r.created_at) || null,
  };
}

export function normalizeTurn(rawIn: unknown): ThreadTurn {
  const r = (rawIn ?? {}) as Raw;
  return {
    turnId: str(r.turn_id ?? r.id ?? r.message_id),
    runId: str(r.run_id),
    role: str(r.role ?? r.sender) || 'user',
    text: str(r.text ?? r.content ?? r.instruction ?? r.goal),
    createdAt: str(r.created_at) || null,
  };
}

export function normalizeGrant(rawIn: unknown): SessionGrant {
  const r = (rawIn ?? {}) as Raw;
  return {
    toolName: str(r.tool_name ?? r.tool),
    scope: str(r.scope ?? r.scope_label ?? r.authorization_scope),
    status: str(r.status) || 'active',
    grantedAt: str(r.granted_at ?? r.created_at) || null,
    expiresAt: str(r.expires_at) || null,
    usedCount: typeof r.used_count === 'number' ? r.used_count : (typeof r.use_count === 'number' ? r.use_count : null),
  };
}

function listOf(raw: unknown, keys: string[]): unknown[] {
  if (Array.isArray(raw)) return raw;
  const r = (raw ?? {}) as Raw;
  for (const k of keys) if (Array.isArray(r[k])) return r[k] as unknown[];
  return [];
}

export async function listThreads(params: { limit?: number; q?: string } = {}): Promise<AgentThread[]> {
  const qs = new URLSearchParams();
  qs.set('limit', String(params.limit ?? 100));
  if (params.q) qs.set('q', params.q);
  const raw = await threadFetch<unknown>(`/api/agent/threads?${qs.toString()}`);
  return listOf(raw, ['items', 'threads']).map(normalizeThread).filter((t) => t.threadId);
}

export async function createThread(body: {
  instruction: string;
  title?: string;
  context?: Record<string, unknown>;
  constraints?: Record<string, unknown>;
  budget?: Record<string, unknown>;
  expected_artifacts?: string[];
  idempotency_key: string;
}): Promise<{ thread: AgentThread; runId: string }> {
  // D10：建线程即建 Run，必须登记触发源（本通道调用方均为页面交互）。
  const raw = await post<Raw>('/api/agent/threads', { trigger_source: 'page', ...body }, 20000);
  const thread = normalizeThread(raw.thread ?? raw);
  const runId = str(raw.run_id) || thread.activeRunId;
  return { thread: { ...thread, activeRunId: runId, runIds: thread.runIds.length ? thread.runIds : (runId ? [runId] : []) }, runId };
}

export async function getThread(threadId: string): Promise<ThreadDetail> {
  const raw = await threadFetch<Raw>(`/api/agent/threads/${encodeURIComponent(threadId)}`);
  const thread = normalizeThread(raw.thread ?? raw);
  const turns = listOf(raw, ['turns', 'messages']).map(normalizeTurn).filter((t) => t.text || t.runId);
  return { thread, turns };
}

export async function postTurn(threadId: string, body: {
  message: string;
  idempotency_key: string;
  model_preference?: string;
}): Promise<{ runId: string; turnId: string }> {
  const raw = await post<Raw>(`/api/agent/threads/${encodeURIComponent(threadId)}/turns`, {
    message: body.message,
    text: body.message,
    idempotency_key: body.idempotency_key,
    ...(body.model_preference ? { model_preference: body.model_preference } : {}),
  }, 20000);
  return { runId: str(raw.run_id), turnId: str(raw.turn_id ?? raw.id) };
}

export async function steerRun(runId: string, body: { message: string; idempotency_key: string }): Promise<{ ok: boolean; steerId: string }> {
  const raw = await post<Raw>(`/api/agent/runs/${encodeURIComponent(runId)}/steer`, body);
  return { ok: raw.ok !== false, steerId: str(raw.steer_id ?? raw.id) };
}

export async function listGrants(threadId: string): Promise<SessionGrant[]> {
  const raw = await threadFetch<unknown>(`/api/agent/threads/${encodeURIComponent(threadId)}/grants`);
  return listOf(raw, ['items', 'grants']).map(normalizeGrant).filter((g) => g.toolName);
}

export async function createGrant(threadId: string, toolName: string, scope?: string): Promise<SessionGrant> {
  const raw = await post<Raw>(`/api/agent/threads/${encodeURIComponent(threadId)}/grants`, {
    tool_name: toolName,
    ...(scope ? { scope } : {}),
  });
  return normalizeGrant(raw.grant ?? raw);
}

export async function revokeGrant(threadId: string, toolName: string): Promise<void> {
  await threadFetch(`/api/agent/threads/${encodeURIComponent(threadId)}/grants/${encodeURIComponent(toolName)}`, { method: 'DELETE' });
}

/** 建线程原始响应（agentHandoff 回退编排用，状态判定在调用方）。 */
export async function postAgentThreadRaw(body: Record<string, unknown>, signal: AbortSignal): Promise<Response> {
  return fetch(`${getApiBase()}/api/agent/threads`, {
    method: 'POST',
    body: JSON.stringify(body),
    signal,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
  });
}
