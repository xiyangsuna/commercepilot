// types 领域模块：run（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { parseIntentInfo } from './agent';
import { asArr, asBool, asNum, asStr } from './shared';
import type { AgentPlan, AgentTaskConstraints, AgentTaskContext, ApprovalStatus, BudgetSpec, BudgetUsed, ExecutionStatus, IntentInfo, PlanStep, ResultQuality, RunEvent, RunStatus, SideEffect } from './agent';
import type { Raw } from './shared';

export interface BusinessRef {
  route?: string;
  url?: string;
  label?: string;
  ref_id?: string;
  kind?: string;
}

export interface AgentArtifact {
  artifact_id: string;
  kind: string;
  title?: string;
  version: number;
  content_hash: string;
  approval_status: ApprovalStatus;
  execution_status: ExecutionStatus;
  business_ref?: BusinessRef | string | null;
  content?: unknown;
  summary?: string;
  evidence_ids?: string[];
  approval_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  receipt?: Record<string, unknown> | null;
}

export interface AgentEvidence {
  evidence_id: string;
  run_id: string;
  tool_call_id?: string | null;
  source: string;
  domain: string;
  resource_ref: string;
  fetched_at?: string | null;
  content_hash: string;
  is_demo: boolean;
  quality_scope: string;
  summary: string;
}

export interface AgentApproval {
  approval_id: string;
  run_id: string;
  step_id?: string | null;
  artifact_id?: string | null;
  artifact_version?: number | null;
  artifact_hash?: string | null;
  kind: string;
  title: string;
  target_label?: string;
  target_ref?: string;
  old_value?: unknown;
  new_value?: unknown;
  content?: unknown;
  risk_level: 'low' | 'medium' | 'high' | string;
  scope_label?: string;
  authorization_scope?: string;
  status: ApprovalStatus;
  execution_status?: ExecutionStatus;
  expires_at?: string | null;
  created_at?: string | null;
  business_ref?: BusinessRef | string | null;
  external_action?: boolean;
}

export interface RunConfigSnapshot {
  provider?: string | null;
  model?: string | null;
  execution_mode?: string | null;
  /** 流式档位（stream_full/stream_text/staged；段3 后端下发，缺失为 null）。 */
  stream_mode?: string | null;
  context_window?: number | null;
  reasoning_effort?: string | null;
}

export interface RunSnapshot {
  run_id: string;
  task_id: string;
  run_status: RunStatus;
  result_quality: ResultQuality;
  approval_status: ApprovalStatus;
  execution_status: ExecutionStatus;
  version: number;
  plan_version: number;
  plan: AgentPlan | null;
  budget: BudgetSpec;
  budget_used: BudgetUsed;
  allowed_actions: string[];
  current_step: string | null;
  current_role?: string | null;
  last_event_seq: number;
  stop_reason: string | null;
  artifacts: AgentArtifact[];
  approvals?: AgentApproval[];
  evidence_count: number;
  config_snapshot: RunConfigSnapshot;
  constraints?: AgentTaskConstraints | null;
  goal?: string;
  domain?: string;
  blocking_reason?: string | null;
  /** 待答问题结构化载荷（后端补齐中；前端双通道渲染的快照通道，原始对象透传给 reducer 解析）。 */
  pending_question?: unknown;
  /** 结论缺失项（证据不足时明示还缺什么）。 */
  missing_items?: string[];
  /** 快照自带结论（最新 conclusion.emitted 摘要）；历史运行不靠事件回放重建。 */
  conclusion?: {
    status?: string | null;
    verdict?: string | null;
    execution_mode?: string | null;
    model?: string | null;
    stream_mode?: string | null;
    quality?: string | null;
    confidence?: unknown;
    claims?: unknown[];
    missing?: string[];
    evidence_ids?: string[];
  } | null;
  /** 意图识别结果（快照通道；事件 intent.identified 优先）。 */
  intent_info?: IntentInfo | null;
  /** 段3 快照顶层模型字段（与 config_snapshot 双通道，归一化时合并）。 */
  model?: string | null;
  provider?: string | null;
  stream_mode?: string | null;
  execution_mode?: string | null;
  /** 快照自带四段完成回执（与 run.completed 的 receipt 同构）。 */
  receipt?: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface AgentRunListItem {
  run_id: string;
  task_id: string;
  goal: string;
  domain?: string;
  run_status: RunStatus;
  result_quality: ResultQuality;
  approval_status: ApprovalStatus;
  execution_status: ExecutionStatus;
  current_step?: string | null;
  current_role?: string | null;
  artifact_count?: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface AgentWorkspaceData {
  recent_runs: AgentRunListItem[];
  waiting_input: AgentRunListItem[];
  waiting_approval: AgentRunListItem[];
  resumable_failed: AgentRunListItem[];
  delivered: AgentRunListItem[];
}

export interface TaskMessageSummary {
  message_id?: string;
  role?: string;
  text: string;
  created_at?: string | null;
  version?: number;
}

export interface AgentTaskDetail {
  task_id: string;
  goal: string;
  instruction: string;
  messages: TaskMessageSummary[];
  run_id?: string | null;
  context?: AgentTaskContext | null;
  constraints?: AgentTaskConstraints | null;
  expected_artifacts?: string[];
  created_at?: string | null;
}

// ---------------- 归一化（防御式：后端并行实现，容忍缺失与别名） ----------------
const RUN_STATUS_SET = new Set<string>([
  'queued', 'planning', 'running', 'waiting_input', 'waiting_approval',
  'pausing', 'paused', 'cancelling', 'cancelled', 'completed', 'failed', 'interrupted',
]);

export function normalizeRunStatus(v: unknown, fallback: RunStatus = 'queued'): RunStatus {
  const s = asStr(v);
  if (RUN_STATUS_SET.has(s)) return s as RunStatus;
  const alias: Record<string, RunStatus> = {
    awaiting_approval: 'waiting_approval', pending_approval: 'waiting_approval',
    needs_input: 'waiting_input', blocked: 'waiting_input', done: 'completed',
    success: 'completed', error: 'failed', canceled: 'cancelled', canceling: 'cancelling',
  };
  return alias[s] ?? fallback;
}

function normalizeResultQuality(v: unknown): ResultQuality {
  const s = asStr(v);
  return (['verified', 'partial', 'insufficient_evidence', 'not_applicable'].includes(s) ? s : 'not_applicable') as ResultQuality;
}

function normalizeApprovalStatus(v: unknown): ApprovalStatus {
  const s = asStr(v);
  return (['not_required', 'pending', 'approved', 'rejected', 'expired'].includes(s) ? s : 'not_required') as ApprovalStatus;
}

function normalizeExecutionStatus(v: unknown): ExecutionStatus {
  const s = asStr(v);
  return (['not_requested', 'pending', 'running', 'succeeded', 'failed', 'unknown'].includes(s) ? s : 'not_requested') as ExecutionStatus;
}

export function normalizePlanStep(rawIn: unknown): PlanStep {
  const r = (rawIn ?? {}) as Raw;
  const se = asStr(r.side_effect, 'read');
  return {
    step_id: asStr(r.step_id ?? r.id),
    title: asStr(r.title ?? r.name),
    agent_role: asStr(r.agent_role ?? r.role ?? r.agent, 'Supervisor'),
    depends_on: asArr<unknown>(r.depends_on).map((x) => asStr(x)).filter(Boolean),
    allowed_tools: asArr<unknown>(r.allowed_tools ?? r.tools).map((x) => asStr(x)).filter(Boolean),
    expected_output: asStr(r.expected_output ?? r.output),
    required_evidence: asArr<unknown>(r.required_evidence).map((x) => asStr(x)).filter(Boolean),
    side_effect: (['read', 'draft', 'commit'].includes(se) ? se : 'read') as SideEffect,
    approval_required: asBool(r.approval_required),
    resource_ids: asArr<unknown>(r.resource_ids).map((x) => asStr(x)).filter(Boolean),
    budget_allocation: r.budget_allocation && typeof r.budget_allocation === 'object' ? (r.budget_allocation as Record<string, unknown>) : null,
    rationale: asStr(r.rationale ?? r.reason ?? r.why) || undefined,
  };
}

export function normalizePlan(rawIn: unknown): AgentPlan | null {
  if (!rawIn || typeof rawIn !== 'object') return null;
  const r = rawIn as Raw;
  return {
    goal: asStr(r.goal),
    success_criteria: asArr<unknown>(r.success_criteria).map((x) => asStr(x)).filter(Boolean),
    scope: r.scope && typeof r.scope === 'object' ? (r.scope as Record<string, unknown>) : {},
    constraints: r.constraints && typeof r.constraints === 'object' ? (r.constraints as Record<string, unknown>) : {},
    unknowns: asArr<unknown>(r.unknowns).map((x) => asStr(x)).filter(Boolean),
    clarifications: asArr<unknown>(r.clarifications).map((x) => asStr(x)).filter(Boolean),
    plan_version: asNum(r.plan_version ?? r.version, 1),
    steps: asArr<unknown>(r.steps).map(normalizePlanStep),
    rationale: asStr(r.rationale ?? r.reason ?? r.planning_rationale) || undefined,
  };
}

export function normalizeAgentArtifact(rawIn: unknown): AgentArtifact {
  const r = (rawIn ?? {}) as Raw;
  const bref = r.business_ref;
  return {
    artifact_id: asStr(r.artifact_id ?? r.id),
    kind: asStr(r.kind ?? r.type, 'artifact'),
    title: asStr(r.title) || undefined,
    version: asNum(r.version, 1),
    content_hash: asStr(r.content_hash ?? r.hash),
    approval_status: normalizeApprovalStatus(r.approval_status),
    execution_status: normalizeExecutionStatus(r.execution_status),
    business_ref: bref && typeof bref === 'object' ? (bref as BusinessRef) : typeof bref === 'string' ? bref : null,
    content: r.content,
    summary: asStr(r.summary) || undefined,
    evidence_ids: asArr<unknown>(r.evidence_ids).map((x) => asStr(x)).filter(Boolean),
    approval_id: asStr(r.approval_id) || null,
    created_at: asStr(r.created_at) || null,
    updated_at: asStr(r.updated_at) || null,
    receipt: r.receipt && typeof r.receipt === 'object' ? (r.receipt as Record<string, unknown>) : null,
  };
}

export function normalizeAgentEvidence(rawIn: unknown): AgentEvidence {
  const r = (rawIn ?? {}) as Raw;
  return {
    evidence_id: asStr(r.evidence_id ?? r.id),
    run_id: asStr(r.run_id),
    tool_call_id: asStr(r.tool_call_id) || null,
    source: asStr(r.source, '未知来源'),
    domain: asStr(r.domain),
    resource_ref: asStr(r.resource_ref ?? r.resource_id),
    fetched_at: asStr(r.fetched_at ?? r.ts ?? r.created_at) || null,
    content_hash: asStr(r.content_hash ?? r.hash),
    is_demo: asBool(r.is_demo),
    quality_scope: asStr(r.quality_scope ?? r.scope),
    summary: asStr(r.summary ?? r.excerpt ?? r.title),
  };
}

export function normalizeAgentApproval(rawIn: unknown): AgentApproval {
  const r = (rawIn ?? {}) as Raw;
  const bref = r.business_ref;
  return {
    approval_id: asStr(r.approval_id ?? r.id),
    run_id: asStr(r.run_id),
    step_id: asStr(r.step_id) || null,
    artifact_id: asStr(r.artifact_id) || null,
    artifact_version: r.artifact_version == null ? null : asNum(r.artifact_version),
    artifact_hash: asStr(r.artifact_hash ?? r.content_hash) || null,
    kind: asStr(r.kind ?? r.action_type ?? r.type, 'action'),
    title: asStr(r.title ?? r.action_label, '待批准动作'),
    target_label: asStr(r.target_label ?? r.target) || undefined,
    target_ref: asStr(r.target_ref ?? r.resource_ref) || undefined,
    old_value: r.old_value ?? r.before,
    new_value: r.new_value ?? r.after ?? r.proposed,
    content: r.content,
    risk_level: asStr(r.risk_level ?? r.risk, 'medium'),
    scope_label: asStr(r.scope_label) || undefined,
    authorization_scope: asStr(r.authorization_scope ?? r.scope) || undefined,
    status: normalizeApprovalStatus(r.status ?? r.approval_status ?? 'pending'),
    execution_status: normalizeExecutionStatus(r.execution_status),
    expires_at: asStr(r.expires_at) || null,
    created_at: asStr(r.created_at) || null,
    business_ref: bref && typeof bref === 'object' ? (bref as BusinessRef) : typeof bref === 'string' ? bref : null,
    external_action: asBool(r.external_action),
  };
}

export function normalizeRunSnapshot(rawIn: unknown): RunSnapshot {
  const r = (rawIn ?? {}) as Raw;
  const budgetRaw = (r.budget ?? {}) as Raw;
  const usedRaw = (r.budget_used ?? {}) as Raw;
  const cfgRaw = (r.config_snapshot ?? {}) as Raw;
  const conclRaw = (r.conclusion && typeof r.conclusion === 'object' ? r.conclusion : {}) as Raw;
  const constraintsRaw = r.constraints && typeof r.constraints === 'object' ? (r.constraints as Raw) : null;
  return {
    run_id: asStr(r.run_id ?? r.id),
    task_id: asStr(r.task_id),
    run_status: normalizeRunStatus(r.run_status ?? r.status),
    result_quality: normalizeResultQuality(r.result_quality),
    approval_status: normalizeApprovalStatus(r.approval_status),
    execution_status: normalizeExecutionStatus(r.execution_status),
    version: asNum(r.version, 1),
    plan_version: asNum(r.plan_version, 0),
    plan: normalizePlan(r.plan),
    budget: {
      max_steps: asNum(budgetRaw.max_steps, 12),
      max_wall_seconds: asNum(budgetRaw.max_wall_seconds, 300),
      max_credits: asNum(budgetRaw.max_credits, 3),
      max_tool_calls: budgetRaw.max_tool_calls == null ? undefined : asNum(budgetRaw.max_tool_calls),
    },
    budget_used: {
      steps_used: usedRaw.steps_used == null ? undefined : asNum(usedRaw.steps_used),
      tool_calls_used: usedRaw.tool_calls_used == null ? undefined : asNum(usedRaw.tool_calls_used),
      credits_used: usedRaw.credits_used == null ? null : asNum(usedRaw.credits_used),
      wall_seconds_used: usedRaw.wall_seconds_used == null ? undefined : asNum(usedRaw.wall_seconds_used),
      cost_cny: usedRaw.cost_cny == null ? null : asNum(usedRaw.cost_cny),
    },
    allowed_actions: asArr<unknown>(r.allowed_actions).map((x) => asStr(x)).filter(Boolean),
    current_step: asStr(r.current_step) || null,
    current_role: asStr(r.current_role) || null,
    last_event_seq: asNum(r.last_event_seq, 0),
    stop_reason: asStr(r.stop_reason) || null,
    artifacts: asArr<unknown>(r.artifacts).map(normalizeAgentArtifact),
    approvals: Array.isArray(r.approvals) ? asArr<unknown>(r.approvals).map(normalizeAgentApproval) : undefined,
    evidence_count: asNum(r.evidence_count, 0),
    config_snapshot: {
      provider: asStr(cfgRaw.provider ?? r.provider ?? conclRaw.provider) || null,
      model: asStr(cfgRaw.model ?? r.model ?? conclRaw.model) || null,
      execution_mode: asStr(cfgRaw.execution_mode ?? cfgRaw.mode ?? r.execution_mode ?? conclRaw.execution_mode) || null,
      stream_mode: asStr(cfgRaw.stream_mode ?? cfgRaw.streaming_mode ?? r.stream_mode ?? r.streaming_mode ?? conclRaw.stream_mode) || null,
      context_window: cfgRaw.context_window == null ? null : asNum(cfgRaw.context_window),
      reasoning_effort: asStr(cfgRaw.reasoning_effort) || null,
    },
    model: asStr(r.model ?? cfgRaw.model ?? conclRaw.model) || null,
    provider: asStr(r.provider ?? cfgRaw.provider ?? conclRaw.provider) || null,
    stream_mode: asStr(r.stream_mode ?? r.streaming_mode ?? cfgRaw.stream_mode ?? conclRaw.stream_mode) || null,
    execution_mode: asStr(r.execution_mode ?? cfgRaw.execution_mode ?? conclRaw.execution_mode) || null,
    // 快照自带结论/回执透传（reducer 防御式解析；历史运行不靠事件回放重建）
    conclusion: r.conclusion && typeof r.conclusion === 'object'
      ? (r.conclusion as RunSnapshot['conclusion']) : null,
    receipt: r.receipt && typeof r.receipt === 'object'
      ? (r.receipt as Record<string, unknown>) : null,
    intent_info: parseIntentInfo(
      r.intent_info && typeof r.intent_info === 'object' ? r.intent_info
        : r.intent && typeof r.intent === 'object' ? r.intent
          : {
            intent: r.intent ?? r.intent_kind, confidence: r.intent_confidence,
            rationale: r.intent_rationale, route: r.intent_route, source: r.intent_source,
          },
    ),
    constraints: constraintsRaw ? {
      allow_external_send: asBool(constraintsRaw.allow_external_send),
      allow_purchase: asBool(constraintsRaw.allow_purchase),
      allow_listing: asBool(constraintsRaw.allow_listing),
      forbidden_actions: asArr<unknown>(constraintsRaw.forbidden_actions).map((x) => asStr(x)).filter(Boolean),
      llm_only: asBool(constraintsRaw.llm_only),
    } : null,
    goal: asStr(r.goal ?? r.instruction) || undefined,
    domain: asStr(r.domain) || undefined,
    blocking_reason: asStr(r.blocking_reason) || null,
    pending_question: r.pending_question ?? (r.blocking && typeof r.blocking === 'object' ? (r.blocking as Raw).question ?? r.blocking : undefined),
    missing_items: asArr<unknown>(r.missing_items ?? r.missing).map((x) => {
      if (typeof x === 'string') return x.trim();
      if (x && typeof x === 'object') {
        const o = x as Raw;
        const name = asStr(o.item ?? o.name ?? o.label ?? o.field).trim();
        const hint = asStr(o.hint ?? o.detail ?? o.reason).trim();
        return name && hint ? `${name}：${hint}` : name || hint;
      }
      return '';
    }).filter(Boolean),
    created_at: asStr(r.created_at) || null,
    updated_at: asStr(r.updated_at) || null,
  };
}

export function normalizeRunListItem(rawIn: unknown): AgentRunListItem {
  const r = (rawIn ?? {}) as Raw;
  return {
    run_id: asStr(r.run_id ?? r.id),
    task_id: asStr(r.task_id),
    goal: asStr(r.goal ?? r.instruction ?? r.title, '未命名任务'),
    domain: asStr(r.domain) || undefined,
    run_status: normalizeRunStatus(r.run_status ?? r.status),
    result_quality: normalizeResultQuality(r.result_quality),
    approval_status: normalizeApprovalStatus(r.approval_status),
    execution_status: normalizeExecutionStatus(r.execution_status),
    current_step: asStr(r.current_step) || null,
    current_role: asStr(r.current_role) || null,
    artifact_count: r.artifact_count == null ? undefined : asNum(r.artifact_count),
    created_at: asStr(r.created_at) || null,
    updated_at: asStr(r.updated_at) || null,
  };
}

export function normalizeWorkspace(rawIn: unknown): AgentWorkspaceData {
  const r = (rawIn ?? {}) as Raw;
  const list = (k: string) => asArr<unknown>(r[k]).map(normalizeRunListItem).filter((x) => x.run_id);
  return {
    recent_runs: list('recent_runs'),
    waiting_input: list('waiting_input'),
    waiting_approval: list('waiting_approval'),
    resumable_failed: list('resumable_failed'),
    delivered: list('delivered'),
  };
}

export function normalizeRunEvent(rawIn: unknown): RunEvent | null {
  if (!rawIn || typeof rawIn !== 'object') return null;
  const r = rawIn as Raw;
  const type = asStr(r.type);
  if (!type) return null;
  const payload = r.payload && typeof r.payload === 'object' ? (r.payload as Record<string, unknown>) : {};
  return {
    schema_version: asNum(r.schema_version, 1),
    event_id: asStr(r.event_id),
    seq: asNum(r.seq, 0),
    task_id: asStr(r.task_id),
    run_id: asStr(r.run_id),
    attempt_id: asStr(r.attempt_id),
    step_id: asStr(r.step_id) || null,
    agent_role: asStr(r.agent_role) || null,
    type,
    occurred_at: asStr(r.occurred_at ?? r.ts),
    item_id: asStr(r.item_id ?? payload.item_id) || null,
    payload,
  };
}

export function normalizeTaskDetail(rawIn: unknown): AgentTaskDetail {
  const r = (rawIn ?? {}) as Raw;
  const task = (r.task && typeof r.task === 'object' ? (r.task as Raw) : r);
  const msgs = asArr<unknown>(task.messages ?? r.messages).map((m) => {
    const mr = (m ?? {}) as Raw;
    return {
      message_id: asStr(mr.message_id ?? mr.id) || undefined,
      role: asStr(mr.role ?? mr.sender) || undefined,
      text: asStr(mr.text ?? mr.content),
      created_at: asStr(mr.created_at) || null,
      version: mr.version == null ? undefined : asNum(mr.version),
    };
  }).filter((m) => m.text);
  return {
    task_id: asStr(task.task_id ?? task.id ?? r.task_id),
    goal: asStr(task.goal ?? task.instruction ?? task.title),
    instruction: asStr(task.instruction ?? task.goal),
    messages: msgs,
    run_id: asStr(task.run_id ?? task.active_run_id ?? r.run_id) || null,
    context: task.context && typeof task.context === 'object' ? (task.context as AgentTaskContext) : null,
    constraints: task.constraints && typeof task.constraints === 'object' ? (task.constraints as AgentTaskConstraints) : null,
    expected_artifacts: asArr<unknown>(task.expected_artifacts).map((x) => asStr(x)).filter(Boolean),
    created_at: asStr(task.created_at) || null,
  };
}
