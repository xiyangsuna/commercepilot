export type Market = 'cross_border' | 'domestic' | 'both';
export type MarketFilter = 'cross_border' | 'domestic' | 'both';

export interface Health { status: string; engine_mode: 'rules' | 'llm-assisted'; executor: string; version: string; demo_data: boolean; }
export interface Evidence { source: string; title: string; url: string; excerpt: string; ts: string; is_demo: boolean; }
export interface Hotspot { id: string; topic: string; market: string; category: string; heat: number; velocity: number; baseline_missing: boolean; corroboration_score: number; source_count: number; brands: string[]; evidence: Evidence[]; is_demo: boolean; }
export interface TrendPoint { date: string; cross_border: number; domestic: number; }
export interface Kpis { hotspot_count: number; brand_count: number; avg_velocity: number; pending_tickets: number; go_candidates: number; }
export interface Summary { kpis: Kpis; trend_series: TrendPoint[]; top_hotspots: Hotspot[]; engine_mode: string; is_demo: boolean; }
export interface Sentiment { positive: number; neutral: number; negative: number; }
export interface Brand { name: string; category: string; market: string; volume: number; sov: number; sentiment: Sentiment; hotspot_count: number; price_band: string; is_demo: boolean; }
export interface BrandDetail { name: string; category: string; market: string; volume: number; sov: number; sentiment: Sentiment; price_band: string; sentiment_trend: { date: string; positive: number; negative: number }[]; related_hotspots: { topic: string; cooccurrence: number }[]; competitors: { name: string; volume: number; sov: number; sentiment_positive: number; price_band: string }[]; is_demo: boolean; }
export interface Scores { demand: number; competition: number; margin: number; trend: number; risk: number; }
export interface Profit { unit_profit: number; margin_rate: number; breakeven_units: number | null; }
export interface PriceBandStats { count: number; min: number; p25: number; median: number; p75: number; max: number; low_band_share: number; top3_concentration?: number | null; }
export interface Candidate {
  id: string; name: string; category: string; market: string; platforms: string[]; price_cny: number; cost_cny: number;
  scores: Scores; total_score: number; profit: Profit; verdict: 'go' | 'watch' | 'no_go'; verdict_reason: string;
  approval_status: string; is_demo: boolean;
  // v0.2 provenance / explanation fields (optional; backend may omit)
  fallback_demo?: boolean; provenance?: Provenance; source?: string; platform?: string; url?: string;
  fetched_at?: string; sample_count?: number; score_reasons?: Partial<Record<keyof Scores, string>>;
  price_band_stats?: PriceBandStats | null; voc_status?: string;
}
export interface ProfitInput { price_cny: number; cost_cny: number; shipping_cny: number; platform_fee_rate: number; ad_rate: number; return_rate: number; return_loss_rate: number; fixed_cost_cny: number; }
export interface ProfitResult { unit_profit: number; margin_rate: number; breakeven_units: number | null; loss_warning: boolean; breakdown: Record<string, number>; }
export interface Ticket { id: string; text: string; category: string; priority: string; status: string; policy_ids: string[]; draft: string; created_at: string; first_response_minutes: number | null; approved_by: string | null; approved_at: string | null; is_demo: boolean; }
export interface Sla { avg_first_response_minutes: number; timeout_count: number; total: number; }
export interface TriageResult { ticket_id: string; category: string; priority: string; matched_rules: string[]; policy_ids: string[]; draft: string; status: string; handoff_path: string[]; guardrail_tripped: boolean; }
export type SourceHealth = 'connected' | 'needs_key' | 'failed' | 'not_configured';
export interface SourceItem {
  id: string; name: string; platform: string; tier: string; method: string; status: string;
  last_checked: string | null; detail: string;
  // v0.2 health fields (optional; normalized from legacy status when absent)
  health_status?: SourceHealth; last_success_at?: string | null; last_count?: number | null;
  ttl_minutes?: number | null; is_demo?: boolean;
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
export type TraceEventType = 'plan' | 'tool_call' | 'judgment' | 'critic_challenge' | 'response' | 'decision';
export interface TraceEvent { id: string; type: TraceEventType | string; agent: string; title: string; detail?: string; ts?: string; round?: number; duration_ms?: number; }
export interface AnalysisResult {
  id: string; question: string; status: string; rounds: number; plan: AnalysisPlan;
  conclusion: string; claims: AnalysisClaim[]; experts: ExpertConclusion[];
  evidence: AnalysisEvidence[]; counter_evidence: AnalysisEvidence[];
  critic: CriticIssue[]; confidence: Confidence; sensitivity: Sensitivity | null;
  next_actions: string[]; is_demo: boolean; created_at?: string;
}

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
  const critic: CriticIssue[] = asArr<Raw>(raw.critic ?? raw.critic_issues).map((c) => ({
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
  };
}

const ISSUE_LABEL: Record<string, string> = {
  evidence_insufficient: '证据不足', data_quality: '数据质量', caliber_mismatch: '口径不一致',
  survivorship_bias: '幸存者偏差', price_band_misread: '价格带误读', sample_bias: '样本偏差',
};

const summarizePayload = (type: string, p: Raw): { title: string; detail?: string } => {
  const notes = asArr<string>(p.data_notes).join('；');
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

export function normalizeTrace(rawIn: unknown): TraceEvent[] {
  const raw = (rawIn ?? {}) as Raw;
  const list = Array.isArray(rawIn) ? rawIn : asArr<Raw>(raw.events ?? raw.trace ?? raw.items);
  return list.map((e, i) => {
    const r = e as Raw;
    const type = asStr(r.type ?? r.event_type, 'judgment');
    const payload = (r.payload ?? {}) as Raw;
    const s = summarizePayload(type, payload);
    return {
      id: asStr(r.id, `t-${i + 1}`), type,
      agent: asStr(r.agent, 'Supervisor'), title: asStr(r.title ?? r.action) || s.title,
      detail: asStr(r.detail ?? r.conclusion ?? r.content) || s.detail,
      ts: asStr(r.ts ?? r.created_at ?? r.timestamp) || undefined,
      round: typeof r.round === 'number' ? r.round : typeof payload.round === 'number' ? (payload.round as number) : undefined,
      duration_ms: typeof r.duration_ms === 'number' ? r.duration_ms : undefined,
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
