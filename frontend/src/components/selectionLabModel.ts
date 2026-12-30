// 批 3b 巨型文件拆分：SelectionLab 的纯数据/纯函数/类型（无 JSX，
// 单独成 .ts 模块，避免与组件同文件混放）。
import { isRealCandidate } from '../api';
import type { Candidate, CandidateScores, ProfitInput, ProfitResult, Scores } from '../types';

export const DEFAULT_WEIGHTS: Scores = { demand: 0.25, competition: 0.2, margin: 0.25, trend: 0.15, risk: 0.15 };
export const DEFAULT_PROFIT: ProfitInput = {
  price_cny: 299,
  cost_cny: 120,
  shipping_cny: 6,
  platform_fee_rate: 0.05,
  ad_rate: 0.08,
  return_rate: 0.07,
  return_loss_rate: 0.3,
  fixed_cost_cny: 10000,
};
export const COST_BASIS_LABELS: Record<string, string> = {
  merchant_manual: '商家手录成本',
  merchant_default: '默认成本参数（待确认）',
  merchant_csv: '供应商 CSV 成本',
  factory_1688: '1688 工厂价',
  missing: '成本缺失',
  demo_estimate: '离线估算',
  supplier_quote: '供应商报价',
};
export const COST_MATCH_LABELS: Record<string, string> = {
  product: '按产品匹配', category: '按类目匹配', platform_default: '平台默认配置',
  factory_median: '工厂中位价', exact: '精确匹配',
};
export const COST_PLATFORM_LABELS: Record<string, string> = {
  taobao: '淘宝', tmall: '天猫', jd: '京东', pinduoduo: '拼多多', douyin: '抖音', '1688': '1688',
};
export function formatCostDetail(detail: Record<string, unknown>): string {
  const source = typeof detail.source === 'string' ? detail.source : null;
  if (!source) return '未配置商家成本';
  const parts: string[] = [];
  if (source === '1688') {
    parts.push('1688 工厂价');
    if (typeof detail.count === 'number') parts.push(`样本 ${detail.count} 个`);
  } else {
    parts.push(source === 'csv_import' ? '供应商报价导入' : source === 'default' ? '系统默认成本（待确认）' : '商家成本配置');
    const matched = typeof detail.matched_by === 'string' ? COST_MATCH_LABELS[detail.matched_by] : undefined;
    if (matched) parts.push(matched);
    if (typeof detail.supplier === 'string' && detail.supplier) parts.push(`供应商：${detail.supplier}`);
    if (typeof detail.platform === 'string' && detail.platform) parts.push(`平台：${COST_PLATFORM_LABELS[detail.platform] ?? detail.platform}`);
    if (typeof detail.category === 'string' && detail.category && detail.category !== '*') parts.push(`类目：${detail.category}`);
  }
  return parts.join(' · ');
}
export function provField(candidate: Candidate, field: string): string {
  const provenance = candidate.provenance as unknown;
  if (provenance && typeof provenance === 'object') {
    const value = (provenance as Record<string, unknown>)[field];
    if (value == null) return '';
    if (typeof value === 'object') {
      if (field === 'cost_detail') return formatCostDetail(value as Record<string, unknown>);
      console.warn('[selection] non-scalar provenance field suppressed:', field);
      return '';
    }
    return String(value);
  }
  return '';
}
export function costBasisLabel(candidate: Candidate): string {
  const basis = provField(candidate, 'cost_basis');
  return COST_BASIS_LABELS[basis] ?? (basis || '—');
}
export const COST_BASIS_META: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted'; implication: string }> = {
  merchant_manual: { label: '商家已确认（手录）', variant: 'success', implication: '成本来自商家手录配置，利润结论可直接采信；报价变化时请及时更新配置后重算。' },
  merchant_default: { label: '默认参数·待确认', variant: 'warning', implication: '成本来自系统默认参数，尚未经商家确认；结论仅供参考，确认真实成本后应重算再下单。' },
  merchant_csv: { label: '供应商 CSV', variant: 'success', implication: '成本来自供应商报价 CSV 导入，可信度较高；注意报价时效与最小起订量。' },
  factory_1688: { label: '1688 工厂价', variant: 'info', implication: '成本来自 1688 工厂价样本；未叠加商家实际运费与费率时，利润为估算值。' },
  supplier_quote: { label: '供应商报价', variant: 'info', implication: '手工录入的供应商报价，按录入值测算；请核对报价有效期。' },
  missing: { label: '成本缺失', variant: 'danger', implication: '缺少成本数据，系统已拒绝或降级结论；补齐商家成本后再下结论。' },
  demo_estimate: { label: '离线估算', variant: 'muted', implication: '离线种子估算，只能验证测算流程，不可作为下单依据。' },
};
export function costBasisMeta(candidate: Candidate): { basis: string; label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted'; implication: string } {
  const rawBasis = provField(candidate, 'cost_basis');
  const basis = rawBasis === '演示供应商报价' ? 'demo_estimate' : rawBasis;
  const meta = COST_BASIS_META[basis];
  if (meta) return { basis, ...meta };
  if (basis) return { basis, label: costBasisLabel(candidate), variant: 'info', implication: `成本来源已标注为「${costBasisLabel(candidate)}」，请结合该来源的时效与完整度判断利润结论可信度。` };
  return { basis, label: '未标注', variant: 'muted', implication: '该候选未标注成本来源，利润结论请谨慎采信。' };
}
export type ProvenanceKind = 'real' | 'manual' | 'seed';
export function provenanceKind(candidate: Candidate): ProvenanceKind {
  if (candidate.id.startsWith('manual-') || candidate.source === '手工录入') return 'manual';
  return isRealCandidate(candidate) ? 'real' : 'seed';
}
export function clampScore(value: number): number {
  return Math.max(0, Math.min(100, value));
}
export function cleanTechText(text: string): string {
  const cleaned = text
    .replace(/[A-Z][A-Z0-9_]*(_KEY|_SECRET|_TOKEN|_SK|_ID)\b/g, '密钥')
    .replace(/taobao-affiliate/g, '淘宝联盟')
    .replace(/jd-union/g, '京东联盟')
    .replace(/pdd-ddk/g, '多多进宝')
    .replace(/API Key/g, '密钥')
    .replace(/tbk\.[a-z.]+/g, '联盟接口')
    .replace(/（[^）]*(注册|填入|pub\.|union\.)[^）]*）/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (cleaned !== text) console.warn('[selection] backend note sanitized for user:', text);
  return cleaned;
}
export interface DeepBucket { index: number; low: number; high: number; label: string; count: number; share: number; shop_count: number; kind: 'blank' | 'sparse' | 'occupied' }
export interface DeepBand { low: number; high: number; label: string; count: number; share: number; position?: string; note: string }
export interface DeepDistribution {
  status: string;
  buckets: DeepBucket[];
  blank_bands: DeepBand[];
  sparse_bands: DeepBand[];
  basis: { sample_total: number; priced_count: number; note: string };
  summary_lines?: string[];
  insufficient_note?: string;
  missing_items?: string[];
  real_error?: string;
}
export interface DeepCompareRow {
  keyword: string;
  rank: number | null;
  rank_reason: string;
  missing_items: string[];
  sample_total: number;
  priced_total: number;
  best_candidate: {
    name: string; verdict: string; total_score: number | null; confidence: number | null;
    scores: Record<string, number | null>; margin_rate: number | null; unit_profit: number | null;
    breakeven_units: number | null;
  } | null;
}
export interface DeepCompare {
  status: string;
  rows: DeepCompareRow[];
  ranking: string[];
  dimension_leaders: Record<string, { keyword: string; score?: number; margin_rate?: number }>;
  recommendation: { keyword: string; action: string; reason: string } | null;
  insufficient_note?: string | null;
}
export interface DeepFlip { value: number; from_verdict: string; to_verdict: string }
export interface DeepSensitivity {
  status: string;
  base?: { verdict: string; total_score: number | null; profit: { margin_rate: number; unit_profit: number } };
  scans?: {
    return_rate: { flip: DeepFlip | null; points: { value: number; margin_rate: number; verdict: string }[] };
    price: { flip: DeepFlip | null };
    cost: { flip: DeepFlip | null };
  } | null;
  thresholds?: {
    return_rate_max_for_go: number | null;
    return_rate_breakeven: number | null;
    price_floor_for_go: number | null;
    cost_ceiling_for_go: number | null;
  } | null;
  summary_lines: string[];
  insufficient_note?: string;
  missing_items?: string[];
}
export interface DeepHistoryCase {
  case_id: string; verdict: string | null; created_at: string | null;
  outcome_status: string; conclusion_excerpt: string;
  outcome: { actual_gross_profit: number | null; listed: boolean | null } | null;
}
export interface DeepHistory {
  status: string;
  matched_count: number; pending_count: number; hit_count: number; miss_count: number;
  hit_rate: number | null;
  badge: { label: string; tone: string; detail: string };
  cases: DeepHistoryCase[];
}
export const OUTCOME_BADGES: Record<string, { label: string; variant: 'success' | 'danger' | 'warning' | 'info' | 'muted' }> = {
  hit: { label: '命中', variant: 'success' },
  miss: { label: '未命中', variant: 'danger' },
  pending_outcome: { label: '待回填', variant: 'warning' },
  filled_no_profit: { label: '已回填未记毛利', variant: 'warning' },
  filled_non_go: { label: '已回填（非 go）', variant: 'info' },
};
export function weightedTotal(scores: CandidateScores, weights: Scores): number {
  const keys = (Object.keys(weights) as (keyof Scores)[]).filter((key) => scores[key] != null);
  const totalWeight = keys.reduce((sum, key) => sum + weights[key], 0) || 1;
  return keys.reduce((sum, key) => sum + (scores[key] ?? 0) * weights[key], 0) / totalWeight;
}
export function verdictFrom(total: number, profit: ProfitResult | null): 'go' | 'watch' | 'no_go' {
  const margin = profit?.margin_rate ?? 0;
  const unit = profit?.unit_profit ?? 0;
  if (total >= 72 && margin >= 0.25 && unit > 0) return 'go';
  if (total >= 62 && margin >= 0.15 && unit > 0) return 'watch';
  return 'no_go';
}
export interface ManualValues {
  name: string;
  category: string;
  platform: string;
  market: string;
  price: number;
  cost: number;
  shipping: number;
  demand: number;
  competition: number;
  trend: number;
  risk: number;
  url: string;
  note: string;
}
export const EMPTY_MANUAL: ManualValues = {
  name: '',
  category: '',
  platform: '淘宝',
  market: 'domestic',
  price: 299,
  cost: 120,
  shipping: 6,
  demand: 70,
  competition: 65,
  trend: 70,
  risk: 75,
  url: '',
  note: '',
};
