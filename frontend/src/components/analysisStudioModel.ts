// 批 4 巨型文件拆分：AnalysisStudio 的链类型、证据标签表与纯函数迁入本模块，
// AnalysisStudio.tsx 只留页面组件与子视图，行为与口径不变。
import { AGENT_LABELS, type AnalysisResult } from '../types';
import { percent } from './shared';
export const EXAMPLES = ['宠物智能喂食器现在入场晚不晚', '车载香氛跨境和国内哪个先做', '桌面静音加湿器国内做自有品牌值不值', '宠物除毛滚筒跨境测款预算怎么分'];

// ---- 深度分析增强（deep-analysis）：组件内 fetch 封装（不改 api.ts）----


// ---- 六阶段深度链条（deep-analysis-chain）：组件内 fetch 封装（不改 api.ts）----
export interface ChainToolRef { name: string; description: string }
export interface ChainSubQuestion { id: string; question: string; evidence_needed: string[]; evidence_types: string[]; tools: ChainToolRef[]; evidence_standard: { min_real_samples: number; min_independent_sources: number }; rationale?: string }
export interface ChainUnderstanding { question: string; restated: string; keyword: string; decision_type: string; decision_label: string; matched_keywords: string[]; missing_info: { item: string; impact: string }[]; assumptions: string[] }
export interface ChainPlan { decision_type: string; decision_label: string; keyword: string; sub_questions: ChainSubQuestion[]; evidence_checklist: { kind: string; description: string; standard: string; tool: string }[]; confirmed_by_user: boolean; editable_note: string }
export interface ChainStage { stage: string; label: string; seq: number; status: string; started_at?: string | null; finished_at?: string | null; duration_ms?: number | null; input?: unknown; output?: Record<string, unknown> | null; evidence_refs: string[]; error?: string | null }
export interface ChainEvidenceItem { id: string; kind: string; title: string; source: string; platform: string; url: string; fetched_at?: string | null; is_demo: boolean; sample_count?: number | null; key_numbers: Record<string, unknown>; tool: string; sub_question_ids: string[]; detail: Record<string, unknown>; independent: boolean; kind_label?: string; tool_label?: string; platform_label?: string; source_label?: string; key_number_labels?: Record<string, string>; detail_labeled?: Record<string, unknown> }
export interface ChainToolCall { tool: string; status: string; duration_ms?: number; error?: string }
export interface ChainFinding { id: string; expert: string; expert_label: string; kind: string; title: string; text: string; evidence_ids: string[]; caliber: string; caliber_note: string; metrics: Record<string, unknown>; speculated: boolean }
export interface ChainPair { challenge_id: string; challenge: { id: string; target_claim: string; issue_type: string; severity: string; detail: string; suggested_evidence?: string; resolved: boolean }; response: { challenge_id: string; stance: string; text: string; evidence_ids: string[]; effect: string } }
export interface ChainConclusion { verdict: string; verdict_label: string; conclusion: string; confidence: { score: number; level: string; components: Record<string, { value: number; weight: number; detail: string }>; real_ratio?: number }; gate: { passed: boolean; reasons: string[]; independent_source_count: number; independent_sources: string[]; priced_count: number; critic_completed: boolean; rule: string }; missing_items: string[]; sensitivity?: { status?: string; summary_lines?: string[]; thresholds?: Record<string, unknown> | null; insufficient_note?: string } | null; sensitivity_chart?: SensitivityChart | null; next_actions: string[]; risks_and_unknowns: string[]; data_status?: string }
export interface ChainRun { run_id: string; question: string; market: string; budget_cny: number; status: string; decision_type: string; keyword: string; understanding?: ChainUnderstanding | null; plan?: ChainPlan | null; stages: ChainStage[]; evidence: ChainEvidenceItem[]; tool_calls: ChainToolCall[]; findings: ChainFinding[]; critic_pairs: ChainPair[]; conclusion?: ChainConclusion | null; created_at?: string }
export interface ChainRunSummary { run_id: string; question: string; status: string; decision_type: string; keyword: string; verdict?: string | null; verdict_label?: string | null; created_at?: string }


// ---- 自主循环（deep2-loop）：组件内 fetch 封装（不改 api.ts）----

export const CHAIN_STAGE_ORDER = ['understand', 'plan', 'gather', 'experts', 'critic', 'synthesize'];
export const STANCE_LABELS: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'muted' }> = {
  accepted: { label: '接受质疑', variant: 'warning' },
  refuted: { label: '以证据反驳', variant: 'success' },
  needs_evidence: { label: '需补证', variant: 'danger' },
};

export function stageSummary(stage: ChainStage, run: ChainRun): string {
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

export function fmtKeyValue(v: unknown): string {
  if (v == null) return '—';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
  if (typeof v === 'boolean') return v ? '是' : '否';
  return String(v);
}

// ---- 证据卡中文标签（deep2-rag）：与后端 knowledge.py 标签注册表逐项对齐；
// payload 携带 *_label 时优先使用 payload 标签（后端单一事实源）。
export const EV_KEY_LABELS: Record<string, string> = {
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
export const EV_KIND_LABELS: Record<string, string> = {
  price: '价格证据', selection: '选品候选', product: '商品样本', distribution: '价格分布',
  breakdown: '竞品拆解', hotspot: '热点', brand: '品牌声量', playbook: '经验手册', risk: '风险信号', cost: '成本测算',
};
export const EV_TOOL_LABELS: Record<string, string> = {
  'selection.analyze': '选品分析', 'domestic_price.search': '国内价格检索',
  'selection_deep.price_distribution': '价格分布分析', 'analysis.competitor_breakdown': '竞品拆解',
  'watchlist.rank_hotspots': '关注热点排序', 'hotspots.list_hotspots': '热点榜单',
  'brands.list_brands': '品牌声量查询', 'knowledge.search': '知识库检索',
  'analysis.risk_analysis': '风险分析', 'merchant_config.calc_profit': '利润测算',
  'hotspots.match': '热点匹配', 'bilibili_demand.search': 'B站需求检索',
  'domestic_price.detail': '商品详情检索', 'selection.calc_profit': '利润测算', unknown: '取证工具',
};
export const EV_PLATFORM_LABELS: Record<string, string> = {
  taobao: '淘宝', tmall: '天猫', jd: '京东', pinduoduo: '拼多多', douyin: '抖音',
  xiaohongshu: '小红书', '1688': '1688', amazon: '亚马逊', knowledge: '知识库',
  domestic: '国内', cross_border: '跨境', both: '通用', all: '全部',
};
export const EV_DETAIL_LABELS: Record<string, string> = {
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
export const EV_VALUE_LABELS: Record<string, string> = {
  go: '建议做', watch: '观察', no_go: '不建议做', insufficient_data: '数据不足', ok: '正常',
  available: '有评价数据', unavailable: '评价数据不可得', unknown: '不可评估', missing: '成本缺失',
  merchant_default: '默认成本（待确认）', demo_estimate: '演示估算', merchant_config: '商家成本配置',
  demo_only: '仅演示数据', real: '真实数据', brand_seed: '品牌种子库', rule: '规则引擎',
  unreachable_fallback: '上游不可达', pending_approval: '待审批', not_required: '无需审批', demo: '演示口径',
  selection: '选品', pricing: '定价', listing: '物料', support: '客服', launch: '开店', ops: '运营',
  compliance: '合规', general: '通用',
};
export const EV_VALUE_TOKENS: Record<string, string> = {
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
export const EV_RATE_KEYS = new Set(['margin_rate', 'top3_share', 'low_price_density', 'return_rate_est', 'top_sov', 'sov', 'estimated_rate']);
export const EV_MONEY_KEYS = new Set(['median', 'p25', 'p75', 'min', 'max', 'price_cny', 'unit_profit', 'cost_cny']);

export function hasCjk(s: string): boolean { return /[一-鿿]/.test(s); }

export function evValueLabel(v: unknown): string {
  if (v == null) return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (typeof v === 'number') return fmtKeyValue(v);
  const s = String(v);
  if (EV_VALUE_LABELS[s]) return EV_VALUE_LABELS[s];
  if (hasCjk(s) || !/^[a-z0-9_.]+$/.test(s)) return s;
  return s.split(/[_.]/).filter(Boolean).map((p) => EV_VALUE_TOKENS[p] ?? '其他').join('') || s;
}

export function evKeyLabel(ev: ChainEvidenceItem, k: string): string {
  return ev.key_number_labels?.[k] ?? EV_KEY_LABELS[k] ?? '其他指标';
}

export function evKeyValue(k: string, v: unknown): string {
  if (typeof v === 'number') {
    if (EV_RATE_KEYS.has(k)) return percent(v);
    if (EV_MONEY_KEYS.has(k)) return `¥${fmtKeyValue(v)}`;
  }
  return evValueLabel(v);
}

export function evKindLabel(ev: ChainEvidenceItem): string {
  return ev.kind_label ?? EV_KIND_LABELS[ev.kind] ?? '证据';
}

export function evToolLabel(tool?: string, payloadLabel?: string): string {
  return payloadLabel ?? EV_TOOL_LABELS[tool ?? ''] ?? '取证工具';
}

export function evPlatformLabel(ev: ChainEvidenceItem): string {
  if (ev.platform_label) return ev.platform_label;
  const parts = (ev.platform || '').split(',').map((p) => p.trim()).filter(Boolean)
    .map((p) => EV_PLATFORM_LABELS[p] ?? (hasCjk(p) ? p : '平台'));
  return parts.join('、') || '—';
}

export function evSourceLabel(ev: ChainEvidenceItem): string {
  return ev.source_label ?? evValueLabel(ev.source || '');
}

export function evDetailLabel(k: string): string {
  if (hasCjk(k)) return k;
  return EV_DETAIL_LABELS[k] ?? EV_KEY_LABELS[k] ?? '补充信息';
}

export interface DeepTemplate { id: string; name: string; description: string; default_questions: string[]; evidence_checklist: { kind: string; description: string; standard: string; tool: string }[] }
export interface AppliedTemplate { template_id: string; template_name: string; question: string; default_questions: string[]; plan_skeleton: { id: string; question: string; evidence_types: string[]; sources: string }[]; evidence_checklist: DeepTemplate['evidence_checklist'] }
export interface ChainEvidence { id: string; kind: string; title: string; source: string; platform: string; url: string; fetched_at?: string | null; is_demo: boolean; tool: string; confidence_contribution: number }
export interface ChainClaim { id: string; kind: string; agent: string; text: string; speculated: boolean; support_level: string; evidence_ids: string[]; evidence: ChainEvidence[] }
export interface EvidenceChain { conclusion: { text: string; confidence_score?: number | null; confidence_level?: string | null }; claims: ChainClaim[]; edges: { from: string; to: string; relation: string }[]; summary: { claim_count: number; cited_claim_count: number; coverage: number; evidence_count: number; cited_evidence_count: number; orphan_evidence_ids: string[]; source_counts: Record<string, number>; contribution_basis: string } }
export interface SensPoint { x: number; unit_profit: number; margin_rate: number; verdict: string; robustness: number }
export interface SensVariable { label: string; points: SensPoint[]; flip_points: { from_x: number; to_x: number; from_verdict: string; to_verdict: string }[]; flip_zone: { x_min: number; x_max: number } | null; flip_summary: string }
export interface SensitivityChart { base: { price: number; cost: number; return_rate: number; unit_profit: number; margin_rate: number; verdict: string }; breakeven_price: number | null; base_confidence: number; variables: Record<string, SensVariable>; verdict_basis: string; robustness_note: string }

export const TOOL_BY_KIND: Record<string, string> = { product: 'domestic_price.search', price: 'domestic_price.search', hotspot: 'hotspots.match', demand: 'bilibili_demand.search', playbook: 'knowledge.search', review: 'domestic_price.detail' };

export const FALLBACK_TEMPLATES: DeepTemplate[] = [
  { id: 'category_entry', name: '类目进入', description: '判断一个类目现在能不能进：趋势、价格带空白、头部壁垒、利润垫与退货翻转点。', default_questions: ['{keyword}现在入场晚不晚，预算1万元先做国内还是跨境？', '{keyword}这个类目现在还能进吗，头部竞争有多强？', '{keyword}入场的话利润空间够不够，退货率多高会翻车？'], evidence_checklist: [{ kind: 'product', description: '真实商品样本（带价）', standard: '≥20 个带价样本', tool: 'domestic_price.search' }, { kind: 'hotspot', description: '类目相关热点与速度', standard: '≥2 个独立来源佐证', tool: 'hotspots.match' }, { kind: 'playbook', description: '入场/合规经验条目', standard: '≥1 条相关 playbook', tool: 'knowledge.search' }] },
  { id: 'competitor_compare', name: '竞品对比', description: '拆竞品：价格分层、卖点差异、头部集中度、评价痛点与可切入的缝隙。', default_questions: ['{keyword}的竞品都在卖多少钱，卖点有什么差异？', '{keyword}头部店铺集中度多高，新店还有没有缝隙？', '{keyword}竞品评价里用户最常抱怨什么？'], evidence_checklist: [{ kind: 'product', description: '竞品真实商品样本', standard: '≥20 个带价样本', tool: 'domestic_price.search' }, { kind: 'review', description: '竞品评价原文', standard: '≥10 条，不可得时明示', tool: 'domestic_price.detail' }] },
  { id: 'price_war', name: '价格战', description: '评估价格战烈度与跟价底线：低价密度、盈亏平衡价、成本/退货翻转点。', default_questions: ['{keyword}现在价格战打得有多凶，降到多少钱就没利润？', '{keyword}低价区商品占比多高，要不要跟价？', '{keyword}退货率涨到多少这门生意就不能做了？'], evidence_checklist: [{ kind: 'product', description: '真实商品样本（带价）', standard: '≥20 个带价样本', tool: 'domestic_price.search' }, { kind: 'profit', description: '敏感度三变量（售价/成本/退货率）', standard: '给出翻转点', tool: 'selection.calc_profit' }] },
];

export function deriveChainLocally(result: AnalysisResult): EvidenceChain {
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

export function clientMarkdown(result: AnalysisResult, chain: EvidenceChain | null): string {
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

export function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export const AGENT_FLOW = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Critic', 'Reporter'];

export const EVENT_META: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'danger' | 'muted' }> = {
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

