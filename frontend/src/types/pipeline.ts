// types 领域模块：pipeline（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { asArr, asBool, asNum, asStr } from './shared';
import type { Raw } from './shared';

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
