// types 领域模块：eval（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { asArr, asBool, asNum, asStr, firstNum } from './shared';
import type { Raw } from './shared';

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
