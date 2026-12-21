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
  if (call.status === 'running') {
    // 参数流式阶段优先人话化参数进度；参数已成形进入执行后走后端进度文案。
    if (call.partialArgsText && !call.progressLabel) return humanizePartialArgs(call.tool, call.partialArgsText, call.humanSummary);
    return call.progressLabel || (call.partialArgsText ? humanizePartialArgs(call.tool, call.partialArgsText, call.humanSummary) : '');
  }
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

/** 路线类型 → 人话（与后端 ROUTE_KIND_LABELS 对齐，agent_routes.py）。 */
export const ROUTE_KIND_HUMAN: Record<string, string> = {
  source_switch: '换数据源', tool_switch: '换工具',
  query_expand: '换查询策略', strategy_switch: '换执行策略',
  model_role_retry: '换模型角色重试', evidence_repair: '证据修复',
};

/** route.attempted outcome → 人话结果。 */
export const ROUTE_OUTCOME_HUMAN: Record<string, string> = {
  repaired: '已补齐证据，继续原任务',
  evidence_added: '已补到新证据，继续尝试下一条路线',
  unavailable: '该路线工具未配置不可用，继续下一条路线',
  not_found: '未找到可用数据，继续下一条路线',
  evidence_rejected: '证据未过硬门已拒绝，继续下一条路线',
  unsupported_action: '该路线动作不受支持，继续下一条路线',
  failed: '未补到证据，继续下一条路线',
};

export interface RouteSwitchHumanInput {
  eventType: string;
  kind: string;
  kindLabel: string;
  title: string;
  fromRoute: string;
  toRoute: string;
  reason: string;
  humanSummary: string;
  gainLabel: string;
  outcome: string;
  evidenceCount: number;
  routeCount: number;
  routesTried: string[];
  attemptsTotal: number;
}

/** 数据源路线 id → 人话（与后端 sources 注册表对齐）。 */
const SOURCE_ROUTE_HUMAN: Record<string, string> = {
  api_direct: 'API 直连', 'api-direct': 'API 直连',
  web_extracted: '公开网页抽取', 'web-extract': '公开网页抽取', crawl4ai: '公开网页抽取',
  merchant_config: '商家配置', 'merchant-config': '商家配置',
  manual_import: '手工导入', 'manual-import': '手工导入',
  cache: '本地缓存', demo: '演示数据', sorftime: 'Sorftime 接口',
  domestic_price: '国内价格查询', knowledge: '知识库检索',
  memory: '商家记忆', browser: '浏览器取证',
};

/** 路线名的人话化：数据源/工具 id 优先映射工具人话名，未知 id 不直出机器串。 */
export function humanRouteName(route: string): string {
  const name = (route ?? '').trim();
  if (!name) return '原路线';
  if (SOURCE_ROUTE_HUMAN[name]) return SOURCE_ROUTE_HUMAN[name];
  if (TOOL_HUMAN_TITLES[name]) return TOOL_HUMAN_TITLES[name];
  if (/[一-鿿]/.test(name)) return name.length > 30 ? `${name.slice(0, 30)}…` : name;
  for (const [prefix, label] of PREFIX_TITLES) {
    if (name.startsWith(prefix)) return label;
  }
  // 机器 id（如 sorftime-mcp / api_direct）转可读短语：下划线/连字符转空格仍是机器串，
  // 执行流只呈现「替代路线」语义，原始 id 在管理端绕路审计与执行详情可见。
  return '替代路线';
}

/**
 * 路线切换人话条目（标题 + 一行说明）：优先后端 human_summary（中文
 * 实测文案），缺失时按事件字段派生；不编造收益，机器 id 不直出。
 */
export function humanRouteSwitchText(input: RouteSwitchHumanInput): { title: string; line: string } {
  const kindLabel = input.kindLabel || ROUTE_KIND_HUMAN[input.kind] || '';
  const routeTitle = input.title && /[一-鿿]/.test(input.title) ? input.title : '';
  const summary = /[一-鿿]/.test(input.humanSummary) ? input.humanSummary : '';
  if (input.eventType === 'route.planned' || input.outcome === 'planned') {
    return {
      title: '已规划替代路线',
      line: summary || (input.routeCount > 0
        ? `已规划 ${input.routeCount} 条替代路线，按预期收益排序逐条尝试`
        : '正在按预期收益排序替代路线'),
    };
  }
  if (input.eventType === 'route.exhausted' || input.outcome === 'exhausted') {
    return {
      title: '替代路线已用尽',
      line: summary || `已尝试 ${input.attemptsTotal} 次、${input.routesTried.length} 条路线，按现有证据有界收尾并明示缺失`,
    };
  }
  if (input.eventType === 'route.attempted') {
    const outcomeText = ROUTE_OUTCOME_HUMAN[input.outcome] ?? '';
    const bits: string[] = [];
    if (kindLabel) bits.push(kindLabel);
    if (routeTitle) bits.push(`路线「${routeTitle}」`);
    if (input.evidenceCount > 0) bits.push(`补到 ${input.evidenceCount} 条证据`);
    return {
      title: input.outcome === 'repaired' ? '替代路线已走通' : '替代路线尝试结果',
      line: summary || [bits.join(' · '), outcomeText].filter(Boolean).join('：'),
    };
  }
  // route.switched（默认）：换路决策条目。
  const bits: string[] = [];
  if (kindLabel) bits.push(kindLabel);
  if (routeTitle) bits.push(`切换到「${routeTitle}」`);
  else if (input.toRoute) bits.push(`切换到${humanRouteName(input.toRoute)}`);
  if (input.gainLabel && /[一-鿿]/.test(input.gainLabel)) bits.push(`预期收益：${input.gainLabel}`);
  return {
    title: '已切换路线继续',
    line: summary || bits.join(' · ') || (/[一-鿿]/.test(input.reason) ? input.reason : '原路线未补齐，切换到替代路线继续执行'),
  };
}

/** error_kind（网关 12 类）→ 人话失败分类（工具卡联动状态用）。 */
export const ERROR_KIND_HUMAN: Record<string, string> = {
  schema_invalid: '参数不合规',
  permission_denied: '权限不足',
  approval_required: '需要批准',
  budget_exceeded: '预算已达上限',
  outcome_unknown: '结果未知',
  timeout: '调用超时',
  needs_config: '待配置',
  network: '网络不可达',
  not_found: '未找到数据',
  blocked: '被拦截',
  tool_exception: '工具执行异常',
  unknown_tool: '工具不可用',
};

export interface ToolErrorLinkage {
  /** 联动状态人话（已自动换路线/改参重试中/待配置…）。 */
  label: string;
  tone: 'sky' | 'amber' | 'orange';
}

/**
 * 工具失败联动状态（思考链不断档）：按 error_kind + 路线联动 + 重试状态派生人话。
 * route.* 已接管时优先「已自动换路线」；schema_invalid 且改参/重试中为「改参重试中」；
 * needs_config/permission_denied 为「待配置」；其余按分类给可行动状态。非失败返回 null。
 */
export function humanToolErrorLinkage(call: ToolCallState): ToolErrorLinkage | null {
  if (call.status !== 'failed' && call.status !== 'unknown') return null;
  const kind = call.errorKind;
  if (call.routeLinked) {
    return { label: call.routeLabel ? `已自动换路线 · ${call.routeLabel}` : '已自动换路线继续', tone: 'sky' };
  }
  if (kind === 'schema_invalid' || call.suggestedAction === 'args_repaired') {
    return { label: call.retryCount > 0 ? `改参重试中（已重试 ${call.retryCount} 次）` : '已自动改参，等待重试结果', tone: 'sky' };
  }
  if (kind === 'needs_config' || kind === 'permission_denied') {
    const alt = call.fallbackTools.length
      ? `，已尝试替代工具：${call.fallbackTools.map((t) => humanToolTitle(t)).join('、')}`
      : '';
    return { label: `待配置${alt}，补齐配置后可继续`, tone: 'amber' };
  }
  if (kind === 'approval_required') return { label: '等待批准，批准后继续执行', tone: 'amber' };
  if (kind === 'budget_exceeded') return { label: '预算已达上限，按现有证据有界收尾', tone: 'amber' };
  if (kind === 'network' || kind === 'timeout') {
    return { label: call.retryable ? '网络波动，已自动重试' : '网络不可达，正在换数据源路线', tone: 'sky' };
  }
  if (kind === 'not_found') return { label: '未找到数据，已换查询策略继续', tone: 'sky' };
  if (kind === 'blocked') return { label: '原路线被拦截，已换路线继续', tone: 'sky' };
  if (kind === 'outcome_unknown' || call.status === 'unknown') {
    return { label: '已提交但未收到回执，等待核对（不会自动重发）', tone: 'orange' };
  }
  if (call.fallbackTools.length) {
    return { label: `已切换替代工具：${call.fallbackTools.map((t) => humanToolTitle(t)).join('、')}`, tone: 'sky' };
  }
  if (kind) return { label: `${ERROR_KIND_HUMAN[kind] ?? '执行失败'}，Agent 正在处理`, tone: 'orange' };
  return { label: '执行失败，Agent 正在处理', tone: 'orange' };
}

/** 工具决定来源人话（decider_source）：模型驱动循环下明示「模型决定调用」，回退路径诚实标注。 */
export function humanDeciderLabel(source: string): string {
  switch ((source ?? '').trim().toLowerCase()) {
    case 'model': return '模型决定调用';
    case 'heuristic': return '规则兜底决定';
    case 'route': return '路线引擎决定';
    default: return '';
  }
}

/** 参数键 → 中文名（partial JSON 人话化用；未知键保留原名但截断）。 */
const ARG_KEY_LABELS: Record<string, string> = {
  category: '品类', keyword: '关键词', keywords: '关键词', query: '查询', q: '查询',
  product: '商品', product_name: '商品', name: '名称', title: '标题', brand: '品牌',
  days: '天数', time_range: '时间范围', market: '市场', platform: '平台', shop_id: '店铺',
  price: '价格', budget: '预算', cost: '成本', limit: '条数', count: '数量',
  question: '问题', text: '文本', message: '消息', reason: '原因', url: '链接',
  order_id: '订单', status: '状态', type: '类型', kind: '类型', sort: '排序',
};

/**
 * 工具参数流式文本人话化：从未闭合的 partial JSON 中提取已成形的键值对，
 * 渐进呈现「正在准备调用：查价格（品类：猫砂…）」。提取不到键值时只给准备态文案，
 * 原始 JSON 不直出（折叠详情可见）。不编造未到达的参数。
 */
export function humanizePartialArgs(tool: string, partialArgsText: string, humanSummary?: string): string {
  const title = humanToolTitle(tool, humanSummary);
  const text = (partialArgsText ?? '').trim();
  if (!text) return `正在准备调用：${title}`;
  const pairs: string[] = [];
  const seen = new Set<string>();
  const pushPair = (key: string, value: string) => {
    const label = ARG_KEY_LABELS[key.toLowerCase()] ?? key;
    const v = value.trim().replace(/\s+/g, ' ');
    if (!v || seen.has(label)) return;
    seen.add(label);
    pairs.push(`${label}：${v.length > 24 ? `${v.slice(0, 24)}…` : v}`);
  };
  // 已闭合的 "key": "value" / "key": number / "key": true|false
  const closedRe = /"([A-Za-z_][\w-]*)"\s*:\s*(?:"((?:[^"\\]|\\.)*)"|(-?\d+(?:\.\d+)?)|(true|false))/g;
  let m: RegExpExecArray | null;
  while ((m = closedRe.exec(text)) !== null && pairs.length < 3) {
    pushPair(m[1], m[2] ?? m[3] ?? m[4] ?? '');
  }
  // 尾部未闭合的字符串值（正在流式输出中）：以 … 明示未完。
  if (pairs.length < 3) {
    const tail = text.match(/"([A-Za-z_][\w-]*)"\s*:\s*"((?:[^"\\]|\\.)*)$/);
    if (tail && tail[2].trim()) {
      const label = ARG_KEY_LABELS[tail[1].toLowerCase()] ?? tail[1];
      if (!seen.has(label)) pairs.push(`${label}：${tail[2].trim().slice(0, 24)}…`);
    }
  }
  const closed = /}\s*$/.test(text);
  return pairs.length
    ? `正在准备调用：${title}（${pairs.join('，')}${closed ? '' : '…'}）`
    : `正在准备调用：${title}…`;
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
