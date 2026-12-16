// 工具人话层（P0-3）：标题与结果行只呈现「做了什么、得到什么」，原始参数/结构串只进折叠详情。
// 优先消费后端 human_summary（后端线在 tool.* 事件补齐）；缺失时按工具名映射人话动词短语，
// 结果行由真实事件字段派生（evidence_summary.count/sources、summary 结构计数），不编造。
import type { ToolCallState } from './runReducer';

/** 工具名 → 人话动词短语（与后端工具注册表对齐；未知工具走前缀兜底）。 */
export const TOOL_HUMAN_TITLES: Record<string, string> = {
  'domestic_price.search': '查国内价格证据',
  'domestic_price.detail': '看价格明细',
  'selection_deep.price_distribution': '看价格分布',
  'selection.analyze': '分析选品机会',
  'selection.calc_profit': '测算选品利润',
  'selection.expand': '扩展候选品类',
  'merchant_config.calc_profit': '按成本配置测算利润',
  'analysis.competitor_breakdown': '拆解竞品',
  'analysis.risk_analysis': '做风险分析',
  'analysis.trend_lifecycle': '看趋势生命周期',
  'trend.lifecycle': '看趋势生命周期',
  'orders.anomaly_scan': '扫描订单异常',
  'orders.create_anomaly_ticket': '创建异常工单',
  'inventory.low_stock': '查低库存商品',
  'inventory.overview': '看库存概览',
  'hotspots.list_hotspots': '拉取热点列表',
  'hotspots.match': '匹配热点与品类',
  'watchlist.rank_hotspots': '按关注词排热点',
  'bilibili_demand.search': '查 B 站需求信号',
  'brands.list_brands': '列品牌清单',
  'knowledge.search': '检索知识库',
  'support.draft': '生成客服回复草稿',
  'support.create_ticket': '创建客服工单',
  'support.policy_evidence': '查客服政策依据',
  'listing.deliver_draft': '交付上架草稿',
  'station.write_draft': '写入站内草稿',
  'decider.decision': '做决策判断',
  'browser.open_page': '打开页面取证',
  'browser.snapshot': '截取页面快照',
  'browser.click': '在页面上点击',
  'browser.fill': '在页面上填表',
  'browser.plan': '规划浏览器动作',
  'browser.preview': '预览浏览器动作',
  'browser.loop': '浏览器观察-动作循环',
};

const PREFIX_TITLES: [string, string][] = [
  ['domestic_price.', '查价格'],
  ['selection', '做选品分析'],
  ['orders.', '处理订单'],
  ['inventory.', '查库存'],
  ['hotspots.', '看热点'],
  ['support.', '处理客服'],
  ['listing.', '处理上架物料'],
  ['analysis.', '做分析'],
  ['browser.', '浏览器取证'],
  ['knowledge.', '检索知识'],
  ['trend.', '看趋势'],
  ['watchlist.', '看关注清单'],
  ['brands.', '查品牌'],
  ['merchant_config.', '读商家配置'],
  ['station.', '写入站内'],
  ['decider.', '做决策'],
];

/** 人话标题：后端 human_summary（若像标题而非长句）> 工具名映射 > 前缀兜底 > 原始工具名。 */
export function humanToolTitle(tool: string, humanSummary?: string): string {
  const hs = (humanSummary ?? '').trim();
  if (hs && hs.length <= 40 && !/[{}[\]=]/.test(hs)) return hs;
  if (TOOL_HUMAN_TITLES[tool]) return TOOL_HUMAN_TITLES[tool];
  for (const [prefix, label] of PREFIX_TITLES) {
    if (tool.startsWith(prefix)) return label;
  }
  // 未知工具不直出机器 id（原文在展开详情的工具名行保留）。
  return '工具调用';
}

/** summary 结构串的键名 → 中文名词（后端 _summarize_tool_value 的计数键）。 */
const RESULT_KEY_NOUNS: Record<string, string> = {
  candidates: '候选', items: '条目', products: '商品', hotspots: '热点',
  anomalies: '异常', data_notes: '数据说明', orders: '订单', tickets: '工单',
  evidence: '证据', sources: '来源', brands: '品牌', results: '结果',
  rows: '行', records: '记录', matches: '匹配', suggestions: '建议',
  cache: '缓存', count: '数量', total: '总数',
};

/**
 * 把后端结构摘要（如 "candidates×2，data_notes×6"）译成人话结果短语。
 * 只翻译可识别的计数键；不可识别的片段丢弃（原文保留在展开详情中），不编造。
 */
export function humanizeStructuralSummary(summary: string): string {
  if (!summary) return '';
  const parts = summary.split(/[，,；;]/).map((s) => s.trim()).filter(Boolean);
  const phrases: string[] = [];
  for (const part of parts) {
    const m = part.match(/^([a-z_]+)×(\d+)$/i);
    if (m) {
      const noun = RESULT_KEY_NOUNS[m[1].toLowerCase()];
      if (noun) phrases.push(`${noun} ${m[2]} 条`);
      continue;
    }
    const eq = part.match(/^([a-z_]+)=(.+)$/i);
    if (eq && RESULT_KEY_NOUNS[eq[1].toLowerCase()] && eq[2].length <= 20 && !/[{}[\]]/.test(eq[2])) {
      phrases.push(`${RESULT_KEY_NOUNS[eq[1].toLowerCase()]} ${eq[2]}`);
    }
  }
  return phrases.join(' · ');
}

/** 结果行（折叠态可见）：human_summary 长句 > 证据规模 > 结构摘要人话化 > 失败原因首句。 */
export function humanToolResultLine(call: ToolCallState | undefined): string {
  if (!call) return '';
  if (call.status === 'running') return call.progressLabel || '';
  const hs = call.humanSummary.trim();
  if (hs && hs.length > 40) return hs;
  if (call.status === 'failed') {
    const err = (call.summary || '').split('\n')[0].trim();
    return err ? `失败：${err.length > 80 ? `${err.slice(0, 80)}…` : err}` : '执行失败';
  }
  if (call.status === 'unknown') return '已提交但未收到回执，等待核对';
  if (call.evidenceCount != null && call.evidenceCount > 0) {
    const src = call.evidenceSources.length ? `（来源：${call.evidenceSources.join('、')}）` : '';
    return `产出 ${call.evidenceCount} 条证据${src}`;
  }
  const humanized = humanizeStructuralSummary(call.summary);
  if (humanized) return `返回：${humanized}`;
  if (call.framesCount > 0) return `截取 ${call.framesCount} 帧页面证据`;
  if (call.evidenceSummary && !/证据条目经/.test(call.evidenceSummary)) return call.evidenceSummary;
  return '';
}

/** 工具组一句话 label（assistant-ui ToolGroup 语义：人话概括 + 计数）。 */
export function humanToolGroupLabel(calls: ToolCallState[]): string {
  if (!calls.length) return '';
  const titles = [...new Set(calls.map((c) => humanToolTitle(c.tool, c.humanSummary)))];
  const running = calls.some((c) => c.status === 'running');
  const failed = calls.filter((c) => c.status === 'failed').length;
  const base = titles.length <= 2 ? titles.join('、') : `${titles[0]}等 ${calls.length} 个调用`;
  if (running) return `正在${base}`;
  return failed ? `${base}（${failed} 个失败）` : base;
}
