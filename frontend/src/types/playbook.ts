// types 领域模块：playbook（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { asBool, asStr } from './shared';
import type { Raw } from './shared';

// ---------------- v0.2: knowledge base ----------------
export type PlaybookOrigin = 'fetched' | 'curated' | 'imported';

export interface Playbook {
  id: string; scene: string; title: string; steps: string[]; source_url: string;
  source_type?: string; market: string; evidence?: string; origin: PlaybookOrigin | string; is_demo?: boolean;
}

export const PLAYBOOK_SCENES = ['选品', '定价', 'Listing', '客服', '广告', '合规', '物流', '复购'] as const;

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
