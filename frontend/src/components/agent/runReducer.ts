// 单运行状态 reducer（方案 §5.4）：快照 + 事件按 seq 合并。
// 快照是状态真源；事件只做增量推进，seq 不单调的事件一律忽略，
// 避免乱序/重放把状态倒退。步骤与工具状态由事件派生，不猜测。
import {
  normalizeAgentApproval, normalizeAgentArtifact, normalizePlan,
  type AgentApproval, type AgentArtifact, type AgentEvidence,
  type BudgetUsed, type RunEvent, type RunSnapshot,
} from '../../types';

export type StepRunState = 'pending' | 'running' | 'completed' | 'failed' | 'skipped' | 'waiting';

export interface ToolCallState {
  toolCallId: string;
  tool: string;
  stepId: string | null;
  status: 'running' | 'succeeded' | 'failed' | 'unknown';
  startedAt: string | null;
  finishedAt: string | null;
  summary: string;
  evidenceIds: string[];
}

export interface StepState {
  stepId: string;
  status: StepRunState;
  role: string | null;
  summary: string;
  toolCallIds: string[];
}

export interface HandoffEdge {
  from: string;
  to: string;
  at: string;
  summary: string;
  stepId: string | null;
}

export interface Delegation {
  role: string;
  stepId: string | null;
  status: 'delegated' | 'running' | 'completed';
  summary: string;
  at: string;
}

export interface RunViewState {
  snapshot: RunSnapshot | null;
  events: RunEvent[];
  lastSeq: number;
  steps: Record<string, StepState>;
  toolCalls: Record<string, ToolCallState>;
  delegations: Delegation[];
  handoffs: HandoffEdge[];
  approvals: AgentApproval[];
  artifacts: AgentArtifact[];
  evidence: AgentEvidence[];
  evidenceTotal: number;
  budgetUsed: BudgetUsed;
  currentRole: string | null;
  blockingReason: string | null;
  clarificationQuestion: string | null;
  criticNotes: string[];
  replanNotes: string[];
  /** 模型请求等待起点（无 token 流时展示已等待秒数）；工具执行中为 null。 */
  modelWaitSince: number | null;
  planConfirmed: boolean;
}

export const initialRunState: RunViewState = {
  snapshot: null,
  events: [],
  lastSeq: 0,
  steps: {},
  toolCalls: {},
  delegations: [],
  handoffs: [],
  approvals: [],
  artifacts: [],
  evidence: [],
  evidenceTotal: 0,
  budgetUsed: {},
  currentRole: null,
  blockingReason: null,
  clarificationQuestion: null,
  criticNotes: [],
  replanNotes: [],
  modelWaitSince: null,
  planConfirmed: false,
};

export type RunAction =
  | { type: 'snapshot'; snapshot: RunSnapshot }
  | { type: 'event'; event: RunEvent }
  | { type: 'evidence'; items: AgentEvidence[]; total: number }
  | { type: 'artifacts'; items: AgentArtifact[] }
  | { type: 'reset' };

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));
const strArr = (v: unknown): string[] => (Array.isArray(v) ? v.map(str).filter(Boolean) : []);

function upsertArtifact(list: AgentArtifact[], next: AgentArtifact): AgentArtifact[] {
  const idx = list.findIndex((a) => a.artifact_id === next.artifact_id && a.version === next.version);
  if (idx >= 0) {
    const copy = [...list];
    copy[idx] = { ...copy[idx], ...next };
    return copy;
  }
  return [...list, next];
}

function upsertApproval(list: AgentApproval[], next: AgentApproval): AgentApproval[] {
  if (!next.approval_id) return list;
  const idx = list.findIndex((a) => a.approval_id === next.approval_id);
  if (idx >= 0) {
    const copy = [...list];
    copy[idx] = { ...copy[idx], ...next };
    return copy;
  }
  return [...list, next];
}

function patchStep(state: RunViewState, stepId: string | null, patch: Partial<StepState>): Record<string, StepState> {
  if (!stepId) return state.steps;
  const prev = state.steps[stepId] ?? { stepId, status: 'pending' as StepRunState, role: null, summary: '', toolCallIds: [] };
  return { ...state.steps, [stepId]: { ...prev, ...patch } };
}

function applySnapshot(state: RunViewState, snapshot: RunSnapshot): RunViewState {
  // 快照覆盖状态真源；事件列表保留 seq <= last_event_seq 的历史，
  // 步骤派生态按快照 current_step 校正（已完成步骤由事件回放重建时不丢失）。
  const steps = { ...state.steps };
  if (snapshot.plan) {
    for (const step of snapshot.plan.steps) {
      if (!steps[step.step_id]) {
        steps[step.step_id] = { stepId: step.step_id, status: 'pending', role: step.agent_role, summary: '', toolCallIds: [] };
      }
    }
    if (snapshot.current_step && steps[snapshot.current_step]?.status === 'pending') {
      steps[snapshot.current_step] = { ...steps[snapshot.current_step], status: 'running' };
    }
    if (snapshot.run_status === 'completed') {
      for (const step of snapshot.plan.steps) {
        if (steps[step.step_id]?.status === 'running') {
          steps[step.step_id] = { ...steps[step.step_id], status: 'completed' };
        }
      }
    }
  }
  let artifacts = state.artifacts;
  for (const a of snapshot.artifacts) artifacts = upsertArtifact(artifacts, a);
  let approvals = state.approvals;
  for (const a of snapshot.approvals ?? []) approvals = upsertApproval(approvals, a);
  const active = ['running', 'planning'].includes(snapshot.run_status);
  return {
    ...state,
    snapshot,
    lastSeq: Math.max(state.lastSeq, snapshot.last_event_seq),
    steps,
    artifacts,
    approvals,
    evidenceTotal: Math.max(state.evidenceTotal, snapshot.evidence_count),
    budgetUsed: { ...state.budgetUsed, ...snapshot.budget_used },
    currentRole: snapshot.current_role ?? state.currentRole,
    blockingReason: snapshot.blocking_reason ?? (snapshot.run_status === 'waiting_input' ? state.blockingReason : null),
    modelWaitSince: active ? (state.modelWaitSince ?? Date.now()) : null,
  };
}

function applyEvent(state: RunViewState, event: RunEvent): RunViewState {
  if (event.seq > 0 && event.seq <= state.lastSeq && state.events.some((e) => e.event_id === event.event_id)) {
    return state;
  }
  const events = [...state.events, event].sort((a, b) => a.seq - b.seq);
  const p = event.payload ?? {};
  let next: RunViewState = {
    ...state,
    events,
    lastSeq: Math.max(state.lastSeq, event.seq),
  };
  const snap = state.snapshot;

  switch (event.type) {
    case 'run.started':
      next = { ...next, modelWaitSince: Date.now() };
      break;
    case 'run.completed':
    case 'run.failed':
    case 'run.cancelled':
    case 'run.paused':
    case 'run.interrupted':
      next = { ...next, modelWaitSince: null };
      break;
    case 'plan.created':
    case 'plan.revised': {
      const plan = normalizePlan(p.plan);
      const prevTotal = snap?.plan?.steps.length ?? 0;
      if (plan) {
        const note = event.type === 'plan.revised'
          ? `计划已调整（v${plan.plan_version}）：已知步骤 ${prevTotal} → ${plan.steps.length}${str(p.reason) ? `，原因：${str(p.reason)}` : ''}`
          : `计划已生成（v${plan.plan_version}）：共 ${plan.steps.length} 个已知步骤`;
        next = {
          ...next,
          snapshot: snap ? { ...snap, plan, plan_version: plan.plan_version } : snap,
          replanNotes: [...state.replanNotes, note],
          planConfirmed: event.type === 'plan.revised' ? state.planConfirmed : false,
        };
        for (const step of plan.steps) {
          if (!next.steps[step.step_id]) {
            next = { ...next, steps: patchStep(next, step.step_id, { role: step.agent_role }) };
          }
        }
      }
      break;
    }
    case 'plan.confirmed':
      next = { ...next, planConfirmed: true, modelWaitSince: Date.now() };
      break;
    case 'input.required': {
      const question = str(p.question ?? p.prompt ?? p.summary);
      next = {
        ...next,
        clarificationQuestion: question || state.clarificationQuestion,
        blockingReason: question || '等待补充信息',
        modelWaitSince: null,
        steps: patchStep(next, event.step_id, { status: 'waiting' }),
      };
      break;
    }
    case 'input.received':
      next = { ...next, clarificationQuestion: null, blockingReason: null, modelWaitSince: Date.now() };
      break;
    case 'agent.delegated': {
      const role = str(p.to_role ?? p.role) || event.agent_role || '';
      if (role) {
        next = {
          ...next,
          delegations: [...state.delegations, { role, stepId: event.step_id, status: 'delegated', summary: str(p.summary ?? p.objective), at: event.occurred_at }],
          steps: patchStep(next, event.step_id, { role }),
        };
      }
      break;
    }
    case 'agent.started': {
      const role = event.agent_role || str(p.role);
      next = {
        ...next,
        currentRole: role || state.currentRole,
        steps: patchStep(next, event.step_id, { status: 'running', role: role || undefined }),
      };
      break;
    }
    case 'agent.completed': {
      const role = event.agent_role || str(p.role);
      next = {
        ...next,
        steps: patchStep(next, event.step_id, { status: 'completed', summary: str(p.summary) || state.steps[event.step_id ?? '']?.summary || '' }),
        delegations: state.delegations.map((d) => (d.role === role && d.status !== 'completed' ? { ...d, status: 'completed' as const } : d)),
      };
      break;
    }
    case 'agent.handoff': {
      const from = str(p.from_role ?? p.from) || event.agent_role || '';
      const to = str(p.to_role ?? p.to);
      if (from && to) {
        next = {
          ...next,
          handoffs: [...state.handoffs, { from, to, at: event.occurred_at, summary: str(p.summary), stepId: event.step_id }],
          currentRole: to,
        };
      }
      break;
    }
    case 'tool.started': {
      const callId = str(p.tool_call_id) || `${event.event_id}`;
      const tool = str(p.tool) || '工具';
      next = {
        ...next,
        modelWaitSince: null,
        toolCalls: {
          ...state.toolCalls,
          [callId]: { toolCallId: callId, tool, stepId: event.step_id, status: 'running', startedAt: event.occurred_at, finishedAt: null, summary: str(p.summary), evidenceIds: [] },
        },
        steps: patchStep(next, event.step_id, {
          status: 'running',
          toolCallIds: [...(state.steps[event.step_id ?? '']?.toolCallIds ?? []), callId],
        }),
      };
      break;
    }
    case 'tool.completed':
    case 'tool.failed':
    case 'tool.outcome_unknown': {
      const callId = str(p.tool_call_id) || Object.keys(state.toolCalls).find((id) => state.toolCalls[id].status === 'running' && state.toolCalls[id].stepId === event.step_id) || `${event.event_id}`;
      const prev = state.toolCalls[callId];
      const status = event.type === 'tool.completed' ? 'succeeded' : event.type === 'tool.failed' ? 'failed' : 'unknown';
      next = {
        ...next,
        modelWaitSince: Date.now(),
        toolCalls: {
          ...state.toolCalls,
          [callId]: {
            toolCallId: callId,
            tool: str(p.tool) || prev?.tool || '工具',
            stepId: event.step_id ?? prev?.stepId ?? null,
            status,
            startedAt: prev?.startedAt ?? null,
            finishedAt: event.occurred_at,
            summary: str(p.summary ?? p.error) || prev?.summary || '',
            evidenceIds: strArr(p.evidence_ids),
          },
        },
      };
      if (status === 'failed') {
        next = { ...next, steps: patchStep(next, event.step_id, { status: 'failed', summary: str(p.error ?? p.summary) }) };
      }
      break;
    }
    case 'evidence.added': {
      const added = strArr(p.evidence_ids).length || 1;
      next = { ...next, evidenceTotal: state.evidenceTotal + added };
      break;
    }
    case 'critic.completed': {
      const note = str(p.summary ?? p.verdict_label ?? p.verdict);
      if (note) next = { ...next, criticNotes: [...state.criticNotes, note] };
      break;
    }
    case 'approval.required': {
      const approvalRaw = (p.approval && typeof p.approval === 'object' ? p.approval : p) as Record<string, unknown>;
      const approval = normalizeAgentApproval({ run_id: event.run_id, ...approvalRaw });
      next = {
        ...next,
        approvals: upsertApproval(state.approvals, approval),
        blockingReason: '等待批准',
        modelWaitSince: null,
      };
      break;
    }
    case 'approval.decided':
    case 'approval.expired': {
      const approvalId = str(p.approval_id);
      const decision = str(p.decision);
      next = {
        ...next,
        approvals: state.approvals.map((a) => (a.approval_id === approvalId
          ? { ...a, status: event.type === 'approval.expired' ? 'expired' as const : decision === 'reject' ? 'rejected' as const : 'approved' as const }
          : a)),
        blockingReason: null,
      };
      break;
    }
    case 'artifact.created':
    case 'artifact.revised': {
      const artifactRaw = (p.artifact && typeof p.artifact === 'object' ? p.artifact : p) as Record<string, unknown>;
      const artifact = normalizeAgentArtifact(artifactRaw);
      if (artifact.artifact_id) next = { ...next, artifacts: upsertArtifact(state.artifacts, artifact) };
      break;
    }
    case 'action.receipt': {
      const artifactId = str(p.artifact_id);
      if (artifactId) {
        next = {
          ...next,
          artifacts: state.artifacts.map((a) => (a.artifact_id === artifactId
            ? { ...a, execution_status: 'succeeded' as const, receipt: p }
            : a)),
        };
      }
      break;
    }
    case 'budget.updated': {
      const used = (p.budget_used && typeof p.budget_used === 'object' ? p.budget_used : p) as Record<string, unknown>;
      next = {
        ...next,
        budgetUsed: {
          ...state.budgetUsed,
          ...(typeof used.steps_used === 'number' ? { steps_used: used.steps_used } : {}),
          ...(typeof used.tool_calls_used === 'number' ? { tool_calls_used: used.tool_calls_used } : {}),
          ...(typeof used.credits_used === 'number' ? { credits_used: used.credits_used } : {}),
          ...(typeof used.wall_seconds_used === 'number' ? { wall_seconds_used: used.wall_seconds_used } : {}),
        },
      };
      break;
    }
    default:
      break;
  }

  // 运行状态随事件推进（快照到达后以快照为准）。
  if (snap && event.type.startsWith('run.')) {
    const statusMap: Record<string, RunSnapshot['run_status']> = {
      'run.queued': 'queued', 'run.started': 'running', 'run.completed': 'completed',
      'run.failed': 'failed', 'run.paused': 'paused', 'run.cancelled': 'cancelled',
      'run.interrupted': 'interrupted',
    };
    const mapped = statusMap[event.type];
    if (mapped) {
      next = {
        ...next,
        snapshot: {
          ...(next.snapshot ?? snap),
          run_status: mapped,
          stop_reason: str(p.stop_reason) || (next.snapshot ?? snap).stop_reason,
        },
      };
    }
  }
  if (snap && event.type === 'input.required') {
    next = { ...next, snapshot: { ...(next.snapshot ?? snap), run_status: 'waiting_input' } };
  }
  if (snap && event.type === 'approval.required') {
    next = { ...next, snapshot: { ...(next.snapshot ?? snap), run_status: 'waiting_approval', approval_status: 'pending' } };
  }
  return next;
}

export function runReducer(state: RunViewState, action: RunAction): RunViewState {
  switch (action.type) {
    case 'reset':
      return initialRunState;
    case 'snapshot':
      return applySnapshot(state, action.snapshot);
    case 'event':
      return applyEvent(state, action.event);
    case 'evidence': {
      const byId = new Map(state.evidence.map((e) => [e.evidence_id, e]));
      for (const item of action.items) byId.set(item.evidence_id, item);
      return { ...state, evidence: [...byId.values()], evidenceTotal: Math.max(action.total, byId.size) };
    }
    case 'artifacts': {
      let artifacts = state.artifacts;
      for (const a of action.items) artifacts = upsertArtifact(artifacts, a);
      return { ...state, artifacts };
    }
    default:
      return state;
  }
}

/** 已完成 / 已知步骤数（无假百分比；重规划时分母随计划更新）。 */
export function stepProgress(state: RunViewState): { done: number; total: number; failed: number } {
  const plan = state.snapshot?.plan;
  const total = plan?.steps.length ?? 0;
  let done = 0;
  let failed = 0;
  if (plan) {
    for (const step of plan.steps) {
      const s = state.steps[step.step_id]?.status;
      if (s === 'completed') done += 1;
      if (s === 'failed') failed += 1;
    }
  }
  return { done, total, failed };
}
