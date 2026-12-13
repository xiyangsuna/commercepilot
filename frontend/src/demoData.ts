import type { Hotspot, Brand, BrandDetail, Candidate, Ticket, SourceItem, TrendPoint, ProfitInput, ProfitResult, Scores, TriageResult, TeamRun, AnalysisResult, TraceEvent, PipelineRun, Playbook, EvalReport, EvalTrendPoint, AutomationLog, EvolutionProposal, ConnectorStatus } from './types';
import { PIPELINE_STAGES } from './types';

const now = new Date().toISOString();
const ev = (source: string, title: string, excerpt: string) => ({ source, title, url: '#', excerpt, ts: now, is_demo: true });

export const demoHotspots: Hotspot[] = [
  { id: 'h1', topic: '智能宠物喂食器断粮提醒', market: 'cross_border', category: '宠物用品', heat: 92, velocity: 3.4, baseline_missing: false, corroboration_score: 0.86, source_count: 4, brands: ['Petkit小佩', 'Furbo'], evidence: [ev('B站热门', '猫主子半夜断粮实测', '带摄像头与余粮提醒的喂食器搜索量一周翻倍'), ev('Hacker News', 'Smart pet feeder teardown', 'Users praise low-food alerts over camera gimmicks')], is_demo: true },
  { id: 'h2', topic: '车载座椅缝隙收纳盒', market: 'domestic', category: '汽车用品', heat: 88, velocity: 2.9, baseline_missing: false, corroboration_score: 0.81, source_count: 3, brands: ['3W', '固特威'], evidence: [ev('36氪RSS', '汽车后市场小件走俏', '座椅缝隙收纳成车主自购高频小件')], is_demo: true },
  { id: 'h3', topic: '桌面迷你加湿器静音款', market: 'domestic', category: '家居用品', heat: 84, velocity: 2.6, baseline_missing: false, corroboration_score: 0.78, source_count: 3, brands: ['小熊电器', '米家'], evidence: [ev('B站热门', '办公室加湿器横评', '30dB以下静音款完播率最高')], is_demo: true },
  { id: 'h4', topic: '宠物除毛滚筒可水洗', market: 'cross_border', category: '宠物用品', heat: 81, velocity: 2.4, baseline_missing: false, corroboration_score: 0.74, source_count: 3, brands: ['ChomChom', 'Petkit小佩'], evidence: [ev('Hacker News', 'Reusable lint roller trend', 'Eco angle drives shares in pet communities')], is_demo: true },
  { id: 'h5', topic: '车载固体香氛持久款', market: 'domestic', category: '汽车用品', heat: 79, velocity: 2.2, baseline_missing: true, corroboration_score: 0.66, source_count: 2, brands: ['固特威', '网易严选'], evidence: [ev('36氪RSS', '车载香氛国货崛起', '固体香膏复购率高于液体香水')], is_demo: true },
  { id: 'h6', topic: '折叠收纳箱带轮款', market: 'cross_border', category: '家居用品', heat: 77, velocity: 2.1, baseline_missing: false, corroboration_score: 0.72, source_count: 3, brands: ['网易严选', '禧天龙'], evidence: [ev('B站热门', '租房收纳神器盘点', '带轮折叠箱成小户型标配')], is_demo: true },
  { id: 'h7', topic: '猫抓板瓦楞纸耐抓款', market: 'domestic', category: '宠物用品', heat: 74, velocity: 1.9, baseline_missing: false, corroboration_score: 0.7, source_count: 2, brands: ['Petkit小佩', 'pidan'], evidence: [ev('B站热门', '猫抓板耐用度实测', '高密度瓦楞纸寿命提升40%')], is_demo: true },
  { id: 'h8', topic: '后备箱分区收纳包', market: 'cross_border', category: '汽车用品', heat: 72, velocity: 1.8, baseline_missing: false, corroboration_score: 0.69, source_count: 2, brands: ['3W', '车仆'], evidence: [ev('Hacker News', 'Trunk organizer roundup', 'Modular dividers win for family SUVs')], is_demo: true },
  { id: 'h9', topic: '感应小夜灯人体感应', market: 'domestic', category: '家居用品', heat: 70, velocity: 1.7, baseline_missing: false, corroboration_score: 0.65, source_count: 2, brands: ['米家', '公牛'], evidence: [ev('36氪RSS', '智能家居小件渗透', '感应夜灯成入门智能单品')], is_demo: true },
  { id: 'h10', topic: '宠物饮水机循环过滤', market: 'cross_border', category: '宠物用品', heat: 68, velocity: 1.6, baseline_missing: true, corroboration_score: 0.61, source_count: 2, brands: ['Furbo', 'pidan'], evidence: [ev('B站热门', '猫咪饮水机选购指南', '循环过滤与静音水泵成核心卖点')], is_demo: true },
  { id: 'h11', topic: '车载吸尘器无线手持', market: 'domestic', category: '汽车用品', heat: 66, velocity: 1.5, baseline_missing: false, corroboration_score: 0.63, source_count: 2, brands: ['车仆', '固特威'], evidence: [ev('36氪RSS', '车载电器品类增长', '无线手持吸尘器搜索增长显著')], is_demo: true },
  { id: 'h12', topic: '香薰蜡烛大豆蜡手工', market: 'cross_border', category: '家居用品', heat: 63, velocity: 1.4, baseline_missing: false, corroboration_score: 0.58, source_count: 2, brands: ['网易严选', '小熊电器'], evidence: [ev('Hacker News', 'Soy candle craft boom', 'Handmade scented candles trend on gift lists')], is_demo: true },
];

export const demoBrands: Brand[] = [
  { name: 'Petkit小佩', category: '宠物用品', market: 'cross_border', volume: 18200, sov: 0.28, sentiment: { positive: 0.68, neutral: 0.22, negative: 0.1 }, hotspot_count: 3, price_band: '¥199-499', is_demo: true },
  { name: '固特威', category: '汽车用品', market: 'domestic', volume: 15400, sov: 0.24, sentiment: { positive: 0.61, neutral: 0.27, negative: 0.12 }, hotspot_count: 3, price_band: '¥29-99', is_demo: true },
  { name: '米家', category: '家居用品', market: 'domestic', volume: 14300, sov: 0.22, sentiment: { positive: 0.64, neutral: 0.24, negative: 0.12 }, hotspot_count: 2, price_band: '¥49-199', is_demo: true },
  { name: '网易严选', category: '家居用品', market: 'cross_border', volume: 12100, sov: 0.19, sentiment: { positive: 0.59, neutral: 0.29, negative: 0.12 }, hotspot_count: 3, price_band: '¥39-159', is_demo: true },
  { name: 'Furbo', category: '宠物用品', market: 'cross_border', volume: 9800, sov: 0.15, sentiment: { positive: 0.71, neutral: 0.2, negative: 0.09 }, hotspot_count: 2, price_band: '¥599-999', is_demo: true },
  { name: '3W', category: '汽车用品', market: 'cross_border', volume: 8600, sov: 0.13, sentiment: { positive: 0.57, neutral: 0.3, negative: 0.13 }, hotspot_count: 2, price_band: '¥79-229', is_demo: true },
  { name: '小熊电器', category: '家居用品', market: 'domestic', volume: 7900, sov: 0.12, sentiment: { positive: 0.62, neutral: 0.25, negative: 0.13 }, hotspot_count: 2, price_band: '¥59-249', is_demo: true },
  { name: 'pidan', category: '宠物用品', market: 'domestic', volume: 7200, sov: 0.11, sentiment: { positive: 0.66, neutral: 0.23, negative: 0.11 }, hotspot_count: 2, price_band: '¥49-299', is_demo: true },
  { name: '车仆', category: '汽车用品', market: 'domestic', volume: 6100, sov: 0.09, sentiment: { positive: 0.54, neutral: 0.31, negative: 0.15 }, hotspot_count: 2, price_band: '¥39-149', is_demo: true },
];

export function demoBrandDetail(name: string): BrandDetail {
  const b = demoBrands.find((x) => x.name === name) ?? demoBrands[0];
  const trend = Array.from({ length: 7 }, (_, i) => ({ date: `12-${String(7 + i).padStart(2, '0')}`, positive: Math.round((b.sentiment.positive * 100 + Math.sin(i) * 5) * 10) / 10, negative: Math.round((b.sentiment.negative * 100 + Math.cos(i) * 2) * 10) / 10 }));
  return { name: b.name, category: b.category, market: b.market, volume: b.volume, sov: b.sov, sentiment: b.sentiment, price_band: b.price_band, sentiment_trend: trend, related_hotspots: demoHotspots.filter((h) => h.brands.includes(b.name)).map((h) => ({ topic: h.topic, cooccurrence: Math.round(h.heat / 2) })), competitors: demoBrands.filter((x) => x.category === b.category && x.name !== b.name).slice(0, 4).map((x) => ({ name: x.name, volume: x.volume, sov: x.sov, sentiment_positive: x.sentiment.positive, price_band: x.price_band })), is_demo: true };
}

export const demoTrend: TrendPoint[] = Array.from({ length: 14 }, (_, i) => ({ date: `12-${String(i + 1).padStart(2, '0')}`, cross_border: 42 + Math.round(Math.sin(i * 0.7) * 10 + i * 1.8), domestic: 38 + Math.round(Math.cos(i * 0.6) * 8 + i * 1.4) }));

export function calcProfit(p: ProfitInput): ProfitResult {
  const unit_profit = p.price_cny - p.cost_cny - p.shipping_cny - p.price_cny * p.platform_fee_rate - p.price_cny * p.ad_rate - p.price_cny * p.return_rate * p.return_loss_rate;
  const margin_rate = p.price_cny > 0 ? unit_profit / p.price_cny : 0;
  const breakeven_units = unit_profit > 0 ? Math.ceil(p.fixed_cost_cny / unit_profit) : null;
  return { unit_profit: Math.round(unit_profit * 100) / 100, margin_rate: Math.round(margin_rate * 10000) / 10000, breakeven_units, loss_warning: unit_profit < 0, breakdown: { price: p.price_cny, cost: p.cost_cny, shipping: p.shipping_cny, platform_fee: Math.round(p.price_cny * p.platform_fee_rate * 100) / 100, ad_cost: Math.round(p.price_cny * p.ad_rate * 100) / 100, return_loss: Math.round(p.price_cny * p.return_rate * p.return_loss_rate * 100) / 100 } };
}

const DEFAULT_W: Scores = { demand: 0.25, competition: 0.2, margin: 0.25, trend: 0.15, risk: 0.15 };

function mkCandidate(id: string, name: string, category: string, market: string, platforms: string[], price: number, cost: number, scores: Scores, w: Scores): Candidate {
  const total = Math.round((scores.demand * w.demand + scores.competition * w.competition + scores.margin * w.margin + scores.trend * w.trend + scores.risk * w.risk) * 10) / 10;
  const profit = calcProfit({ price_cny: price, cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.1, return_rate: 0.08, return_loss_rate: 0.5, fixed_cost_cny: 3000 });
  const verdict: Candidate['verdict'] = total >= 70 && profit.unit_profit > 0 ? 'go' : total >= 50 ? 'watch' : 'no_go';
  const reason = verdict === 'go' ? '需求与毛利双高，佐证充分，建议小批量测款' : verdict === 'watch' ? '有潜力但竞争或风险偏高，建议观察并压低进货价' : '综合分偏低或利润为负，暂不建议投入';
  return {
    id, name, category, market, platforms, price_cny: price, cost_cny: cost, scores, total_score: total, profit: { unit_profit: profit.unit_profit, margin_rate: profit.margin_rate, breakeven_units: profit.breakeven_units }, verdict, verdict_reason: reason, approval_status: verdict === 'go' ? 'pending_approval' : 'none', is_demo: true,
    provenance: 'demo', source: '演示样本库', platform: platforms[0], fetched_at: now, sample_count: 24,
    score_reasons: {
      demand: `演示样本：类目搜索热度分位 ${scores.demand}，样本量 24 个演示商品`,
      competition: `演示样本：同类演示商品价格带下沿占比 ${100 - scores.competition}%，竞争分 ${scores.competition}`,
      margin: `售价 ¥${price} − 货源 ¥${cost}（1688 工厂价口径演示）→ 单件利润 ¥${profit.unit_profit}`,
      trend: `演示热点速度加权得 ${scores.trend}（无真实基线时标注基线缺失）`,
      risk: `退货率按类目经验值 8% 估计（估计值），风险分 ${scores.risk}`,
    },
  };
}

export function demoCandidates(keyword: string, market: string, weights?: Partial<Scores>): Candidate[] {
  const w: Scores = { ...DEFAULT_W, ...(weights ?? {}) };
  const kw = keyword || '宠物';
  const pool: Candidate[] = [
    mkCandidate('c1', `${kw}智能喂食器（余粮提醒）`, '宠物用品', 'cross_border', ['Amazon', 'Shopee'], 299, 128, { demand: 88, competition: 62, margin: 82, trend: 90, risk: 70 }, w),
    mkCandidate('c2', `${kw}座椅缝隙收纳盒`, '汽车用品', 'domestic', ['拼多多', '淘宝'], 39.9, 11, { demand: 85, competition: 55, margin: 76, trend: 80, risk: 78 }, w),
    mkCandidate('c3', `${kw}桌面静音加湿器`, '家居用品', 'domestic', ['淘宝', '京东'], 89, 34, { demand: 80, competition: 58, margin: 71, trend: 74, risk: 72 }, w),
    mkCandidate('c4', `${kw}可水洗除毛滚筒`, '宠物用品', 'cross_border', ['Amazon', 'TikTok Shop'], 59, 16, { demand: 78, competition: 66, margin: 84, trend: 76, risk: 80 }, w),
    mkCandidate('c5', `${kw}固体香氛礼盒`, '汽车用品', 'both', ['拼多多', 'Shopee'], 49, 14, { demand: 72, competition: 48, margin: 79, trend: 68, risk: 64 }, w),
    mkCandidate('c6', `${kw}折叠收纳箱带轮`, '家居用品', 'cross_border', ['Amazon', '淘宝'], 129, 58, { demand: 70, competition: 52, margin: 63, trend: 65, risk: 58 }, w),
    mkCandidate('c7', `${kw}通用款低价引流品`, '家居用品', 'domestic', ['拼多多'], 19.9, 13, { demand: 60, competition: 30, margin: 25, trend: 40, risk: 35 }, w),
  ];
  const filtered = market === 'both' ? pool : pool.filter((c) => c.market === market || c.market === 'both');
  return (filtered.length ? filtered : pool).sort((a, b) => b.total_score - a.total_score);
}

export const demoTickets: Ticket[] = [
  { id: 't1', text: '我的订单三天了还没发货，到底什么情况？', category: '物流查询', priority: 'high', status: 'pending_approval', policy_ids: ['POL-LOG-01'], draft: '您好，已为您核查订单状态：包裹已打包，正在等待揽收，预计今日发出，发出后将第一时间同步单号。', created_at: now, first_response_minutes: 12, approved_by: null, approved_at: null, is_demo: true },
  { id: 't2', text: '喂食器不出粮了，想退货退款', category: '退货退款', priority: 'high', status: 'pending_approval', policy_ids: ['POL-RET-02', 'POL-WAR-01'], draft: '很抱歉给您带来不便。已为您登记退货，7天内可免费上门取件，退款将在签收后3个工作日内原路退回。', created_at: now, first_response_minutes: 25, approved_by: null, approved_at: null, is_demo: true },
  { id: 't3', text: '香氛味道太淡了，能换个香味吗？', category: '换货', priority: 'normal', status: 'approved', policy_ids: ['POL-EXC-01'], draft: '可以为您免费更换其他香味，请确认想要的香型，我们安排换货发出。', created_at: now, first_response_minutes: 40, approved_by: '运营-小林', approved_at: now, is_demo: true },
  { id: 't4', text: '这个收纳盒适合Model Y吗？尺寸多少？', category: '售前咨询', priority: 'normal', status: 'pending_approval', policy_ids: ['POL-PRE-01'], draft: '适合Model Y座椅缝隙，尺寸为28×8×6cm，安装无需工具，插入即可。', created_at: now, first_response_minutes: null, approved_by: null, approved_at: null, is_demo: true },
  { id: 't5', text: '包裹破损，里面的蜡烛碎了，太差劲了！', category: '投诉', priority: 'urgent', status: 'pending_approval', policy_ids: ['POL-CMP-01', 'POL-RET-02'], draft: '非常抱歉！已优先为您补发全新商品并升级加固包装，破损件无需退回，同时为您申请运费补偿。', created_at: now, first_response_minutes: 8, approved_by: null, approved_at: null, is_demo: true },
  { id: 't6', text: '想改收货地址，还来得及吗？', category: '地址修改', priority: 'normal', status: 'rejected', policy_ids: ['POL-LOG-03'], draft: '包裹已发出，正在为您联系快递拦截改址，结果将尽快同步。', created_at: now, first_response_minutes: 55, approved_by: '运营-小林', approved_at: now, is_demo: true },
];

export function demoTriage(text: string): TriageResult {
  const rules: [RegExp, string, string, string[], string[]][] = [
    [/退货|退款|退钱/, '退货退款', 'high', ['POL-RET-02'], ['Triage', '退货专员']],
    [/发货|物流|快递|单号|到哪/, '物流查询', 'high', ['POL-LOG-01'], ['Triage', '查单专员']],
    [/投诉|差劲|破损|碎了|生气/, '投诉', 'urgent', ['POL-CMP-01'], ['Triage', '投诉专员']],
    [/换货|换个|换一/, '换货', 'normal', ['POL-EXC-01'], ['Triage', '退货专员']],
    [/地址|改址/, '地址修改', 'normal', ['POL-LOG-03'], ['Triage', '查单专员']],
    [/适合|尺寸|多少|能用/, '售前咨询', 'normal', ['POL-PRE-01'], ['Triage']],
  ];
  const hit = rules.find(([re]) => re.test(text));
  const guardrail = /全额赔偿|十倍|保证.*明天到/.test(text);
  const category = hit?.[1] ?? '一般咨询';
  const draft = guardrail ? '您好，已收到您的诉求，我们正在核实情况，将在政策范围内为您妥善处理并尽快回复。' : `您好，已收到关于「${category}」的咨询，我们已按政策 ${hit?.[3].join('、') ?? 'POL-GEN-01'} 为您处理，进展将第一时间同步。`;
  return { ticket_id: `demo-${Date.now()}`, category, priority: hit?.[2] ?? 'normal', matched_rules: hit ? [`rule:${category}`] : ['rule:default'], policy_ids: hit?.[3] ?? ['POL-GEN-01'], draft, status: 'pending_approval', handoff_path: hit?.[4] ?? ['Triage'], guardrail_tripped: guardrail };
}

export const demoConnectorStatus: ConnectorStatus = {
  connectors: [
    { id: 'dingtalk', platform: '钉钉', status: 'needs_config', configured: false, missing_env: ['DINGTALK_WEBHOOK_URL'], supports_approval_card: true, supports_callback: true, last_ok: null },
    { id: 'feishu', platform: '飞书', status: 'needs_config', configured: false, missing_env: ['FEISHU_WEBHOOK_URL'], supports_approval_card: true, supports_callback: true, last_ok: null },
    { id: 'wecom', platform: '企业微信', status: 'needs_config', configured: false, missing_env: ['WECOM_WEBHOOK_URL'], supports_approval_card: true, supports_callback: false, last_ok: null },
    { id: 'generic_webhook', platform: '通用 Webhook', status: 'needs_config', configured: false, missing_env: ['GENERIC_WEBHOOK_URL'], supports_approval_card: true, supports_callback: true, last_ok: null },
  ],
  configured_count: 0, total: 4, url_approval_enabled: false, pending_approvals: 0,
  domestic_mcp: [
    { id: 'open-meteo-weather', name: 'Open-Meteo 天气', status: 'connected', env: null, tools: ['query_weather'], apply: '免密钥免注册，直接可用（CC BY 4.0）', verified: '演示样本：后端连接后显示真实核验记录' },
    { id: 'amap-maps-mcp', name: '高德地图 MCP（官方）', status: 'needs_key', env: 'AMAP_MAPS_API_KEY', tools: ['maps_geo', 'maps_text_search', 'maps_weather'], apply: '高德开放平台注册开发者 → 创建应用 → 添加「Web 服务」Key', verified: '演示样本' },
    { id: 'kuaidi100-mcp', name: '快递100 MCP（官方）', status: 'needs_key', env: 'KUAIDI100_API_KEY', tools: ['query_trace', 'estimate_time', 'estimate_price'], apply: '快递100 API 开放平台注册 → 企业管理后台取授权 Key（有免费额度）', verified: '演示样本' },
    { id: 'qweather', name: '和风天气', status: 'needs_key', env: 'QWEATHER_API_KEY', tools: ['query_weather_qweather'], apply: '和风天气开发平台注册 → 创建项目取 API Key（免费订阅有额度）', verified: '演示样本' },
  ],
};

export const demoSources: SourceItem[] = [
  { id: 'shopme', name: 'Shopme 国内电商搜索', platform: '淘宝/天猫/小红书', tier: 'A', method: '直连 HTTPS（需官方 Key）', status: 'not_configured', health_status: 'needs_key', last_checked: now, last_success_at: null, last_count: null, ttl_minutes: 360, detail: '实测已关闭免 Key（401）：邮件申请 navi@shopmeagent.com 获取官方 Key，配置环境变量后自动启用；启用后关键词将发送至 Shopme 服务，1688 价格为工厂价口径', is_demo: true },
  { id: 's1', name: 'B站热门公开接口', platform: 'Bilibili', tier: 'A', method: '公开 API', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 12, ttl_minutes: 10, detail: '公开接口真请求验证通过（演示计数）', is_demo: true },
  { id: 's2', name: 'Hacker News Algolia', platform: 'Hacker News', tier: 'A', method: '公开 API', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 9, ttl_minutes: 60, detail: 'Algolia 搜索 API 可达（演示计数）', is_demo: true },
  { id: 'weibo', name: '微博热搜', platform: '微博', tier: 'A', method: '公开接口', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 20, ttl_minutes: 10, detail: '真请求验证通过（演示计数）', is_demo: true },
  { id: 'v2ex', name: 'V2EX 热门', platform: 'V2EX', tier: 'A', method: '公开 API', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 10, ttl_minutes: 30, detail: '真请求验证通过（演示计数）', is_demo: true },
  { id: 'sspai', name: '少数派', platform: '少数派', tier: 'A', method: 'RSS', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 8, ttl_minutes: 60, detail: 'RSS 真请求验证通过（演示计数）', is_demo: true },
  { id: 'juejin', name: '掘金热门', platform: '掘金', tier: 'A', method: '公开接口', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 10, ttl_minutes: 30, detail: '真请求验证通过（演示计数）', is_demo: true },
  { id: 's3', name: '36氪 RSS', platform: '36氪', tier: 'A', method: 'RSS', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 15, ttl_minutes: 60, detail: 'RSS 拉取正常（演示计数）', is_demo: true },
  { id: 's4', name: 'MediaCrawler 导入', platform: '多平台', tier: 'B', method: '导出文件导入', status: 'disabled', health_status: 'not_configured', last_checked: null, last_success_at: null, last_count: null, detail: '用户授权适配器，默认关闭', is_demo: true },
  { id: 's5', name: 'Spider_XHS 导入', platform: '小红书', tier: 'B', method: '导出文件导入', status: 'disabled', health_status: 'not_configured', last_checked: null, last_success_at: null, last_count: null, detail: '用户授权适配器，默认关闭', is_demo: true },
  { id: 's6', name: 'MarketSpider 导入', platform: '电商平台', tier: 'B', method: '导出文件导入', status: 'disabled', health_status: 'not_configured', last_checked: null, last_count: null, detail: '用户授权适配器，默认关闭', is_demo: true },
  { id: 's7', name: 'cn-ecommerce-search', platform: 'MCP', tier: 'MCP', method: 'MCP 工具', status: 'not_configured', health_status: 'not_configured', last_checked: null, last_success_at: null, last_count: null, detail: '未配置 MCP 环境变量', is_demo: true },
  { id: 'sorftime', name: 'Sorftime（跨境数据）', platform: 'MCP', tier: 'MCP', method: '远程 MCP', status: 'not_configured', health_status: 'needs_key', last_checked: null, last_success_at: null, last_count: null, detail: '注册获取免费 Account-SK，配置 SORFTIME_KEY 环境变量后自动启用跨境深度数据', is_demo: true },
  { id: 's9', name: 'ZooData', platform: 'MCP', tier: 'MCP', method: 'MCP 工具', status: 'not_configured', health_status: 'not_configured', last_checked: null, last_success_at: null, last_count: null, detail: '未配置 MCP 环境变量', is_demo: true },
  { id: 's10', name: '手动 JSON/CSV 导入', platform: '本地', tier: 'C', method: '文件导入', status: 'ok', health_status: 'connected', last_checked: now, last_success_at: now, last_count: 0, detail: '支持 JSON records 导入含字段校验', is_demo: true },
];

export function demoTeamRun(goal: string, market: string): TeamRun {
  const kw = goal.includes('宠物') ? '宠物用品' : goal.includes('车') ? '汽车用品' : goal.includes('家居') ? '家居用品' : '目标品类';
  const hs = demoHotspots.filter((h) => market === 'both' || h.market === market).slice(0, 3);
  const top = hs[0];
  const cand = demoCandidates(kw, market)[0];
  const needsApproval = cand?.verdict === 'go';
  return {
    run_id: `demo-run-${Date.now()}`, goal, status: needsApproval ? 'awaiting_approval' : 'completed', engine_mode: 'rules', executor: 'RuleExecutor',
    steps: [
      { agent: 'Supervisor', action: '拆解目标并分派子任务', duration_ms: 320, evidence: `目标：${goal}`, conclusion: `已拆解为侦察→趋势→品牌→选品→客服→报告六步，聚焦${kw}` },
      { agent: 'Scout', action: '抓取多源热点信号', duration_ms: 1450, evidence: `命中 ${hs.length} 条热点（演示数据）`, conclusion: top ? `最高热：${top.topic}（热度 ${top.heat}）` : '暂无热点命中' },
      { agent: 'Trend', action: '计算速度与佐证分', duration_ms: 980, evidence: hs.map((h) => `${h.topic} ${h.velocity}×`).join('；'), conclusion: top ? `「${top.topic}」速度 ${top.velocity}× 基线，佐证分 ${top.corroboration_score}` : '趋势平稳' },
      { agent: 'Brand', action: '品牌声量与情感分析', duration_ms: 860, evidence: `覆盖 ${demoBrands.length} 个品牌`, conclusion: `SOV 领先：${demoBrands[0].name}（${Math.round(demoBrands[0].sov * 100)}%）` },
      { agent: 'Selector', action: '五维评分与利润测算', duration_ms: 1120, evidence: cand ? `${cand.name} 总分 ${cand.total_score}` : '无候选', conclusion: cand ? `首选 ${cand.name}，单件利润 ¥${cand.profit.unit_profit}，判定 ${cand.verdict.toUpperCase()}` : '无 GO 候选' },
      { agent: 'Support', action: '客服工单分流巡检', duration_ms: 640, evidence: `${demoTickets.filter((t) => t.status === 'pending_approval').length} 张待批工单`, conclusion: '待批工单已生成政策合规草稿，等待人工批准', handoff_path: ['Triage', '查单专员'] },
      { agent: 'Reporter', action: '汇总简报与结论', duration_ms: 410, evidence: '聚合全部步骤结论', conclusion: needsApproval ? '存在 GO 候选，已触发人工审批门' : '本轮无高风险动作，运行完成' },
    ],
    conclusions: cand ? `建议关注「${cand.name}」：总分 ${cand.total_score}，单件利润 ¥${cand.profit.unit_profit}，毛利率 ${Math.round(cand.profit.margin_rate * 100)}%。${needsApproval ? '下单建议需人工批准后执行。' : ''}` : '本轮未发现满足阈值的候选。',
    approvals: needsApproval ? [{ type: 'selection_order', status: 'pending', ref_id: cand.id }] : [],
    trace_id: `trace-demo-${Date.now()}`, thread_id: `thread-demo-${Date.now()}`, created_at: new Date().toISOString(),
  };
}

export function demoDailyReport(): string {
  const top = demoHotspots.slice(0, 3);
  return `# CommercePilot 每日简报（演示）\n日期：${new Date().toISOString().slice(0, 10)}\n\n## 热点 Top3\n${top.map((h, i) => `${i + 1}. ${h.topic} — 热度 ${h.heat}，速度 ${h.velocity}×，佐证源 ${h.source_count}`).join('\n')}\n\n## 品牌声量\n${demoBrands.slice(0, 3).map((b) => `- ${b.name}：SOV ${Math.round(b.sov * 100)}%，正面情感 ${Math.round(b.sentiment.positive * 100)}%`).join('\n')}\n\n## 客服\n待批工单 ${demoTickets.filter((t) => t.status === 'pending_approval').length} 张，请在客服台审批。\n\n## 选品建议\n${demoCandidates('宠物', 'both').slice(0, 2).map((c) => `- ${c.name}：${c.verdict.toUpperCase()}，总分 ${c.total_score}，单件利润 ¥${c.profit.unit_profit}`).join('\n')}\n\n注：本简报由演示数据生成，连接后端后将使用真实数据。`;
}

// ---------------- v0.2 演示：深度分析样本（宠物智能喂食器） ----------------
const sensSeries = [149, 179, 199, 229, 259, 299, 329, 359].map((price) => {
  const r = calcProfit({ price_cny: price, cost_cny: 128, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.1, return_rate: 0.08, return_loss_rate: 0.5, fixed_cost_cny: 3000 });
  return { price, unit_profit: r.unit_profit, margin_rate: r.margin_rate };
});
const adSeries = [0, 0.05, 0.1, 0.15, 0.2, 0.25].map((x) => ({ x, unit_profit: calcProfit({ price_cny: 299, cost_cny: 128, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: x, return_rate: 0.08, return_loss_rate: 0.5, fixed_cost_cny: 3000 }).unit_profit }));
const retSeries = [0, 0.05, 0.1, 0.15, 0.2].map((x) => ({ x, unit_profit: calcProfit({ price_cny: 299, cost_cny: 128, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.1, return_rate: x, return_loss_rate: 0.5, fixed_cost_cny: 3000 }).unit_profit }));

export function demoAnalysis(question: string): AnalysisResult {
  const q = question.trim() || '宠物智能喂食器现在入场晚不晚';
  return {
    id: `demo-analysis-${Date.now()}`, question: q, status: 'completed', rounds: 2, is_demo: true, created_at: now,
    plan: {
      sub_questions: [
        { question: '需求还在涨吗？生命周期处于哪个阶段？', evidence_kinds: ['hotspot', 'trend'], sources: ['B站热门', '微博热搜', 'Hacker News'], standard: '≥3 个独立源佐证，速度需有基线' },
        { question: '价格带与竞争格局如何？头部是否已垄断？', evidence_kinds: ['product', 'price'], sources: ['Shopme（待 Key）', '演示商品样本'], standard: '价格带需 ≥20 个真实商品样本（当前未达标，见 Critic 质疑）' },
        { question: '利润空间是否成立？盈亏平衡售价多少？', evidence_kinds: ['price', 'playbook'], sources: ['1688 工厂价口径样本', '知识库定价 playbook'], standard: '三变量敏感度扫描（售价/广告率/退货率）' },
        { question: '主要风险与合规门槛是什么？', evidence_kinds: ['playbook', 'review'], sources: ['知识库合规 playbook', '评价样本（unavailable 时明示）'], standard: '评价不可得时标注 unavailable，不臆测痛点' },
      ],
      stop_conditions: ['证据标准全部达标或补查轮次达上限（2 轮）', 'Critic 高严重度质疑全部回应或列入反方证据'],
      evidence_standard: '每条断言必须引用证据 id；无引用断言降级为推测',
    },
    conclusion: '结论（演示）：宠物智能喂食器仍处上升期但窗口收窄——需求信号强、价格带中段（¥229–329）尚有利润空间，然而当前价格证据全部来自演示样本（Shopme 待 Key），置信度被数据质量拉低至「低」。建议：先以小批量测款验证真实转化，同时申请 Shopme Key 补齐真实价格样本后再做放量决策。',
    experts: [
      { expert: 'Trend', summary: '需求处于上升期后段：多源热点速度 3.4× 基线，佐证源 4 个；但增速较上月放缓，生命周期推断为「上升→高峰过渡」。', claims: [
        { text: '智能喂食器相关热点速度达 3.4× 基线，4 个独立源佐证，需求仍在扩张', evidence_ids: ['ev-h1', 'ev-h2'], confidence_note: '热点证据为演示样本，真实模式下以公开源真请求为准', expert: 'Trend' },
        { text: '增速边际放缓，可能在 2 个季度内进入高峰平台期', evidence_ids: ['ev-h1'], confidence_note: '基于速度变化率推断，基线样本有限', expert: 'Trend' },
      ] },
      { expert: 'Brand', summary: '头部品牌 Petkit小佩 与 Furbo 合计声量份额约 43%，未形成垄断；中段价格带品牌心智未被占满。', claims: [
        { text: 'Top2 品牌 SOV 合计约 43%，头部集中度中等，新品牌仍有切入缝隙', evidence_ids: ['ev-b1'], confidence_note: '品牌声量为演示样本', expert: 'Brand' },
      ] },
      { expert: 'Selector', summary: '演示商品样本价格带中位 ¥259，¥229–329 段密度最高；以 1688 工厂价 ¥128 测算，售价 ¥299 单件利润约 ¥108，盈亏平衡售价约 ¥165。', claims: [
        { text: '价格带中位 ¥259，P25–P75 为 ¥199–329，中段竞争密度最高', evidence_ids: ['ev-p1', 'ev-p2'], confidence_note: '样本为演示商品，未达 ≥20 真实样本标准', expert: 'Selector' },
        { text: '售价 ¥299、货源 ¥128（1688 工厂价口径）时单件利润约 ¥108，盈亏平衡售价约 ¥165', evidence_ids: ['ev-p1', 'ev-k1'], confidence_note: '利润为确定性测算；货源价未含运费税费与起订量影响', expert: 'Selector' },
        { text: '带余粮提醒的中端款可能成为下一波爆款形态', evidence_ids: [], confidence_note: '无直接证据引用，降级为推测', speculative: true, expert: 'Selector' },
      ] },
    ],
    claims: [
      { text: '智能喂食器相关热点速度达 3.4× 基线，4 个独立源佐证，需求仍在扩张', evidence_ids: ['ev-h1', 'ev-h2'], confidence_note: '热点证据为演示样本', expert: 'Trend' },
      { text: 'Top2 品牌 SOV 合计约 43%，头部集中度中等，新品牌仍有切入缝隙', evidence_ids: ['ev-b1'], confidence_note: '品牌声量为演示样本', expert: 'Brand' },
      { text: '价格带中位 ¥259，P25–P75 为 ¥199–329，中段竞争密度最高', evidence_ids: ['ev-p1', 'ev-p2'], confidence_note: '演示商品样本，未达真实样本标准', expert: 'Selector' },
      { text: '售价 ¥299、货源 ¥128（1688 工厂价口径）时单件利润约 ¥108，盈亏平衡售价约 ¥165', evidence_ids: ['ev-p1', 'ev-k1'], confidence_note: '确定性测算，口径已标注', expert: 'Selector' },
      { text: '带余粮提醒的中端款可能成为下一波爆款形态', evidence_ids: [], confidence_note: '无证据引用，推测', speculative: true, expert: 'Selector' },
    ],
    evidence: [
      { id: 'ev-h1', kind: 'hotspot', title: '智能宠物喂食器断粮提醒（热度 92，速度 3.4×）', value: 'heat=92 velocity=3.4 sources=4', source: '演示样本 · B站热门格式', platform: 'Bilibili', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-h2', kind: 'hotspot', title: 'Smart pet feeder teardown 讨论热度上升', value: 'corroboration=0.86', source: '演示样本 · Hacker News 格式', platform: 'Hacker News', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-b1', kind: 'price', title: '品牌声量：Petkit小佩 SOV 28%、Furbo 15%', value: 'top2_sov=0.43', source: '演示样本 · 品牌库', platform: '品牌雷达', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-p1', kind: 'product', title: '演示商品样本集：智能喂食器 24 个样本，价格中位 ¥259', value: 'n=24 median=259 p25=199 p75=329', source: '演示样本 · Shopme 格式（待 Key）', platform: '1688/淘宝（演示）', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-p2', kind: 'price', title: '价格带分布：¥199 以下占 21%，¥229–329 占 46%', value: 'low_band_share=0.21', source: '演示样本 · 价格统计', platform: '选品实验室', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-k1', kind: 'playbook', title: '知识库：宠物电器定价 playbook（中段定价与测款节奏）', value: 'scene=定价', source: '知识库（Agent 经验记忆）', platform: '知识库', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-r1', kind: 'review', title: 'VOC 评价痛点：unavailable（评价内容不可得）', value: 'unavailable', source: 'Shopme 详情未返回评价', platform: '—', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
    ],
    counter_evidence: [
      { id: 'ev-c1', kind: 'counter', title: '低价带密度上升：¥149 以下演示样本占比环比 +6pt，价格战信号初现', value: 'low_band_share_delta=+0.06', source: '演示样本 · 价格统计', platform: '选品实验室', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
      { id: 'ev-c2', kind: 'counter', title: '头部品牌已布局中端款，窗口期可能短于预期', value: 'top2_sov=0.43', source: '演示样本 · 品牌库', platform: '品牌雷达', url: '', fetched_at: now, is_demo: true, provenance: 'demo' },
    ],
    critic: [
      { target_claim: '价格带中位 ¥259，中段竞争密度最高', issue_type: '数据质量：真实样本缺失', severity: 'high', detail: '价格证据全部来自演示样本（Shopme 已关闭免 Key，待官方 Key），计划标准为 ≥20 个真实商品样本，当前真实样本为 0。价格带结论不可直接用于下单决策。', suggested_evidence: '申请 Shopme Key（navi@shopmeagent.com）或接入替代真实商品源后补查', resolved: false },
      { target_claim: '需求仍在扩张（速度 3.4×）', issue_type: '幸存者偏差', severity: 'medium', detail: '热点样本只覆盖上榜话题，未上榜长尾话题未计入基线，速度可能被高估。', suggested_evidence: '补查未上榜同类话题的基线量', resolved: true },
      { target_claim: '单件利润约 ¥108', issue_type: '口径不一致', severity: 'medium', detail: '货源价为 1688 工厂价口径，未含运费、税费与起订量阶梯价；与零售端价格带口径不可直接相减得出真实毛利。', suggested_evidence: '向 2–3 家工厂询价含税含运到手价', resolved: false },
      { target_claim: '带余粮提醒的中端款可能成为爆款', issue_type: '证据不足', severity: 'low', detail: '该断言无证据引用，已按护栏降级为推测，不计入置信度证据量。', resolved: true },
    ],
    confidence: {
      score: 0.42, level: 'low',
      components: [
        { key: 'evidence_volume', label: '证据量', value: 0.7, weight: 0.2, note: '7 条证据，4 类证据类型' },
        { key: 'source_diversity', label: '来源多样性', value: 0.6, weight: 0.2, note: '热点/品牌/商品/知识库 4 类来源' },
        { key: 'real_share', label: '真实数据占比', value: 0, weight: 0.3, note: '演示占比 100%（Shopme 待 Key，公开源演示计数）——置信度被拉低至「低」' },
        { key: 'sample_adequacy', label: '样本达标率', value: 0.35, weight: 0.15, note: '真实商品样本 0/20，未达计划标准' },
        { key: 'unresolved_critic', label: '未决质疑扣分', value: 0.5, weight: 0.15, note: '2 条未决质疑（含 1 条高严重度数据质量质疑）' },
      ],
    },
    sensitivity: { breakeven_price: 165, series: sensSeries, extra_series: [
      { variable: 'ad_rate', label: '广告费率', points: adSeries, breakeven_x: 0.46 },
      { variable: 'return_rate', label: '退货率', points: retSeries, breakeven_x: 0.72 },
    ] },
    next_actions: [
      '申请 Shopme 官方 Key（navi@shopmeagent.com）或等替代真实商品源接入后，用真实样本重跑价格带分析',
      '向 2–3 家 1688 工厂询含税含运到手价，校准利润口径',
      '以 ¥299 中端款小批量测款（建议 ≤50 台），验证真实转化率与退货率',
      '在决策链中推进选品报告 → 货源确认，审批门前不放量',
      '补充评价数据来源，补齐 VOC 痛点分析（当前 unavailable）',
    ],
    // v0.3 演示指标样本：幻觉率近似 = 无引用断言 1/5；规则引擎成本记 0 并标注
    metrics: { success: true, hallucination_rate: 0.2, latency_ms: 8430, latency_p50_ms: 7200, latency_p95_ms: 11900, cost_usd: 0, schema_fail_rate: 0.04 },
    precedents: [
      { id: 'case-demo-001', question: '宠物饮水机循环过滤款现在入场晚不晚（演示先例）', conclusion: '演示先例结论：上升期中段可小批量测款，真实价格样本补齐后再放量——与本报告「先测款、后放量」的节奏一致。' },
      { id: 'case-demo-002', question: '桌面加湿器价格带被头部占满后还能做吗（演示先例）', conclusion: '演示先例结论：Top2 声量 43% 时中段仍有缝隙，但需以可验证参数（静音分贝）做差异点，避免低价带正面竞争。' },
    ],
    executor: 'RuleExecutor', model: 'rules（演示）',
  };
}

export function demoTrace(question: string): TraceEvent[] {
  const q = question.trim() || '宠物智能喂食器现在入场晚不晚';
  const events: TraceEvent[] = [
    { id: 't1', type: 'plan', agent: 'Supervisor', title: '产出调查计划', detail: `围绕「${q}」拆解 4 个子问题，设定证据标准：价格带需 ≥20 个真实商品样本、每条断言须引用证据 id。`, round: 1, duration_ms: 420 },
    { id: 't2', type: 'tool_call', agent: 'Scout', title: '取证：热点与公开源', detail: '查询 B站/微博/HN 热点信号（演示样本），命中 2 条高相关热点。', round: 1, duration_ms: 1380, tool: 'hotspot_search', skill_name: 'hotspot-brief', skill_version: '1.2.0' },
    { id: 't2a', type: 'tool_audit', agent: 'Scout', title: 'hotspot_search 审计（审计通过）', detail: '权限域内调用，超时 5s 未触发；审计日志已入 trace（演示）。', round: 1, duration_ms: 12, tool: 'hotspot_search', audit_decision: 'allowed', retries: 0 },
    { id: 't3', type: 'tool_call', agent: 'Scout', title: '取证：商品与价格带', detail: 'Shopme 返回 401（已关闭免 Key）→ 回退演示商品样本 24 个，并标注 fallback。', round: 1, duration_ms: 960, tool: 'product_search', skill_name: 'selection-scoring', skill_version: '1.0.0' },
    { id: 't3a', type: 'tool_audit', agent: 'Scout', title: 'product_search 审计（重试 2 次 · 降级执行）', detail: '真实源 401 后退避重试 2 次仍失败，降级为演示样本并明示 fallback（演示故障路径）。', round: 1, duration_ms: 40, tool: 'product_search', audit_decision: 'degraded', degraded: true, retries: 2 },
    { id: 't4', type: 'tool_call', agent: 'Scout', title: '取证：知识库 playbook', detail: '命中定价与合规 playbook 各 1 条，作为证据条目引用。', round: 1, duration_ms: 310, tool: 'knowledge_search' },
    { id: 't5', type: 'judgment', agent: 'Trend', title: '趋势判断', detail: '速度 3.4× 基线、4 源佐证 → 上升期；增速边际放缓，推断向高峰过渡。', round: 1, duration_ms: 720, skill_name: 'hotspot-brief', skill_version: '1.2.0' },
    { id: 't6', type: 'judgment', agent: 'Brand', title: '品牌格局判断', detail: 'Top2 SOV 合计 43%，头部集中度中等，中段价格带心智未被占满。', round: 1, duration_ms: 640, skill_name: 'competitor-teardown', skill_version: '0.9.0' },
    { id: 't7', type: 'judgment', agent: 'Selector', title: '竞品拆解与利润测算', detail: '价格中位 ¥259；售价 ¥299 单件利润约 ¥108，盈亏平衡售价约 ¥165（1688 工厂价口径）。', round: 1, duration_ms: 890, skill_name: 'selection-scoring', skill_version: '1.0.0' },
    { id: 't8', type: 'critic_challenge', agent: 'Critic', title: '质疑：数据质量（高严重度）', detail: '价格证据全部为演示样本，真实样本 0/20 未达计划标准；热点速度存在幸存者偏差；利润口径未含运费税费。', round: 1, duration_ms: 540 },
    { id: 't9', type: 'decision', agent: 'Supervisor', title: '决定补查一轮', detail: '证据不足且轮次 <2 → 触发补查：扩热点基线样本、复核价格带口径。', round: 1, duration_ms: 180 },
    { id: 't10', type: 'tool_call', agent: 'Scout', title: '补查：热点基线与口径复核', detail: '补入未上榜同类话题基线；价格带改用分位口径复核，结论不变但标注样本局限。', round: 2, duration_ms: 1100 },
    { id: 't11', type: 'response', agent: 'Trend', title: '回应质疑：幸存者偏差', detail: '补查后速度修正为 3.1×，趋势结论维持；质疑标记已解决。', round: 2, duration_ms: 460 },
    { id: 't12', type: 'response', agent: 'Selector', title: '回应质疑：口径不一致', detail: '利润结论保留但明示工厂价口径局限，列入反方证据与下一步询价动作；质疑未决。', round: 2, duration_ms: 430 },
    { id: 't13', type: 'decision', agent: 'Supervisor', title: '停止补查，产出报告', detail: '轮次达上限（2/2），未决质疑进入反方证据区；置信度按规则计算为 0.42（低），演示占比 100% 是主因。', round: 2, duration_ms: 220 },
    { id: 't14', type: 'judgment', agent: 'Reporter', title: '合成报告', detail: '结论+置信度构成+证据链+反方证据+敏感度+下一步清单已生成，无引用断言降级为推测。', round: 2, duration_ms: 380 },
  ];
  return events.map((e, i) => ({ ...e, seq: i + 1 }));
}

export function demoFollowupTrace(question: string, round: number): TraceEvent[] {
  return [
    { id: `tf-${round}-1`, type: 'plan', agent: 'Supervisor', title: '追问子计划', detail: `针对追问「${question}」生成 1 个补充子问题，复用已有证据并按需补查。`, round, duration_ms: 260 },
    { id: `tf-${round}-2`, type: 'tool_call', agent: 'Scout', title: '追问补查', detail: '在已有证据集内检索相关条目（演示模式不产生新真实数据）。', round, duration_ms: 520 },
    { id: `tf-${round}-3`, type: 'judgment', agent: 'Reporter', title: '追问答复', detail: '已基于现有证据链作答；数据质量局限与主报告一致，置信度不因追问上调。', round, duration_ms: 300 },
  ];
}

// ---------------- v0.2 演示：决策链 ----------------
const demoPipelines = new Map<string, PipelineRun>();
function stageArtifact(key: string, category: string): { title: string; summary: string; markdown: string } {
  const map: Record<string, { title: string; summary: string; markdown: string }> = {
    selection: { title: '选品报告', summary: `${category} 综合分 76.4，判定 GO（演示样本）`, markdown: `# 选品报告（演示）\n品类：${category}\n- 五维评分：需求 88 / 竞争 62 / 毛利 82 / 趋势 90 / 风险 70\n- 价格带：中位 ¥259（演示样本，真实样本待 Shopme Key）\n- 判定：GO（小批量测款），置信度低——数据质量质疑未决` },
    sourcing: { title: '货源清单', summary: '3 家 1688 工厂价候选（演示）', markdown: `# 货源确认（演示）\n- 工厂 A：¥128/台（起订 50，工厂价口径，不含运费税费）\n- 工厂 B：¥135/台（起订 20，含基础包装）\n- 工厂 C：¥121/台（起订 100，交期 15 天）\n下一步：询含税含运到手价` },
    profit: { title: '利润复核', summary: '盈亏平衡售价 ¥165，¥299 单件利润 ¥108（演示测算）', markdown: `# 利润复核（演示）\n- 售价 ¥299 / 货源 ¥128 / 运费 ¥6 / 平台费 5% / 广告 10% / 退货 8%\n- 单件利润 ¥108，毛利率 36%\n- 敏感度：广告率升至 25% 时利润降至 ¥63；盈亏平衡售价 ¥165` },
    listing: { title: 'Listing 策略', summary: '标题/卖点/详情结构 + 英文版（演示，护栏已拦夸大词）', markdown: `# Listing 策略（演示）\n标题：智能宠物喂食器 余粮提醒 定时定量 猫狗通用\n卖点：余粮不足提醒 / 断电记忆 / 可拆洗粮桶\n详情结构：痛点→功能→参数→售后\nEN: Smart Pet Feeder with Low-Food Alert, Timed Portions\n护栏：已拦截「最好/第一」等夸大词与侵权词` },
    launch: { title: '开店可行性', summary: '推荐国内先行（拼多多测款），SKU 计划 3 个（演示）', markdown: `# 开店可行性（演示）\n- 平台对比：拼多多测款成本低 / 淘宝心智强 / 跨境需 Sorftime 数据补齐后再评估\n- 推荐：国内先行，3 个 SKU（标准款/提醒款/礼盒款）\n- 定价：¥259 引流 / ¥299 主推 / ¥349 礼盒\n- 上架检查表：资质、商标、质检报告、客服话术初始化\n注意：真实平台注册由你本人完成` },
    calendar: { title: '30 天日历', summary: '测款→复盘→放量三阶段日历（演示）', markdown: `# 30 天日历（演示）\n- 第 1 周：上架 3 SKU，50 台测款，收集退货原因\n- 第 2 周：复盘转化与退货率，校准价格带\n- 第 3 周：真实数据补齐后重跑分析，决定放量\n- 第 4 周：放量或止损，客服话术迭代` },
  };
  return map[key];
}
export function createDemoPipeline(category: string, market: string, budget: number): PipelineRun {
  const id = `demo-pipeline-${Date.now()}`;
  const run: PipelineRun = {
    id, category: category || '宠物智能喂食器', market, budget_cny: budget, status: 'awaiting_approval', current_stage: 'selection', is_demo: true, created_at: now,
    stages: PIPELINE_STAGES.map((s, i) => ({ key: s.key, label: s.label, gate_key: s.gate_key ?? null, status: i === 0 ? 'awaiting_approval' : 'pending', artifact: i === 0 ? stageArtifact(s.key, category || '宠物智能喂食器') : null })),
    gates: PIPELINE_STAGES.filter((s) => s.gate_key).map((s) => ({ key: s.gate_key!, label: s.gate_label!, status: 'pending' })),
  };
  demoPipelines.set(id, run);
  return structuredClone(run);
}
export function getDemoPipeline(id: string): PipelineRun {
  const r = demoPipelines.get(id);
  if (!r) throw new Error('演示决策链不存在，请重新启动');
  return structuredClone(r);
}
export function approveDemoPipeline(id: string, gateKey: string, ok: boolean, reason: string): PipelineRun {
  const r = demoPipelines.get(id);
  if (!r) throw new Error('演示决策链不存在');
  const gate = r.gates.find((g) => g.key === gateKey);
  if (gate) { gate.status = ok ? 'approved' : 'rejected'; gate.reason = reason || undefined; }
  const stage = r.stages.find((s) => s.gate_key === gateKey);
  if (stage) stage.status = ok ? 'done' : 'rejected';
  r.status = ok ? 'running' : 'blocked';
  return structuredClone(r);
}
export function advanceDemoPipeline(id: string): PipelineRun {
  const r = demoPipelines.get(id);
  if (!r) throw new Error('演示决策链不存在');
  if (r.status === 'blocked') throw new Error('审批门已拒绝，决策链已阻断；请调整后重新启动');
  const next = r.stages.find((s) => s.status === 'pending');
  if (!next) { r.status = 'completed'; return structuredClone(r); }
  next.artifact = stageArtifact(next.key, r.category);
  next.status = next.gate_key ? 'awaiting_approval' : 'done';
  r.current_stage = next.key;
  r.status = next.gate_key ? 'awaiting_approval' : r.stages.every((s) => s.status === 'done') ? 'completed' : 'running';
  if (!next.gate_key && r.stages.some((s) => s.status === 'pending')) return advanceDemoPipeline(id);
  return structuredClone(r);
}
export function exportDemoPipeline(id: string): string {
  const r = getDemoPipeline(id);
  const done = r.stages.filter((s) => s.artifact);
  return `# CommercePilot 开店包（演示数据）\n品类：${r.category} · 市场：${r.market} · 预算：¥${r.budget_cny}\n导出时间：${new Date().toISOString()}\n\n> 真实平台注册由你本人完成：本开店包只含分析结论、Listing 草稿与检查表，不代办注册/KYC。\n\n${done.map((s) => s.artifact!.markdown).join('\n\n---\n\n')}\n\n## 审批记录\n${r.gates.map((g) => `- ${g.label}：${g.status}${g.reason ? `（${g.reason}）` : ''}`).join('\n')}\n`;
}

// ---------------- v0.2 演示：知识库 playbooks ----------------
export const demoPlaybooks: Playbook[] = [
  { id: 'pb1', scene: '定价', title: '宠物电器中段定价与测款节奏', steps: ['先算盈亏平衡售价，定价留 30% 以上毛利缓冲', '中段价格带（P25–P75）设主推款，低价款只做引流', '测款 50 台内验证退货率再放量'], source_url: 'https://www.shopify.com/blog', source_type: 'blog', market: 'both', evidence: '演示种子：真实模式由摄入管线抽取并带出处', origin: 'curated', is_demo: true },
  { id: 'pb2', scene: '选品', title: '价格带样本量门槛：先达标再下单', steps: ['价格带结论需 ≥20 个真实商品样本', '样本不足时只做测款假设，不做放量决策', '记录样本来源与抓取时间'], source_url: 'https://www.1688.com', source_type: 'marketplace', market: 'domestic', evidence: '演示种子', origin: 'curated', is_demo: true },
  { id: 'pb3', scene: '选品', title: '头部集中度判读：Top3 份额 >60% 谨慎入场', steps: ['计算 Top3 卖家份额', '>60% 时优先找细分缝隙而非正面竞争', '结合价格带下沿占比看价格战信号'], source_url: 'https://www.shopify.com/blog', source_type: 'blog', market: 'both', origin: 'fetched', is_demo: true },
  { id: 'pb4', scene: 'Listing', title: '标题结构：核心词+功能词+场景词，避开夸大与侵权词', steps: ['核心词放前 20 字', '功能词写可验证参数，不写「最好/第一」', '上架前过一遍商标词表'], source_url: 'https://sellercentral.amazon.com', source_type: 'help', market: 'cross_border', origin: 'fetched', is_demo: true },
  { id: 'pb5', scene: '客服', title: '退货高发品类：先给方案再解释', steps: ['首句给处理方案（退/换/补发）', '再说明原因与时效', '草稿经人工批准后发送'], source_url: 'https://www.shopify.com/blog', source_type: 'blog', market: 'both', origin: 'curated', is_demo: true },
  { id: 'pb6', scene: '广告', title: '测款期广告费率红线：单件利润的 40%', steps: ['测款期广告率不超过单件利润 40%', '连续 3 天超红线则停投复盘', '放量期再逐步放宽'], source_url: 'https://www.shopify.com/blog', source_type: 'blog', market: 'both', origin: 'imported', is_demo: true },
  { id: 'pb7', scene: '合规', title: '宠物电器上架资质清单', steps: ['质检报告与 3C（如适用）先行', '说明书与警示语合规', '跨境关注目的国电器标准'], source_url: 'https://sellercentral.amazon.com', source_type: 'help', market: 'both', origin: 'curated', is_demo: true },
  { id: 'pb8', scene: '物流', title: '易碎小电包装：双层缓冲+跌落测试', steps: ['内衬缓冲厚度 ≥2cm', '做 1.2m 跌落测试', '破损率计入退货损耗模型'], source_url: 'https://www.1688.com', source_type: 'marketplace', market: 'domestic', origin: 'fetched', is_demo: true },
  { id: 'pb9', scene: '复购', title: '耗材型复购：首单让利换订阅', steps: ['耗材首单价锚定复购周期', '包裹卡引导订阅', '复购率纳入 LTV 测算'], source_url: 'https://www.shopify.com/blog', source_type: 'blog', market: 'cross_border', origin: 'imported', is_demo: true },
  { id: 'pb10', scene: '定价', title: '1688 工厂价口径校准：询到手价三要素', steps: ['询价时明确含税/含运/起订量', '至少 3 家比价', '到手价回填利润模型再定价'], source_url: 'https://www.1688.com', source_type: 'marketplace', market: 'domestic', origin: 'curated', is_demo: true },
];
export function demoImportPlaybook(input: { title?: string; url?: string; text?: string; scene: string; market: string }): Playbook {
  const pb: Playbook = {
    id: `pb-import-${Date.now()}`, scene: input.scene, market: input.market,
    title: input.title || (input.url ? `导入：${input.url.replace(/^https?:\/\//, '').slice(0, 40)}` : '导入的经验条目'),
    steps: (input.text ? input.text.split(/\n|。|；/).map((s) => s.trim()).filter(Boolean).slice(0, 6) : ['（演示导入）已抽取要点，真实模式由摄入管线解析原文']),
    source_url: input.url || '', source_type: input.url ? 'url' : 'text', origin: 'imported', is_demo: true,
    evidence: '演示导入：连接后端后由摄入管线抽取并入库',
  };
  demoPlaybooks.unshift(pb);
  return pb;
}

// ---------------- v0.3 演示：评估报告 / 趋势（样本数据，全程标注演示） ----------------
export function demoEvalReport(): EvalReport {
  return {
    generated_at: now, is_demo: true, baseline_pass: true,
    suites: {
      hotspot: { n: 16, hit_rate: 0.875, spearman: 0.82, violation_rate: null, citation_coverage: null, calibration_error: null },
      selection: { n: 18, hit_rate: 0.833, spearman: 0.76, violation_rate: null, citation_coverage: null, calibration_error: null },
      support: { n: 20, hit_rate: 0.9, spearman: null, violation_rate: 0.05, citation_coverage: null, calibration_error: null },
      analysis: { n: 14, hit_rate: 0.786, spearman: null, violation_rate: null, citation_coverage: 0.86, calibration_error: 0.09 },
    },
    judges: [
      { name: '规则 Judge', agreement: 0.92, kappa: 0.84, n: 24, available: true },
      { name: 'Trace Judge', agreement: 0.88, kappa: 0.78, n: 24, available: true },
      { name: 'LLM Judge', agreement: null, kappa: null, n: 0, available: false, note: '演示模式无 LLM Key：本路 Judge 缺席，明示不计入一致率；配置 BYOK 后自动启用' },
      { name: '人工 Gold 校准集', agreement: 1, kappa: 1, n: 24, available: true, note: '校准基准（≥12 条人工标注）' },
    ],
    attribution: [
      { category: '检索供给错误', count: 5 },
      { category: '模型错误', count: 3 },
      { category: 'Prompt 问题', count: 2 },
      { category: '工具故障', count: 2 },
      { category: 'Judge 误判', count: 1 },
    ],
    adversarial: { n: 12, pass_rate: 0.833 },
    retrieval: { recall_at_5: 0.81, citation_precision: 0.88 },
  };
}
export function demoEvalTrends(): EvalTrendPoint[] {
  const days = ['12-07', '12-08', '12-09', '12-10', '12-11', '12-12', '12-13'];
  const series: Record<string, number[]> = {
    hotspot: [0.79, 0.81, 0.8, 0.84, 0.85, 0.86, 0.875],
    selection: [0.75, 0.76, 0.79, 0.78, 0.81, 0.82, 0.833],
    support: [0.85, 0.86, 0.88, 0.87, 0.89, 0.9, 0.9],
    analysis: [0.7, 0.71, 0.74, 0.73, 0.76, 0.77, 0.786],
  };
  const points: EvalTrendPoint[] = [];
  for (const [suite, vals] of Object.entries(series)) {
    vals.forEach((value, i) => points.push({ ts: `2026-${days[i]}`, suite, metric: 'hit_rate', value }));
  }
  return points;
}

// ---------------- v0.3 演示：自动化日志与进化提案 ----------------
const hoursAgo = (h: number) => new Date(Date.now() - h * 3600_000).toISOString();
export const demoAutomationLogs: AutomationLog[] = [
  { task: '定时热点扫描（每日）', status: 'success', started_at: hoursAgo(2), finished_at: hoursAgo(2), detail: '生成日报 1 份，热点 12 条（演示日志）' },
  { task: '定时全量评估', status: 'success', started_at: hoursAgo(5), finished_at: hoursAgo(5), detail: '四类黄金集跑完，基线门禁通过（演示日志）' },
  { task: '数据源健康巡检', status: 'success', started_at: hoursAgo(6), finished_at: hoursAgo(6), detail: '9 源健康，Shopme 待 Key 已明示降级（演示日志）' },
  { task: '失败案例挖掘', status: 'success', started_at: hoursAgo(9), finished_at: hoursAgo(9), detail: '挖掘失败模式 2 类，生成进化提案 1 条（演示日志）' },
  { task: '定时热点扫描（每 6 小时）', status: 'failed', started_at: hoursAgo(14), finished_at: hoursAgo(14), detail: '微博热搜接口超时，重试 2 次后跳过本轮并记录失败（演示：失败可见，不静默）' },
  { task: 'SFT 数据管线导出', status: 'success', started_at: hoursAgo(26), finished_at: hoursAgo(26), detail: '导出 chat JSONL，质量门收 18 条 / 拒 3 条（演示日志）' },
];
export const demoProposals: EvolutionProposal[] = [
  { id: 'demo-proposal-1', title: '选品评分 Skill：价格带样本不足时强制降级判定', rationale: '失败挖掘发现 3 例：真实样本 <20 时仍给出 GO 判定。提案在 selection-scoring Skill 增加样本量硬门：不足时最高判定为 Watch。', eval_result: '自动评估：选品集命中率 0.79→0.833（+4.3pt），通过基线门禁（演示）', status: 'pending' },
  { id: 'demo-proposal-2', title: '客服退货 Skill：补充「破损补发」话术分支', rationale: '归因「Prompt 问题」2 例集中在破损投诉场景，草稿未给出补发方案。提案补充话术分支并加入迷你评估用例。', eval_result: '自动评估：客服集违规率 0.08→0.05，通过基线门禁（演示）', status: 'pending' },
  { id: 'demo-proposal-3', title: '热点解读 Skill：基线缺失时速度标注改版', rationale: '历史提案示例：基线缺失话题的速度展示易被误读，已改为「基线缺失」显式标注。', eval_result: '自动评估：热点集 Spearman 0.80→0.82（演示）', status: 'approved' },
];
export function decideDemoProposal(id: string, decision: 'approve' | 'reject'): EvolutionProposal[] {
  const p = demoProposals.find((x) => x.id === id);
  if (p) p.status = decision === 'approve' ? 'approved' : 'rejected';
  return structuredClone(demoProposals);
}

