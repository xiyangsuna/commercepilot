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
  /** 参数摘要（等宽展示，截断）；后端未给时为空，不编造。 */
  paramsSummary: string;
  /** 副作用类别（read/draft/commit），后端事件或计划步骤给出时才有。 */
  sideEffect: string;
  /** 耗时毫秒：后端 duration_ms 优先，否则由 started/finished 事件时间差派生；未知为 null。 */
  durationMs: number | null;
  /** 证据摘要（tool.finished 的 evidence_summary/result_summary）；后端未给时为空。 */
  evidenceSummary: string;
}

/** 反思轮次（reflection.round）：本轮反思摘要 + 补查决定，全部来自事件字段。 */
export interface ReflectionRound {
  round: number;
  summary: string;
  decision: string;
  requeryQuery: string;
  requeryStatus: 'none' | 'requested' | 'completed' | 'failed';
  requerySummary: string;
  at: string;
}

/** Critic 质疑（critic.challenge / critic.revision）：质疑与修正状态来自事件。 */
export interface CriticChallenge {
  challengeId: string;
  target: string;
  issue: string;
  severity: string;
  status: 'open' | 'revised';
  revision: string;
  at: string;
}

/** 结论（conclusion 事件或 run.completed 载荷）：文本 + 证据引用，缺证据时明示。 */
export interface RunConclusion {
  text: string;
  evidenceIds: string[];
  confidence: string;
}

/** 流式文本消息（message.delta 累积；无流式时保持为空，走等待计时）。 */
export interface StreamingMessage {
  messageId: string;
  role: string;
  text: string;
  done: boolean;
  firstSeq: number;
}

/** steer 插话标记：本地乐观条目先以 pending 呈现，事件到达后转 received/applied。 */
export interface SteerMark {
  steerId: string;
  text: string;
  status: 'pending' | 'received' | 'applied';
  at: string;
  clientKey: string;
}

/** 会话授权（session_grant.* 事件派生；权威列表以 grants API 为准）。 */
export interface SessionGrantState {
  toolName: string;
  scope: string;
  status: 'active' | 'revoked';
  usedCount: number;
  at: string;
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
  /** 规划理由摘要（plan.created/revised 的 rationale；快照计划自带时亦可）。 */
  planRationale: string;
  reflections: ReflectionRound[];
  criticChallenges: CriticChallenge[];
  conclusion: RunConclusion | null;
  /** 模型请求等待起点（无 token 流时展示已等待秒数）；工具执行中为 null。 */
  modelWaitSince: number | null;
  planConfirmed: boolean;
  streamingMessages: StreamingMessage[];
  steers: SteerMark[];
  grants: SessionGrantState[];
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
  planRationale: '',
  reflections: [],
  criticChallenges: [],
  conclusion: null,
  modelWaitSince: null,
  planConfirmed: false,
  streamingMessages: [],
  steers: [],
  grants: [],
};

export type RunAction =
  | { type: 'snapshot'; snapshot: RunSnapshot }
  | { type: 'event'; event: RunEvent }
  | { type: 'evidence'; items: AgentEvidence[]; total: number }
  | { type: 'artifacts'; items: AgentArtifact[] }
  | { type: 'localSteer'; text: string; clientKey: string }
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
    planRationale: snapshot.plan?.rationale || state.planRationale,
    currentRole: snapshot.current_role ?? state.currentRole,
    blockingReason: snapshot.blocking_reason ?? (snapshot.run_status === 'waiting_input' ? state.blockingReason : null),
    modelWaitSince: active ? (state.modelWaitSince ?? Date.now()) : null,
  };
}

function paramsSummaryOf(p: Record<string, unknown>): string {
  const direct = str(p.params_summary ?? p.args_summary ?? p.input_summary);
  if (direct) return direct.slice(0, 600);
  const raw = p.params ?? p.args ?? p.arguments ?? p.input;
  if (raw == null) return '';
  try {
    const text = typeof raw === 'string' ? raw : JSON.stringify(raw);
    return text.length > 600 ? `${text.slice(0, 600)}…` : text;
  } catch {
    return '';
  }
}

function applyEvent(state: RunViewState, event: RunEvent): RunViewState {
  if (event.event_id && state.events.some((e) => e.event_id === event.event_id)) {
    return state;
  }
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
    case 'run.interrupted': {
      next = { ...next, modelWaitSince: null, streamingMessages: state.streamingMessages.map((m) => ({ ...m, done: true })) };
      const conclusionText = str(p.conclusion ?? p.conclusion_summary);
      if (conclusionText) {
        next = {
          ...next,
          conclusion: {
            text: conclusionText,
            evidenceIds: strArr(p.evidence_ids),
            confidence: str(p.confidence_label ?? p.confidence),
          },
        };
      }
      break;
    }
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
          planRationale: str(p.rationale ?? p.planning_rationale) || plan.rationale || state.planRationale,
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
          [callId]: { toolCallId: callId, tool, stepId: event.step_id, status: 'running', startedAt: event.occurred_at, finishedAt: null, summary: str(p.summary), evidenceIds: strArr(p.evidence_ids), paramsSummary: paramsSummaryOf(p), sideEffect: str(p.side_effect), durationMs: null, evidenceSummary: str(p.evidence_summary ?? p.result_summary) },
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
      const explicitDuration = typeof p.duration_ms === 'number' ? p.duration_ms
        : typeof p.elapsed_ms === 'number' ? p.elapsed_ms : null;
      const derivedDuration = prev?.startedAt
        ? Math.max(0, new Date(event.occurred_at).getTime() - new Date(prev.startedAt).getTime())
        : null;
      const mergedEvidenceIds = [...new Set([...(prev?.evidenceIds ?? []), ...strArr(p.evidence_ids)])];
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
            evidenceIds: mergedEvidenceIds,
            paramsSummary: paramsSummaryOf(p) || prev?.paramsSummary || '',
            sideEffect: str(p.side_effect) || prev?.sideEffect || '',
            durationMs: explicitDuration ?? (derivedDuration != null && Number.isFinite(derivedDuration) ? derivedDuration : null),
            evidenceSummary: str(p.evidence_summary ?? p.result_summary) || prev?.evidenceSummary || '',
          },
        },
      };
      if (status === 'failed') {
        next = { ...next, steps: patchStep(next, event.step_id, { status: 'failed', summary: str(p.error ?? p.summary) }) };
      }
      break;
    }
    case 'evidence.added': {
      // 历史回放时快照已计入的证据不重复计数（seq <= 快照游标）。
      const alreadyCounted = snap != null && event.seq > 0 && event.seq <= snap.last_event_seq;
      const added = alreadyCounted ? 0 : (strArr(p.evidence_ids).length || 1);
      next = { ...next, evidenceTotal: state.evidenceTotal + added };
      break;
    }
    case 'critic.completed': {
      const note = str(p.summary ?? p.verdict_label ?? p.verdict);
      if (note) next = { ...next, criticNotes: [...state.criticNotes, note] };
      break;
    }
    case 'reflection.round':
    case 'reflection.completed': {
      const roundNum = typeof p.round === 'number' ? p.round : state.reflections.length + 1;
      const wantsRequery = p.requery === true || p.needs_requery === true || Boolean(str(p.requery_query ?? p.query));
      const entry: ReflectionRound = {
        round: roundNum,
        summary: str(p.summary ?? p.reflection ?? p.note ?? p.thinking_summary),
        decision: str(p.decision ?? p.next_action ?? p.decision_label) || (wantsRequery ? '证据不足，决定补查' : ''),
        requeryQuery: str(p.requery_query ?? p.query),
        requeryStatus: wantsRequery ? 'requested' : 'none',
        requerySummary: '',
        at: event.occurred_at,
      };
      const existing = state.reflections.findIndex((r) => r.round === roundNum);
      const list = [...state.reflections];
      if (existing >= 0) list[existing] = { ...list[existing], ...entry, requeryStatus: entry.requeryStatus === 'none' ? list[existing].requeryStatus : entry.requeryStatus };
      else list.push(entry);
      next = { ...next, reflections: list, modelWaitSince: Date.now() };
      break;
    }
    case 'requery':
    case 'requery.requested':
    case 'requery.completed':
    case 'requery.failed': {
      const status: ReflectionRound['requeryStatus'] = event.type === 'requery.completed' ? 'completed'
        : event.type === 'requery.failed' ? 'failed' : 'requested';
      const query = str(p.query ?? p.requery_query ?? p.question);
      const summary = str(p.summary ?? p.result_summary ?? p.reason);
      const list = [...state.reflections];
      const roundNum = typeof p.round === 'number' ? p.round : (list.length ? list[list.length - 1].round : 1);
      const idx = list.findIndex((r) => r.round === roundNum);
      if (idx >= 0) {
        list[idx] = {
          ...list[idx],
          requeryStatus: status,
          requeryQuery: query || list[idx].requeryQuery,
          requerySummary: status === 'requested' ? (summary || list[idx].requerySummary) : (summary || list[idx].requerySummary),
          decision: list[idx].decision || '证据不足，决定补查',
        };
      } else {
        list.push({
          round: roundNum, summary: '', decision: '证据不足，决定补查',
          requeryQuery: query, requeryStatus: status, requerySummary: summary, at: event.occurred_at,
        });
      }
      next = { ...next, reflections: list, modelWaitSince: status === 'requested' ? null : Date.now() };
      break;
    }
    case 'critic.challenge': {
      const challengeId = str(p.challenge_id ?? p.id) || event.event_id;
      if (!state.criticChallenges.some((c) => c.challengeId === challengeId)) {
        next = {
          ...next,
          criticChallenges: [...state.criticChallenges, {
            challengeId,
            target: str(p.target ?? p.target_claim ?? p.claim),
            issue: str(p.issue ?? p.detail ?? p.summary ?? p.challenge),
            severity: str(p.severity),
            status: 'open',
            revision: '',
            at: event.occurred_at,
          }],
        };
      }
      break;
    }
    case 'critic.revision':
    case 'critic.revised': {
      const challengeId = str(p.challenge_id ?? p.id);
      const revision = str(p.revision ?? p.summary ?? p.resolution ?? p.fix);
      const list = [...state.criticChallenges];
      let idx = challengeId ? list.findIndex((c) => c.challengeId === challengeId) : -1;
      if (idx < 0) idx = list.map((c, i) => (c.status === 'open' ? i : -1)).filter((i) => i >= 0).pop() ?? -1;
      if (idx >= 0) list[idx] = { ...list[idx], status: 'revised', revision: revision || list[idx].revision };
      else if (revision) list.push({ challengeId: challengeId || event.event_id, target: str(p.target ?? p.target_claim), issue: '', severity: '', status: 'revised', revision, at: event.occurred_at });
      next = { ...next, criticChallenges: list };
      break;
    }
    case 'conclusion.created':
    case 'conclusion.ready':
    case 'run.conclusion': {
      const text = str(p.conclusion ?? p.summary ?? p.text);
      if (text) {
        next = {
          ...next,
          conclusion: {
            text,
            evidenceIds: strArr(p.evidence_ids),
            confidence: str(p.confidence_label ?? p.confidence),
          },
        };
      }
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
    case 'message.delta': {
      const messageId = str(p.message_id) || `stream-${event.step_id ?? 'main'}`;
      const delta = str(p.delta ?? p.text ?? p.content);
      if (!delta) break;
      const idx = state.streamingMessages.findIndex((m) => m.messageId === messageId);
      const list = [...state.streamingMessages];
      if (idx >= 0) list[idx] = { ...list[idx], text: list[idx].text + delta };
      else list.push({ messageId, role: str(p.role) || event.agent_role || 'agent', text: delta, done: false, firstSeq: event.seq });
      next = { ...next, streamingMessages: list, modelWaitSince: null };
      break;
    }
    case 'message.completed':
    case 'message.final': {
      const messageId = str(p.message_id);
      const finalText = str(p.text ?? p.content);
      const list = state.streamingMessages.map((m) => (
        (messageId && m.messageId === messageId) || (!messageId && !m.done)
          ? { ...m, text: finalText || m.text, done: true }
          : m
      ));
      next = { ...next, streamingMessages: list };
      break;
    }
    case 'steer.received':
    case 'steer.applied': {
      const status = event.type === 'steer.applied' ? 'applied' as const : 'received' as const;
      const steerId = str(p.steer_id);
      const clientKey = str(p.idempotency_key ?? p.client_key);
      const text = str(p.message ?? p.text);
      const list = [...state.steers];
      const idx = list.findIndex((s) => (steerId && s.steerId === steerId) || (clientKey && s.clientKey === clientKey) || (s.status === 'pending' && text && s.text === text));
      if (idx >= 0) list[idx] = { ...list[idx], status, steerId: steerId || list[idx].steerId, text: text || list[idx].text, at: event.occurred_at };
      else list.push({ steerId: steerId || event.event_id, text, status, at: event.occurred_at, clientKey });
      next = { ...next, steers: list };
      break;
    }
    case 'session_grant.created':
    case 'session_grant.revoked':
    case 'session_grant.used': {
      const toolName = str(p.tool_name ?? p.tool);
      if (!toolName) break;
      const list = [...state.grants];
      const idx = list.findIndex((g) => g.toolName === toolName);
      if (event.type === 'session_grant.created') {
        const grant: SessionGrantState = { toolName, scope: str(p.scope ?? p.scope_label), status: 'active', usedCount: idx >= 0 ? list[idx].usedCount : 0, at: event.occurred_at };
        if (idx >= 0) list[idx] = grant; else list.push(grant);
      } else if (event.type === 'session_grant.revoked') {
        if (idx >= 0) list[idx] = { ...list[idx], status: 'revoked', at: event.occurred_at };
      } else if (idx >= 0) {
        list[idx] = { ...list[idx], usedCount: list[idx].usedCount + 1, at: event.occurred_at };
      }
      next = { ...next, grants: list };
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
    case 'localSteer': {
      if (state.steers.some((s) => s.clientKey === action.clientKey)) return state;
      return {
        ...state,
        steers: [...state.steers, { steerId: '', text: action.text, status: 'pending' as const, at: new Date().toISOString(), clientKey: action.clientKey }],
      };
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
