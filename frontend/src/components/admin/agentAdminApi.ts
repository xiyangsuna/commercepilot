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
  chain_metrics?: ChainMetrics;
  smoothness?: {
    available: boolean; note?: string;
    watchdog_triggered: number; watchdog_recovered: number;
    stall_failed_runs: number; stall_failed_sample: string[];
    auto_filled: number; input_required: number;
    clarification_timeouts: number;
    evidence_gap_diagnosed: number; evidence_repair_attempted: number;
    evidence_repaired: number; evidence_action_required: number;
    evidence_repair_success_rate: number | null;
    approval_required: number; step_blocked: number; basis: string };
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
  // ---- v19 运行治理（管理端同步更新线）----
  govThreads: (params: { page?: number; pageSize?: number; status?: string; q?: string } = {}) => {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 20));
    if (params.status) qs.set('status', params.status);
    if (params.q) qs.set('q', params.q);
    return call<ThreadGovernanceListResp>(`/api/admin/agent-governance/threads?${qs.toString()}`);
  },
  govThreadDetail: (threadId: string) => call<ThreadGovernanceDetail>(
    `/api/admin/agent-governance/threads/${encodeURIComponent(threadId)}`),
  govGrants: (params: { page?: number; pageSize?: number; status?: string; toolName?: string } = {}) => {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 20));
    if (params.status) qs.set('status', params.status);
    if (params.toolName) qs.set('tool_name', params.toolName);
    return call<GrantsGovernanceResp>(`/api/admin/agent-governance/grants?${qs.toString()}`);
  },
  govGrantsUsage: (limit = 100) => call<GrantUsageResp>(
    `/api/admin/agent-governance/grants/usage?limit=${limit}`),
  govGrantRevoke: (threadId: string, toolName: string) => call<Record<string, unknown>>(
    `/api/admin/agent-governance/grants/${encodeURIComponent(threadId)}/${encodeURIComponent(toolName)}`,
    { method: 'DELETE' }),
  govTwoTier: () => call<TwoTierGovernance>('/api/admin/agent-governance/two-tier-model'),
  govTwoTierPut: (value: { planner_model: string; decider_model: string }) =>
    call<GovSaveResp>('/api/admin/agent-governance/two-tier-model', {
      method: 'PUT', body: JSON.stringify(value) }),
  govTwoTierTest: (role: 'planner' | 'decider') => call<TwoTierTestResp>(
    '/api/admin/agent-governance/two-tier-model/test', {
      method: 'POST', body: JSON.stringify({ role }) }),
  govCrawl4ai: () => call<Crawl4aiGovernance>('/api/admin/agent-governance/crawl4ai'),
  govCrawl4aiPut: (value: Crawl4aiValue) => call<GovSaveResp>(
    '/api/admin/agent-governance/crawl4ai', {
      method: 'PUT', body: JSON.stringify(value) }),
  govBrowser: () => call<BrowserGovernance>('/api/admin/agent-governance/browser-tools'),
  govBrowserPut: (value: BrowserValue) => call<GovSaveResp>(
    '/api/admin/agent-governance/browser-tools', {
      method: 'PUT', body: JSON.stringify(value) }),
  govFreefall: () => call<FreefallGovernance>('/api/admin/agent-governance/freefall'),
  govFreefallPut: (value: FreefallValue) => call<GovSaveResp>(
    '/api/admin/agent-governance/freefall', {
      method: 'PUT', body: JSON.stringify(value) }),
  govFreefallTest: () => call<FreefallTestResp>(
    '/api/admin/agent-governance/freefall/test', { method: 'POST' }),
  govMcpExposure: () => call<McpExposureGovernance>('/api/admin/agent-governance/mcp-exposure'),
  govMcpExposurePut: (value: { enabled: boolean; exposed_tools: string[]; acknowledge_approval_gate?: boolean }) =>
    call<GovSaveResp>('/api/admin/agent-governance/mcp-exposure', {
      method: 'PUT', body: JSON.stringify(value) }),
  // ---- v22 执行韧性（路线引擎治理；接口由协调者集成后定版）----
  resilienceMetrics: () => call<ResilienceMetrics>(
    '/api/admin/agent-resilience/metrics'),
  resiliencePolicy: () => call<ResiliencePolicyResp>(
    '/api/admin/agent-resilience/route-policy'),
  resiliencePolicyPut: (value: RoutePolicyValue) => call<GovSaveResp>(
    '/api/admin/agent-resilience/route-policy', {
      method: 'PUT', body: JSON.stringify(value) }),
  resilienceSwitches: (params: { page?: number; pageSize?: number; runId?: string; q?: string } = {}) => {
    const qs = new URLSearchParams();
    qs.set('page', String(params.page ?? 1));
    qs.set('page_size', String(params.pageSize ?? 20));
    if (params.runId) qs.set('run_id', params.runId);
    if (params.q) qs.set('q', params.q);
    return call<RouteSwitchListResp>(`/api/admin/agent-resilience/route-switches?${qs.toString()}`);
  },
  resilienceSwitchDetail: (switchId: string) => call<RouteSwitchDetailResp>(
    `/api/admin/agent-resilience/route-switches/${encodeURIComponent(switchId)}`),
  // ---- 工具健康（活体冒烟面板，docs/tool-health-plan.md §6）----
  toolHealth: (window = 50) => call<ToolHealthResp>(
    `/api/admin/tool-health?window=${window}`),
  toolHealthSmokeRun: (tools?: string[]) => call<ToolSmokeReport>(
    '/api/admin/tool-health/smoke/run', {
      method: 'POST', body: JSON.stringify(tools?.length ? { tools } : {}) }),
};

// ---- 工具健康类型（GET /api/admin/tool-health，字段见 tool_health.health_summary）----
export interface ToolHealthItem {
  name: string; description: string; category: string; side_effect: string;
  risk_level?: string; approval_required: boolean; capability: string;
  source_kind?: string; fallback_tools: string[]; result_provenance?: string;
  smoke_mode?: string; smoke_write?: boolean; smoke_network?: boolean;
  has_smoke_case?: boolean;
  /** healthy / needs_config / failing / degraded / unknown */
  health: string; last_status: string | null; last_checked_at: string | null;
  success_rate: number | null; samples: number; consecutive_failures: number;
  avg_latency_ms: number | null; last_error: string;
}
export interface ToolHealthResp {
  available: boolean; generated_at: string; window?: number;
  total_tools?: number; health_counts?: Record<string, number>;
  tools: ToolHealthItem[]; reason?: string;
}
export interface ToolSmokeResultItem {
  tool: string; status: string; ok: boolean; latency_ms: number;
  error_kind?: string; error_summary?: string; detail?: string; checked_at?: string;
}
export interface ToolSmokeReport {
  run_id: string; source: string; started_at: string; finished_at: string;
  total: number; healthy: number; healthy_rate: number | null;
  summary: Record<string, number>; results: ToolSmokeResultItem[];
  failures: ToolSmokeResultItem[];
}

// ---- v19 运行治理类型 ----
export interface GovConfigMeta<T> {
  value: T; version: number; updated_by: string | null;
  updated_at: string | null; source: string;
}
export interface GovSaveResp {
  key: string; version: number; updated_by: string; updated_at: string;
  applies_to: string; note: string; value?: Record<string, unknown>;
  diff?: { added: string[]; removed: string[] };
  [k: string]: unknown;
}
export interface ThreadGovernanceItem {
  thread_id: string; task_id: string; owner_id: string | null;
  title: string; status: string; last_run_id: string | null;
  run_count: number; turn_count: number;
  terminal_distribution: { completed: number; cancelled: number; failed: number };
  in_flight_runs: number; steer_count: number; active_grants: number;
  created_at: string | null; updated_at: string | null;
}
export interface ThreadGovernanceListResp {
  available: boolean; items: ThreadGovernanceItem[]; total: number;
  page: number; page_size: number;
  terminal_distribution: Record<string, number>;
  note: string; generated_at: string;
}
export interface ThreadGovernanceDetail {
  thread: { thread_id: string; task_id: string; owner_id: string | null;
    title: string; status: string; last_run_id: string | null;
    created_at: string | null; updated_at: string | null };
  turns: { run_id: string; turn_index: number; run_status: string;
    result_quality: string | null; stop_reason: string;
    cancel_requested: boolean; parent_run_id: string | null;
    plan_version: number | null; credits_used: number;
    created_at: string | null; updated_at: string | null }[];
  steers: { steer_id: string; run_id: string; message: string;
    status: string; boundary: string; applied_step_id: string;
    latency_ms: number | null; received_at: string | null;
    applied_at: string | null }[];
  cancels: { run_id: string; turn_index: number; cancel_reason: string;
    cancel_requested: boolean; updated_at: string | null }[];
  grants: { grant_id: string; tool_name: string; owner_id: string | null;
    status: string; created_at: string | null; revoked_at: string | null;
    expires_at: string | null; last_used_at: string | null;
    use_count: number }[];
  terminal_distribution: { completed: number; cancelled: number; failed: number };
  in_flight_runs: number; note: string; generated_at: string;
}
export interface GrantsGovernanceResp {
  available: boolean; total: number; page: number; page_size: number;
  items: { grant_id: string; thread_id: string; thread_title: string;
    tool_name: string; owner_id: string | null; status: string;
    created_at: string | null; revoked_at: string | null;
    expires_at: string | null; last_used_at: string | null;
    use_count: number }[];
  note: string; generated_at: string;
}
export interface GrantUsageResp {
  available: boolean; counts: Record<string, number>;
  items: { event_type: string; run_id: string; seq: number;
    occurred_at: string | null; grant_id: string | null;
    tool_name: string | null; thread_id: string | null;
    actor: string; step_id: string }[];
  note: string; generated_at: string;
}
export interface TwoTierGovernance {
  config: GovConfigMeta<{ planner_model?: string; decider_model?: string }>;
  effective: { planner_model: string; planner_source: string;
    decider_model: string; decider_source: string; two_tier: boolean;
    mode: string; note: string };
  provider: { provider: string | null; model: string | null; enabled: boolean };
  run_usage: { planner_model: string; decider_model: string;
    run_count: number; in_flight_count: number; last_run_at: string | null;
    runs: RunRef[]; runs_truncated: boolean }[];
  total_runs: number; recorded_runs: number;
  applies_to: string; note: string; basis: string; generated_at: string;
}
export interface TwoTierTestResp {
  role: string; model: string; ok: boolean; status: string;
  detail: string; latency_ms: number | null; generated_at: string;
}
export interface Crawl4aiValue {
  enabled: boolean; allowlist: string[]; search_templates: string[];
  min_interval_s: number;
}
export interface Crawl4aiGovernance {
  config: GovConfigMeta<Crawl4aiValue>;
  status: { configured: boolean; enabled: boolean; package_available: boolean;
    allowlist: string[]; search_templates: string[]; search_configured: boolean;
    user_agent: string; min_interval_s: number; cache_ttl_s: number;
    missing: string[]; note: string };
  registry: { id: string; name: string; status: string; detail: string;
    last_checked: string | null; last_count: number | null } | null;
  truth_tier: { tier: string; label: string; confidence_note: string };
  evidence_stats: { available: boolean; evidence_rows: number;
    runs_with_evidence: number };
  applies_to: string; note: string; generated_at: string;
}
export interface BrowserValue {
  enabled: boolean; allowlist: string[]; dry_run_default: boolean;
}
export interface BrowserGovernance {
  config: GovConfigMeta<BrowserValue>;
  status: { configured: boolean; driver_available: boolean;
    allowlist: string[]; session_state_configured: boolean;
    missing: string[]; note: string };
  effective_allowlist: string[]; dry_run_default: boolean;
  tools: { name: string; description: string; side_effect: string | null;
    side_effect_label: string; risk_label: string;
    approval_required: boolean; enabled: boolean; run_ref_count: number }[];
  tool_grading_note: string; applies_to: string; note: string;
  generated_at: string;
}
export interface FreefallValue {
  enabled: boolean; transport: 'stdio' | 'http'; command: string;
  endpoint: string; default_mode: string; allowed_modes: string[];
  allow_drive: boolean; app_allowlist: string[]; domain_allowlist: string[];
  planner_model: string; decider_model: string; risk_floor: string;
  timeout_s: number;
}
export interface FreefallGovernance {
  config: GovConfigMeta<FreefallValue>;
  status: { status: string; configured: boolean; missing: string[];
    detail_zh: string; remote_tools: string[]; missing_remote_tools: string[];
    token_set: boolean; install_guide: string; transport: string };
  modes: string[];
  tools: { name: string; description: string; side_effect: string | null;
    side_effect_label: string; risk_label: string;
    approval_required: boolean; enabled: boolean; run_ref_count: number }[];
  safety_note: string; token_note: string;
  applies_to: string; note: string; generated_at: string;
}
export interface FreefallTestResp {
  ok: boolean; status: string; detail: string; missing: string[];
  remote_tools: string[]; missing_remote_tools: string[];
  install_guide: string; generated_at: string;
}
export interface McpExposureGovernance {
  config: GovConfigMeta<{ enabled: boolean; exposed_tools: string[] }>;
  catalog: Record<string, { name: string; description: string;
    side_effect_label: string; risk_label: string;
    approval_required: boolean; enabled: boolean; exposed: boolean }[]>;
  exposed_commit_tools: string[]; approval_gate_note: string;
  applies_to: string; note: string; generated_at: string;
}
export interface ChainMetricItem {
  key: string; label: string; available: boolean;
  measured: unknown; threshold: unknown; unit: string;
  passed: boolean | null; source: string; note: string;
  measured_at: string | null; environment: string;
}
export interface ChainMetrics {
  available: boolean; items: ChainMetricItem[];
  evidence_sources: { file: string; generated_at: string | null;
    source: string | null }[];
  basis: string; generated_at: string;
}

// ---- v22 执行韧性类型（契约预留：协调者集成线1-3 后定版）----
// 口径见 docs/agent-resilience.md：所有比率必须带分母计数，样本不足时
// 后端返回 null，前端诚实显示「暂无样本」，不编造百分比。
export interface ResilienceMetrics {
  available: boolean;
  generated_at: string;
  /** 绕路成功率 = 绕路后达成目标的次数 / 绕路尝试次数。 */
  detour_success_rate: number | null;
  detour_attempts: number;
  detour_succeeded: number;
  detour_failed: number;
  runs_with_detour: number;
  /** 工具命中率 = 首选工具即产出可用结果的调用数 / 工具调用总数。 */
  tool_hit_rate: number | null;
  tool_calls: number;
  tool_first_hit: number;
  /** 参数一次成功率 = 参数首次即通过校验并执行的调用数 / 工具调用总数。 */
  param_first_try_rate: number | null;
  param_first_try_ok: number;
  /** 平均路线数 = 每运行实际走过的路线条数均值（首选路线计 1）。 */
  avg_routes_per_run: number | null;
  runs_measured: number;
  total_routes: number;
  route_switches: number;
  /** 障碍任务集（单路阻断）验收结果，后端未跑时为 null。 */
  obstacle: {
    available: boolean; total: number; passed: number;
    pass_rate: number | null; note: string;
  } | null;
  /** 绕路缺口分布（gap_kind → 次数，9 类缺口见 agent_evidence_repair）。 */
  gap_distribution: Record<string, number>;
  /** 路线类型分布（route_kind → 次数）。 */
  kind_distribution: Record<string, number>;
  basis: string;
  note: string;
}

export interface RoutePolicyValue {
  enabled: boolean;
  /** 路线总尝试预算（RouteExecutor.max_total_attempts，契约默认 8）。 */
  max_total_attempts: number;
  /** 路线引擎总时限（秒，deadline_s，契约默认 180）。 */
  deadline_s: number;
  /** 单路线默认时间预算（秒，契约默认 30）。 */
  default_route_time_budget_s: number;
  /** 路线最低分阈值（MIN_ROUTE_SCORE，低于此分的路线不进入尝试队列）。 */
  min_route_score: number;
  /** 规划候选路线上限（plan_routes max_routes，契约默认 14）。 */
  max_planned_routes: number;
  /** 数据源优先级（靠前优先），数据源 id 列表。 */
  source_priority: string[];
  /** 工具路由权重：工具名/类别前缀 → 权重（越大越优先，0=停用该路线）。 */
  tool_weights: Record<string, number>;
  /** 路线耗尽时策略：conclude_insufficient 按证据不足收尾 / ask_user 请求用户。 */
  exhausted_policy: 'conclude_insufficient' | 'ask_user';
}

export interface ResiliencePolicyResp {
  config: GovConfigMeta<RoutePolicyValue>;
  effective: RoutePolicyValue & { source: string; note: string };
  source_catalog: { id: string; name: string; status: string }[];
  tool_catalog: { name: string; category: string }[];
  applies_to: string;
  note: string;
  generated_at: string;
}

export interface RouteSwitchItem {
  switch_id: string;
  run_id: string;
  step_id: string | null;
  at: string | null;
  route_id: string;
  /** 路线类型（后端 ROUTE_KINDS）：source_switch/tool_switch/query_expand/strategy_switch/model_role_retry/evidence_repair。 */
  route_kind: string;
  kind_label: string;
  route_title: string;
  from_route: string;
  to_route: string;
  reason: string;
  gap_kinds: string[];
  human_summary: string;
  expected_gain: number | null;
  gain_label: string;
  score: number | null;
  /** route.attempted outcome：repaired/evidence_added/unavailable/not_found/evidence_rejected/failed；未尝试完为 pending。 */
  outcome: string;
  attempts: number;
  candidates: { route_id: string; title: string; kind_label: string; score: number | null; gain_label: string }[];
  evidence_ids: string[];
  cost_tool_calls: number | null;
  cost_credits: number | null;
}

export interface RouteSwitchListResp {
  available: boolean;
  items: RouteSwitchItem[];
  total: number;
  page: number;
  page_size: number;
  note: string;
  generated_at: string;
}

export interface RouteSwitchDetailResp {
  item: RouteSwitchItem;
  run: RunRef | null;
  note: string;
  generated_at: string;
}

/** 路线类型中文标签（与后端 ROUTE_KIND_LABELS 对齐）。 */
export const ROUTE_KIND_LABELS: Record<string, string> = {
  source_switch: '换数据源', tool_switch: '换工具',
  query_expand: '换查询策略', strategy_switch: '换执行策略',
  model_role_retry: '换模型角色重试', evidence_repair: '证据修复',
};

/** 缺口类型中文标签（与后端 9 类 GAP 对齐，agent_evidence_repair）。 */
export const ROUTE_GAP_LABELS: Record<string, string> = {
  source_not_connected: '数据源未连接/未配置',
  query_too_narrow: '查询词太窄',
  extraction_failed: '抽取失败/被限流',
  cache_stale: '缓存过期',
  candidate_no_data: '候选本身无数据',
  cost_missing: '成本参数未填',
  tool_failure: '工具调用失败',
  model_failure: '模型调用失败',
  unknown: '未分类缺口',
};

export const ROUTE_OUTCOME_LABELS: Record<string, string> = {
  repaired: '已补齐证据', evidence_added: '已补到证据',
  unavailable: '工具未配置', not_found: '未找到数据',
  evidence_rejected: '证据未过硬门', unsupported_action: '动作不受支持',
  failed: '未补到证据', exhausted: '路线耗尽', pending: '绕路中',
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
