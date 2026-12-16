// Agent 治理同步 API（Agent-first 管理端线）：与 backend agent_admin.py 对齐。
// 管理端只做治理：本层全部为只读聚合 + 配置变更影响预检，不执行任务；
// 运行深链只读引用运营端运行现场。错误口径与全站一致（友好中文）。
import { API_BASE, ApiError } from '../../api';

export interface RunRef {
  run_id: string; task_id?: string | null; owner_id?: string | null;
  run_status: string; result_quality?: string; plan_version?: number;
  credits_used: number; credits_reserved?: number;
  created_at: string | null; updated_at?: string | null; source?: string;
}

export interface ModelUsageGroup {
  provider: string | null; model: string | null;
  config_version: string | null; recorded: boolean; label: string;
  run_count: number; in_flight_count: number;
  credits_used: number; credits_reserved: number;
  last_run_at: string | null; status_counts: Record<string, number>;
  runs: RunRef[]; runs_truncated: boolean;
}
export interface ModelUsageResp {
  items: ModelUsageGroup[]; total_runs: number; recorded_runs: number;
  unrecorded_runs: number;
  current: { provider: string | null; model: string | null;
    mode_label?: string | null; source?: string };
  generated_at: string; note: string;
}

export interface SkillVersionGroup {
  version: string; is_current: boolean; run_count: number;
  last_ref_at: string | null;
  runs: { run_id: string; run_status: string | null;
    created_at: string | null; source: string }[];
  runs_truncated: boolean;
}
export interface SkillUsageItem {
  skill_name: string; current_version: string | null; in_registry: boolean;
  test_result: { passed: number; total: number; skipped: number;
    pass_rate: number; version: string; basis: string } | null;
  total_refs: number; versions: SkillVersionGroup[];
}
export interface SkillUsageResp {
  items: SkillUsageItem[]; pin_enabled: boolean;
  generated_at: string; note: string;
}

export interface AgentUsageGroup {
  agent_role: string; config_version: number | string | null;
  recorded: boolean; current_version: number | null; is_current: boolean;
  run_count: number; in_flight_count: number;
  runs: RunRef[]; runs_truncated: boolean;
}
export interface SuiteUsageGroup {
  suite_id: string; version: string | number | null; recorded: boolean;
  label: string; current_version: string | number | null;
  is_current: boolean; run_count: number; in_flight_count: number;
  runs: RunRef[]; runs_truncated: boolean;
}
export interface AgentUsageResp {
  agents: AgentUsageGroup[]; suites: SuiteUsageGroup[];
  generated_at: string; note: string;
}

export interface ImpactResp {
  change: { kind: string; target: string; summary: string };
  applies_to: string; in_flight_total: number;
  in_flight_referencing: number; in_flight_affected: number;
  in_flight_sample: string[]; explanation: string;
  next_run_effect: string; generated_at: string;
}

export interface ToolGovernanceItem {
  name: string; description: string; category: string;
  side_effect: string | null; side_effect_label: string;
  side_effect_annotated: boolean;
  risk_level: string | null; risk_label: string; risk_annotated: boolean;
  approval_required: boolean; permission_scope: string[];
  idempotent: boolean; idempotency_policy: string;
  result_provenance: string; executable: boolean; enabled: boolean;
  server_enabled: boolean; server_id: string; connector_id: string;
  connector_name: string; run_ref_count: number; run_count: number;
  last_run_at: string | null; execution_statuses: Record<string, number>;
}

export interface ConnectorRefItem {
  connector_id: string; name: string; kind: string; tools: string[];
  tool_execution_count: number; run_count: number; event_ref_count: number;
  last_ref_at: string | null; aliases: string[];
}
export interface ConnectorRefsResp {
  items: ConnectorRefItem[]; generated_at: string; note: string;
}

export interface GateMetrics {
  available: boolean; generated_at: string;
  run_totals: { runs: number; completed: number; verified: number;
    failed: number; cancelled: number; in_flight: number;
    insufficient_evidence: number; safety_blocked: number;
    success_rate: number | null };
  success_by_scenario: { scenario: string; runs: number; completed: number;
    verified: number; insufficient_evidence: number; safety_blocked: number;
    failed: number; cancelled: number; in_flight: number;
    success_rate: number | null }[];
  event_integrity: { available: boolean; checked_runs: number;
    ok_runs: number; integrity_rate: number | null;
    broken: { run_id: string; event_count: number; max_seq: number;
      missing_seqs: number[]; problems: string[] }[]; note: string };
  credits: { reserved: number; used: number; budget_total: number;
    runs_with_budget: number; over_limit_runs: number;
    over_limit_sample: string[] };
  write_safety: { commit_tools: string[];
    executions: { total: number; unknown: number; failed: number;
      succeeded: number; running: number; pending: number };
    unknown_runs: string[];
    blocked: { permission_denied: number; approval_required: number;
      budget_exceeded: number; schema_invalid: number };
    blocked_total: number; approvals_rejected: number; basis: string };
  eval_panel: Record<string, unknown>; eval_panel_source: string;
  basis: string; note: string;
}

export interface AuditByRunItem {
  time: string | null; source: 'audit' | 'event'; actor: string;
  role: string; action: string; target_type?: string; target_id?: string;
  seq?: number; step_id?: string; event_id?: string;
  detail: Record<string, unknown>; sensitive?: boolean;
}
export interface AuditByRunResp {
  run_id: string; run_exists: boolean; run: RunRef | null;
  items: AuditByRunItem[]; counts: { audit: number; events: number; total: number };
  generated_at: string; note: string;
}

export interface EffectiveConfigResp {
  run_id: string; run: RunRef; in_flight: boolean;
  effective: { provider: string | null; model: string | null;
    config_version: string | null; context_window: unknown;
    reasoning_effort: unknown; tool_protocol: unknown;
    model_recorded: boolean;
    skills: Record<string, { version: string; source: string }>;
    suite: { suite_id: string | null; version: unknown };
    agent_versions: Record<string, unknown>; roles: string[];
    plan_version: number };
  current: Record<string, unknown>;
  diff: { field: string; run_value: unknown; current_value: unknown; note: string }[];
  unrecorded: string[]; budget: Record<string, unknown>;
  fixed_note: string; generated_at: string;
}

export const RUN_STATUS_LABELS: Record<string, string> = {
  queued: '排队中', planning: '规划中', running: '执行中',
  waiting_input: '等待补充', waiting_approval: '等待审批',
  pausing: '暂停中', paused: '已暂停', cancelling: '取消中',
  cancelled: '已取消', completed: '已完成', failed: '失败',
  interrupted: '已中断',
};

/** 运营端运行现场深链（只读引用；管理端不执行任务）。 */
export function opsRunUrl(runId: string): string {
  const dir = window.location.pathname.replace(/[^/]*$/, '');
  return `${dir}index.html#/agent/runs/${encodeURIComponent(runId)}`;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init, credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let msg = '请求失败，请稍后重试';
    try {
      const data = await resp.json();
      msg = data?.error?.message ?? msg;
    } catch { /* 保持友好文案 */ }
    throw new ApiError(msg, resp.status);
  }
  return (await resp.json()) as T;
}

export const agentAdminApi = {
  modelUsage: (modelId?: string) => call<ModelUsageResp>(
    `/api/admin/agent-config/model-usage${modelId ? `?model_id=${encodeURIComponent(modelId)}` : ''}`),
  skillUsage: (skillName?: string) => call<SkillUsageResp>(
    `/api/admin/agent-config/skill-usage${skillName ? `?skill_name=${encodeURIComponent(skillName)}` : ''}`),
  agentUsage: () => call<AgentUsageResp>('/api/admin/agent-config/agent-usage'),
  effectiveConfig: (runId: string) => call<EffectiveConfigResp>(
    `/api/admin/agent-runs/${encodeURIComponent(runId)}/effective-config`),
  impact: (change: { kind: string; target: string; summary?: string }) =>
    call<ImpactResp>('/api/admin/agent-config/impact', {
      method: 'POST', body: JSON.stringify(change) }),
  toolGovernance: () => call<{ items: ToolGovernanceItem[]; total: number;
    unannotated: number; note: string }>('/api/admin/tools/governance'),
  connectorRunRefs: (connectorId?: string) => call<ConnectorRefsResp>(
    `/api/admin/connectors/run-refs${connectorId ? `?connector_id=${encodeURIComponent(connectorId)}` : ''}`),
  gateMetrics: () => call<GateMetrics>('/api/admin/eval/agent-gate-metrics'),
  auditByRun: (runId: string) => call<AuditByRunResp>(
    `/api/admin/audit/by-run/${encodeURIComponent(runId)}`),
};

/**
 * 配置变更保存前影响预检：调用 impact 端点，弹窗明示「只影响新运行」。
 * 返回 true 表示用户确认继续保存；预检接口失败时仍明示平台规则后确认。
 */
export async function confirmConfigImpact(
  change: { kind: string; target: string; summary?: string },
): Promise<boolean> {
  let body: string;
  try {
    const r = await agentAdminApi.impact(change);
    body = `${r.explanation}\n${r.next_run_effect}`;
  } catch {
    body = '影响预检暂不可用。按平台规则，配置变更只影响新运行或显式重规划，'
      + '在途运行固定其启动时的配置快照，不会被静默改变。';
  }
  return window.confirm(`${body}\n\n确认保存该配置变更？`);
}
