// api-client.ts：P1a codex_kernel_router 接口的薄适配层（唯一对接点）。
// P1a 实际接口（2026-12-21 对齐，以 backend/evidence/codex-kernel-p1a/
// progress-20261221-1446.md 与 backend/app/codex_kernel_router.py 为准）：
//   POST /api/codex/runs {instruction, engine:"codex"} → {task_id, run_id}
//   GET  /api/codex/runs/{run_id} → 状态/指标/approvals/credits
//   POST /api/codex/runs/{run_id}/steer {text}
//   POST /api/codex/runs/{run_id}/interrupt
//   GET  /api/codex/runs/{run_id}/approvals
//   POST /api/codex/approvals/{approval_id}/decide {decision: accept|decline|cancel}
//   GET  /api/codex/toolset（工具集断言，兼探活）
//   SSE 复用既有 GET /api/agent/runs/{run_id}/events?after_seq=N
// 错误口径：永不抛原始异常给 UI——友好中文文案，细节进 console（复用 api.ts 映射）。
import { getApiBase, listArtifacts, listEvidence, listRuns, statusFriendlyMessage } from '../api';
import type { ArtifactItem, EvidenceItem } from './types';

export const CW_API = {
  toolset: '/api/codex/toolset',
  createRun: '/api/codex/runs',
  runDetail: (runId: string) => `/api/codex/runs/${encodeURIComponent(runId)}`,
  events: (runId: string, afterSeq: number) =>
    `/api/agent/runs/${encodeURIComponent(runId)}/events?after_seq=${afterSeq}`,
  steer: (runId: string) => `/api/codex/runs/${encodeURIComponent(runId)}/steer`,
  interrupt: (runId: string) => `/api/codex/runs/${encodeURIComponent(runId)}/interrupt`,
  runApprovals: (runId: string) => `/api/codex/runs/${encodeURIComponent(runId)}/approvals`,
  decideApproval: (approvalId: string) =>
    `/api/codex/approvals/${encodeURIComponent(approvalId)}/decide`,
  approvalMode: '/api/codex/approval-mode',
};

export class FriendlyError extends Error {}

async function postJson<T>(path: string, body: unknown, timeoutMs = 20000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${getApiBase()}${path}`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
      signal: ctrl.signal,
    });
    if (!res.ok) {
      console.error('[codex-workbench] 请求失败', path, res.status);
      throw new FriendlyError(statusFriendlyMessage(res.status));
    }
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof FriendlyError) throw e;
    console.error('[codex-workbench] 网络异常', path, e);
    throw new FriendlyError('网络连接不稳定，请稍后重试');
  } finally {
    clearTimeout(timer);
  }
}

async function getJson<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${getApiBase()}${path}`, { credentials: 'include' });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch (e) {
    console.error('[codex-workbench] 读取失败', path, e);
    return null;
  }
}

export interface CreateTaskResult {
  run_id: string;
  task_id?: string;
  thread_id?: string;
}

/** 探活：工具集断言接口可达即视为 Codex 内核在线（未登录/未部署时回退回放模式）。 */
export async function probeCodexKernel(): Promise<boolean> {
  try {
    const res = await fetch(`${getApiBase()}${CW_API.toolset}`, { credentials: 'include' });
    return res.ok;
  } catch (e) {
    console.error('[codex-workbench] 内核探活失败（将使用回放模式）', e);
    return false;
  }
}

export type ApprovalMode = 'per_item' | 'session' | 'off';

export async function createCodexTask(body: { text: string; model: string; effort: string; approvalMode?: ApprovalMode }): Promise<CreateTaskResult> {
  return postJson<CreateTaskResult>(CW_API.createRun, {
    instruction: body.text, engine: 'codex', approval_mode: body.approvalMode,
  });
}

export async function fetchApprovalMode(): Promise<'per_item' | 'off'> {
  const d = await getJson<{ mode: string }>(CW_API.approvalMode);
  return d?.mode === 'off' ? 'off' : 'per_item';
}

export async function saveApprovalMode(mode: 'per_item' | 'off'): Promise<void> {
  const res = await fetch(`${getApiBase()}${CW_API.approvalMode}`, {
    method: 'PUT', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }),
  });
  if (!res.ok) throw new FriendlyError(statusFriendlyMessage(res.status));
}

export async function steerCodexRun(runId: string, text: string): Promise<void> {
  await postJson(CW_API.steer(runId), { text });
}

export async function interruptCodexRun(runId: string): Promise<void> {
  await postJson(CW_API.interrupt(runId), {});
}

export type ApprovalDecision = 'accept_once' | 'accept_session' | 'decline';

export async function decideCodexApproval(_runId: string, approvalId: string, decision: ApprovalDecision): Promise<void> {
  // P1a 决定口径 accept|decline|cancel：UI 的 accept_once/accept_session 均映射 accept
  const mapped = decision === 'decline' ? 'decline' : 'accept';
  await postJson(CW_API.decideApproval(approvalId), { decision: mapped });
}

export interface CodexRunDetail {
  run_id: string;
  run_status?: string;
  engine?: string;
  credits?: number | null;
  terminal_state?: string | null;
  evidence_count?: number;
  approvals?: unknown[];
  metrics?: Record<string, unknown>;
}

export async function fetchCodexRun(runId: string): Promise<CodexRunDetail | null> {
  return getJson<CodexRunDetail>(CW_API.runDetail(runId));
}

export interface LiveThread {
  run_id: string;
  thread_id?: string;
  title: string;
  domain?: string | null;
  status?: string;
  credits?: number;
}

/**
 * 成果数据（live）：Codex run 与既有 agent run 同源 PG，草稿/证据复用既有
 * /api/agent/runs/{id}/artifacts|evidence 接口；credits 取 /api/codex/runs/{id}。
 * 失败返回空（诚实空态），不编造。
 */
export async function fetchRunOutcomes(runId: string): Promise<{ artifacts: ArtifactItem[]; evidence: EvidenceItem[]; credits?: number }> {
  try {
    const [arts, evs, detail] = await Promise.all([
      listArtifacts(runId).catch(() => ({ items: [] })),
      listEvidence(runId).catch(() => ({ items: [], total: 0 })),
      fetchCodexRun(runId).catch(() => null),
    ]);
    // 草稿审批状态以 /api/codex/runs/{id} 的 approvals 为准（artifact 自身
    // approval_status 对 codex 草稿可能为 not_required，审批在独立记录里）
    const apprByArtifact = new Map<string, string>();
    for (const raw of detail?.approvals ?? []) {
      const a = raw as { artifact_id?: string; status?: string };
      if (a.artifact_id && a.status) apprByArtifact.set(a.artifact_id, a.status);
    }
    return {
      artifacts: arts.items.map((a) => ({
        id: a.artifact_id,
        kind: a.kind ?? 'artifact',
        status: apprByArtifact.get(a.artifact_id) === 'pending'
          ? 'draft_awaiting_approval'
          : apprByArtifact.get(a.artifact_id) ?? (a.approval_status === 'pending' ? 'draft_awaiting_approval' : String(a.approval_status ?? '')),
        title: a.title || (a.content && typeof a.content === 'object' ? (a.content as { title?: string }).title : undefined),
        conclusionDetail: a.summary || undefined,
        content: a.content,
      })),
      evidence: evs.items.map((e) => ({
        id: e.evidence_id,
        source: e.source ?? '',
        data_time: e.fetched_at ?? '',
        content_hash: e.content_hash ?? '',
      })),
      credits: typeof detail?.credits === 'number' ? detail.credits : undefined,
    };
  } catch (err) {
    console.error('[codex-workbench] 成果数据获取失败', err);
    return { artifacts: [], evidence: [] };
  }
}

/**
 * 线程列表（live）：P1a 无 codex 线程列表接口，复用既有 /api/agent/runs
 * 列表并按 /api/codex/runs/{id} 的 engine 字段过滤出 codex 内核运行。
 */
export async function listCodexThreads(): Promise<LiveThread[]> {
  try {
    const { items } = await listRuns({ limit: 30 });
    const candidates = items.slice(0, 12);
    const details = await Promise.allSettled(candidates.map((r) => fetchCodexRun(r.run_id)));
    const out: LiveThread[] = [];
    candidates.forEach((r, i) => {
      const d = details[i];
      if (d.status !== 'fulfilled' || !d.value || d.value.engine !== 'codex') return;
      out.push({
        run_id: r.run_id,
        title: r.goal || '未命名任务',
        domain: r.domain ?? null,
        status: d.value.run_status ?? r.run_status,
        credits: typeof d.value.credits === 'number' ? d.value.credits : undefined,
      });
    });
    return out;
  } catch (e) {
    console.error('[codex-workbench] 线程列表获取失败', e);
    return [];
  }
}
