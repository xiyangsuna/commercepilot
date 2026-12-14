import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { CheckCircle2, ChevronDown, ChevronUp, Circle, ExternalLink, FlaskConical, Loader2, Play, Plus, RefreshCw, Search, ShoppingCart, Trash2, XCircle } from 'lucide-react';
import { CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, subscribeAnalysisEvents, friendlyError, API_BASE, isUserFacingMessage, statusFriendlyMessage } from '../api';
import type { AnalysisEvidence, AnalysisResult, TraceEvent } from '../types';
import { AGENT_LABELS, normalizeAnalysis } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, PageShell, ProvenanceBadge, ScoreBar, SectionCard, SegmentedControl, StatusBadge, fmtTime, money, percent, toast } from './shared';
import type { AnalysisSeed } from '../App';
import LoopRoundsView from './LoopRoundsView';
import type { LoopRunData } from './LoopRoundsView';
import { useLiveEvent } from '../live/hooks';

const EXAMPLES = ['宠物智能喂食器现在入场晚不晚', '车载香氛跨境和国内哪个先做', '桌面静音加湿器国内做自有品牌值不值', '宠物除毛滚筒跨境测款预算怎么分'];

// ---- 深度分析增强（deep-analysis）：组件内 fetch 封装（不改 api.ts）----
const DEEP_BASE: string = API_BASE;

async function deepFetch(path: string, init?: RequestInit): Promise<Response> {
  return fetch(`${DEEP_BASE}${path}`, { credentials: 'include', ...init });
}

// ---- 六阶段深度链条（deep-analysis-chain）：组件内 fetch 封装（不改 api.ts）----
interface ChainToolRef { name: string; description: string }
interface ChainSubQuestion { id: string; question: string; evidence_needed: string[]; evidence_types: string[]; tools: ChainToolRef[]; evidence_standard: { min_real_samples: number; min_independent_sources: number }; rationale?: string }
interface ChainUnderstanding { question: string; restated: string; keyword: string; decision_type: string; decision_label: string; matched_keywords: string[]; missing_info: { item: string; impact: string }[]; assumptions: string[] }
interface ChainPlan { decision_type: string; decision_label: string; keyword: string; sub_questions: ChainSubQuestion[]; evidence_checklist: { kind: string; description: string; standard: string; tool: string }[]; confirmed_by_user: boolean; editable_note: string }
interface ChainStage { stage: string; label: string; seq: number; status: string; started_at?: string | null; finished_at?: string | null; duration_ms?: number | null; input?: unknown; output?: Record<string, unknown> | null; evidence_refs: string[]; error?: string | null }
interface ChainEvidenceItem { id: string; kind: string; title: string; source: string; platform: string; url: string; fetched_at?: string | null; is_demo: boolean; sample_count?: number | null; key_numbers: Record<string, unknown>; tool: string; sub_question_ids: string[]; detail: Record<string, unknown>; independent: boolean; kind_label?: string; tool_label?: string; platform_label?: string; source_label?: string; key_number_labels?: Record<string, string>; detail_labeled?: Record<string, unknown> }
interface ChainToolCall { tool: string; status: string; duration_ms?: number; error?: string }
interface ChainFinding { id: string; expert: string; expert_label: string; kind: string; title: string; text: string; evidence_ids: string[]; caliber: string; caliber_note: string; metrics: Record<string, unknown>; speculated: boolean }
interface ChainPair { challenge_id: string; challenge: { id: string; target_claim: string; issue_type: string; severity: string; detail: string; suggested_evidence?: string; resolved: boolean }; response: { challenge_id: string; stance: string; text: string; evidence_ids: string[]; effect: string } }
interface ChainConclusion { verdict: string; verdict_label: string; conclusion: string; confidence: { score: number; level: string; components: Record<string, { value: number; weight: number; detail: string }>; real_ratio?: number }; gate: { passed: boolean; reasons: string[]; independent_source_count: number; independent_sources: string[]; priced_count: number; critic_completed: boolean; rule: string }; missing_items: string[]; sensitivity?: { status?: string; summary_lines?: string[]; thresholds?: Record<string, unknown> | null; insufficient_note?: string } | null; sensitivity_chart?: SensitivityChart | null; next_actions: string[]; risks_and_unknowns: string[]; data_status?: string }
interface ChainRun { run_id: string; question: string; market: string; budget_cny: number; status: string; decision_type: string; keyword: string; understanding?: ChainUnderstanding | null; plan?: ChainPlan | null; stages: ChainStage[]; evidence: ChainEvidenceItem[]; tool_calls: ChainToolCall[]; findings: ChainFinding[]; critic_pairs: ChainPair[]; conclusion?: ChainConclusion | null; created_at?: string }
interface ChainRunSummary { run_id: string; question: string; status: string; decision_type: string; keyword: string; verdict?: string | null; verdict_label?: string | null; created_at?: string }

async function chainFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, { credentials: 'include', ...init });
  } catch (error) {
    console.warn('[analysis-chain] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!resp.ok) {
    let msg = '';
    try {
      const data = (await resp.json()) as { error?: { message?: string } };
      msg = data.error?.message ?? '';
    } catch { /* 非 JSON 响应走状态映射 */ }
    if (!msg || !isUserFacingMessage(msg)) {
      console.warn('[analysis-chain] error detail suppressed for user:', path, resp.status, msg);
      msg = statusFriendlyMessage(resp.status);
    }
    throw new Error(msg.trim());
  }
  return (await resp.json()) as T;
}

// ---- 自主循环（deep2-loop）：组件内 fetch 封装（不改 api.ts）----
async function loopFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, { credentials: 'include', ...init });
  if (!resp.ok) {
    let msg = '自主循环服务暂不可用，请稍后重试';
    try {
      const data = (await resp.json()) as { error?: { message?: string } };
      if (data.error?.message) msg = data.error.message;
    } catch { /* 非 JSON 响应走友好兜底 */ }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}

const CHAIN_STAGE_ORDER = ['understand', 'plan', 'gather', 'experts', 'critic', 'synthesize'];
const STANCE_LABELS: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'muted' }> = {
  accepted: { label: '接受质疑', variant: 'warning' },
  refuted: { label: '以证据反驳', variant: 'success' },
  needs_evidence: { label: '需补证', variant: 'danger' },
};

function stageSummary(stage: ChainStage, run: ChainRun): string {
  const out = stage.output ?? {};
  switch (stage.stage) {
    case 'understand': return run.understanding ? `${run.understanding.decision_label} · 关键词「${run.understanding.keyword}」· 缺失信息 ${run.understanding.missing_info.length} 项` : '';
    case 'plan': return `子问题 ${run.plan?.sub_questions.length ?? 0} 个${run.plan?.confirmed_by_user ? '（用户确认版）' : ''}`;
    case 'gather': return `证据 ${run.evidence.length} 条 · 工具调用 ${run.tool_calls.length} 次（成功 ${run.tool_calls.filter((t) => t.status === 'ok').length}）`;
    case 'experts': return `专家发现 ${run.findings.length} 条 · ${(out as { caliber_note?: string }).caliber_note ?? ''}`;
    case 'critic': return `质疑-回应 ${run.critic_pairs.length} 对`;
    case 'synthesize': return run.conclusion ? `结论：${run.conclusion.verdict_label} · 门槛${run.conclusion.gate.passed ? '通过' : '未通过'}` : '';
    default: return '';
  }
}

function fmtKeyValue(v: unknown): string {
  if (v == null) return '—';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
  if (typeof v === 'boolean') return v ? '是' : '否';
  return String(v);
}

// ---- 证据卡中文标签（deep2-rag）：与后端 knowledge.py 标签注册表逐项对齐；
// payload 携带 *_label 时优先使用 payload 标签（后端单一事实源）。
const EV_KEY_LABELS: Record<string, string> = {
  median: '中位价', p25: '价格25分位', p75: '价格75分位', min: '最低价', max: '最高价',
  total_score: '综合评分', verdict: '判定结论', margin_rate: '毛利率', unit_profit: '单件利润',
  priced_count: '带价样本数', price_cny: '价格（元）', sales: '销量', shop: '店铺', status: '状态',
  blank_bands: '价格空白带数', sparse_bands: '价格稀疏带数', top3_share: '头部三家占比',
  concentration_basis: '集中度口径', distinct_shops: '店铺数', voc_status: '评论洞察状态',
  velocity: '增长速度', heat: '热度', corroboration_score: '多源印证分', watchlist_matched: '命中关注词',
  top_brand: '头部品牌', top_sov: '头部品牌声量份额', brand_count: '品牌数', scene: '场景', steps: '要点条数',
  price_war_level: '价格战等级', low_price_density: '低价密度', return_rate_est: '预估退货率',
  seasonality: '季节性', cost_cny: '成本（元）', cost_basis: '成本口径',
};
const EV_KIND_LABELS: Record<string, string> = {
  price: '价格证据', selection: '选品候选', product: '商品样本', distribution: '价格分布',
  breakdown: '竞品拆解', hotspot: '热点', brand: '品牌声量', playbook: '经验手册', risk: '风险信号', cost: '成本测算',
};
const EV_TOOL_LABELS: Record<string, string> = {
  'selection.analyze': '选品分析', 'domestic_price.search': '国内价格检索',
  'selection_deep.price_distribution': '价格分布分析', 'analysis.competitor_breakdown': '竞品拆解',
  'watchlist.rank_hotspots': '关注热点排序', 'hotspots.list_hotspots': '热点榜单',
  'brands.list_brands': '品牌声量查询', 'knowledge.search': '知识库检索',
  'analysis.risk_analysis': '风险分析', 'merchant_config.calc_profit': '利润测算',
  'hotspots.match': '热点匹配', 'bilibili_demand.search': 'B站需求检索',
  'domestic_price.detail': '商品详情检索', 'selection.calc_profit': '利润测算', unknown: '取证工具',
};
const EV_PLATFORM_LABELS: Record<string, string> = {
  taobao: '淘宝', tmall: '天猫', jd: '京东', pinduoduo: '拼多多', douyin: '抖音',
  xiaohongshu: '小红书', '1688': '1688', amazon: '亚马逊', knowledge: '知识库',
  domestic: '国内', cross_border: '跨境', both: '通用', all: '全部',
};
const EV_DETAIL_LABELS: Record<string, string> = {
  price_band: '价格带', data_status: '数据状态', data_notes: '数据说明', candidate: '候选详情',
  price_note: '价格说明', summary_lines: '分布摘要', insufficient_note: '数据不足说明',
  buckets: '价格分桶', selling_points: '竞品卖点', histogram: '价格直方图', voc: '评论洞察',
  category: '类目', baseline_missing: '缺少历史基线', sources: '来源清单', brands: '品牌清单',
  steps: '经验要点', playbook_id: '经验编号', risk: '风险详情', cost_calc: '成本测算详情',
  caliber_note: '口径说明', count: '样本数', low: '下限', high: '上限', label: '区间', id: '编号',
  name: '名称', scores: '维度评分', verdict_reason: '判定理由', provenance: '数据溯源',
  missing_signals: '缺失信号', source: '来源', is_demo: '演示数据', fetched_at: '抓取时间',
  sample_count: '样本量', demand: '需求分', competition: '竞争分', margin: '毛利分', trend: '趋势分',
  risk_score: '风险分', sov: '声量份额', volume: '声量', sentiment: '情感倾向', reason: '说明',
  clusters: '主题聚类', review_count: '评论数', price_war: '价格战', return_risk: '退货风险',
  basis: '依据', estimated_rate: '预估退货率', level: '等级', profit: '利润测算',
  assumptions_missing: '缺失费率假设', price_basis: '价格口径', cost_detail: '成本明细',
  approval_status: '审批状态',
};
const EV_VALUE_LABELS: Record<string, string> = {
  go: '建议做', watch: '观察', no_go: '不建议做', insufficient_data: '数据不足', ok: '正常',
  available: '有评价数据', unavailable: '评价数据不可得', unknown: '不可评估', missing: '成本缺失',
  merchant_default: '默认成本（待确认）', demo_estimate: '演示估算', merchant_config: '商家成本配置',
  demo_only: '仅演示数据', real: '真实数据', brand_seed: '品牌种子库', rule: '规则引擎',
  unreachable_fallback: '上游不可达', pending_approval: '待审批', not_required: '无需审批', demo: '演示口径',
  selection: '选品', pricing: '定价', listing: '物料', support: '客服', launch: '开店', ops: '运营',
  compliance: '合规', general: '通用',
};
const EV_VALUE_TOKENS: Record<string, string> = {
  data: '数据', insufficient: '不足', real: '真实', demo: '演示', only: '仅', unknown: '未知',
  missing: '缺失', available: '可用', unavailable: '不可得', ok: '正常', fallback: '兜底',
  unreachable: '不可达', pending: '待处理', approval: '审批', required: '需要', not: '不',
  estimate: '估算', default: '默认', merchant: '商家', config: '配置', seed: '种子库', brand: '品牌',
  rule: '规则', count: '数量', rate: '率', score: '评分', price: '价格', cost: '成本', status: '状态', level: '等级',
  evidence: '证据', gap: '缺口', logic: '逻辑', support: '支撑', strong: '强', medium: '中', weak: '弱',
  high: '高', low: '低', critical: '严重', minor: '轻微', contradiction: '矛盾', stale: '过时',
  demand: '需求', competition: '竞争', margin: '毛利', trend: '趋势', risk: '风险', supply: '供给',
  sales: '销量', review: '评价', signal: '信号', signals: '信号', volume: '声量', sentiment: '情感',
};
const EV_RATE_KEYS = new Set(['margin_rate', 'top3_share', 'low_price_density', 'return_rate_est', 'top_sov', 'sov', 'estimated_rate']);
const EV_MONEY_KEYS = new Set(['median', 'p25', 'p75', 'min', 'max', 'price_cny', 'unit_profit', 'cost_cny']);

function hasCjk(s: string): boolean { return /[一-鿿]/.test(s); }

function evValueLabel(v: unknown): string {
  if (v == null) return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (typeof v === 'number') return fmtKeyValue(v);
  const s = String(v);
  if (EV_VALUE_LABELS[s]) return EV_VALUE_LABELS[s];
  if (hasCjk(s) || !/^[a-z0-9_.]+$/.test(s)) return s;
  return s.split(/[_.]/).filter(Boolean).map((p) => EV_VALUE_TOKENS[p] ?? '其他').join('') || s;
}

function evKeyLabel(ev: ChainEvidenceItem, k: string): string {
  return ev.key_number_labels?.[k] ?? EV_KEY_LABELS[k] ?? '其他指标';
}

function evKeyValue(k: string, v: unknown): string {
  if (typeof v === 'number') {
    if (EV_RATE_KEYS.has(k)) return percent(v);
    if (EV_MONEY_KEYS.has(k)) return `¥${fmtKeyValue(v)}`;
  }
  return evValueLabel(v);
}

function evKindLabel(ev: ChainEvidenceItem): string {
  return ev.kind_label ?? EV_KIND_LABELS[ev.kind] ?? '证据';
}

function evToolLabel(tool?: string, payloadLabel?: string): string {
  return payloadLabel ?? EV_TOOL_LABELS[tool ?? ''] ?? '取证工具';
}

function evPlatformLabel(ev: ChainEvidenceItem): string {
  if (ev.platform_label) return ev.platform_label;
  const parts = (ev.platform || '').split(',').map((p) => p.trim()).filter(Boolean)
    .map((p) => EV_PLATFORM_LABELS[p] ?? (hasCjk(p) ? p : '平台'));
  return parts.join('、') || '—';
}

function evSourceLabel(ev: ChainEvidenceItem): string {
  return ev.source_label ?? evValueLabel(ev.source || '');
}

function evDetailLabel(k: string): string {
  if (hasCjk(k)) return k;
  return EV_DETAIL_LABELS[k] ?? EV_KEY_LABELS[k] ?? '补充信息';
}

function DetailValue({ value }: { value: unknown }) {
  if (value == null) return <span>—</span>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span>无</span>;
    if (value.every((x) => x == null || typeof x !== 'object')) {
      return <span>{value.map((x) => evValueLabel(x)).join('；')}</span>;
    }
    return (
      <ul className="mt-1 space-y-1">
        {value.slice(0, 8).map((x, i) => (
          <li key={i} className="rounded bg-muted/40 px-2 py-1"><DetailValue value={x} /></li>
        ))}
        {value.length > 8 && <li>等共 {value.length} 项</li>}
      </ul>
    );
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return <span>无</span>;
    return (
      <dl className="mt-1 space-y-1">
        {entries.map(([k, v]) => (
          <div key={k} className="flex gap-2">
            <dt className="shrink-0 font-medium text-foreground">{evDetailLabel(k)}</dt>
            <dd className="min-w-0"><DetailValue value={v} /></dd>
          </div>
        ))}
      </dl>
    );
  }
  return <span>{evValueLabel(value)}</span>;
}

interface DeepTemplate { id: string; name: string; description: string; default_questions: string[]; evidence_checklist: { kind: string; description: string; standard: string; tool: string }[] }
interface AppliedTemplate { template_id: string; template_name: string; question: string; default_questions: string[]; plan_skeleton: { id: string; question: string; evidence_types: string[]; sources: string }[]; evidence_checklist: DeepTemplate['evidence_checklist'] }
interface ChainEvidence { id: string; kind: string; title: string; source: string; platform: string; url: string; fetched_at?: string | null; is_demo: boolean; tool: string; confidence_contribution: number }
interface ChainClaim { id: string; kind: string; agent: string; text: string; speculated: boolean; support_level: string; evidence_ids: string[]; evidence: ChainEvidence[] }
interface EvidenceChain { conclusion: { text: string; confidence_score?: number | null; confidence_level?: string | null }; claims: ChainClaim[]; edges: { from: string; to: string; relation: string }[]; summary: { claim_count: number; cited_claim_count: number; coverage: number; evidence_count: number; cited_evidence_count: number; orphan_evidence_ids: string[]; source_counts: Record<string, number>; contribution_basis: string } }
interface SensPoint { x: number; unit_profit: number; margin_rate: number; verdict: string; robustness: number }
interface SensVariable { label: string; points: SensPoint[]; flip_points: { from_x: number; to_x: number; from_verdict: string; to_verdict: string }[]; flip_zone: { x_min: number; x_max: number } | null; flip_summary: string }
interface SensitivityChart { base: { price: number; cost: number; return_rate: number; unit_profit: number; margin_rate: number; verdict: string }; breakeven_price: number | null; base_confidence: number; variables: Record<string, SensVariable>; verdict_basis: string; robustness_note: string }

const TOOL_BY_KIND: Record<string, string> = { product: 'domestic_price.search', price: 'domestic_price.search', hotspot: 'hotspots.match', demand: 'bilibili_demand.search', playbook: 'knowledge.search', review: 'domestic_price.detail' };

const FALLBACK_TEMPLATES: DeepTemplate[] = [
  { id: 'category_entry', name: '类目进入', description: '判断一个类目现在能不能进：趋势、价格带空白、头部壁垒、利润垫与退货翻转点。', default_questions: ['{keyword}现在入场晚不晚，预算1万元先做国内还是跨境？', '{keyword}这个类目现在还能进吗，头部竞争有多强？', '{keyword}入场的话利润空间够不够，退货率多高会翻车？'], evidence_checklist: [{ kind: 'product', description: '真实商品样本（带价）', standard: '≥20 个带价样本', tool: 'domestic_price.search' }, { kind: 'hotspot', description: '类目相关热点与速度', standard: '≥2 个独立来源佐证', tool: 'hotspots.match' }, { kind: 'playbook', description: '入场/合规经验条目', standard: '≥1 条相关 playbook', tool: 'knowledge.search' }] },
  { id: 'competitor_compare', name: '竞品对比', description: '拆竞品：价格分层、卖点差异、头部集中度、评价痛点与可切入的缝隙。', default_questions: ['{keyword}的竞品都在卖多少钱，卖点有什么差异？', '{keyword}头部店铺集中度多高，新店还有没有缝隙？', '{keyword}竞品评价里用户最常抱怨什么？'], evidence_checklist: [{ kind: 'product', description: '竞品真实商品样本', standard: '≥20 个带价样本', tool: 'domestic_price.search' }, { kind: 'review', description: '竞品评价原文', standard: '≥10 条，不可得时明示', tool: 'domestic_price.detail' }] },
  { id: 'price_war', name: '价格战', description: '评估价格战烈度与跟价底线：低价密度、盈亏平衡价、成本/退货翻转点。', default_questions: ['{keyword}现在价格战打得有多凶，降到多少钱就没利润？', '{keyword}低价区商品占比多高，要不要跟价？', '{keyword}退货率涨到多少这门生意就不能做了？'], evidence_checklist: [{ kind: 'product', description: '真实商品样本（带价）', standard: '≥20 个带价样本', tool: 'domestic_price.search' }, { kind: 'profit', description: '敏感度三变量（售价/成本/退货率）', standard: '给出翻转点', tool: 'selection.calc_profit' }] },
];

function deriveChainLocally(result: AnalysisResult): EvidenceChain {
  const evById = new Map(result.evidence.map((e) => [e.id, e]));
  const claims = result.claims.length ? result.claims : result.experts.flatMap((e) => e.claims.map((c) => ({ ...c, expert: e.expert })));
  const cited: string[] = [];
  claims.forEach((c) => c.evidence_ids.forEach((id) => { if (evById.has(id) && !cited.includes(id)) cited.push(id); }));
  const weights = new Map(cited.map((id) => [id, evById.get(id)?.is_demo ? 0.25 : 1.0]));
  const totalW = [...weights.values()].reduce((a, b) => a + b, 0) || 1;
  const chainClaims: ChainClaim[] = claims.map((c, i) => {
    const evs: ChainEvidence[] = c.evidence_ids.filter((id) => evById.has(id)).map((id) => {
      const e = evById.get(id)!;
      return { id: e.id, kind: e.kind, title: e.title, source: e.source, platform: e.platform, url: e.url, fetched_at: e.fetched_at, is_demo: e.is_demo, tool: TOOL_BY_KIND[e.kind] ?? 'unknown', confidence_contribution: Math.round(((weights.get(id) ?? 0) / totalW) * 10000) / 10000 };
    });
    const speculated = Boolean(c.speculative) || evs.length === 0;
    return { id: `claim-${i + 1}`, kind: '', agent: c.expert ?? '专家', text: c.text, speculated, support_level: speculated ? 'speculated' : evs.every((e) => !e.is_demo) ? 'supported' : 'partial', evidence_ids: evs.map((e) => e.id), evidence: evs };
  });
  const sourceCounts: Record<string, number> = {};
  result.evidence.forEach((e) => { sourceCounts[e.source] = (sourceCounts[e.source] ?? 0) + 1; });
  return {
    conclusion: { text: result.conclusion, confidence_score: result.confidence.score, confidence_level: result.confidence.level },
    claims: chainClaims,
    edges: chainClaims.flatMap((c) => c.evidence_ids.map((to) => ({ from: c.id, to, relation: 'cites' }))),
    summary: { claim_count: chainClaims.length, cited_claim_count: chainClaims.filter((c) => c.evidence_ids.length).length, coverage: chainClaims.length ? chainClaims.filter((c) => c.evidence_ids.length).length / chainClaims.length : 0, evidence_count: result.evidence.length, cited_evidence_count: cited.length, orphan_evidence_ids: result.evidence.filter((e) => !cited.includes(e.id)).map((e) => e.id), source_counts: sourceCounts, contribution_basis: '被引用证据权重：真实 1.0 / 演示 0.25，贡献为权重占比（前端本地派生）' },
  };
}

function clientMarkdown(result: AnalysisResult, chain: EvidenceChain | null): string {
  const lines = [`# 深度分析报告：${result.question}`, '', `- 分析 ID：${result.id}｜置信度：${result.confidence.score}（${result.confidence.level}）`, '', '## 结论', '', result.conclusion, '', '## 证据链', ''];
  (chain?.claims ?? []).forEach((c) => {
    lines.push(`### [${AGENT_LABELS[c.agent] ?? '专家'}] ${c.text}`, `- 支撑等级：${evValueLabel(c.support_level)}`);
    c.evidence.forEach((e) => lines.push(`  - ${e.id}《${e.title}》来源 ${evValueLabel(e.source)}/${evPlatformLabel({ platform: e.platform } as ChainEvidenceItem)}，工具 ${evToolLabel(e.tool)}，置信贡献 ${(e.confidence_contribution * 100).toFixed(1)}%${e.is_demo ? '（演示）' : ''}`));
    lines.push('');
  });
  lines.push('## Critic 质疑', '');
  result.critic.forEach((c) => lines.push(`- [${evValueLabel(c.severity)}/${evValueLabel(c.issue_type)}] ${c.target_claim}：${c.detail}${c.resolved ? '（已解决）' : '（未解决）'}`));
  lines.push('', '## 下一步行动', '');
  result.next_actions.forEach((a, i) => lines.push(`${i + 1}. ${a}`));
  lines.push('', '---', '由 CommercePilot 本地生成。');
  return lines.join('\n');
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}
const AGENT_FLOW = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Critic', 'Reporter'];

const EVENT_META: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'danger' | 'muted' }> = {
  plan: { label: '调查计划', variant: 'info' },
  tool_call: { label: '取证', variant: 'info' },
  tool_audit: { label: '工具审计', variant: 'warning' },
  judgment: { label: '专家判断', variant: 'success' },
  critic_challenge: { label: 'Critic 质疑', variant: 'danger' },
  response: { label: '回应质疑', variant: 'warning' },
  decision: { label: '决策', variant: 'info' },
  replan: { label: '重规划', variant: 'warning' },
  skill_loaded: { label: 'Skill 加载', variant: 'muted' },
  context_assembled: { label: '上下文组装', variant: 'muted' },
};

function AgentStrip({ activeAgent, doneAgents }: { activeAgent: string | null; doneAgents: Set<string> }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {AGENT_FLOW.map((agent, index) => {
        const active = activeAgent === agent;
        const done = doneAgents.has(agent);
        return (
          <span key={agent} className="flex items-center gap-2">
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm font-medium transition-colors ${active ? 'border-primary bg-blue-50 text-primary' : done ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'bg-background text-muted-foreground'}`}>
              <span className={`h-2 w-2 rounded-full ${active ? 'animate-pulse bg-primary' : done ? 'bg-emerald-500' : 'bg-slate-300'}`} />
              {agent} · {AGENT_LABELS[agent] ?? agent}
            </span>
            {index < AGENT_FLOW.length - 1 && <span className="h-px w-4 bg-border" />}
          </span>
        );
      })}
    </div>
  );
}

const CONFIDENCE_LABELS: Record<string, string> = {
  evidence_volume: '证据量',
  source_diversity: '来源多样性',
  real_ratio: '真实数据占比',
  sample_adequacy: '样本充足度',
  challenge_penalty: '质疑扣分',
  corroboration: '佐证强度',
  counter_evidence: '反证压力',
  calibration: '校准度',
};

function confidenceLabel(key: string, label: string) {
  return CONFIDENCE_LABELS[key] ?? CONFIDENCE_LABELS[label] ?? (hasCjk(label) ? label : '其他构成');
}

function polishConclusion(text: string) {
  return text
    .replaceAll('unknown', '未知')
    .replaceAll('判定 go', '判定：建议做')
    .replaceAll('判定 watch', '判定：观察')
    .replaceAll('判定 no_go', '判定：不建议做');
}

function EvidenceChainGraph({ chain, selectedClaim, onSelect }: { chain: EvidenceChain; selectedClaim: string; onSelect: (id: string) => void }) {
  const citedEvidence: ChainEvidence[] = [];
  chain.claims.forEach((c) => c.evidence.forEach((e) => { if (!citedEvidence.some((x) => x.id === e.id)) citedEvidence.push(e); }));
  const shownEvidence = citedEvidence.slice(0, 24);
  const evY = new Map(shownEvidence.map((e, i) => [e.id, 56 + i * 34]));
  const claimY = new Map<string, number>();
  chain.claims.forEach((c, i) => {
    const ys = c.evidence_ids.map((id) => evY.get(id)).filter((v): v is number => v != null);
    claimY.set(c.id, ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 56 + i * 34);
  });
  const height = Math.max(120, 56 + Math.max(shownEvidence.length, chain.claims.length) * 34 + 16);
  const trunc = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}…` : s);
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 920 ${height}`} className="min-w-[720px] w-full" role="img" aria-label="证据链连线图">
        <text x={10} y={20} fontSize={12} fill="#475467">专家断言（点击高亮证据）</text>
        <text x={610} y={20} fontSize={12} fill="#475467">证据条目（置信贡献）</text>
        {chain.claims.map((c) => c.evidence_ids.filter((id) => evY.has(id)).map((eid) => {
          const y1 = claimY.get(c.id) ?? 56; const y2 = evY.get(eid) ?? 56;
          const active = !selectedClaim || selectedClaim === c.id;
          return <path key={`${c.id}-${eid}`} d={`M 300 ${y1} C 450 ${y1}, 460 ${y2}, 600 ${y2}`} fill="none" stroke={selectedClaim === c.id ? '#175cd3' : '#98a2b3'} strokeWidth={selectedClaim === c.id ? 2.5 : 1.2} opacity={active ? 0.9 : 0.12} />;
        }))}
        {chain.claims.map((c) => {
          const y = claimY.get(c.id) ?? 56;
          const active = selectedClaim === c.id;
          return (
            <g key={c.id} onClick={() => onSelect(active ? '' : c.id)} className="cursor-pointer">
              <rect x={10} y={y - 15} width={290} height={30} rx={6} fill={active ? '#eff4ff' : '#ffffff'} stroke={c.speculated ? '#dc6803' : active ? '#175cd3' : '#d0d5dd'} strokeDasharray={c.speculated ? '4 3' : undefined} />
              <text x={18} y={y + 4} fontSize={11} fill="#1a202c">{trunc(`[${AGENT_LABELS[c.agent] ?? '专家'}] ${c.text}`, 30)}{c.speculated ? '（推测）' : ''}</text>
            </g>
          );
        })}
        {shownEvidence.map((e) => {
          const y = evY.get(e.id) ?? 56;
          const linked = !selectedClaim || chain.claims.find((c) => c.id === selectedClaim)?.evidence_ids.includes(e.id);
          return (
            <g key={e.id} opacity={linked ? 1 : 0.25}>
              <rect x={600} y={y - 14} width={310} height={28} rx={6} fill={e.is_demo ? '#fff4e5' : '#ecfdf3'} stroke="#d0d5dd" />
              <text x={608} y={y + 4} fontSize={11} fill="#1a202c">{trunc(`${e.title || e.id}`, 22)} · {(e.confidence_contribution * 100).toFixed(1)}%{e.is_demo ? ' 演示' : ''}</text>
            </g>
          );
        })}
      </svg>
      <p className="mt-1 text-xs text-muted-foreground">
        覆盖 {chain.summary.cited_claim_count}/{chain.summary.claim_count} 条断言有引用；未被引用证据 {chain.summary.orphan_evidence_ids.length} 条
        {citedEvidence.length > shownEvidence.length ? `；图示前 ${shownEvidence.length} 条被引用证据，其余见下表` : ''}。{chain.summary.contribution_basis}
      </p>
    </div>
  );
}

export default function AnalysisStudio({
  market,
  seed,
  onSelection,
  onListing,
}: {
  market: string;
  seed: AnalysisSeed;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  onListing: (category: string, market?: string, budget?: number, autoStart?: boolean) => void;
}) {
  const [question, setQuestion] = useState(seed.question);
  const [questionError, setQuestionError] = useState('');
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [transport, setTransport] = useState<'idle' | 'running' | 'sse' | 'polling' | 'replay'>('idle');
  const [replayIndex, setReplayIndex] = useState(0);
  const [followup, setFollowup] = useState('');
  const [followupError, setFollowupError] = useState('');
  const [busy, setBusy] = useState('');
  // 深度分析增强状态
  const [templates, setTemplates] = useState<DeepTemplate[]>(FALLBACK_TEMPLATES);
  const [templateSource, setTemplateSource] = useState<'server' | 'fallback'>('fallback');
  const [selectedTemplate, setSelectedTemplate] = useState<string>('');
  const [templateKeyword, setTemplateKeyword] = useState('');
  const [appliedTemplate, setAppliedTemplate] = useState<AppliedTemplate | null>(null);
  const [deepChain, setDeepChain] = useState<EvidenceChain | null>(null);
  const [deepChart, setDeepChart] = useState<SensitivityChart | null>(null);
  const [deepNote, setDeepNote] = useState('');
  const [sensVar, setSensVar] = useState<'price' | 'cost' | 'return_rate'>('price');
  const [selectedClaim, setSelectedClaim] = useState<string>('');
  const replayTimer = useRef<number | null>(null);
  const unsubscribeRef = useRef<(() => void) | null>(null);
  // 六阶段深度链条状态
  const [mode, setMode] = useState<'deep' | 'quick'>('deep');
  const [chainBudget, setChainBudget] = useState('10000');
  const [chainPlan, setChainPlan] = useState<{ understanding: ChainUnderstanding; plan: ChainPlan } | null>(null);
  const [editableSubs, setEditableSubs] = useState<ChainSubQuestion[]>([]);
  const [newSubText, setNewSubText] = useState('');
  const [planBusy, setPlanBusy] = useState(false);
  const [chainRun, setChainRun] = useState<ChainRun | null>(null);
  const [chainRunId, setChainRunId] = useState('');
  const [chainError, setChainError] = useState('');
  const [expandedEv, setExpandedEv] = useState<Record<string, boolean>>({});
  const [highlightEv, setHighlightEv] = useState('');
  const [chainHistory, setChainHistory] = useState<ChainRunSummary[]>([]);
  const [nowTick, setNowTick] = useState(Date.now());
  const chainPollRef = useRef<number | null>(null);
  const chainRunning = Boolean(chainRunId) && (!chainRun || ['running', 'pending'].includes(chainRun.status));

  // 自主循环（deep2-loop）状态：与六阶段链条并行可选的推理路径
  const [loopRun, setLoopRun] = useState<LoopRunData | null>(null);
  const [loopRunId, setLoopRunId] = useState('');
  const [loopError, setLoopError] = useState('');
  const [loopBusy, setLoopBusy] = useState(false);
  const loopRunning = Boolean(loopRunId) && (!loopRun || loopRun.status === 'running');

  const startLoopRun = useCallback(async () => {
    const q = question.trim();
    if (q.length < 6) { setLoopError('问题至少 6 个字'); return; }
    setLoopBusy(true);
    setLoopError('');
    try {
      const started = await loopFetch<{ run_id: string }>('/api/loop/analysis/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: q, market: 'both', budget_cny: Number(chainBudget) || 10000, wait: false }),
      });
      setLoopRun(null);
      setLoopRunId(started.run_id);
      toast.success('自主循环已启动，正在逐轮取证与反思');
    } catch (err) {
      setLoopError(friendlyError(err, '自主循环启动失败，请稍后重试'));
    } finally {
      setLoopBusy(false);
    }
  }, [question, chainBudget]);

  // deep2-dynamic：SSE loop.round 到达时立即拉取最新轮次（轮询兜底保留）。
  const loopPollRef = useRef<(() => Promise<void>) | null>(null);
  useLiveEvent('loop.round', () => { void loopPollRef.current?.(); });

  // 循环轮询：以服务端轮次状态为准
  useEffect(() => {
    if (!loopRunId) return undefined;
    let cancelled = false;
    const poll = async () => {
      try {
        const run = await loopFetch<LoopRunData>(`/api/loop/runs/${encodeURIComponent(loopRunId)}`);
        if (cancelled) return;
        setLoopRun(run);
        if (run.status !== 'running') {
          setLoopRunId('');
          if (run.status === 'completed') toast.success('自主循环已完成');
          else if (run.status === 'blocked_by_critic') toast.success('自主循环已结束：结论被 Critic 门禁拦截');
          else setLoopError('自主循环执行失败，可重试');
        }
      } catch (err) {
        if (!cancelled) console.warn('[loop] poll failed:', err);
      }
    };
    loopPollRef.current = poll;
    void poll();
    const t = window.setInterval(() => void poll(), 1500);
    return () => { cancelled = true; loopPollRef.current = null; window.clearInterval(t); };
  }, [loopRunId]);

  const stopReplay = useCallback(() => {
    if (replayTimer.current) window.clearInterval(replayTimer.current);
    replayTimer.current = null;
  }, []);

  const playTrace = useCallback((events: TraceEvent[]) => {
    stopReplay();
    setTrace(events);
    setTransport('replay');
    setReplayIndex(0);
    if (!events.length) return;
    replayTimer.current = window.setInterval(() => {
      setReplayIndex((index) => {
        if (index >= events.length) {
          stopReplay();
          return index;
        }
        return index + 1;
      });
    }, 450);
  }, [stopReplay]);

  const attachLive = useCallback((analysis: AnalysisResult) => {
    if (!analysis.id || !['running', 'pending'].includes(analysis.status)) return;
    setTransport('sse');
    unsubscribeRef.current?.();
    unsubscribeRef.current = subscribeAnalysisEvents(analysis.id, {
      onEvent: (event) => setTrace((current) => current.some((item) => item.id === event.id) ? current : [...current, event]),
      onFallback: () => {
        setTransport('polling');
        const poll = async () => {
          try {
            const next = await api.getAnalysis(analysis.id);
            setResult(next);
            if (['running', 'pending'].includes(next.status)) window.setTimeout(() => void poll(), 3000);
            else {
              const events = await api.getTrace(analysis.id).catch(() => [] as TraceEvent[]);
              playTrace(events);
            }
          } catch {
            // 轮询失败时保留当前结果，用户可手动刷新。
          }
        };
        void poll();
      },
    });
  }, [playTrace]);

  const start = useCallback(async (nextQuestion: string) => {
    if (nextQuestion.trim().length < 6) {
      setQuestionError('问题至少 6 个字，请写清品类、市场或预算约束');
      return;
    }
    setQuestionError('');
    setRunning(true);
    setError('');
    setTransport('running');
    setResult(null);
    setTrace([]);
    setReplayIndex(0);
    setDeepChain(null);
    setDeepChart(null);
    setSelectedClaim('');
    try {
      let analysis: AnalysisResult;
      if (selectedTemplate) {
        try {
          const resp = await deepFetch('/api/analysis/deep/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: nextQuestion.trim(), market, template_id: selectedTemplate }) });
          if (!resp.ok) throw new Error('深度分析启动失败，请稍后重试');
          analysis = normalizeAnalysis(await resp.json(), nextQuestion.trim());
          setDeepNote('');
        } catch {
          setDeepNote('模板子问题暂未并入调查计划，已按普通方式启动（模板仅填充问题）。');
          analysis = await api.startAnalysis(nextQuestion.trim(), market);
        }
      } else {
        analysis = await api.startAnalysis(nextQuestion.trim(), market);
      }
      setResult(analysis);
      if (['running', 'pending'].includes(analysis.status)) {
        attachLive(analysis);
      } else {
        const events = analysis.id ? await api.getTrace(analysis.id).catch(() => [] as TraceEvent[]) : [];
        playTrace(events);
      }
      toast.success('快速初筛已完成（深度结论请走六阶段链条）');
    } catch (err) {
      setError(friendlyError(err, '快速初筛失败'));
      setTransport('idle');
    } finally {
      setRunning(false);
    }
  }, [attachLive, market, playTrace, selectedTemplate]);

  // ---- 六阶段深度链条：计划生成 / 确认执行 / 真实轮询 ----
  const genChainPlan = useCallback(async (nextQuestion: string) => {
    if (nextQuestion.trim().length < 6) {
      setQuestionError('问题至少 6 个字，请写清品类、市场或预算约束');
      return;
    }
    setQuestionError('');
    setPlanBusy(true);
    setChainError('');
    try {
      const data = await chainFetch<{ understanding: ChainUnderstanding; plan: ChainPlan }>('/api/analysis/chain/plan', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: nextQuestion.trim(), market, budget_cny: Number(chainBudget) || 10000 }),
      });
      setChainPlan(data);
      setEditableSubs(data.plan.sub_questions);
      setChainRun(null);
      setChainRunId('');
      toast.success('调查计划已生成，请确认或编辑子问题后执行');
    } catch (err) {
      setChainError(friendlyError(err, '调查计划生成失败，请稍后重试'));
    } finally {
      setPlanBusy(false);
    }
  }, [chainBudget, market]);

  const loadChainHistory = useCallback(async () => {
    try {
      const data = await chainFetch<{ runs: ChainRunSummary[] }>('/api/analysis/chain/runs?limit=10');
      setChainHistory(data.runs ?? []);
    } catch { /* 历史加载失败不打扰主流程 */ }
  }, []);

  const startChainRun = useCallback(async () => {
    if (!editableSubs.length) {
      setChainError('确认计划至少保留 1 个子问题');
      return;
    }
    setChainError('');
    setPlanBusy(true);
    try {
      const started = await chainFetch<{ run_id: string; status: string }>('/api/analysis/chain/start', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question: question.trim(), market, budget_cny: Number(chainBudget) || 10000,
          sub_questions: editableSubs, decision_type: chainPlan?.understanding.decision_type,
        }),
      });
      setChainRun(null);
      setChainRunId(started.run_id);
      setExpandedEv({});
      setHighlightEv('');
      toast.success('深度链条已启动，正在逐阶段执行');
    } catch (err) {
      setChainError(friendlyError(err, '深度链条启动失败，请稍后重试'));
    } finally {
      setPlanBusy(false);
    }
  }, [chainBudget, chainPlan, editableSubs, market, question]);

  const openChainHistory = useCallback(async (runId: string) => {
    setChainError('');
    try {
      const run = await chainFetch<ChainRun>(`/api/analysis/chain/${encodeURIComponent(runId)}`);
      setChainRun(run);
      setChainRunId(run.status === 'running' ? runId : '');
      if (run.plan) setEditableSubs(run.plan.sub_questions);
      if (run.understanding && run.plan) setChainPlan({ understanding: run.understanding, plan: run.plan });
      setQuestion(run.question);
    } catch (err) {
      setChainError(friendlyError(err, '历史链条加载失败'));
    }
  }, []);

  // 真实轮询：以服务端阶段状态为准，禁止假进度
  useEffect(() => {
    if (!chainRunId) return undefined;
    let cancelled = false;
    const poll = async () => {
      try {
        const run = await chainFetch<ChainRun>(`/api/analysis/chain/${encodeURIComponent(chainRunId)}`);
        if (cancelled) return;
        setChainRun(run);
        if (['completed', 'failed'].includes(run.status)) {
          setChainRunId('');
          void loadChainHistory();
          if (run.status === 'completed') toast.success('深度链条已完成');
          else setChainError('深度链条执行失败：某阶段未跑完，可重新生成计划后重试');
        }
      } catch (err) {
        if (!cancelled) console.warn('[chain] poll failed:', err);
      }
    };
    void poll();
    chainPollRef.current = window.setInterval(() => void poll(), 1500);
    return () => {
      cancelled = true;
      if (chainPollRef.current) window.clearInterval(chainPollRef.current);
    };
  }, [chainRunId, loadChainHistory]);

  // 运行中阶段的真实已用时计时（非进度条）
  useEffect(() => {
    if (!chainRunning) return undefined;
    const t = window.setInterval(() => setNowTick(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [chainRunning]);

  useEffect(() => { void loadChainHistory(); }, [loadChainHistory]);

  const updateSub = (id: string, text: string) => setEditableSubs((subs) => subs.map((s) => (s.id === id ? { ...s, question: text } : s)));
  const removeSub = (id: string) => setEditableSubs((subs) => subs.filter((s) => s.id !== id));
  const addSub = () => {
    const text = newSubText.trim();
    if (text.length < 4) { setChainError('新增子问题至少 4 个字'); return; }
    setChainError('');
    setEditableSubs((subs) => [...subs, {
      id: `sq-custom-${Date.now()}`, question: text,
      evidence_needed: ['真实商品样本（标题/价格/店铺/平台）', '知识库经验条目（入场/定价/合规）'],
      evidence_types: ['product', 'playbook'],
      tools: [{ name: 'selection.analyze', description: '选品数据（真实商品搜索+候选评分）' }, { name: 'knowledge.search', description: '知识库 playbook 检索' }],
      evidence_standard: { min_real_samples: 20, min_independent_sources: 2 },
      rationale: '用户新增子问题',
    }]);
    setNewSubText('');
  };
  const focusEvidence = (id: string) => {
    setHighlightEv(id);
    setExpandedEv((prev) => ({ ...prev, [id]: true }));
    window.setTimeout(() => document.getElementById(`chain-ev-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50);
  };

  // 模板库加载（服务端优先，失败回退内置模板并明示）
  useEffect(() => {
    void (async () => {
      try {
        const resp = await deepFetch('/api/analysis/deep/templates');
        if (!resp.ok) throw new Error(statusFriendlyMessage(resp.status));
        const data = (await resp.json()) as { templates: DeepTemplate[] };
        if (data.templates?.length) { setTemplates(data.templates); setTemplateSource('server'); }
      } catch { /* 保持 fallback 模板，UI 明示 */ }
    })();
  }, []);

  // 结果就绪后拉取证据链与敏感度图表（失败本地派生并明示）
  useEffect(() => {
    if (!result?.id || ['running', 'pending'].includes(result.status)) return;
    let cancelled = false;
    void (async () => {
      try {
        const [chainResp, chartResp] = await Promise.all([
          deepFetch(`/api/analysis/deep/${encodeURIComponent(result.id)}/evidence-chain`),
          deepFetch(`/api/analysis/deep/${encodeURIComponent(result.id)}/sensitivity-chart`),
        ]);
        if (!chainResp.ok || !chartResp.ok) throw new Error('深度数据暂时不可用');
        const chainData = (await chainResp.json()) as { evidence_chain: EvidenceChain };
        const chartData = (await chartResp.json()) as { sensitivity_chart: SensitivityChart | null };
        if (cancelled) return;
        setDeepChain(chainData.evidence_chain);
        setDeepChart(chartData.sensitivity_chart);
      } catch {
        if (cancelled) return;
        setDeepChain(deriveChainLocally(result));
        setDeepNote((prev) => prev || '证据链已按断言引用本地整理，敏感度仅展示售价曲线。');
      }
    })();
    return () => { cancelled = true; };
  }, [result]);

  const applyTemplateUi = async (templateId: string) => {
    setSelectedTemplate(templateId);
    const kw = templateKeyword.trim();
    const tpl = templates.find((t) => t.id === templateId);
    if (!tpl) return;
    try {
      const resp = await deepFetch(`/api/analysis/deep/templates/${encodeURIComponent(templateId)}/apply`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ keyword: kw, market }) });
      if (!resp.ok) throw new Error(statusFriendlyMessage(resp.status));
      const applied = (await resp.json()) as AppliedTemplate;
      setAppliedTemplate(applied);
      setQuestion(applied.question);
      setQuestionError('');
    } catch {
      const fill = (q: string) => q.replaceAll('{keyword}', kw || '该品类');
      const applied: AppliedTemplate = { template_id: tpl.id, template_name: tpl.name, question: fill(tpl.default_questions[0]), default_questions: tpl.default_questions.map(fill), plan_skeleton: [], evidence_checklist: tpl.evidence_checklist };
      setAppliedTemplate(applied);
      setQuestion(applied.question);
      setQuestionError('');
    }
  };

  const exportReport = async (format: 'md' | 'html' | 'pdf') => {
    if (!result) return;
    setBusy(`export-${format}`);
    try {
      const resp = await deepFetch(`/api/analysis/deep/${encodeURIComponent(result.id)}/export?format=${format}`);
      if (!resp.ok) throw new Error(statusFriendlyMessage(resp.status));
      downloadBlob(await resp.blob(), `analysis-${result.id}.${format}`);
      toast.success(format === 'pdf' ? 'PDF 已导出（纯文本排版，内置 CJK 字体引用）' : '报告已导出');
    } catch {
      if (format === 'md') {
        downloadBlob(new Blob([clientMarkdown(result, deepChain)], { type: 'text/markdown;charset=utf-8' }), `analysis-${result.id}.md`);
        toast.success('已本地生成 Markdown（导出说明已写入文件）');
      } else if (format === 'html') {
        const md = clientMarkdown(result, deepChain);
        const html = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>深度分析报告</title><style>body{font-family:sans-serif;max-width:860px;margin:24px auto;line-height:1.7}pre{white-space:pre-wrap}@media print{@page{margin:16mm}}</style></head><body><pre>${md.replaceAll('&', '&amp;').replaceAll('<', '&lt;')}</pre></body></html>`;
        downloadBlob(new Blob([html], { type: 'text/html;charset=utf-8' }), `analysis-${result.id}.html`);
        toast.success('已本地生成 HTML 打印版');
      } else {
        toast.error('PDF 导出暂不可用；可先导出 HTML 打印版另存 PDF');
      }
    } finally {
      setBusy('');
    }
  };

  useEffect(() => {
    setQuestion(seed.question);
    if (seed.nonce > 0) { setMode('deep'); void genChainPlan(seed.question); }
    // seed.nonce 是跨页跳转触发器：进入深度链条并生成调查计划（确认后执行）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed.nonce]);

  useEffect(() => () => {
    stopReplay();
    unsubscribeRef.current?.();
  }, [stopReplay]);

  const submitFollowup = async () => {
    if (!result) return;
    if (followup.trim().length < 4) {
      setFollowupError('追问至少 4 个字');
      return;
    }
    setFollowupError('');
    setBusy('followup');
    try {
      const next = await api.followupAnalysis(result.id, followup.trim(), result);
      setResult(next.result);
      playTrace(next.trace);
      setFollowup('');
      toast.success('追问分析已更新');
    } catch (err) {
      toast.error(friendlyError(err, '追问失败'));
    } finally {
      setBusy('');
    }
  };

  const refreshTrace = async () => {
    if (!result?.id) return;
    setBusy('trace');
    try {
      const events = await api.getTrace(result.id);
      playTrace(events);
    } catch (err) {
      toast.error(friendlyError(err, '轨迹加载失败'));
    } finally {
      setBusy('');
    }
  };

  const visibleTrace = transport === 'replay' ? trace.slice(0, replayIndex) : trace;
  const activeAgent = running ? AGENT_FLOW[Math.floor(Date.now() / 1200) % AGENT_FLOW.length] : visibleTrace[visibleTrace.length - 1]?.agent ?? null;
  const doneAgents = useMemo(() => new Set(visibleTrace.map((event) => event.agent)), [visibleTrace]);
  const evidenceById = useMemo(() => new Map((result?.evidence ?? []).map((item) => [item.id, item])), [result]);
  const sensitivityData = result?.sensitivity?.series?.map((point) => ({ price: point.price, unit_profit: point.unit_profit, margin_rate: point.margin_rate })) ?? [];

  const evidenceColumns: ColumnDef<AnalysisEvidence, unknown>[] = [
    {
      accessorKey: 'title',
      header: '证据',
      size: 320,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.id} · {row.original.kind}{row.original.value ? ` · ${row.original.value}` : ''}</span>
        </span>
      ),
    },
    { accessorKey: 'source', header: '来源', size: 140 },
    { accessorKey: 'platform', header: '平台', size: 120 },
    { accessorKey: 'fetched_at', header: '抓取时间', size: 170, cell: ({ row }) => fmtTime(row.original.fetched_at) },
    { id: 'provenance', header: '数据来源', size: 110, enableSorting: false, cell: ({ row }) => <ProvenanceBadge item={row.original} /> },
    {
      accessorKey: 'url',
      header: '链接',
      size: 90,
      enableSorting: false,
      cell: ({ row }) => row.original.url && row.original.url !== '#' ? <a className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline" href={row.original.url} target="_blank" rel="noreferrer">打开 <ExternalLink className="h-3.5 w-3.5" /></a> : '—',
    },
  ];

  return (
    <PageShell
      title="深度分析"
      description="六阶段真实调查链：任务理解→调查计划（可编辑确认）→逐工具取证→多专家分析→Critic 质疑→带硬门槛的结论合成。快速初筛为旧规则路径，仅供初筛。"
      breadcrumb={['Agent 团队中心', '深度分析']}
      workflow="输入经营问题 → 生成并确认调查计划 → 看六阶段真实执行 → 按结论行动清单去选品或上架"
      extra={mode === 'quick' && result ? <Button variant="outline" disabled={busy === 'trace'} onClick={() => void refreshTrace()}><RefreshCw /> 回放轨迹</Button> : undefined}
    >
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <SegmentedControl value={mode} onChange={setMode} options={[
          { value: 'deep', label: '深度分析（六阶段链条）' },
          { value: 'quick', label: '快速初筛' },
        ]} />
        <span className="text-xs text-muted-foreground">
          {mode === 'deep' ? '深度结论只认链条硬门槛：独立来源 ≥2、Critic 跑完、带价样本达标，否则结论为「证据不足」。' : '快速初筛：规则快速路径同步出结果，未经计划确认与硬门槛校验，不得冒充深度结论。'}
        </span>
      </div>

      {mode === 'deep' && (
        <div className="space-y-4">
          <SectionCard title="经营问题" description="先生成调查计划：系统会复述问题、识别决策类型并列出子问题与拟调用工具，你可编辑确认后再执行">
            <div className="space-y-4">
              <FormField label="经营问题" error={questionError} hint={`${question.length}/240`}>
                <Textarea value={question} maxLength={240} rows={3} onChange={(event) => setQuestion(event.target.value)} placeholder="例如：车载收纳现在入场晚不晚，预算 1 万元先做国内还是跨境？" />
              </FormField>
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-2 text-sm text-muted-foreground">
                  预算（元）
                  <input className="h-9 w-28 rounded-md border bg-background px-2 text-sm text-foreground" inputMode="numeric" value={chainBudget} onChange={(e) => setChainBudget(e.target.value.replace(/[^0-9]/g, ''))} />
                </label>
                <Button disabled={planBusy || chainRunning} onClick={() => void genChainPlan(question)}><Play /> {planBusy ? '生成中…' : '生成调查计划'}</Button>
                {EXAMPLES.map((example) => (
                  <Button key={example} variant="outline" size="sm" disabled={planBusy || chainRunning} onClick={() => { setQuestion(example); void genChainPlan(example); }}>{example}</Button>
                ))}
              </div>
              {chainError && <ErrorState text={chainError} onRetry={() => void genChainPlan(question)} />}
            </div>
          </SectionCard>

          <SectionCard title="自主循环分析" description="循环推理路径：规划→逐轮取证→反思证据充分性→不足继续查；四道缰绳（步数预算/成本上限/证据增量/Critic 门禁）全程可见，结论过同一 Critic 硬门槛才放行">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Button disabled={loopBusy || loopRunning || chainRunning} onClick={() => void startLoopRun()}>
                  <Play /> {loopRunning ? '循环执行中…' : '启动自主循环'}
                </Button>
                <span className="text-xs text-muted-foreground">使用上方经营问题与预算；默认步数预算 12 步，无 LLM key 时为规则版循环并明示。</span>
              </div>
              {loopError && <ErrorState text={loopError} onRetry={() => void startLoopRun()} />}
              {loopRun && <LoopRoundsView run={loopRun} />}
              {!loopRun && !loopRunning && !loopError && (
                <EmptyState
                  title="尚未启动自主循环"
                  description="点击上方「启动自主循环」后，这里会逐轮展示计划、工具取证、证据增长、反思结论与缰绳状态；证据不足时循环会自动续查，结论须过 Critic 门禁才放行。"
                  action={{ label: '启动自主循环', onClick: () => void startLoopRun() }}
                />
              )}
            </div>
          </SectionCard>

          {(chainPlan || chainRun) && (
            <SectionCard title="调查计划确认" description="子问题可增删改；取证只调用确认计划引用的工具。执行中修改不影响已启动的运行">
              <div className="space-y-4">
                {(chainPlan?.understanding ?? chainRun?.understanding) && (() => {
                  const u = (chainPlan?.understanding ?? chainRun?.understanding)!;
                  return (
                    <div className="rounded-lg border bg-muted/40 p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="info">{u.decision_label}</Badge>
                        <span className="font-medium">关键词：{u.keyword}</span>
                        {u.matched_keywords.length > 0 && <span className="text-xs text-muted-foreground">命中：{u.matched_keywords.join('、')}</span>}
                      </div>
                      <p className="mt-2 leading-6">{u.restated}</p>
                      {u.missing_info.length > 0 && (
                        <ul className="mt-2 list-disc space-y-1 pl-5 text-muted-foreground">
                          {u.missing_info.map((m) => <li key={m.item}>{m.item}（{m.impact}）</li>)}
                        </ul>
                      )}
                    </div>
                  );
                })()}
                <ol className="space-y-3">
                  {editableSubs.map((sub, index) => (
                    <li key={sub.id} className="rounded-lg border p-3 text-sm">
                      <div className="flex items-start gap-2">
                        <span className="mt-2 grid h-6 w-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{index + 1}</span>
                        <Textarea value={sub.question} rows={2} disabled={chainRunning} onChange={(e) => updateSub(sub.id, e.target.value)} aria-label={`子问题 ${index + 1}`} />
                        <Button variant="ghost" size="sm" disabled={chainRunning} onClick={() => removeSub(sub.id)} aria-label="删除子问题"><Trash2 /></Button>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5 pl-8">
                        {sub.evidence_needed.map((n) => <Badge key={n} variant="muted">证据：{n}</Badge>)}
                        {sub.tools.map((t) => <Badge key={t.name} variant="outline">{evToolLabel(t.name)}</Badge>)}
                        <span className="text-xs text-muted-foreground">标准：真实样本 ≥{sub.evidence_standard.min_real_samples} · 独立来源 ≥{sub.evidence_standard.min_independent_sources}</span>
                      </div>
                    </li>
                  ))}
                </ol>
                <div className="flex flex-wrap items-center gap-2">
                  <input className="h-9 min-w-64 flex-1 rounded-md border bg-background px-2 text-sm" placeholder="新增子问题，如：头部店铺的退货话术有什么共性？" value={newSubText} disabled={chainRunning} onChange={(e) => setNewSubText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') addSub(); }} />
                  <Button variant="outline" disabled={chainRunning} onClick={addSub}><Plus /> 新增子问题</Button>
                  <Button disabled={planBusy || chainRunning || !editableSubs.length} onClick={() => void startChainRun()}>
                    <Play /> {chainRunning ? '链条执行中…' : '确认计划并执行'}
                  </Button>
                </div>
              </div>
            </SectionCard>
          )}

          {chainRun && (
            <SectionCard title="六阶段时间线" description="阶段状态与耗时来自服务端落库记录（真实轮询，非进度条）">
              <ol className="space-y-3">
                {CHAIN_STAGE_ORDER.map((key) => {
                  const stage = chainRun.stages.find((s) => s.stage === key);
                  if (!stage) return null;
                  const runningStage = stage.status === 'running';
                  const elapsed = runningStage && stage.started_at ? Math.max(0, Math.round((nowTick - new Date(stage.started_at).getTime()) / 1000)) : null;
                  return (
                    <li key={key} className="flex gap-3 text-sm">
                      <span className="mt-0.5 shrink-0">
                        {stage.status === 'completed' ? <CheckCircle2 className="h-5 w-5 text-emerald-600" />
                          : runningStage ? <Loader2 className="h-5 w-5 animate-spin text-primary" />
                          : stage.status === 'failed' ? <XCircle className="h-5 w-5 text-red-600" />
                          : <Circle className="h-5 w-5 text-slate-300" />}
                      </span>
                      <div className="min-w-0 flex-1 rounded-lg border p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{stage.seq}. {stage.label}</span>
                          <StatusBadge status={stage.status === 'skipped' ? 'draft' : stage.status} />
                          {stage.status === 'skipped' && <span className="text-xs text-muted-foreground">已跳过（上游阶段失败）</span>}
                          {stage.duration_ms != null && <span className="text-xs tabular-nums text-muted-foreground">耗时 {stage.duration_ms}ms</span>}
                          {elapsed != null && <span className="text-xs tabular-nums text-muted-foreground">已运行 {elapsed}s</span>}
                          {stage.started_at && <span className="text-xs text-muted-foreground">{fmtTime(stage.started_at)}</span>}
                        </div>
                        {stageSummary(stage, chainRun) && <p className="mt-1 leading-6 text-muted-foreground">{stageSummary(stage, chainRun)}</p>}
                        {stage.stage === 'gather' && chainRun.tool_calls.length > 0 && (
                          <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
                            {chainRun.tool_calls.map((t, i) => (
                              <li key={`${t.tool}-${i}`} className="flex flex-wrap items-center gap-2">
                                <Badge variant={t.status === 'ok' ? 'success' : 'danger'}>{t.status === 'ok' ? '成功' : '失败'}</Badge>
                                <span>{evToolLabel(t.tool)}</span>
                                {t.duration_ms != null && <span className="tabular-nums">{t.duration_ms}ms</span>}
                                {t.status !== 'ok' && <span>该工具未取到证据，已计入缺失项</span>}
                              </li>
                            ))}
                          </ul>
                        )}
                        {stage.status === 'failed' && <p className="mt-1 text-xs text-red-700">该阶段执行失败，后续阶段已跳过；可调整问题后重新生成计划重试。</p>}
                      </div>
                    </li>
                  );
                })}
              </ol>
            </SectionCard>
          )}

          {chainRun && chainRun.evidence.length > 0 && (
            <SectionCard title="证据卡" description="每条证据含来源、抓取时间、样本量与关键数字，点击展开详情">
              <div className="grid gap-3 md:grid-cols-2">
                {chainRun.evidence.map((ev) => {
                  const open = Boolean(expandedEv[ev.id]);
                  return (
                    <div key={ev.id} id={`chain-ev-${ev.id}`} className={`rounded-lg border p-3 text-sm ${highlightEv === ev.id ? 'border-primary ring-1 ring-primary' : ''}`}>
                      <button type="button" className="flex w-full items-start justify-between gap-2 text-left" onClick={() => setExpandedEv((prev) => ({ ...prev, [ev.id]: !open }))}>
                        <span className="min-w-0">
                          <span className="block font-medium leading-6">{ev.title || ev.id}</span>
                          <span className="mt-0.5 block text-xs text-muted-foreground">{ev.id} · {evKindLabel(ev)} · {evSourceLabel(ev)}{ev.platform ? `/${evPlatformLabel(ev)}` : ''} · {fmtTime(ev.fetched_at)}</span>
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5">
                          <ProvenanceBadge item={ev} />
                          {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                        </span>
                      </button>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        <Badge variant="outline">{evToolLabel(ev.tool, ev.tool_label)}</Badge>
                        {ev.sample_count != null && <Badge variant="muted">样本 {ev.sample_count}</Badge>}
                        {ev.independent && !ev.is_demo && <Badge variant="success">独立来源</Badge>}
                        {Object.entries(ev.key_numbers).slice(0, 4).map(([k, v]) => (
                          <Badge key={k} variant="secondary">{evKeyLabel(ev, k)}：{evKeyValue(k, v)}</Badge>
                        ))}
                      </div>
                      {open && (
                        <div className="mt-3 space-y-2 border-t pt-2 text-xs leading-5 text-muted-foreground">
                          <DescriptionList items={[
                            { label: '证据类型', value: evKindLabel(ev) },
                            { label: '来源', value: evSourceLabel(ev) }, { label: '平台', value: evPlatformLabel(ev) },
                            { label: '抓取时间', value: fmtTime(ev.fetched_at) }, { label: '取证工具', value: evToolLabel(ev.tool, ev.tool_label) },
                            { label: '样本量', value: ev.sample_count ?? '—' },
                            { label: '关联子问题', value: ev.sub_question_ids.join('、') || '—' },
                          ]} />
                          {Object.keys(ev.key_numbers).length > 0 && (
                            <p>关键数字：{Object.entries(ev.key_numbers).map(([k, v]) => `${evKeyLabel(ev, k)}=${evKeyValue(k, v)}`).join('；')}</p>
                          )}
                          {ev.url && ev.url !== '#' && <a className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline" href={ev.url} target="_blank" rel="noreferrer">打开来源链接 <ExternalLink className="h-3.5 w-3.5" /></a>}
                          {Object.keys(ev.detail_labeled ?? ev.detail).length > 0 && (
                            <div className="max-h-64 overflow-auto rounded bg-muted/40 p-2">
                              <p className="mb-1 font-medium text-foreground">证据详情</p>
                              <DetailValue value={ev.detail_labeled ?? ev.detail} />
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </SectionCard>
          )}

          {chainRun && chainRun.findings.length > 0 && (
            <SectionCard title="专家发现" description="选品/趋势/品牌/客服影响四专家并行产出，每条带证据引用（点击证据号定位证据卡）">
              <div className="space-y-4">
                {[...new Set(chainRun.findings.map((f) => f.expert_label))].map((label) => (
                  <div key={label}>
                    <p className="mb-2 font-medium">{label}</p>
                    <ul className="space-y-2">
                      {chainRun.findings.filter((f) => f.expert_label === label).map((f) => (
                        <li key={f.id} className="rounded-lg border p-3 text-sm">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium">{f.title}</span>
                            <Badge variant={f.caliber === 'llm' ? 'info' : 'muted'}>{f.caliber === 'llm' ? 'LLM 专家' : '规则专家'}</Badge>
                            {f.speculated && <Badge variant="warning">推测（无有效引用）</Badge>}
                            {f.kind === 'evidence_gap' && <Badge variant="warning">证据缺口</Badge>}
                          </div>
                          <p className="mt-1 leading-6 text-muted-foreground">{f.text}</p>
                          <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                            证据：
                            {f.evidence_ids.length ? f.evidence_ids.map((id) => (
                              <button key={id} type="button" className="rounded bg-muted px-1.5 py-0.5 text-primary hover:underline" onClick={() => focusEvidence(id)}>{id}</button>
                            )) : '无引用'}
                          </p>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </SectionCard>
          )}

          {chainRun && chainRun.critic_pairs.length > 0 && (
            <SectionCard title="Critic 质疑与回应" description="每条质疑都有成对回应：接受并下调结论、以证据反驳、或需补证">
              <div className="space-y-3">
                {chainRun.critic_pairs.map((pair) => {
                  const stance = STANCE_LABELS[pair.response.stance] ?? { label: pair.response.stance, variant: 'muted' as const };
                  return (
                    <div key={pair.challenge_id} className="rounded-lg border p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={pair.challenge.severity === 'high' ? 'danger' : pair.challenge.severity === 'medium' ? 'warning' : 'muted'}>{evValueLabel(pair.challenge.severity)}</Badge>
                        <Badge variant="secondary">{evValueLabel(pair.challenge.issue_type)}</Badge>
                        <span className="font-medium">{pair.challenge.target_claim}</span>
                      </div>
                      <p className="mt-1 leading-6 text-muted-foreground">质疑：{pair.challenge.detail}</p>
                      {pair.challenge.suggested_evidence && <p className="mt-1 text-xs text-muted-foreground">建议补证：{pair.challenge.suggested_evidence}</p>}
                      <div className="mt-2 rounded-md bg-muted/40 p-2.5">
                        <Badge variant={stance.variant}>{stance.label}</Badge>
                        <p className="mt-1 leading-6">{pair.response.text}</p>
                        <p className="mt-1 text-xs text-muted-foreground">对结论的影响：{pair.response.effect}</p>
                      </div>
                    </div>
                  );
                })}
              </div>
            </SectionCard>
          )}

          {chainRun?.conclusion && (() => {
            const c = chainRun.conclusion;
            const insufficient = c.verdict === 'insufficient_evidence';
            return (
              <SectionCard title="结论合成" description="置信度、硬门槛、敏感度、行动建议与风险未知项">
                <div className="space-y-4">
                  <Alert variant={insufficient ? 'destructive' : c.verdict === 'go' ? 'success' : 'warning'}>
                    <FlaskConical className="h-4 w-4" />
                    <AlertTitle>{c.verdict_label} · 置信度 {percent(c.confidence.score)}（{c.confidence.level}）· 门槛{c.gate.passed ? '通过' : '未通过'}</AlertTitle>
                    <AlertDescription>{c.conclusion}</AlertDescription>
                  </Alert>
                  <DescriptionList items={[
                    { label: '独立来源', value: `${c.gate.independent_source_count} 个（${c.gate.independent_sources.join('、') || '无'}）` },
                    { label: '带价样本', value: `${c.gate.priced_count} 个` },
                    { label: 'Critic', value: c.gate.critic_completed ? '已跑完' : '未跑完' },
                    { label: '数据状态', value: c.data_status ? evValueLabel(c.data_status) : '—' },
                  ]} />
                  {!c.gate.passed && c.gate.reasons.length > 0 && (
                    <p className="text-sm text-red-700">门槛未通过：{c.gate.reasons.join('；')}（{c.gate.rule}）</p>
                  )}
                  {insufficient && c.missing_items.length > 0 && (
                    <div>
                      <p className="text-sm font-medium">缺失项（补齐后重跑）</p>
                      <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                        {c.missing_items.map((m) => <li key={m}>{m}</li>)}
                      </ul>
                    </div>
                  )}
                  <div className="grid gap-4 md:grid-cols-2">
                    <div>
                      <p className="mb-2 text-sm font-medium">置信度构成</p>
                      <div className="space-y-3">
                        {Object.entries(c.confidence.components).map(([key, comp]) => (
                          <div key={key}>
                            <div className="mb-1 flex items-center justify-between text-sm"><span>{confidenceLabel(key, key)}</span><span className="tabular-nums text-muted-foreground">{percent(comp.value)} · 权重 {percent(comp.weight, 0)}</span></div>
                            <ScoreBar value={comp.value} />
                            <p className="mt-1 text-xs text-muted-foreground">{comp.detail}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                    <div>
                      <p className="mb-2 text-sm font-medium">敏感度（翻转点）</p>
                      {c.sensitivity_chart ? (
                        <ul className="space-y-2 text-sm text-muted-foreground">
                          {Object.values(c.sensitivity_chart.variables).map((v) => (
                            <li key={v.label} className="rounded-md bg-muted/40 p-2.5">
                              <span className="font-medium text-foreground">{v.label}</span>：
                              {v.flip_summary ? <span className="text-red-700"> {v.flip_summary}{v.flip_zone ? `（不建议做区间 ${v.flip_zone.x_min} ~ ${v.flip_zone.x_max}）` : ''}</span> : ' 扫描范围内判定未翻转'}
                            </li>
                          ))}
                          <li className="text-xs">盈亏平衡价：{money(c.sensitivity_chart.breakeven_price)}。{c.sensitivity_chart.verdict_basis}</li>
                        </ul>
                      ) : (
                        <p className="text-sm text-muted-foreground">{c.sensitivity?.insufficient_note ?? '无候选或样本不足，敏感度不可得（不编造曲线）。'}</p>
                      )}
                      {(c.sensitivity?.summary_lines ?? []).length > 0 && (
                        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                          {c.sensitivity!.summary_lines!.map((l) => <li key={l}>{l}</li>)}
                        </ul>
                      )}
                    </div>
                  </div>
                  <div className="grid gap-4 md:grid-cols-2">
                    <div>
                      <p className="mb-2 text-sm font-medium">行动建议</p>
                      <ol className="space-y-2">
                        {c.next_actions.map((a, i) => (
                          <li key={`${a}-${i}`} className="flex gap-2 text-sm">
                            <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{i + 1}</span>
                            <span className="leading-6">{a}</span>
                          </li>
                        ))}
                      </ol>
                    </div>
                    <div>
                      <p className="mb-2 text-sm font-medium">风险与未知项</p>
                      <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                        {c.risks_and_unknowns.map((r) => <li key={r}>{r}</li>)}
                      </ul>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button onClick={() => onSelection(chainRun.keyword || question, market)}><Search /> 用该品类去选品</Button>
                    <Button variant="outline" onClick={() => onListing(chainRun.keyword || question, market, Number(chainBudget) || 10000, true)}><ShoppingCart /> 进入上架物料</Button>
                  </div>
                </div>
              </SectionCard>
            );
          })()}

          {!chainPlan && !chainRun && !chainError && (
            <EmptyState title="尚未生成调查计划" description="输入经营问题并点击「生成调查计划」，确认子问题后执行六阶段链条。" />
          )}

          {chainHistory.length > 0 && (
            <SectionCard title="链条历史" description="点击回看已完成的深度链条运行">
              <div className="flex flex-wrap gap-2">
                {chainHistory.map((h) => (
                  <Button key={h.run_id} variant="outline" size="sm" onClick={() => void openChainHistory(h.run_id)}>
                    {h.keyword || h.question} · {h.verdict_label ?? h.status} · {fmtTime(h.created_at)}
                  </Button>
                ))}
              </div>
            </SectionCard>
          )}
        </div>
      )}

      {mode === 'quick' && (
        <>
      <SectionCard title="快速初筛 · 分析问题" description="规则快速路径：同步单轮分析，仅供初筛；深度结论请切换到「深度分析（六阶段链条）」">
        <div className="space-y-4">
          <FormField label="经营问题" error={questionError} hint={`${question.length}/240`}>
            <Textarea value={question} maxLength={240} rows={3} onChange={(event) => setQuestion(event.target.value)} placeholder="例如：宠物智能喂食器现在入场晚不晚，预算 1 万元先做国内还是跨境？" />
          </FormField>
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={running} onClick={() => void start(question)}><Play /> {running ? '初筛中…' : '开始快速初筛'}</Button>
            {EXAMPLES.map((example) => (
              <Button key={example} variant="outline" size="sm" onClick={() => { setQuestion(example); void start(example); }}>{example}</Button>
            ))}
          </div>
          <div className="rounded-lg border p-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">分析模板</span>
              {templateSource === 'fallback' && <Badge variant="warning">内置模板</Badge>}
              <input className="h-9 w-44 rounded-md border bg-background px-2 text-sm" placeholder="品类关键词，如 车载香氛" value={templateKeyword} onChange={(e) => setTemplateKeyword(e.target.value)} />
              {templates.map((tpl) => (
                <Button key={tpl.id} variant={selectedTemplate === tpl.id ? 'default' : 'outline'} size="sm" onClick={() => void applyTemplateUi(tpl.id)}>{tpl.name}</Button>
              ))}
              {selectedTemplate && <Button variant="ghost" size="sm" onClick={() => { setSelectedTemplate(''); setAppliedTemplate(null); }}>清除模板</Button>}
            </div>
            {appliedTemplate && (
              <div className="mt-3 space-y-3 text-sm">
                <p className="text-muted-foreground">{templates.find((t) => t.id === appliedTemplate.template_id)?.description}</p>
                <div className="flex flex-wrap gap-2">
                  {appliedTemplate.default_questions.map((q) => (
                    <Button key={q} variant="outline" size="sm" onClick={() => setQuestion(q)}>{q}</Button>
                  ))}
                </div>
                {appliedTemplate.plan_skeleton.length > 0 && (
                  <div>
                    <p className="font-medium">调查计划骨架</p>
                    <ol className="mt-1 list-decimal space-y-1 pl-5 text-muted-foreground">
                      {appliedTemplate.plan_skeleton.map((s) => <li key={s.id}>{s.question}（证据：{s.evidence_types.join('、')}）</li>)}
                    </ol>
                  </div>
                )}
                <div>
                  <p className="font-medium">证据清单</p>
                  <ul className="mt-1 space-y-1 text-muted-foreground">
                    {appliedTemplate.evidence_checklist.map((c) => <li key={`${c.kind}-${c.description}`}>{c.description}｜标准：{c.standard}｜工具：{evToolLabel(c.tool)}</li>)}
                  </ul>
                </div>
              </div>
            )}
          </div>
          {deepNote && <p className="text-xs text-amber-700">{deepNote}</p>}
          <div className="rounded-lg border bg-muted/40 p-3">
            <AgentStrip activeAgent={running ? activeAgent : transport === 'replay' ? activeAgent : null} doneAgents={doneAgents} />
            <p className="mt-2 text-xs text-muted-foreground">
              传输状态：{transport === 'running' ? '后端运行中' : transport === 'sse' ? 'SSE 实时' : transport === 'polling' ? '轮询回退' : transport === 'replay' ? `轨迹回放 ${Math.min(replayIndex, trace.length)}/${trace.length}` : '待开始'}
            </p>
          </div>
        </div>
      </SectionCard>

      {running && !result && <div className="mt-4"><LoadingState label="Agent 正在制定调查计划并取证…" variant="cards" /></div>}
      {error && <div className="mt-4"><ErrorState text={error} onRetry={() => void start(question)} /></div>}
      {!result && !running && !error && (
        <div className="mt-4"><EmptyState title="尚未开始分析" description="输入问题后，页面将展示调查计划、证据链、Critic 质疑与置信度结论。" /></div>
      )}

      {result && (
        <div className="mt-4 space-y-4">
          <div className="grid gap-4 xl:grid-cols-3">
            <SectionCard title="结论" description="结论必须能被证据链与 Critic 质疑共同支撑" className="xl:col-span-2">
              <div className="space-y-4">
                <Alert variant={result.confidence.score >= 0.7 ? 'success' : result.confidence.score >= 0.45 ? 'warning' : 'destructive'}>
                  <FlaskConical className="h-4 w-4" />
                  <AlertTitle>分析结论 · 置信度 {percent(result.confidence.score)}（{result.confidence.level}）</AlertTitle>
                  <AlertDescription>{result.conclusion ? polishConclusion(result.conclusion) : '暂无结论正文，请查看专家判断与证据链。'}</AlertDescription>
                </Alert>
                <DescriptionList items={[
                  { label: '状态', value: <StatusBadge status={result.status} /> },
                  { label: '轮次', value: result.rounds },
                  { label: '执行器', value: result.executor ?? '—' },
                  { label: '模型', value: result.model ?? '—' },
                  { label: '分析 ID', value: result.id },
                  { label: '创建时间', value: fmtTime(result.created_at) },
                ]} />
                {result.metrics && (
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">成功</p><p className="mt-1 font-semibold">{result.metrics.success ? '是' : '否'}</p></div>
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">幻觉率近似</p><p className="mt-1 font-semibold tabular-nums">{percent(result.metrics.hallucination_rate)}</p></div>
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">延迟</p><p className="mt-1 font-semibold tabular-nums">{result.metrics.latency_ms == null ? '—' : `${Math.round(result.metrics.latency_ms)}ms`}</p></div>
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">成本 / Schema 失败率</p><p className="mt-1 font-semibold tabular-nums">{result.metrics.cost_usd == null ? '—' : `$${result.metrics.cost_usd.toFixed(4)}`} · {percent(result.metrics.schema_fail_rate)}</p></div>
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => onSelection(result.question, market)}><Search /> 用该问题去选品</Button>
                  <Button variant="outline" onClick={() => onListing(result.question, market, 10000, true)}><ShoppingCart /> 进入上架物料</Button>
                  <Button variant="outline" disabled={busy === 'export-md'} onClick={() => void exportReport('md')}>导出 Markdown</Button>
                  <Button variant="outline" disabled={busy === 'export-html'} onClick={() => void exportReport('html')}>导出 HTML 打印版</Button>
                  <Button variant="outline" disabled={busy === 'export-pdf'} onClick={() => void exportReport('pdf')}>导出 PDF</Button>
                </div>
                <p className="text-xs text-muted-foreground">报告含结论、证据链、敏感度、Critic 质疑与置信度；PDF 为纯文本排版（内置 CJK 字体引用，未嵌入字体），精细排版请用 HTML 打印版另存。</p>
              </div>
            </SectionCard>

            <SectionCard title="置信度构成" description="分数来自证据覆盖、佐证、反证与校准等后端组件">
              <div className="space-y-4">
                <div>
                  <div className="mb-2 flex items-center justify-between text-sm"><span className="font-medium">综合置信度</span><span className="tabular-nums">{percent(result.confidence.score)}</span></div>
                  <Progress value={Math.round(result.confidence.score * 100)} />
                </div>
                {result.confidence.components.length ? result.confidence.components.map((component) => (
                  <div key={component.key}>
                    <div className="mb-1 flex items-center justify-between text-sm"><span>{confidenceLabel(component.key, component.label)}</span><span className="tabular-nums text-muted-foreground">{percent(component.value)}{component.weight != null ? ` · 权重 ${percent(component.weight, 0)}` : ''}</span></div>
                    <ScoreBar value={component.value} />
                    {component.note && <p className="mt-1 text-xs text-muted-foreground">{component.note}</p>}
                  </div>
                )) : <EmptyState compact title="暂无置信度构成" description="完成一次分析后，这里会展示置信度各构成项的权重与得分。" />}
              </div>
            </SectionCard>
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <SectionCard title="调查计划" description="子问题、证据类型与停止条件" className="xl:col-span-1">
              {result.plan.sub_questions.length ? (
                <ol className="space-y-3">
                  {result.plan.sub_questions.map((subQuestion, index) => (
                    <li key={`${subQuestion.question}-${index}`} className="rounded-lg border p-3 text-sm">
                      <p className="font-medium">{index + 1}. {subQuestion.question}</p>
                      <p className="mt-1 text-xs leading-5 text-muted-foreground">证据：{subQuestion.evidence_kinds.join('、') || '—'}；来源：{subQuestion.sources.join('、') || '—'}；标准：{subQuestion.standard || '—'}</p>
                    </li>
                  ))}
                </ol>
              ) : <EmptyState compact title="暂无调查计划" description="本次分析未沉淀调查计划，可重新生成计划后执行。" />}
              {result.plan.stop_conditions.length > 0 && (
                <div className="mt-4">
                  <p className="text-sm font-medium">停止条件</p>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                    {result.plan.stop_conditions.map((condition) => <li key={condition}>{condition}</li>)}
                  </ul>
                </div>
              )}
            </SectionCard>

            <SectionCard title="执行轨迹" description="计划、取证、工具审计、专家判断与 Critic 质疑" className="xl:col-span-2">
              {visibleTrace.length ? (
                <ol className="space-y-3">
                  {visibleTrace.map((event) => {
                    const meta = EVENT_META[event.type] ?? { label: event.type, variant: 'muted' as const };
                    return (
                      <li key={event.id} className="flex gap-3 text-sm">
                        <span className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full bg-primary" />
                        <div className="min-w-0 flex-1 rounded-lg border p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={meta.variant}>{meta.label}</Badge>
                            <span className="font-medium">{event.agent}</span>
                            <span>{event.title}</span>
                            {event.skill_name && <Badge variant="outline">Skill {event.skill_name}{event.skill_version ? ` v${event.skill_version}` : ''}</Badge>}
                            {event.tool && <Badge variant="muted">工具 {evToolLabel(event.tool)}</Badge>}
                            {event.audit_decision && <Badge variant={event.audit_decision === 'allowed' ? 'success' : 'warning'}>审计 {event.audit_decision}</Badge>}
                            {event.duration_ms != null && <span className="text-xs text-muted-foreground">{event.duration_ms}ms</span>}
                          </div>
                          {event.detail && <p className="mt-2 leading-6 text-muted-foreground">{event.detail}</p>}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              ) : <EmptyState compact title="暂无轨迹事件" description="点击右上角「回放轨迹」可重新拉取本次运行的轨迹。" />}
            </SectionCard>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <SectionCard title="专家判断与断言" description="每条断言应能追溯到证据 ID">
              <div className="space-y-4">
                {result.experts.length ? result.experts.map((expert) => (
                  <div key={expert.expert} className="rounded-lg border p-4">
                    <p className="font-medium">{expert.expert}</p>
                    <p className="mt-1 text-sm leading-6 text-muted-foreground">{expert.summary}</p>
                    <ul className="mt-3 space-y-2">
                      {expert.claims.map((claim, index) => (
                        <li key={`${claim.text}-${index}`} className="rounded-md bg-muted/40 p-3 text-sm">
                          <p>{claim.text}</p>
                          <p className="mt-1 text-xs text-muted-foreground">证据：{claim.evidence_ids.length ? claim.evidence_ids.map((id) => evidenceById.get(id)?.title ?? id).join('；') : '无引用（推测）'}{claim.confidence_note ? ` · ${claim.confidence_note}` : ''}</p>
                        </li>
                      ))}
                    </ul>
                  </div>
                )) : result.claims.length ? (
                  <ul className="space-y-2">
                    {result.claims.map((claim, index) => (
                      <li key={`${claim.text}-${index}`} className="rounded-md border p-3 text-sm">
                        <p>{claim.text}</p>
                        <p className="mt-1 text-xs text-muted-foreground">证据：{claim.evidence_ids.length ? claim.evidence_ids.map((id) => evidenceById.get(id)?.title ?? id).join('；') : '无引用（推测）'}</p>
                      </li>
                    ))}
                  </ul>
                ) : <EmptyState compact title="暂无专家判断" description="本次分析未沉淀专家判断，可重新运行分析。" />}
              </div>
            </SectionCard>

            <SectionCard title="Critic 质疑" description="质疑未解决前，结论不应被放大执行">
              {result.critic.length ? (
                <div className="space-y-3">
                  {result.critic.map((issue, index) => (
                    <div key={`${issue.target_claim}-${index}`} className="rounded-lg border p-4 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={issue.severity === 'high' ? 'danger' : issue.severity === 'medium' ? 'warning' : 'muted'}>{evValueLabel(issue.severity)}</Badge>
                        <Badge variant="secondary">{evValueLabel(issue.issue_type)}</Badge>
                        <Badge variant={issue.resolved ? 'success' : 'warning'}>{issue.resolved ? '已解决' : '未解决'}</Badge>
                      </div>
                      <p className="mt-2 font-medium">{issue.target_claim}</p>
                      <p className="mt-1 leading-6 text-muted-foreground">{issue.detail}</p>
                      {issue.suggested_evidence && <p className="mt-1 text-xs text-muted-foreground">建议补证：{issue.suggested_evidence}</p>}
                    </div>
                  ))}
                </div>
              ) : <EmptyState compact title="暂无 Critic 质疑" description="本次分析未产生质疑记录，结论可信度以证据链与置信度构成为准。" />}
            </SectionCard>
          </div>

          <SectionCard title="证据链" description="结论→断言→证据连线图 + 证据来源、平台、抓取时间与数据来源标注">
            {deepChain && deepChain.claims.length ? (
              <div className="mb-4 rounded-lg border p-3">
                <p className="mb-2 text-sm"><span className="font-medium">结论：</span>{polishConclusion(deepChain.conclusion.text || result.conclusion)}</p>
                <EvidenceChainGraph chain={deepChain} selectedClaim={selectedClaim} onSelect={setSelectedClaim} />
                {selectedClaim && (() => {
                  const claim = deepChain.claims.find((c) => c.id === selectedClaim);
                  return claim ? (
                    <div className="mt-2 rounded-md bg-muted/40 p-3 text-sm">
                      <p>{claim.text}</p>
                      <p className="mt-1 text-xs text-muted-foreground">支撑等级 {evValueLabel(claim.support_level)}；证据：{claim.evidence.map((e) => `${e.id}（${evValueLabel(e.source)}/${evPlatformLabel({ platform: e.platform } as ChainEvidenceItem)}，${evToolLabel(e.tool)}，${e.fetched_at ? fmtTime(e.fetched_at) : '时间未知'}，贡献 ${(e.confidence_contribution * 100).toFixed(1)}%）`).join('；') || '无（推测）'}</p>
                    </div>
                  ) : null;
                })()}
              </div>
            ) : null}
            {result.evidence.length ? <DataTable columns={evidenceColumns} data={result.evidence} getRowId={(row) => row.id} searchPlaceholder="搜索证据/来源/平台…" pageSize={8} totalLabel="条证据" /> : <EmptyState compact title="暂无证据" description="本次分析未沉淀可引用证据，结论可信度受限；补齐真实样本后重跑分析。" />}
            {result.counter_evidence.length > 0 && (
              <div className="mt-4">
                <p className="mb-2 text-sm font-medium">反证</p>
                <DataTable columns={evidenceColumns} data={result.counter_evidence} getRowId={(row) => row.id} enableSearch={false} pageSize={5} totalLabel="条反证" />
              </div>
            )}
          </SectionCard>

          <div className="grid gap-4 xl:grid-cols-3">
            <SectionCard title="敏感度分析" description="售价/成本/退货率扰动 → 单件利润、毛利率与结论翻转区" className="xl:col-span-2">
              {deepChart ? (() => {
                const variable = deepChart.variables[sensVar];
                const data = variable.points.map((p) => ({ x: p.x, unit_profit: p.unit_profit, margin_pct: Math.round(p.margin_rate * 1000) / 10, verdict: p.verdict }));
                const fmtX = (v: number) => (sensVar === 'return_rate' ? `${Math.round(v * 100)}%` : money(v));
                return (
                  <>
                    <div className="mb-3 flex flex-wrap items-center gap-2">
                      {(['price', 'cost', 'return_rate'] as const).map((key) => (
                        <Button key={key} variant={sensVar === key ? 'default' : 'outline'} size="sm" onClick={() => setSensVar(key)}>{deepChart.variables[key].label}</Button>
                      ))}
                      <span className="text-xs text-muted-foreground">基准：售价 {money(deepChart.base.price)} · 成本 {money(deepChart.base.cost)} · 退货率 {percent(deepChart.base.return_rate, 0)} · 判定 {deepChart.base.verdict}</span>
                    </div>
                    <ResponsiveContainer width="100%" height={260}>
                      <LineChart data={data} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                        <CartesianGrid stroke="#eaecf0" strokeDasharray="3 3" />
                        <XAxis dataKey="x" tick={{ fill: '#667085', fontSize: 11 }} tickFormatter={fmtX} />
                        <YAxis yAxisId="profit" tick={{ fill: '#667085', fontSize: 11 }} />
                        <YAxis yAxisId="margin" orientation="right" tick={{ fill: '#667085', fontSize: 11 }} tickFormatter={(v: number) => `${v}%`} />
                        <Tooltip formatter={(value, name) => [name === 'unit_profit' ? money(Number(value)) : `${value}%`, name === 'unit_profit' ? '单件利润' : '毛利率']} labelFormatter={(v) => fmtX(Number(v))} />
                        {variable.flip_zone && <ReferenceArea yAxisId="profit" x1={variable.flip_zone.x_min} x2={variable.flip_zone.x_max} fill="#fecdca" fillOpacity={0.45} label={{ value: '不建议做翻转区', fill: '#b42318', fontSize: 11 }} />}
                        {variable.flip_points.length > 0 && <ReferenceLine yAxisId="profit" x={variable.flip_points[variable.flip_points.length - 1].to_x} stroke="#b42318" strokeDasharray="4 4" label={{ value: `翻转 ${fmtX(variable.flip_points[variable.flip_points.length - 1].to_x)}`, fill: '#b42318', fontSize: 11 }} />}
                        {sensVar === 'price' && deepChart.breakeven_price != null && <ReferenceLine yAxisId="profit" x={deepChart.breakeven_price} stroke="#175cd3" strokeDasharray="2 4" label={{ value: `盈亏平衡 ${money(deepChart.breakeven_price)}`, fill: '#175cd3', fontSize: 11 }} />}
                        <Line yAxisId="profit" type="monotone" dataKey="unit_profit" name="unit_profit" stroke="#175cd3" strokeWidth={2} dot={false} />
                        <Line yAxisId="margin" type="monotone" dataKey="margin_pct" name="margin_pct" stroke="#027a48" strokeWidth={2} dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                    <div className="mt-2 space-y-1 text-sm">
                      {variable.flip_summary ? <p className="font-medium text-red-700">{variable.flip_summary}{variable.flip_zone ? `（不建议做区间 ${fmtX(variable.flip_zone.x_min)} ~ ${fmtX(variable.flip_zone.x_max)}）` : ''}</p> : <p className="text-muted-foreground">该变量扫描范围内判定未翻转。</p>}
                      <p className="text-xs text-muted-foreground">{deepChart.verdict_basis}。{deepChart.robustness_note}（基础置信度 {percent(deepChart.base_confidence)}）。</p>
                    </div>
                  </>
                );
              })() : sensitivityData.length ? (
                <>
                  <ResponsiveContainer width="100%" height={260}>
                    <LineChart data={sensitivityData} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                      <CartesianGrid stroke="#eaecf0" strokeDasharray="3 3" />
                      <XAxis dataKey="price" tick={{ fill: '#667085', fontSize: 11 }} />
                      <YAxis tick={{ fill: '#667085', fontSize: 11 }} />
                      <Tooltip formatter={(value, name) => [name === 'unit_profit' ? money(Number(value)) : value, name === 'unit_profit' ? '单件利润' : name]} />
                      {result.sensitivity?.breakeven_price != null && <ReferenceLine x={result.sensitivity.breakeven_price} stroke="#b42318" strokeDasharray="4 4" label={{ value: `盈亏平衡 ${money(result.sensitivity.breakeven_price)}`, fill: '#b42318', fontSize: 11 }} />}
                      <Line type="monotone" dataKey="unit_profit" name="unit_profit" stroke="#175cd3" strokeWidth={2} dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                  <p className="mt-2 text-sm text-muted-foreground">盈亏平衡价：{money(result.sensitivity?.breakeven_price)}</p>
                </>
              ) : <EmptyState compact title="暂无敏感度数据" description="本次分析未产生敏感度序列，补齐价格样本后重跑可查看翻转点。" />}
            </SectionCard>
            <SectionCard title="下一步行动" description="把分析结论转成经营动作">
              {result.next_actions.length ? (
                <ol className="space-y-3">
                  {result.next_actions.map((action, index) => (
                    <li key={`${action}-${index}`} className="flex gap-3 text-sm">
                      <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{index + 1}</span>
                      <span className="leading-6">{action}</span>
                    </li>
                  ))}
                </ol>
              ) : <EmptyState compact title="暂无行动清单" description="本次分析未沉淀行动清单，可依据结论与证据链自行拆解下一步。" />}
              {result.precedents.length > 0 && (
                <div className="mt-4 border-t pt-4">
                  <p className="text-sm font-medium">案例先例</p>
                  <ul className="mt-2 space-y-2">
                    {result.precedents.map((precedent) => (
                      <li key={precedent.id} className="rounded-md bg-muted/40 p-3 text-sm">
                        <p className="font-medium">{precedent.question}</p>
                        <p className="mt-1 text-muted-foreground">{polishConclusion(precedent.conclusion)}</p>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </SectionCard>
          </div>

          <SectionCard title="继续追问" description="在同一分析上下文中补充证据或调整约束">
            <div className="space-y-4">
              <FormField label="追问" error={followupError}>
                <Textarea value={followup} rows={3} onChange={(event) => setFollowup(event.target.value)} placeholder="例如：如果预算只有 5000 元，结论会变吗？请补退货率敏感度。" />
              </FormField>
              <Button disabled={busy === 'followup'} onClick={() => void submitFollowup()}><Play /> 提交追问</Button>
            </div>
          </SectionCard>
        </div>
      )}
        </>
      )}
    </PageShell>
  );
}
