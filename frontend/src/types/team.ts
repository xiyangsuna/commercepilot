// types 领域模块：team（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { asArr, asBool, asNum, asStr } from './shared';
import type { Raw } from './shared';

export interface RunStep { agent: string; action: string; duration_ms: number; evidence: string; conclusion: string; guardrail_tripped?: boolean; handoff_path?: string[]; }

export interface TeamRun { run_id: string; goal: string; status: 'completed' | 'awaiting_approval'; engine_mode: string; executor: string; steps: RunStep[]; conclusions: string; approvals: { type: string; status: string; ref_id: string }[]; trace_id: string; thread_id: string; created_at: string; }

export interface RunListItem { run_id: string; goal: string; status: string; created_at: string; engine_mode: string; }

export const AGENTS = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Support', 'Reporter'] as const;

export const AGENT_LABELS: Record<string, string> = { Supervisor: '总控', Scout: '侦察', Trend: '趋势', Brand: '品牌', Selector: '选品', Support: '客服', Reporter: '报告', Critic: '质疑', Listing: 'Listing', Launch: '开店' };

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
