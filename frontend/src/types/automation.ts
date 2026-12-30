// types 领域模块：automation（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { DETAIL_KEY_LABELS, asArr, asStr, firstNum } from './shared';
import type { Raw } from './shared';

// ---------------- v0.3: 自动化 ----------------
export interface AutomationLog { task: string; status: string; started_at: string; finished_at: string | null; detail: string; }

export interface EvolutionProposal { id: string; title: string; rationale: string; eval_result: string; status: string; }

export const AUTOMATION_SWITCHES: { key: string; label: string; env: string; desc: string }[] = [
  { key: 'hotspot_scan', label: '定时热点扫描与日报', env: 'AUTOMATION_HOTSPOT_SCAN', desc: '按周期（每日/每 6 小时）自动跑热点分析生成日报' },
  { key: 'eval_run', label: '定时全量评估', env: 'AUTOMATION_EVAL', desc: '定时跑四类黄金集评估，指标历史落库供趋势查看' },
  { key: 'source_patrol', label: '数据源健康巡检', env: 'AUTOMATION_SOURCE_PATROL', desc: '自动巡检各数据源健康，降级时明示' },
  { key: 'failure_mining', label: '失败案例挖掘', env: 'AUTOMATION_FAILURE_MINING', desc: '失败案例自动入评估集/微调集并生成进化提案' },
];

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
