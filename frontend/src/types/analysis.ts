// types 领域模块：analysis（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { normalizeEvidence } from './catalog';
import { asArr, asBool, asNum, asStr, firstNum } from './shared';
import type { Raw } from './shared';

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
