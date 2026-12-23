export type Market = 'cross_border' | 'domestic' | 'both';
export type MarketFilter = 'cross_border' | 'domestic' | 'both';

// ---------------- v0.3: health / executor / finetune ----------------
export interface ExecutorDetail { executor: string; model?: string; provider?: string; stream_mode?: string; skill_versions?: Record<string, string> | string[]; }
export interface FinetuneInfo {
  adapter_version?: string; data_version?: string; base_model?: string;
  active?: string;
  versions?: { version?: string; data_version?: string; base_model?: string }[];
}
export interface Health {
  status: string; engine_mode: 'rules' | 'llm-assisted'; executor: string; version: string; demo_data: boolean;
  // v0.3（后端并行实现，全部可选，缺失时前端隐藏对应徽章）
  model?: string; provider?: string; stream_mode?: string;
  executor_detail?: ExecutorDetail; finetune?: FinetuneInfo;
  automation?: { enabled?: boolean; switches?: Record<string, boolean> };
  langfuse?: { configured?: boolean; enabled?: boolean; host?: string; project_id?: string | null; traces_url?: string; sdk?: string } | boolean;
  knowledge?: { seed_present?: boolean; playbook_count?: number };
}
export interface ExecutorInfo {
  executor: string; model: string | null; adapterVersion: string | null; dataVersion: string | null;
  skillVersions: { name: string; version: string }[];
  /** 当前生效流式档位（后端下发 stream_mode 后非空；缺失为 null 不冒充）。 */
  streamMode: string | null;
  provider: string | null;
}
export function executorInfoOf(h: Health | null): ExecutorInfo | null {
  if (!h) return null;
  const d = h.executor_detail;
  const executor = d?.executor || h.executor || '';
  if (!executor && !d?.model && !h.model && !h.finetune?.adapter_version) return null;
  const sv = d?.skill_versions;
  const skillVersions = Array.isArray(sv)
    ? sv.map((s) => { const [name, version] = String(s).split('@'); return { name: name || String(s), version: version || '' }; })
    : sv && typeof sv === 'object' ? Object.entries(sv).map(([name, version]) => ({ name, version: String(version) })) : [];
  const activeFinetune = h.finetune?.versions?.find((v) => v.version === h.finetune?.active) ?? h.finetune?.versions?.[0];
  return {
    executor: executor || '未知执行器',
    model: d?.model || h.model || activeFinetune?.base_model || h.finetune?.base_model || null,
    adapterVersion: h.finetune?.adapter_version || activeFinetune?.version || h.finetune?.active || null,
    dataVersion: h.finetune?.data_version || activeFinetune?.data_version || null,
    skillVersions,
    streamMode: d?.stream_mode || h.stream_mode || null,
    provider: d?.provider || h.provider || null,
  };
}
export interface Evidence { source: string; title: string; url: string; excerpt: string; ts: string; is_demo: boolean; }
export interface Hotspot { id: string; topic: string; market: string; category: string; heat: number; velocity: number; baseline_missing: boolean; corroboration_score: number; source_count: number; brands: string[]; evidence: Evidence[]; is_demo: boolean; }
export interface TrendPoint { date: string; cross_border: number; domestic: number; }
export interface Kpis { hotspot_count: number; brand_count: number; avg_velocity: number; pending_tickets: number; go_candidates: number; }
export interface Summary { kpis: Kpis; trend_series: TrendPoint[]; top_hotspots: Hotspot[]; engine_mode: string; is_demo: boolean; }
export interface Sentiment { positive: number; neutral: number; negative: number; }
export interface Brand { name: string; category: string; market: string; volume: number; sov: number; sentiment: Sentiment; hotspot_count: number; price_band: string; is_demo: boolean; }
export interface BrandDetail { name: string; category: string; market: string; volume: number; sov: number; sentiment: Sentiment; price_band: string; sentiment_trend: { date: string; positive: number; negative: number }[]; related_hotspots: { topic: string; cooccurrence: number }[]; competitors: { name: string; volume: number; sov: number; sentiment_positive: number; price_band: string }[]; is_demo: boolean; }
export interface Scores { demand: number; competition: number; margin: number; trend: number; risk: number; }
/** 候选五维分数：缺失信号为 null（前端显示「无信号」，不得当 0 分）。 */
export interface CandidateScores { demand: number | null; competition: number | null; margin: number | null; trend: number | null; risk: number | null; }
export type CandidateVerdict = 'go' | 'watch' | 'no_go' | 'insufficient_data';
export interface ProfitAssumptions { shipping_cny?: number | null; platform_fee_rate?: number | null; ad_rate?: number | null; return_rate?: number | null; return_loss_rate?: number | null; fixed_cost_cny?: number | null; }
export interface Profit { unit_profit: number | null; margin_rate: number | null; breakeven_units: number | null; assumptions?: ProfitAssumptions; assumptions_missing?: string[]; }
export interface PriceBandStats { count: number; min: number; p25: number; median: number; p75: number; max: number; low_band_share?: number; top3_concentration?: number | null; }
export interface Candidate {
  id: string; name: string; category: string; market: string; platforms: string[]; price_cny: number | null; cost_cny: number | null;
  scores: CandidateScores; total_score: number | null; profit: Profit; verdict: CandidateVerdict; verdict_reason: string;
  approval_status: string; is_demo: boolean;
  confidence?: number; missing_signals?: string[]; priced_count?: number; shop_count?: number;
  signal_detail?: Partial<Record<keyof Scores, string>>;
  // v0.2 provenance / explanation fields (optional; backend may omit)
  fallback_demo?: boolean; provenance?: Provenance | { source?: string; is_demo?: boolean; fetched_at?: string | null; sample_count?: number; priced_count?: number; price_basis?: string; cost_basis?: string; cost_detail?: string; price_note?: string }; source?: string; platform?: string; url?: string;
  fetched_at?: string; sample_count?: number; score_reasons?: Partial<Record<keyof Scores, string>>;
  price_band_stats?: PriceBandStats | null; voc_status?: string;
}

/** 商家成本配置（管理端，/api/merchant/costs）。未配置字段为 null，不给默认值。 */
export interface MerchantCostConfig {
  id: string; platform: string; category: string; product_key: string;
  purchase_cost_cny: number | null; shipping_cny: number | null; shipping_rate: number | null;
  platform_fee_rate: number | null; ad_rate: number | null; return_rate: number | null; return_loss_rate: number | null;
  supplier: string | null; source: string; note: string | null; created_at: string; updated_at: string;
}
export interface MerchantCostImportResult {
  imported: number; skipped: number; errors: { row: number; error: string }[]; configs: MerchantCostConfig[];
}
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
export interface ProductParamsInput {
  product_name: string; category: string; material: string; specs: Record<string, string>;
  scenarios: string[]; core_selling_points: string[]; forbidden_words: string[];
  target_platform: string; price_cny: number | null; brand: string;
}
export interface ListingSellingPoint { text: string; evidence_ids?: string[]; supported?: boolean; [key: string]: unknown; }
export interface ListingDetailSection { section: string; content: string; }
export interface GuardrailFlag { field: string; word: string; type: string; suggestion: string; }
export interface ListingMaterial {
  material_id: string; status: 'needs_llm' | 'draft' | 'needs_review' | string;
  generation_mode: string; keyword: string; target_platform: string;
  product_params: ProductParamsInput;
  title_cn: string; title_en: string;
  selling_points: ListingSellingPoint[]; detail_sections: ListingDetailSection[];
  pricing_script: string[]; search_keywords: string[];
  evidence_ids: string[]; guardrail_flags: GuardrailFlag[];
  claims_downgraded?: unknown; note?: string; llm_status?: LlmStatus;
  usage?: Record<string, unknown>; created_at: string; updated_at: string; edited?: boolean;
}
export interface ProfitInput { price_cny: number; cost_cny: number; shipping_cny: number; platform_fee_rate: number; ad_rate: number; return_rate: number; return_loss_rate: number; fixed_cost_cny: number; }
export interface ProfitResult { unit_profit: number; margin_rate: number; breakeven_units: number | null; loss_warning: boolean; breakdown: Record<string, number>; }
export interface Ticket { id: string; customer?: string; text: string; category: string; priority: string; status: string; policy_ids: string[]; draft: string; created_at: string; first_response_minutes: number | null; approved_by: string | null; approved_at: string | null; is_demo: boolean; }
export interface Sla { avg_first_response_minutes: number; timeout_count: number; total: number; }
export interface TriageResult { ticket_id: string; category: string; priority: string; matched_rules: string[]; policy_ids: string[]; draft: string; status: string; handoff_path: string[]; guardrail_tripped: boolean; }
export type SourceHealth = 'connected' | 'needs_key' | 'failed' | 'not_configured';
export interface SourceItem {
  id: string; name: string; platform: string; tier: string; method: string; status: string;
  last_checked: string | null; detail: string;
  // v0.2 health fields (optional; normalized from legacy status when absent)
  health_status?: SourceHealth; last_success_at?: string | null; last_count?: number | null;
  ttl_minutes?: number | null; is_demo?: boolean;
  // 健康矩阵字段（/api/sources 真探活：最近延迟/最近错误/数据时间）
  last_latency_ms?: number | null; last_error?: string | null;
  last_ok_at?: string | null; data_time?: string | null;
  probe_checked_at?: string | null; probe_ok?: boolean | null;
  truth_tier_label?: string;
}
export interface RunStep { agent: string; action: string; duration_ms: number; evidence: string; conclusion: string; guardrail_tripped?: boolean; handoff_path?: string[]; }
export interface TeamRun { run_id: string; goal: string; status: 'completed' | 'awaiting_approval'; engine_mode: string; executor: string; steps: RunStep[]; conclusions: string; approvals: { type: string; status: string; ref_id: string }[]; trace_id: string; thread_id: string; created_at: string; }
export interface RunListItem { run_id: string; goal: string; status: string; created_at: string; engine_mode: string; }
export const AGENTS = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Support', 'Reporter'] as const;
export const AGENT_LABELS: Record<string, string> = { Supervisor: '总控', Scout: '侦察', Trend: '趋势', Brand: '品牌', Selector: '选品', Support: '客服', Reporter: '报告', Critic: '质疑', Listing: 'Listing', Launch: '开店' };

// ---------------- v0.2: provenance ----------------
export type Provenance = 'real' | 'demo' | 'fallback';
export function provenanceOf(item: { is_demo?: boolean; fallback_demo?: boolean; provenance?: string }): Provenance {
  if (item.provenance === 'real' || item.provenance === 'demo' || item.provenance === 'fallback') return item.provenance;
  if (item.fallback_demo) return 'fallback';
  return item.is_demo ? 'demo' : 'real';
}

// ---------------- v0.2: deep analysis ----------------
export interface PlanSubQuestion { question: string; evidence_kinds: string[]; sources: string[]; standard: string; }
export interface AnalysisPlan { sub_questions: PlanSubQuestion[]; stop_conditions: string[]; evidence_standard?: string; }
export interface AnalysisEvidence {
  id: string; kind: string; title: string; value?: string; source: string; platform: string;
  url: string; fetched_at: string; is_demo: boolean; fallback_demo?: boolean; provenance: Provenance;
}
export interface AnalysisClaim { text: string; evidence_ids: string[]; confidence_note?: string; speculative?: boolean; expert?: string; }
export interface ExpertConclusion { expert: string; summary: string; claims: AnalysisClaim[]; }
export interface CriticIssue { target_claim: string; issue_type: string; severity: string; detail: string; suggested_evidence?: string; resolved?: boolean; }
export interface ConfidenceComponent { key: string; label: string; value: number; weight?: number; note?: string; }
export interface Confidence { score: number; level: string; components: ConfidenceComponent[]; }
export interface SensitivityPoint { price: number; unit_profit: number; margin_rate?: number; }
export interface SensitivitySeries { variable: string; label: string; points: { x: number; unit_profit: number }[]; breakeven_x?: number | null; }
export interface Sensitivity { breakeven_price: number | null; series: SensitivityPoint[]; extra_series?: SensitivitySeries[]; }
export type TraceEventType = 'plan' | 'tool_call' | 'tool_audit' | 'judgment' | 'critic_challenge' | 'response' | 'decision' | 'replan';
export interface TraceEvent {
  id: string; type: TraceEventType | string; agent: string; title: string; detail?: string; ts?: string; round?: number; duration_ms?: number;
  // v0.3: SSE 序号 + Skill 徽章 + 工具审计
  seq?: number; skill_name?: string; skill_version?: string; tool?: string;
  audit_decision?: string; degraded?: boolean; retries?: number;
}
// v0.3: 运行指标五项（幻觉率为无引用断言占比的近似）
export interface RunMetrics {
  success: boolean; hallucination_rate: number | null; latency_ms: number | null;
  latency_p50_ms?: number | null; latency_p95_ms?: number | null;
  cost_usd: number | null; schema_fail_rate: number | null;
}
// v0.3: 案例记忆先例引用
export interface Precedent { id: string; question: string; conclusion: string; }
export interface AnalysisResult {
  id: string; question: string; status: string; rounds: number; plan: AnalysisPlan;
  conclusion: string; claims: AnalysisClaim[]; experts: ExpertConclusion[];
  evidence: AnalysisEvidence[]; counter_evidence: AnalysisEvidence[];
  critic: CriticIssue[]; confidence: Confidence; sensitivity: Sensitivity | null;
  next_actions: string[]; is_demo: boolean; created_at?: string;
  metrics?: RunMetrics | null; precedents: Precedent[]; executor?: string; model?: string;
}

// ---------------- v0.3: 评估 ----------------
export type EvalSuiteKey = 'hotspot' | 'selection' | 'support' | 'analysis';
export const EVAL_SUITES: { key: EvalSuiteKey; label: string; desc: string }[] = [
  { key: 'hotspot', label: '热点排序', desc: '黄金热点集排序命中与 Spearman 相关' },
  { key: 'selection', label: '选品判定', desc: 'Go/Watch/No-Go 判定命中率' },
  { key: 'support', label: '客服分流', desc: '分类与政策合规（违规率）' },
  { key: 'analysis', label: '深度分析', desc: '引用覆盖率与置信度校准' },
];
export interface EvalSuite {
  n: number; hit_rate: number | null; spearman?: number | null; violation_rate?: number | null;
  citation_coverage?: number | null; calibration_error?: number | null;
}
export interface JudgeResult { name: string; agreement: number | null; kappa: number | null; n: number; available: boolean; note?: string; }
export interface AttributionItem { category: string; count: number; }
export interface EvalReport {
  generated_at: string; suites: Record<EvalSuiteKey, EvalSuite>; judges: JudgeResult[];
  attribution: AttributionItem[]; adversarial: { n: number; pass_rate: number | null };
  retrieval: { recall_at_5: number | null; citation_precision: number | null };
  baseline_pass: boolean; is_demo?: boolean;
}
export interface EvalTrendPoint { ts: string; suite: string; metric: string; value: number; }

// ---------------- v0.3: 自动化 ----------------
export interface AutomationLog { task: string; status: string; started_at: string; finished_at: string | null; detail: string; }
export interface EvolutionProposal { id: string; title: string; rationale: string; eval_result: string; status: string; }
export const AUTOMATION_SWITCHES: { key: string; label: string; env: string; desc: string }[] = [
  { key: 'hotspot_scan', label: '定时热点扫描与日报', env: 'AUTOMATION_HOTSPOT_SCAN', desc: '按周期（每日/每 6 小时）自动跑热点分析生成日报' },
  { key: 'eval_run', label: '定时全量评估', env: 'AUTOMATION_EVAL', desc: '定时跑四类黄金集评估，指标历史落库供趋势查看' },
  { key: 'source_patrol', label: '数据源健康巡检', env: 'AUTOMATION_SOURCE_PATROL', desc: '自动巡检各数据源健康，降级时明示' },
  { key: 'failure_mining', label: '失败案例挖掘', env: 'AUTOMATION_FAILURE_MINING', desc: '失败案例自动入评估集/微调集并生成进化提案' },
];

// ---------------- v0.2: pipeline ----------------
export type StageStatus = 'pending' | 'running' | 'done' | 'awaiting_approval' | 'rejected' | 'blocked';
export interface StageArtifact { title: string; summary?: string; markdown?: string; }
export interface PipelineStage { key: string; label: string; status: StageStatus | string; artifact?: StageArtifact | null; gate_key?: string | null; }
export interface PipelineGate { key: string; label: string; status: string; reason?: string; }
export interface PipelineRun {
  id: string; category: string; market: string; budget_cny: number; status: string;
  current_stage: string; stages: PipelineStage[]; gates: PipelineGate[]; is_demo: boolean; created_at?: string;
}
export const PIPELINE_STAGES: { key: string; label: string; gate_key?: string; gate_label?: string }[] = [
  { key: 'selection', label: '选品分析', gate_key: 'selection_go', gate_label: '选品 Go 审批' },
  { key: 'sourcing', label: '货源确认' },
  { key: 'profit', label: '利润复核' },
  { key: 'listing', label: 'Listing 策略', gate_key: 'listing_final', gate_label: 'Listing 定稿审批' },
  { key: 'launch', label: '开店可行性', gate_key: 'launch_plan', gate_label: '开店计划审批' },
  { key: 'calendar', label: '30 天日历' },
];

// ---------------- v0.2: knowledge base ----------------
export type PlaybookOrigin = 'fetched' | 'curated' | 'imported';
export interface Playbook {
  id: string; scene: string; title: string; steps: string[]; source_url: string;
  source_type?: string; market: string; evidence?: string; origin: PlaybookOrigin | string; is_demo?: boolean;
}
export const PLAYBOOK_SCENES = ['选品', '定价', 'Listing', '客服', '广告', '合规', '物流', '复购'] as const;

// ---------------- contract adapters (backend shape tolerance) ----------------
type Raw = Record<string, unknown>;
const asArr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const asStr = (v: unknown, d = ''): string => (typeof v === 'string' ? v : v == null ? d : String(v));
const asNum = (v: unknown, d = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : d);
const asBool = (v: unknown): boolean => v === true;
const asNumOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const firstNum = (...vs: unknown[]): number | null => { for (const v of vs) { const n = asNumOrNull(v); if (n != null) return n; } return null; };

export interface ConnectorItem {
  id: string; platform: string; status: string; configured: boolean;
  missing_env: string[]; supports_approval_card: boolean; supports_callback: boolean;
  last_ok: boolean | null;
}
export interface DomesticMcpItem {
  id: string; name: string; status: string; env: string | null;
  tools: string[]; apply: string; verified: string;
}
export interface ConnectorStatus {
  connectors: ConnectorItem[]; configured_count: number; total: number;
  url_approval_enabled: boolean; domestic_mcp: DomesticMcpItem[]; pending_approvals: number;
}

export function normalizeConnectorStatus(rawIn: unknown): ConnectorStatus {
  const raw = (rawIn ?? {}) as Raw;
  const connectors: ConnectorItem[] = asArr<Raw>(raw.connectors).map((c) => {
    const lr = c.last_result as Raw | null;
    return {
      id: asStr(c.id), platform: asStr(c.platform, asStr(c.id)), status: asStr(c.status, 'needs_config'),
      configured: asBool(c.configured), missing_env: asArr<string>(c.missing_env),
      supports_approval_card: asBool(c.supports_approval_card), supports_callback: asBool(c.supports_callback),
      last_ok: lr && typeof lr === 'object' ? asBool(lr.ok) : null,
    };
  });
  const domestic_mcp: DomesticMcpItem[] = asArr<Raw>(raw.domestic_mcp).map((m) => ({
    id: asStr(m.id), name: asStr(m.name, asStr(m.id)), status: asStr(m.status, 'needs_key'),
    env: typeof m.env === 'string' ? m.env : null, tools: asArr<string>(m.tools),
    apply: asStr(m.apply), verified: asStr(m.verified),
  }));
  const pendingRaw = raw.pending_approvals;
  return {
    connectors,
    configured_count: asNum(raw.configured_count, connectors.filter((c) => c.configured).length),
    total: asNum(raw.total, connectors.length),
    url_approval_enabled: asBool(raw.url_approval_enabled),
    domestic_mcp,
    pending_approvals: Array.isArray(pendingRaw) ? pendingRaw.length : asNum(pendingRaw),
  };
}

export function normalizeTeamRun(rawIn: unknown): TeamRun {
  const raw = (rawIn ?? {}) as Raw;
  const conclRaw = raw.conclusions;
  let conclusions = '';
  if (typeof conclRaw === 'string') conclusions = conclRaw;
  else if (conclRaw && typeof conclRaw === 'object') {
    const c = conclRaw as Raw;
    const summary = asStr(c.summary);
    if (summary) conclusions = summary;
    else {
      const parts: string[] = [];
      const hs = asArr(c.hotspots).length; if (hs) parts.push(`热点 ${hs} 条`);
      const bs = asArr(c.brands).length; if (bs) parts.push(`品牌 ${bs} 个`);
      const ss = asArr(c.selection).length; if (ss) parts.push(`选品候选 ${ss} 个`);
      conclusions = parts.length ? `本轮团队结论：${parts.join(' · ')}（详见各专家步骤）` : '本轮团队运行已完成，结论见各专家步骤。';
    }
  }
  const steps: RunStep[] = asArr<Raw>(raw.steps).map((s) => ({
    agent: asStr(s.agent), action: asStr(s.action), duration_ms: asNum(s.duration_ms),
    evidence: asStr(s.evidence), conclusion: asStr(s.conclusion),
    guardrail_tripped: asBool(s.guardrail_tripped), handoff_path: asArr<string>(s.handoff_path),
  }));
  const approvals = asArr<Raw>(raw.approvals).map((a) => ({ type: asStr(a.type), status: asStr(a.status), ref_id: asStr(a.ref_id) }));
  return {
    run_id: asStr(raw.run_id), goal: asStr(raw.goal),
    status: raw.status === 'awaiting_approval' ? 'awaiting_approval' : 'completed',
    engine_mode: asStr(raw.engine_mode), executor: asStr(raw.executor),
    steps, conclusions, approvals,
    trace_id: asStr(raw.trace_id), thread_id: asStr(raw.thread_id), created_at: asStr(raw.created_at),
  };
}

export function normalizeEvidence(raw: Raw, idx: number): AnalysisEvidence {
  const isDemo = asBool(raw.is_demo);
  const fb = asBool(raw.fallback_demo);
  return {
    id: asStr(raw.id, `ev-${idx + 1}`), kind: asStr(raw.kind, 'product'), title: asStr(raw.title, asStr(raw.name, '证据条目')),
    value: raw.value == null ? undefined : asStr(raw.value), source: asStr(raw.source, '未知来源'),
    platform: asStr(raw.platform, asStr(raw.source, '')), url: asStr(raw.url, ''),
    fetched_at: asStr(raw.fetched_at, asStr(raw.ts, '')), is_demo: isDemo, fallback_demo: fb,
    provenance: provenanceOf({ is_demo: isDemo, fallback_demo: fb, provenance: asStr(raw.provenance) || undefined }),
  };
}

const fmtStandard = (v: unknown): string => {
  if (typeof v === 'string') return v;
  if (v && typeof v === 'object') {
    const o = v as Raw; const parts: string[] = [];
    const mp = asNum(o.min_real_products, -1); if (mp > 0) parts.push(`真实商品样本 ≥${mp}`);
    const ms = asNum(o.min_sources, -1); if (ms > 0) parts.push(`独立来源 ≥${ms}`);
    for (const [k, val] of Object.entries(o)) {
      if (k === 'min_real_products' || k === 'min_sources') continue;
      parts.push(`${k}：${asStr(val)}`);
    }
    return parts.join(' · ');
  }
  return '';
};

export function normalizeAnalysis(rawIn: unknown, fallbackQuestion = ''): AnalysisResult {
  const raw = (rawIn ?? {}) as Raw;
  const planRaw = (raw.plan ?? {}) as Raw;
  const subs = asArr<Raw>(planRaw.sub_questions ?? planRaw.subQuestions ?? planRaw.questions);
  const plan: AnalysisPlan = {
    sub_questions: subs.map((s) => ({
      question: asStr(s.question ?? s.text), evidence_kinds: asArr<string>(s.evidence_kinds ?? s.evidence_types ?? s.kinds),
      sources: Array.isArray(s.sources) ? asArr<string>(s.sources) : asStr(s.sources) ? [asStr(s.sources)] : [],
      standard: fmtStandard(s.standard ?? s.evidence_standard),
    })),
    stop_conditions: asArr<string>(planRaw.stop_conditions ?? planRaw.stopConditions),
    evidence_standard: fmtStandard(planRaw.evidence_standard) || undefined,
  };
  const claims: AnalysisClaim[] = asArr<Raw>(raw.claims).map((c) => {
    const ids = asArr<string>(c.evidence_ids ?? c.evidenceIds ?? c.evidence);
    return { text: asStr(c.text ?? c.claim), evidence_ids: ids, confidence_note: asStr(c.confidence_note ?? c.note) || undefined, speculative: asBool(c.speculative) || ids.length === 0, expert: asStr(c.expert) || undefined };
  });
  const experts: ExpertConclusion[] = asArr<Raw>(raw.experts ?? raw.expert_conclusions).map((e) => ({
    expert: asStr(e.expert ?? e.agent, '专家'), summary: asStr(e.summary ?? e.conclusion),
    claims: asArr<Raw>(e.claims).map((c) => { const ids = asArr<string>(c.evidence_ids ?? c.evidence); return { text: asStr(c.text ?? c.claim), evidence_ids: ids, confidence_note: asStr(c.confidence_note) || undefined, speculative: asBool(c.speculative) || ids.length === 0, expert: asStr(e.expert ?? e.agent) }; }),
  }));
  const evidence = asArr<Raw>(raw.evidence).map(normalizeEvidence);
  const counter = asArr<Raw>(raw.counter_evidence).map((c, i) => normalizeEvidence({ kind: 'counter', ...c }, i));
  const criticRaw = (raw.critic ?? raw.critic_issues) as Raw | unknown[] | undefined;
  const criticList: Raw[] = Array.isArray(criticRaw) ? (criticRaw as Raw[]) : asArr<Raw>((criticRaw as Raw | undefined)?.challenges);
  const critic: CriticIssue[] = criticList.map((c) => ({
    target_claim: asStr(c.target_claim ?? c.target), issue_type: ISSUE_LABEL[asStr(c.issue_type ?? c.type)] ?? asStr(c.issue_type ?? c.type, '证据不足'),
    severity: asStr(c.severity, 'medium'), detail: asStr(c.detail ?? c.description),
    suggested_evidence: asStr(c.suggested_evidence) || undefined, resolved: asBool(c.resolved),
  }));
  const confRaw = (raw.confidence ?? {}) as Raw;
  const compRaw = confRaw.components;
  const components: ConfidenceComponent[] = Array.isArray(compRaw)
    ? compRaw.map((c) => { const r = c as Raw; return { key: asStr(r.key ?? r.name), label: asStr(r.label ?? r.name ?? r.key), value: asNum(r.value ?? r.score), weight: typeof r.weight === 'number' ? r.weight : undefined, note: asStr(r.note) || undefined }; })
    : compRaw && typeof compRaw === 'object'
      ? Object.entries(compRaw as Raw).map(([k, v]) => ({ key: k, label: k, value: asNum(v) }))
      : [];
  const score = asNum(confRaw.score);
  const confidence: Confidence = { score, level: asStr(confRaw.level, score >= 0.75 ? 'high' : score >= 0.45 ? 'medium' : 'low'), components };
  const sensRaw = raw.sensitivity as Raw | null | undefined;
  let sensitivity: Sensitivity | null = null;
  if (sensRaw && typeof sensRaw === 'object') {
    const seriesRaw = asArr<Raw>(sensRaw.series ?? sensRaw.price_series ?? sensRaw.points);
    const series: SensitivityPoint[] = seriesRaw.map((p) => ({ price: asNum(p.price ?? p.x), unit_profit: asNum(p.unit_profit ?? p.profit ?? p.y), margin_rate: typeof p.margin_rate === 'number' ? p.margin_rate : undefined })).filter((p) => p.price > 0);
    const extra: SensitivitySeries[] = [];
    for (const [varKey, label] of [['ad_series', '广告费率'], ['return_series', '退货率']] as const) {
      const pts = asArr<Raw>(sensRaw[varKey]);
      if (pts.length) extra.push({ variable: varKey, label, points: pts.map((p) => ({ x: asNum(p.x ?? p.rate ?? p.value), unit_profit: asNum(p.unit_profit ?? p.profit ?? p.y) })), breakeven_x: typeof sensRaw[`breakeven_${varKey}`] === 'number' ? (sensRaw[`breakeven_${varKey}`] as number) : null });
    }
    sensitivity = { breakeven_price: typeof sensRaw.breakeven_price === 'number' ? sensRaw.breakeven_price : null, series, extra_series: extra };
  }
  return {
    id: asStr(raw.id ?? raw.analysis_id, 'analysis'), question: asStr(raw.question, fallbackQuestion),
    status: asStr(raw.status, 'completed'), rounds: asNum(raw.rounds, 1), plan,
    conclusion: asStr(raw.conclusion ?? raw.summary ?? raw.verdict),
    claims: claims.length ? claims : experts.flatMap((e) => e.claims),
    experts, evidence, counter_evidence: counter, critic, confidence, sensitivity,
    next_actions: asArr<string>(raw.next_actions ?? raw.nextActions),
    is_demo: asBool(raw.is_demo), created_at: asStr(raw.created_at) || undefined,
    metrics: normalizeMetrics(raw), precedents: normalizePrecedents(raw),
    executor: asStr(raw.executor) || undefined, model: asStr(raw.model) || undefined,
  };
}

// v0.3 运行指标：容忍别名字段与缺失（缺失项为 null，UI 显示「—」而非伪造）
export function normalizeMetrics(rawIn: unknown): RunMetrics | null {
  const raw = (rawIn ?? {}) as Raw;
  const m = (raw.metrics ?? raw.run_metrics ?? null) as Raw | null;
  if (!m || typeof m !== 'object') return null;
  const status = asStr(raw.status);
  return {
    success: typeof m.success === 'boolean' ? m.success : status === 'completed' || status === 'done',
    hallucination_rate: firstNum(m.hallucination_rate, m.hallucination, m.uncited_rate),
    latency_ms: firstNum(m.latency_ms, m.latency, m.duration_ms),
    latency_p50_ms: firstNum(m.latency_p50_ms, m.p50_ms),
    latency_p95_ms: firstNum(m.latency_p95_ms, m.p95_ms),
    cost_usd: firstNum(m.cost_usd, m.cost, m.total_cost_usd),
    schema_fail_rate: firstNum(m.schema_fail_rate, m.schema_failure_rate, m.validation_fail_rate, m.schema_error_rate),
  };
}

// v0.3 先例引用：容忍 precedents / precedent_cases / case_memory 三种命名
export function normalizePrecedents(rawIn: unknown): Precedent[] {
  const raw = (rawIn ?? {}) as Raw;
  const list = asArr<Raw>(raw.precedents ?? raw.precedent_cases ?? raw.case_memory ?? raw.similar_cases);
  return list.map((p, i) => ({
    id: asStr(p.id ?? p.case_id, `case-${i + 1}`),
    question: asStr(p.question ?? p.title),
    conclusion: asStr(p.conclusion ?? p.summary ?? p.verdict),
  })).filter((p) => p.question || p.conclusion);
}

const ISSUE_LABEL: Record<string, string> = {
  evidence_insufficient: '证据不足', data_quality: '数据质量', caliber_mismatch: '口径不一致',
  survivorship_bias: '幸存者偏差', price_band_misread: '价格带误读', sample_bias: '样本偏差',
};

const summarizePayload = (type: string, p: Raw): { title: string; detail?: string } => {
  const notes = asArr<string>(p.data_notes).join('；');
  if (type === 'tool_audit') {
    const tool = asStr(p.tool ?? p.tool_name, '工具');
    const decision = asStr(p.decision ?? p.result ?? p.status);
    const decLabel = decision === 'denied' || decision === 'rejected' ? '权限拦截' : decision === 'degraded' ? '降级执行' : decision === 'retry' ? '重试' : '审计通过';
    const retries = typeof p.retries === 'number' && p.retries > 0 ? `重试 ${p.retries} 次` : '';
    const bits = [decLabel, retries, asStr(p.permission ?? p.scope), asStr(p.reason)].filter(Boolean).join(' · ');
    return { title: `${tool} 审计（${bits}）`, detail: asStr(p.detail) || asStr(p.reason) || notes || undefined };
  }
  if (type === 'tool_call') {
    const tool = asStr(p.tool, '工具调用');
    const ret = typeof p.returned === 'number' ? `返回 ${p.returned} 条` : '';
    const priced = typeof p.priced === 'number' ? `带价 ${p.priced} 条` : '';
    const bits = [ret, priced, asStr(p.provider), asStr(p.data_status)].filter(Boolean).join(' · ');
    return { title: `${tool}${bits ? `（${bits}）` : ''}`, detail: notes || asStr(p.error) || undefined };
  }
  if (type === 'critic_challenge') {
    const label = ISSUE_LABEL[asStr(p.issue_type)] ?? asStr(p.issue_type, '质疑');
    return { title: `${label}（${asStr(p.severity, 'medium')}）`, detail: asStr(p.detail) || asStr(p.target_claim) || undefined };
  }
  if (type === 'plan') {
    const inner = (p.plan ?? p) as Raw;
    const n = asArr<Raw>(inner.sub_questions).length;
    return { title: '调查计划已生成', detail: n ? `${n} 个子问题 · ${asStr(inner.analysis_type_label, '深度分析')}` : asStr(p.summary) || undefined };
  }
  if (type === 'replan') return { title: '重规划：补充取证', detail: asStr(p.reason) || notes || undefined };
  if (type === 'decision') return { title: '合成结论', detail: asStr(p.conclusion) || asStr(p.detail) || undefined };
  const claims = asArr<Raw>(p.claims);
  if (claims.length) {
    const texts = claims.map((c) => asStr(c.text)).filter(Boolean);
    return { title: texts[0]?.slice(0, 60) ?? '专家判断', detail: texts.join('；') || undefined };
  }
  const summ = asStr(p.summary) || asStr(p.conclusion) || asStr(p.detail);
  return { title: summ ? summ.slice(0, 60) : '专家判断', detail: summ && summ.length > 60 ? summ : notes || undefined };
};

// v0.3: 单事件归一化（SSE 逐条与轮询批量共用）；skill 容忍 skill_name / skill{name,version} / payload 内嵌
export function normalizeTraceEvent(rawIn: unknown, idx = 0, seqHint?: number): TraceEvent {
  const r = (rawIn ?? {}) as Raw;
  const type = asStr(r.type ?? r.event_type, 'judgment');
  const payload = (r.payload ?? {}) as Raw;
  const s = summarizePayload(type, payload);
  const skillObj = (r.skill ?? payload.skill ?? null) as Raw | null;
  const skillName = asStr(r.skill_name ?? payload.skill_name ?? skillObj?.name ?? skillObj?.skill_name) || undefined;
  const skillVersion = asStr(r.skill_version ?? payload.skill_version ?? skillObj?.version ?? skillObj?.skill_version) || undefined;
  const seqRaw = firstNum(r.seq, r.sequence, payload.seq);
  const seq = seqRaw != null ? seqRaw : seqHint;
  const decision = asStr(payload.decision ?? payload.result ?? r.decision ?? r.audit_decision);
  return {
    id: asStr(r.id, seq != null ? `seq-${seq}` : `t-${idx + 1}`), type,
    agent: asStr(r.agent, 'Supervisor'), title: asStr(r.title ?? r.action) || s.title,
    detail: asStr(r.detail ?? r.conclusion ?? r.content) || s.detail,
    ts: asStr(r.ts ?? r.created_at ?? r.timestamp) || undefined,
    round: typeof r.round === 'number' ? r.round : typeof payload.round === 'number' ? (payload.round as number) : undefined,
    duration_ms: typeof r.duration_ms === 'number' ? r.duration_ms : typeof payload.duration_ms === 'number' ? (payload.duration_ms as number) : undefined,
    seq, skill_name: skillName, skill_version: skillVersion,
    tool: asStr(r.tool ?? payload.tool ?? payload.tool_name) || undefined,
    audit_decision: type === 'tool_audit' ? (decision || undefined) : undefined,
    degraded: type === 'tool_audit' ? (decision === 'degraded' || asBool(payload.degraded)) : undefined,
    retries: typeof payload.retries === 'number' ? (payload.retries as number) : typeof r.retries === 'number' ? (r.retries as number) : undefined,
  };
}

export function normalizeTrace(rawIn: unknown): TraceEvent[] {
  const raw = (rawIn ?? {}) as Raw;
  const list = Array.isArray(rawIn) ? rawIn : asArr<Raw>(raw.events ?? raw.trace ?? raw.items);
  return list.map((e, i) => normalizeTraceEvent(e, i));
}

// ---------------- v0.3: 评估 / 自动化归一化 ----------------
const emptySuite = (): EvalSuite => ({ n: 0, hit_rate: null, spearman: null, violation_rate: null, citation_coverage: null, calibration_error: null });
function normalizeSuite(v: unknown): EvalSuite {
  const r = (v ?? {}) as Raw;
  return {
    n: asNum(r.n ?? r.cases ?? r.count ?? r.total),
    hit_rate: firstNum(r.hit_rate, r.accuracy, r.pass_rate),
    spearman: firstNum(r.spearman, r.spearman_rho),
    violation_rate: firstNum(r.violation_rate, r.violation),
    citation_coverage: firstNum(r.citation_coverage, r.citation_rate),
    calibration_error: firstNum(r.calibration_error, r.ece, r.calibration),
  };
}
export function normalizeEvalReport(rawIn: unknown): EvalReport {
  const raw = (rawIn ?? {}) as Raw;
  const suitesRaw = (raw.suite_metrics && typeof raw.suite_metrics === 'object') ? raw.suite_metrics : raw.suites;
  const suites = {} as Record<EvalSuiteKey, EvalSuite>;
  for (const def of EVAL_SUITES) {
    if (Array.isArray(suitesRaw)) {
      const hit = (suitesRaw as Raw[]).find((s) => asStr(s.suite ?? s.key ?? s.name) === def.key);
      suites[def.key] = hit ? normalizeSuite(hit) : emptySuite();
    } else if (suitesRaw && typeof suitesRaw === 'object') {
      suites[def.key] = normalizeSuite((suitesRaw as Raw)[def.key]);
    } else suites[def.key] = emptySuite();
  }
  // Judges: backend sends {rule/trace/llm:{enabled,note}} + gold_agreement summary
  const gold = (raw.gold_agreement ?? {}) as Raw;
  const judgesObj = (raw.judges && !Array.isArray(raw.judges) && typeof raw.judges === 'object') ? (raw.judges as Raw) : null;
  const judges: JudgeResult[] = judgesObj
    ? Object.entries(judgesObj).map(([name, v]) => {
        const j = (v ?? {}) as Raw;
        const enabled = j.enabled !== false;
        const g = ((gold[name] ?? {}) as Raw);
        return {
          name: name === 'rule' ? '规则 Judge' : name === 'trace' ? 'Trace Judge' : name === 'llm' ? 'LLM Judge' : name,
          agreement: firstNum(g.raw_agreement, g.agreement, j.agreement, name === 'rule' ? (raw.metrics as Raw)?.gold_agreement : undefined),
          kappa: firstNum(g.kappa, g.cohens_kappa, j.kappa),
          n: asNum(g.n ?? j.n),
          available: enabled,
          note: asStr(j.note) || (!enabled ? '未配置 LLM Key，本路 Judge 缺席（不计入一致率）' : undefined),
        };
      })
    : asArr<Raw>(raw.judges).map((j) => {
        const agreement = firstNum(j.agreement, j.agreement_rate);
        const available = typeof j.available === 'boolean' ? j.available : agreement != null;
        return {
          name: asStr(j.name ?? j.judge, 'Judge'), agreement, kappa: firstNum(j.kappa, j.cohens_kappa),
          n: asNum(j.n ?? j.count), available,
          note: asStr(j.note ?? j.reason) || (!available ? '未配置 LLM Key，本路 Judge 缺席（不计入一致率）' : undefined),
        };
      });
  const attrRaw = raw.attribution_distribution ?? raw.attribution;
  const attribution: AttributionItem[] = Array.isArray(attrRaw)
    ? (attrRaw as Raw[]).map((a) => ({ category: asStr(a.category ?? a.label ?? a.type, '未分类'), count: asNum(a.count ?? a.n) })).filter((a) => a.count > 0)
    : attrRaw && typeof attrRaw === 'object'
      ? Object.entries(attrRaw as Raw).map(([category, count]) => ({ category, count: asNum(count) })).filter((a) => a.count > 0)
      : [];
  const sm = (raw.suite_metrics ?? {}) as Raw;
  const adv = ((sm.adversarial as Raw) ?? raw.adversarial ?? {}) as Raw;
  const ret = (raw.retrieval ?? {}) as Raw;
  return {
    generated_at: asStr(raw.generated_at ?? raw.generatedAt ?? raw.finished_at ?? raw.ts),
    suites, judges, attribution: attribution.sort((a, b) => b.count - a.count),
    adversarial: { n: asNum(adv.n ?? adv.cases ?? adv.count), pass_rate: firstNum(adv.pass_rate, adv.hit_rate) },
    retrieval: { recall_at_5: firstNum(ret.recall_at_5, ret.recall_at_k, ret.recall), citation_precision: firstNum(ret.citation_precision, ret.precision) },
    baseline_pass: asBool(raw.baseline_pass ?? raw.gate_pass ?? raw.passed),
    is_demo: asBool(raw.is_demo),
  };
}
export function normalizeEvalTrends(rawIn: unknown): EvalTrendPoint[] {
  const raw = (rawIn ?? {}) as Raw;
  const list = Array.isArray(rawIn) ? rawIn : asArr<Raw>(raw.points ?? raw.items ?? raw.trends);
  const points: EvalTrendPoint[] = [];
  for (const p of list) {
    const r = p as Raw;
    const ts = asStr(r.ts ?? r.date ?? r.generated_at ?? r.created_at ?? r.finished_at);
    if (!ts) continue;
    const sm = r.suite_metrics as Raw | undefined;
    if (sm && typeof sm === 'object') {
      for (const [suite, v] of Object.entries(sm)) {
        const m = (v ?? {}) as Raw;
        const val = firstNum(m.hit_rate);
        if (val != null) points.push({ ts, suite, metric: 'hit_rate', value: val });
      }
    } else if (r.metrics && typeof r.metrics === 'object') {
      const val = firstNum((r.metrics as Raw).hit_rate);
      if (val != null) points.push({ ts, suite: 'overall', metric: 'hit_rate', value: val });
    } else {
      points.push({ ts, suite: asStr(r.suite ?? r.key), metric: asStr(r.metric, 'hit_rate'), value: asNum(r.value) });
    }
  }
  return points.filter((p) => p.ts && p.suite);
}
const DETAIL_KEY_LABELS: Record<string, string> = {
  count: '出现次数', examples: '典型案例', suggested_fix: '建议修复', mining: '挖掘方式',
  pattern: '失败模式', status: '状态', runner: '评估方式', recall_at_5: '检索召回率',
  citation_precision: '引用精确率', gate_passed: '门禁', note: '说明', analysis_id: '分析编号',
  total: '总数', created: '新建', updated: '更新', skipped: '跳过', errors: '错误',
};

const fmtDetail = (v: unknown): string => {
  if (typeof v === 'string') return v;
  if (v == null) return '';
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (typeof v === 'object') {
    const o = v as Raw;
    const lead = asStr(o.summary) || asStr(o.message) || asStr(o.error) || asStr(o.detail);
    const parts: string[] = lead ? [lead] : [];
    for (const [k, val] of Object.entries(o)) {
      if (['summary', 'message', 'error', 'detail'].includes(k)) continue;
      const label = DETAIL_KEY_LABELS[k];
      if (k === 'examples' && Array.isArray(val) && val.length) {
        const first = val[0] as Raw;
        const text = typeof val[0] === 'string' ? String(val[0]) : asStr(first?.detail ?? first?.text ?? first?.summary);
        if (text) parts.push(`典型案例：${text}`);
        continue;
      }
      if (!label) continue; // 未知英文字段不外抛给用户
      if (typeof val === 'boolean') parts.push(`${label}：${val ? '通过' : '未通过'}`);
      else if (typeof val === 'string' || typeof val === 'number') parts.push(`${label}：${val}`);
      else if (Array.isArray(val)) parts.push(`${label}：${val.length} 项`);
      if (parts.length >= 4) break;
    }
    return parts.length ? parts.join(' · ').slice(0, 260) : '（无详情）';
  }
  return '';
};

export function normalizeAutomationLogs(rawIn: unknown): AutomationLog[] {
  const raw = (rawIn ?? {}) as Raw;
  const list = Array.isArray(rawIn) ? rawIn : asArr<Raw>(raw.items ?? raw.logs);
  return list.map((l) => {
    const r = l as Raw;
    return {
      task: asStr(r.task ?? r.name, '自动化任务'), status: asStr(r.status, 'unknown'),
      started_at: asStr(r.started_at ?? r.startedAt), finished_at: asStr(r.finished_at ?? r.finishedAt) || null,
      detail: fmtDetail(r.detail ?? r.message ?? r.error ?? r.result ?? r.output),
    };
  });
}
const fmtEvalResult = (v: unknown): string => {
  if (typeof v === 'string') return v;
  if (v && typeof v === 'object') {
    const o = v as Raw;
    const parts: string[] = [];
    if (asStr(o.summary)) parts.push(asStr(o.summary));
    const pass = o.passed ?? o.pass ?? o.baseline_pass;
    if (typeof pass === 'boolean') parts.push(pass ? '自动评估：通过基线门禁' : '自动评估：未过基线门禁');
    const delta = firstNum(o.delta, o.hit_rate_delta);
    if (delta != null) parts.push(`命中率变化 ${delta >= 0 ? '+' : ''}${Math.round(delta * 1000) / 10}pt`);
    return parts.length ? parts.join(' · ') : JSON.stringify(o).slice(0, 160);
  }
  return '';
};
const PATTERN_LABELS: Record<string, string> = {
  data_quality: '数据质量', evidence_insufficient: '证据不足', caliber_mismatch: '口径不一致',
  survivor_bias: '幸存者偏差', price_band_misread: '价格带误读', ticket_rejected: '工单被驳回',
  tool_failure: '工具调用失败', timeout: '超时', low_confidence: '低置信度',
};

export function normalizeProposals(rawIn: unknown): EvolutionProposal[] {
  const raw = (rawIn ?? {}) as Raw;
  const list = Array.isArray(rawIn) ? rawIn : asArr<Raw>(raw.items ?? raw.proposals);
  return list.map((p, i) => {
    const r = p as Raw;
    let title = asStr(r.title, '进化提案');
    for (const [code, label] of Object.entries(PATTERN_LABELS)) {
      title = title.replaceAll(code, label);
    }
    return {
      id: asStr(r.id, `proposal-${i + 1}`), title,
      rationale: fmtDetail(r.rationale ?? r.reason ?? r.detail ?? r.change ?? r.proposal), eval_result: fmtEvalResult(r.eval_result ?? r.evaluation),
      status: asStr(r.status, 'pending'),
    };
  });
}

export function normalizePipeline(rawIn: unknown): PipelineRun {
  const raw = (rawIn ?? {}) as Raw;
  const stagesRaw = asArr<Raw>(raw.stages);
  const stages: PipelineStage[] = PIPELINE_STAGES.map((def) => {
    const found = stagesRaw.find((s) => asStr(s.key ?? s.stage) === def.key);
    if (!found) return { key: def.key, label: def.label, status: 'pending', gate_key: def.gate_key ?? null, artifact: null };
    const art = (found.artifact ?? found.output ?? null) as Raw | null;
    return {
      key: def.key, label: asStr(found.label, def.label), status: asStr(found.status, 'pending'),
      gate_key: (asStr(found.gate_key) || def.gate_key) ?? null,
      artifact: art ? { title: asStr(art.title, def.label), summary: asStr(art.summary) || undefined, markdown: asStr(art.markdown ?? art.content ?? art.text) || undefined } : null,
    };
  });
  const gatesRaw = asArr<Raw>(raw.gates ?? raw.approvals);
  const gates: PipelineGate[] = PIPELINE_STAGES.filter((s) => s.gate_key).map((def) => {
    const found = gatesRaw.find((g) => asStr(g.key ?? g.type ?? g.gate_key) === def.gate_key);
    const stage = stages.find((s) => s.key === def.key);
    return { key: def.gate_key!, label: def.gate_label!, status: found ? asStr(found.status, 'pending') : stage?.status === 'awaiting_approval' ? 'pending' : stage?.status === 'done' ? 'approved' : 'pending', reason: found ? asStr(found.reason) || undefined : undefined };
  });
  return {
    id: asStr(raw.id ?? raw.pipeline_id, 'pipeline'), category: asStr(raw.category), market: asStr(raw.market, 'both'),
    budget_cny: asNum(raw.budget_cny ?? raw.budget), status: asStr(raw.status, 'running'),
    current_stage: asStr(raw.current_stage, stages.find((s) => s.status !== 'done')?.key ?? 'calendar'),
    stages, gates, is_demo: asBool(raw.is_demo), created_at: asStr(raw.created_at) || undefined,
  };
}

export function normalizePlaybook(rawIn: unknown, idx = 0): Playbook {
  const r = (rawIn ?? {}) as Raw;
  const stepsRaw = r.steps;
  const steps = Array.isArray(stepsRaw) ? stepsRaw.map((s) => asStr(s)) : asStr(stepsRaw).split(/\n|；|;/).map((s) => s.trim()).filter(Boolean);
  return {
    id: asStr(r.id, `pb-${idx + 1}`), scene: asStr(r.scene, '选品'), title: asStr(r.title, '未命名 playbook'),
    steps, source_url: asStr(r.source_url ?? r.url), source_type: asStr(r.source_type) || undefined,
    market: asStr(r.market, 'both'), evidence: asStr(r.evidence) || undefined,
    origin: asStr(r.origin, 'curated'), is_demo: asBool(r.is_demo),
  };
}

export function normalizeSourceHealth(s: SourceItem): SourceHealth {
  if (s.health_status) return s.health_status;
  const map: Record<string, SourceHealth> = { ok: 'connected', connected: 'connected', available: 'connected', needs_key: 'needs_key', needs_login: 'needs_key', not_configured: 'not_configured', disabled: 'not_configured', error: 'failed', failed: 'failed' };
  return map[s.status] ?? 'not_configured';
}

// ============================================================
// Agent-first 统一契约（镜像 backend/app/agent_dto.py 与方案 §7/§9）
// 四类状态分离：运行 / 结果质量 / 批准 / 业务执行，互不冒充。
// ============================================================

export type RunStatus =
  | 'queued' | 'planning' | 'running' | 'waiting_input' | 'waiting_approval'
  | 'pausing' | 'paused' | 'cancelling' | 'cancelled' | 'completed'
  | 'failed' | 'interrupted';

export type ResultQuality = 'verified' | 'partial' | 'insufficient_evidence' | 'not_applicable';

export type ApprovalStatus = 'not_required' | 'pending' | 'approved' | 'rejected' | 'expired';

export type ExecutionStatus = 'not_requested' | 'pending' | 'running' | 'succeeded' | 'failed' | 'unknown';

export type SideEffect = 'read' | 'draft' | 'commit';

export type RunCommand = 'pause' | 'resume' | 'cancel' | 'retry';

export type ApprovalDecision = 'approve' | 'reject' | 'edit';

export const TERMINAL_RUN_STATUSES: RunStatus[] = ['cancelled', 'completed', 'failed'];

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  queued: '排队中', planning: '规划中', running: '执行中',
  waiting_input: '等待补充', waiting_approval: '等待批准',
  pausing: '暂停中', paused: '已暂停', cancelling: '取消中',
  cancelled: '已取消', completed: '已完成', failed: '失败', interrupted: '已中断',
};

export const RESULT_QUALITY_LABELS: Record<ResultQuality, string> = {
  verified: '证据已核验', partial: '部分核验（降级结论）', insufficient_evidence: '部分核验（降级结论）', not_applicable: '不适用',
};

export const APPROVAL_STATUS_LABELS: Record<ApprovalStatus, string> = {
  not_required: '无需批准', pending: '待批准', approved: '已批准', rejected: '已驳回', expired: '已过期',
};

export const EXECUTION_STATUS_LABELS: Record<ExecutionStatus, string> = {
  not_requested: '未执行', pending: '待执行', running: '执行中', succeeded: '已执行', failed: '执行失败', unknown: '结果未知',
};

export const SIDE_EFFECT_LABELS: Record<SideEffect, string> = {
  read: '只读查询', draft: '生成草稿', commit: '写入业务',
};

export interface BudgetSpec {
  max_steps: number;
  max_wall_seconds: number;
  max_credits: number;
  max_tool_calls?: number;
}

export interface BudgetUsed {
  steps_used?: number;
  tool_calls_used?: number;
  credits_used?: number | null;
  wall_seconds_used?: number;
  cost_cny?: number | null;
}

export interface AgentTaskContext {
  domain: string;
  shop_id?: string | null;
  resource_ids: string[];
  time_range?: { kind: string; days?: number; from?: string; to?: string } | null;
  selection?: Record<string, unknown> | null;
}

export interface AgentTaskConstraints {
  allow_external_send: boolean;
  allow_purchase: boolean;
  allow_listing: boolean;
  forbidden_actions: string[];
  llm_only?: boolean;
}

export interface CreateAgentTaskRequest {
  instruction: string;
  context: AgentTaskContext;
  constraints: AgentTaskConstraints;
  budget: BudgetSpec;
  expected_artifacts: string[];
  suite_id?: string | null;
  idempotency_key?: string;
}

export interface CreateAgentTaskResponse {
  task_id: string;
  run_id: string;
  status: RunStatus;
  version: number;
  next_action: string;
}

export interface PlanStep {
  step_id: string;
  title: string;
  agent_role: string;
  depends_on: string[];
  allowed_tools: string[];
  expected_output: string;
  required_evidence: string[];
  side_effect: SideEffect;
  approval_required: boolean;
  resource_ids: string[];
  budget_allocation?: Record<string, unknown> | null;
  /** 步骤理由摘要（后端 plan.created rationale 链路字段；缺失时不编造）。 */
  rationale?: string;
}

export interface AgentPlan {
  goal: string;
  success_criteria: string[];
  scope: Record<string, unknown>;
  constraints: Record<string, unknown>;
  unknowns: string[];
  clarifications: string[];
  plan_version: number;
  steps: PlanStep[];
  /** 规划理由摘要（后端 plan.created 带 rationale 时呈现）。 */
  rationale?: string;
}

/** 意图识别结果（intent.identified 事件 / 快照 intent 字段双通道）。 */
export interface IntentInfo {
  /** 后端原始意图 token（核查用）。 */
  intent: string;
  /** 中文类别名（选品/客服/热点/复盘/上架/闲聊/能力问答/其他…）。 */
  label: string;
  /** 置信度 0–1；后端未给数值时为 null（用 confidenceText 兜底）。 */
  confidence: number | null;
  confidenceText: string;
  rationale: string;
  route: 'fast_path' | 'full_loop';
  source: 'model' | 'rule' | '';
}

const INTENT_LABELS: Record<string, string> = {
  selection: '选品', product_selection: '选品', select: '选品',
  support: '客服', customer_service: '客服', service: '客服', ticket: '客服',
  hotspot: '热点', hotspots: '热点', trend: '热点', trends: '热点',
  review: '复盘', business_review: '复盘', retrospective: '复盘', analysis_review: '复盘',
  listing: '上架', product_listing: '上架', list_product: '上架',
  chat: '闲聊', chitchat: '闲聊', smalltalk: '闲聊', greeting: '闲聊', casual: '闲聊',
  capability: '能力问答', capabilities: '能力问答', faq: '能力问答', help: '能力问答',
  orders: '订单', order: '订单', inventory: '库存', stock: '库存',
  marketing: '营销', campaign: '营销', aftersale: '售后', after_sale: '售后',
  customers: '客户', customer: '客户', products: '商品', product: '商品',
  market: '市场洞察', market_insight: '市场洞察', analysis: '深度分析',
  general: '其他', other: '其他', unknown: '其他',
};

const FAST_INTENTS = new Set(['chat', 'chitchat', 'smalltalk', 'greeting', 'casual', 'capability', 'capabilities', 'faq', 'help']);

/** 意图 token → 中文类别名；中文直传，未知 token 归「其他」（原始 token 保留核查）。 */
export function intentLabelOf(raw: unknown): string {
  const s = String(raw ?? '').trim();
  if (!s) return '其他';
  if (/[\u4e00-\u9fff]/.test(s)) return s;
  return INTENT_LABELS[s.toLowerCase().replace(/[-\s]+/g, '_')] ?? '其他';
}

/** 置信度展示：数值转百分比；字符串等级原样；缺失明示未下发。 */
export function formatIntentConfidence(info: IntentInfo | null | undefined): string {
  if (!info) return '';
  if (info.confidence != null) return `置信度 ${Math.round(info.confidence * 100)}%`;
  if (info.confidenceText) return `置信度 ${info.confidenceText}`;
  return '置信度未下发';
}

/** 防御式解析 intent.identified 载荷（字段别名兼容；解析不出意图返回 null）。 */
export function parseIntentInfo(rawIn: unknown): IntentInfo | null {
  if (!rawIn || typeof rawIn !== 'object') return null;
  const r = rawIn as Raw;
  const nested = (r.intent_info && typeof r.intent_info === 'object' ? r.intent_info
    : r.intent && typeof r.intent === 'object' ? r.intent : null) as Raw | null;
  const src: Raw = nested ?? r;
  const intent = asStr(src.intent ?? src.intent_kind ?? src.category ?? src.kind).trim();
  if (!intent) return null;
  const confRaw = src.confidence ?? src.confidence_score ?? src.score;
  let confidence: number | null = null;
  let confidenceText = '';
  if (typeof confRaw === 'number' && Number.isFinite(confRaw)) {
    confidence = confRaw > 1 ? Math.min(confRaw, 100) / 100 : Math.max(0, confRaw);
  } else if (typeof confRaw === 'string' && confRaw.trim()) {
    const num = Number(confRaw.replace('%', ''));
    if (Number.isFinite(num)) confidence = num > 1 ? Math.min(num, 100) / 100 : Math.max(0, num);
    else confidenceText = confRaw.trim();
  }
  const routeRaw = asStr(src.route ?? src.routing ?? src.path).trim().toLowerCase();
  const route: IntentInfo['route'] = ['fast_path', 'fast', 'quick', 'direct', 'direct_answer'].includes(routeRaw)
    ? 'fast_path'
    : ['full_loop', 'full', 'loop', 'analysis', 'deep', 'full_analysis'].includes(routeRaw)
      ? 'full_loop'
      : FAST_INTENTS.has(intent.toLowerCase()) ? 'fast_path' : 'full_loop';
  const sourceRaw = asStr(src.source ?? src.identified_by ?? src.method).trim().toLowerCase();
  const source: IntentInfo['source'] = ['rule', 'rules', 'rule_engine', 'heuristic', 'keyword'].includes(sourceRaw)
    ? 'rule'
    : ['model', 'llm', 'ai'].includes(sourceRaw) ? 'model' : '';
  return {
    intent,
    label: intentLabelOf(src.intent_label ?? src.label ?? intent),
    confidence,
    confidenceText,
    rationale: asStr(src.rationale ?? src.reason ?? src.explanation).trim(),
    route,
    source,
  };
}

export interface RunEvent {
  schema_version: number;
  event_id: string;
  seq: number;
  task_id: string;
  run_id: string;
  attempt_id: string;
  step_id: string | null;
  agent_role: string | null;
  type: string;
  occurred_at: string;
  /** 丝滑度契约：item 关联键（tool/plan/conclusion 事件带 item_id），前端按 item 原地更新渲染。 */
  item_id: string | null;
  payload: Record<string, unknown>;
}

export const RUN_EVENT_LABELS: Record<string, string> = {
  'intent.identified': '意图识别',
  'run.queued': '任务已受理', 'run.started': '开始执行', 'run.completed': '运行完成',
  'run.failed': '运行失败', 'run.paused': '已暂停', 'run.cancelled': '已取消',
  'run.interrupted': '运行中断', 'run.degraded': '已降级执行',
  'input.required': '需要补充信息', 'input.received': '已收到补充',
  'plan.created': '计划已生成', 'plan.confirmed': '计划已确认', 'plan.revised': '计划已调整',
  'agent.delegated': '已委派专家', 'agent.started': '专家开始工作',
  'agent.completed': '专家完成子任务', 'agent.handoff': '专家交接',
  'tool.started': '工具开始执行', 'tool.completed': '工具执行完成',
  'tool.failed': '工具执行失败', 'tool.outcome_unknown': '工具结果未知',
  'evidence.added': '新增证据', 'critic.completed': '审查完成',
  'reflection.round': '本轮反思', 'reflection.completed': '反思完成',
  'requery': '补查', 'requery.requested': '发起补查', 'requery.completed': '补查完成', 'requery.failed': '补查失败',
  'critic.challenge': 'Critic 质疑', 'critic.revision': '质疑已修正', 'critic.revised': '质疑已修正',
  'conclusion.created': '结论已生成', 'conclusion.ready': '结论已生成', 'run.conclusion': '结论已生成',
  'approval.required': '需要批准', 'approval.decided': '批准已处理', 'approval.expired': '批准已过期',
  'artifact.created': '成果已生成', 'artifact.revised': '成果已修订',
  'action.receipt': '业务回执', 'budget.updated': '预算更新',
  'route.planned': '已规划替代路线', 'route.switched': '已切换路线继续',
  'route.attempted': '替代路线尝试结果', 'route.exhausted': '替代路线已用尽',
  // 丝滑度契约新增事件（无名帧全量接收，type 在载荷内）。
  'message.status': '状态心跳', 'message.delta': '流式文本', 'message.completed': '消息完成',
  'plan.phase': '规划阶段', 'plan.preview': '计划草稿', 'plan.step_added': '计划步已生成', 'plan.round': '规划轮次',
  'plan.updated': '计划状态更新', 'reasoning.delta': '思考摘要生成中', 'reasoning.completed': '思考摘要完成',
  'conclusion.delta': '结论生成中', 'conclusion.emitted': '结论已生成',
  'tool.progress': '工具进度', 'tool.retry': '工具重试', 'tool.routed': '工具路由',
  'tool.args_repaired': '参数已修复', 'tool.result_compressed': '结果已压缩',
  'tool.budget_allocated': '工具预算分配', 'tool.parallel_started': '工具并行启动', 'tool.cancelled': '工具已取消',
  'watchdog.triggered': '看门狗触发', 'watchdog.recovered': '看门狗已恢复',
  'decider.decision': '决策', 'memory.recalled': '记忆召回', 'memory.conflict': '记忆冲突', 'memory.sedimented': '记忆沉淀',
  'requery.started': '发起补查', 'assumption.verified': '假设已核验',
  'approval.timeout': '批准已超时', 'run.heartbeat': '运行心跳',
  'steer.received': '插话已接收', 'steer.applied': '插话已生效', 'steer.rejected': '插话已拒绝',
  'evidence.gap_diagnosed': '证据缺口已诊断', 'evidence.repair_attempted': '证据补查尝试',
  'evidence.repaired': '证据已补齐', 'evidence.action_required': '证据待你一步',
  'input.auto_filled': '已自动填充', 'clarification.timeout': '澄清超时自动继续',
  'step.blocked': '步骤受阻', 'step.skipped': '步骤已跳过',
  // 思考链连贯性/证据门禁降级新增事件（后端契约 EVENT_CONTRACT_ALL）
  'step.degraded': '步骤降级执行',
};

/**
 * 前端事件注册表（思考链连贯性 2.5）：全部已登记运行事件类型。
 * SSE 为无名帧全量接收（live/client 单 message 监听），注册表完整性由
 * 本表 + reducer case + 时间线标签三处对齐保证；新事件先登记于此再消费。
 */
export const RUN_EVENT_TYPES: string[] = Object.keys(RUN_EVENT_LABELS);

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
