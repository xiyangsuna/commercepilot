// types 领域模块：catalog（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { provenanceOf } from './analysis';
import { asBool, asStr } from './shared';
import type { AnalysisEvidence, Provenance } from './analysis';
import type { Raw } from './shared';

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

export interface ProfitInput { price_cny: number; cost_cny: number; shipping_cny: number; platform_fee_rate: number; ad_rate: number; return_rate: number; return_loss_rate: number; fixed_cost_cny: number; }

export interface ProfitResult { unit_profit: number; margin_rate: number; breakeven_units: number | null; loss_warning: boolean; breakdown: Record<string, number>; }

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
