import type { Hotspot, Brand, BrandDetail, Candidate, Ticket, SourceItem, TrendPoint, ProfitInput, ProfitResult, Scores, TriageResult, TeamRun } from './types';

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
  return { id, name, category, market, platforms, price_cny: price, cost_cny: cost, scores, total_score: total, profit: { unit_profit: profit.unit_profit, margin_rate: profit.margin_rate, breakeven_units: profit.breakeven_units }, verdict, verdict_reason: reason, approval_status: verdict === 'go' ? 'pending_approval' : 'none', is_demo: true };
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

export const demoSources: SourceItem[] = [
  { id: 's1', name: 'B站热门公开接口', platform: 'Bilibili', tier: 'A', method: '公开 API', status: 'ok', last_checked: now, detail: '公开接口真请求验证通过' },
  { id: 's2', name: 'Hacker News Algolia', platform: 'Hacker News', tier: 'A', method: '公开 API', status: 'ok', last_checked: now, detail: 'Algolia 搜索 API 可达' },
  { id: 's3', name: '36氪 RSS', platform: '36氪', tier: 'A', method: 'RSS', status: 'ok', last_checked: now, detail: 'RSS 拉取正常' },
  { id: 's4', name: 'MediaCrawler 导入', platform: '多平台', tier: 'B', method: '导出文件导入', status: 'disabled', last_checked: null, detail: '用户授权适配器，默认关闭' },
  { id: 's5', name: 'Spider_XHS 导入', platform: '小红书', tier: 'B', method: '导出文件导入', status: 'disabled', last_checked: null, detail: '用户授权适配器，默认关闭' },
  { id: 's6', name: 'MarketSpider 导入', platform: '电商平台', tier: 'B', method: '导出文件导入', status: 'disabled', last_checked: null, detail: '用户授权适配器，默认关闭' },
  { id: 's7', name: 'cn-ecommerce-search', platform: 'MCP', tier: 'MCP', method: 'MCP 工具', status: 'not_configured', last_checked: null, detail: '未配置 MCP 环境变量' },
  { id: 's8', name: 'Sorftime', platform: 'MCP', tier: 'MCP', method: 'MCP 工具', status: 'not_configured', last_checked: null, detail: '未配置 MCP 环境变量' },
  { id: 's9', name: 'ZooData', platform: 'MCP', tier: 'MCP', method: 'MCP 工具', status: 'not_configured', last_checked: null, detail: '未配置 MCP 环境变量' },
  { id: 's10', name: '手动 JSON/CSV 导入', platform: '本地', tier: 'C', method: '文件导入', status: 'ok', last_checked: now, detail: '支持 JSON records 导入含字段校验' },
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
