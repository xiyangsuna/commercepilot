// Pages 展示版演示数据集 · 平台/治理/分析域（deep2-pages）。
// 与 data.ts 的经营数据互引：Agent 待批准数、LLM 成本、治理指标均由经营数据集现算或对齐。
import { HOTSPOTS, PIPELINES, PRICE_PROPOSALS, PRODUCTS, RUNS, TICKETS, mockAt, type AnyRec } from './data';

export const AGENTS: AnyRec[] = [
  { id: 'Supervisor', role: '编排主管', responsibilities: '制定调查计划、调度专家、审批门与重规划决策、汇总置信度结论', service_capabilities: ['plan', 'replan', 'approval_gate'], domain: 'today', domain_label: '今日运营' },
  { id: 'Scout', role: '证据侦察', responsibilities: '盘点数据源、采集价格带/商品/热点证据并标注来源', service_capabilities: ['evidence_gather'], domain: 'products', domain_label: '商品中心' },
  { id: 'Trend', role: '趋势分析', responsibilities: '热点排序、增速与 corroboration 评估、日报生成', service_capabilities: ['hotspot_rank'], domain: 'hotspots', domain_label: '市场洞察' },
  { id: 'Brand', role: '品牌与竞品', responsibilities: '品牌声量、情感与竞品价格带分析', service_capabilities: ['brand_analysis'], domain: 'hotspots', domain_label: '市场洞察' },
  { id: 'Selector', role: '选品决策', responsibilities: '五维选品评分、利润测算与 Go/No-Go 判定', service_capabilities: ['selection_score', 'profit_calc'], domain: 'selection', domain_label: '商品中心' },
  { id: 'Support', role: '客服分流', responsibilities: '工单分类、政策匹配、回复草稿与升级扫描', service_capabilities: ['triage', 'draft_reply'], domain: 'support', domain_label: '客户中心' },
  { id: 'Reporter', role: '报告生成', responsibilities: '日报/周报/复盘报告与结论沉淀', service_capabilities: ['report_generate'], domain: 'review', domain_label: '数据分析' },
  { id: 'Critic', role: '质疑审查', responsibilities: '对结论做反例质疑、证据缺口与置信度校准', service_capabilities: ['critic_challenge'], domain: 'team', domain_label: 'Agent 团队中心' },
  { id: 'Listing', role: '上架物料', responsibilities: '标题/卖点/详情文案生成与合规检查', service_capabilities: ['listing_generate'], domain: 'listing', domain_label: '商品中心' },
];

export function agentPending(agentId: string, tickets = TICKETS, proposals = PRICE_PROPOSALS, pipelines = PIPELINES, runs = RUNS): number {
  const pendingTickets = tickets.filter((t) => t.status === 'pending_approval').length;
  const pendingProposals = proposals.filter((p) => p.status === 'pending').length;
  const pendingGates = pipelines.filter((p) => p.status === 'awaiting_approval').reduce((s, p) => s + (p.gates.some((g) => g.status === 'pending') ? 1 : 0), 0);
  const awaitingRuns = runs.filter((r) => r.status === 'awaiting_approval').length;
  switch (agentId) {
    case 'Support': return pendingTickets;
    case 'Selector': return pendingProposals;
    case 'Listing': return pendingGates;
    case 'Supervisor': return awaitingRuns;
    default: return 0;
  }
}
export function totalPendingApprovals(tickets = TICKETS, proposals = PRICE_PROPOSALS, pipelines = PIPELINES, runs = RUNS): number {
  return AGENTS.reduce((s, a) => s + agentPending(a.id, tickets, proposals, pipelines, runs), 0);
}

export const TOOLS: AnyRec[] = [
  { name: 'search_hotspots', description: '检索热点话题与热度（演示工具）', category: 'market', server_id: 'mock-mcp-data', server_name: '演示数据源 MCP', permission_scope: ['read'], idempotent: true, audit: true, executable: true, timeout_s: 15, max_retries: 1, call_count: 42, error_count: 1, avg_latency_ms: 320 },
  { name: 'analyze_selection', description: '选品五维评分与结论（演示工具）', category: 'selection', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['read'], idempotent: true, audit: true, executable: true, timeout_s: 30, max_retries: 1, call_count: 18, error_count: 0, avg_latency_ms: 860 },
  { name: 'calc_profit', description: '利润测算：单台利润/毛利率/回本单数（演示工具）', category: 'selection', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['read'], idempotent: true, audit: false, executable: true, timeout_s: 5, max_retries: 0, call_count: 57, error_count: 0, avg_latency_ms: 24 },
  { name: 'query_orders', description: '查询订单与经营汇总（演示工具）', category: 'orders', server_id: 'mock-mcp-data', server_name: '演示数据源 MCP', permission_scope: ['read'], idempotent: true, audit: true, executable: true, timeout_s: 10, max_retries: 1, call_count: 33, error_count: 0, avg_latency_ms: 140 },
  { name: 'query_inventory', description: '查询库存台账与低水位（演示工具）', category: 'inventory', server_id: 'mock-mcp-data', server_name: '演示数据源 MCP', permission_scope: ['read'], idempotent: true, audit: true, executable: true, timeout_s: 10, max_retries: 1, call_count: 21, error_count: 0, avg_latency_ms: 96 },
  { name: 'triage_ticket', description: '客服工单分类与草稿生成（演示工具）', category: 'support', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['write_draft'], idempotent: false, audit: true, executable: true, timeout_s: 20, max_retries: 1, call_count: 26, error_count: 1, avg_latency_ms: 540 },
  { name: 'generate_listing', description: '生成上架物料文案（演示工具）', category: 'listing', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['write_draft'], idempotent: false, audit: true, executable: true, timeout_s: 60, max_retries: 1, call_count: 9, error_count: 0, avg_latency_ms: 2100 },
  { name: 'send_dingtalk_card', description: '发送钉钉审批卡片（演示工具，未配置时不发送）', category: 'notify', server_id: 'mock-mcp-notify', server_name: '演示通知 MCP', permission_scope: ['notify'], idempotent: false, audit: true, executable: false, timeout_s: 10, max_retries: 1, call_count: 0, error_count: 0, avg_latency_ms: null },
  { name: 'query_express', description: '查询物流轨迹（演示工具）', category: 'orders', server_id: 'mock-mcp-data', server_name: '演示数据源 MCP', permission_scope: ['read'], idempotent: true, audit: false, executable: true, timeout_s: 10, max_retries: 1, call_count: 14, error_count: 0, avg_latency_ms: 210 },
  { name: 'request_approval', description: '向商家发起审批请求（演示工具）', category: 'governance', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['approval'], idempotent: false, audit: true, executable: true, timeout_s: 5, max_retries: 0, call_count: 11, error_count: 0, avg_latency_ms: 45 },
];

export const MCP_SERVERS: AnyRec[] = [
  { id: 'mock-mcp-core', name: '演示核心 MCP', kind: 'builtin', status: 'connected', detail: '演示数据：核心工具服务（展示用）', enabled: true, transport: 'stdio', source: 'mock' },
  { id: 'mock-mcp-data', name: '演示数据源 MCP', kind: 'builtin', status: 'connected', detail: '演示数据：订单/库存/热点查询（展示用）', enabled: true, transport: 'stdio', source: 'mock' },
  { id: 'mock-mcp-notify', name: '演示通知 MCP', kind: 'connector', status: 'needs_config', detail: '演示数据：通知渠道未配置时不发送', enabled: false, transport: 'http', source: 'mock' },
  { id: 'mock-mcp-maps', name: '演示地图 MCP', kind: 'connector', status: 'needs_key', detail: '演示数据：地图工具需配置密钥', enabled: false, transport: 'http', source: 'mock' },
];

export const SKILLS: AnyRec[] = [
  { name: 'selection-scoring', version: '1.2.0', title: '选品五维评分', description: '按需求/竞争/毛利/趋势/风险五维给候选打分并给出 Go/Watch/No-Go（演示技能）', category: '选品', tools: ['analyze_selection', 'calc_profit'], eval_case_count: 24, valid: true, source: 'builtin', enabled: true },
  { name: 'support-triage', version: '2.0.1', title: '客服分流与草稿', description: '工单分类、政策匹配与回复草稿生成，发送前人工批准（演示技能）', category: '客服', tools: ['triage_ticket'], eval_case_count: 40, valid: true, source: 'builtin', enabled: true },
  { name: 'hotspot-briefing', version: '1.0.3', title: '热点日报', description: '热点排序与可执行动作提炼（演示技能）', category: '市场洞察', tools: ['search_hotspots'], eval_case_count: 16, valid: true, source: 'builtin', enabled: true },
  { name: 'listing-copy', version: '1.4.0', title: '上架文案生成', description: '标题/卖点/详情生成与广告法合规检查（演示技能）', category: '上架', tools: ['generate_listing'], eval_case_count: 20, valid: true, source: 'builtin', enabled: true },
  { name: 'weekly-review', version: '0.9.2', title: '经营周复盘', description: '订单聚合、利润归因与结论命中率复盘（演示技能）', category: '复盘', tools: ['query_orders', 'query_inventory'], eval_case_count: 12, valid: true, source: 'builtin', enabled: true },
  { name: 'price-watch', version: '1.1.0', title: '调价巡检', description: '监控价格带并生成调价提议待批准（演示技能）', category: '商品', tools: ['search_hotspots', 'calc_profit'], eval_case_count: 10, valid: true, source: 'builtin', enabled: false },
];

export const PROMPTS: AnyRec[] = [
  { id: 'mock-prompt-01', scene: '选品', name: '选品结论模板', template: '基于证据对「{{keyword}}」给出 Go/Watch/No-Go 结论，引用价格带与利润测算（演示模板）。', variables: ['keyword'], version: 3, source: 'builtin', is_default: true, updated_at: mockAt(6, 10) },
  { id: 'mock-prompt-02', scene: '客服', name: '工单回复草稿模板', template: '按政策《{{policy}}》回复买家问题「{{text}}」，语气友好、不承诺未标注功效（演示模板）。', variables: ['policy', 'text'], version: 5, source: 'builtin', is_default: true, updated_at: mockAt(4, 10) },
  { id: 'mock-prompt-03', scene: '热点', name: '热点日报模板', template: '把热点「{{topic}}」转成商家可执行动作，标注证据来源（演示模板）。', variables: ['topic'], version: 2, source: 'builtin', is_default: true, updated_at: mockAt(8, 10) },
  { id: 'mock-prompt-04', scene: '上架', name: '标题生成模板', template: '为「{{product}}」生成合规标题，避开绝对化用语（演示模板）。', variables: ['product'], version: 4, source: 'builtin', is_default: false, updated_at: mockAt(3, 10) },
  { id: 'mock-prompt-05', scene: '复盘', name: '周复盘模板', template: '汇总近 {{days}} 天订单与结论命中情况，给出下周动作（演示模板）。', variables: ['days'], version: 1, source: 'custom', is_default: false, updated_at: mockAt(2, 10) },
];

export const WORKFLOWS: AnyRec[] = [
  { id: 'mock-wf-01', kind: 'selection', name: '选品决策流水线', trigger_mode: 'manual', steps: ['证据侦察', '五维评分', 'Critic 质疑', '结论与审批'], gates: ['selection_go'], enabled: true, trigger_params: ['keyword', 'budget_cny'], note: '演示工作流' },
  { id: 'mock-wf-02', kind: 'support', name: '客服处理流水线', trigger_mode: 'event', steps: ['工单分流', '政策匹配', '草稿生成', '人工批准', '确认发送'], gates: ['ticket_approve'], enabled: true, trigger_params: ['ticket_id'], note: '演示工作流' },
  { id: 'mock-wf-03', kind: 'hotspot', name: '热点日报流水线', trigger_mode: 'schedule', schedule: '每日 07:30', steps: ['热点扫描', '排序解释', '动作提炼', '推送日报'], gates: [], enabled: true, trigger_params: ['market'], note: '演示工作流' },
  { id: 'mock-wf-04', kind: 'review', name: '周复盘流水线', trigger_mode: 'schedule', schedule: '每周一 09:00', steps: ['订单聚合', '利润归因', '结论验证', '周报生成'], gates: ['conclusion_approve'], enabled: true, trigger_params: ['days'], note: '演示工作流' },
];

export const SOURCES: AnyRec[] = [
  { id: 'mock-src-weibo', name: '微博热搜（演示源）', platform: 'weibo', tier: 'A', method: '公开接口', status: 'available', health_status: 'connected', last_checked: mockAt(0, 7), last_success_at: mockAt(0, 7), last_count: 50, ttl_minutes: 5, detail: '演示数据：公开热搜源（展示用）', is_demo: true },
  { id: 'mock-src-bili', name: 'B站热门（演示源）', platform: 'bilibili', tier: 'A', method: '公开 API', status: 'available', health_status: 'connected', last_checked: mockAt(0, 7), last_success_at: mockAt(0, 7), last_count: 30, ttl_minutes: 10, detail: '演示数据：公开热门源（展示用）', is_demo: true },
  { id: 'mock-src-taobao', name: '淘宝联盟（演示源）', platform: 'taobao', tier: 'B', method: '联盟 API', status: 'needs_key', health_status: 'needs_key', last_checked: mockAt(1, 9), last_success_at: null, last_count: null, ttl_minutes: 60, detail: '演示数据：真实模式需商家注册联盟并配置密钥', is_demo: true },
  { id: 'mock-src-jd', name: '京东联盟（演示源）', platform: 'jd', tier: 'B', method: '联盟 API', status: 'needs_key', health_status: 'needs_key', last_checked: mockAt(1, 9), last_success_at: null, last_count: null, ttl_minutes: 60, detail: '演示数据：真实模式需配置联盟密钥', is_demo: true },
  { id: 'mock-src-pdd', name: '多多进宝（演示源）', platform: 'pinduoduo', tier: 'B', method: '联盟 API', status: 'not_configured', health_status: 'not_configured', last_checked: null, last_success_at: null, last_count: null, ttl_minutes: 60, detail: '演示数据：真实模式需商家完成联盟注册', is_demo: true },
  { id: 'mock-src-1688', name: '1688 货源（演示源）', platform: '1688', tier: 'C', method: '批发 API', status: 'not_configured', health_status: 'not_configured', last_checked: null, last_success_at: null, last_count: null, ttl_minutes: 120, detail: '演示数据：真实模式需个体户执照开通批发 API', is_demo: true },
  { id: 'mock-src-rss', name: '行业资讯 RSS（演示源）', platform: 'rss', tier: 'A', method: 'RSS 订阅', status: 'available', health_status: 'connected', last_checked: mockAt(0, 6), last_success_at: mockAt(0, 6), last_count: 18, ttl_minutes: 30, detail: '演示数据：行业资讯订阅（展示用）', is_demo: true },
  { id: 'mock-src-csv', name: '商家 CSV 导入（演示源）', platform: 'csv', tier: 'A', method: '文件导入', status: 'available', health_status: 'connected', last_checked: mockAt(0, 8), last_success_at: mockAt(0, 8), last_count: 24, ttl_minutes: null, detail: '演示数据：订单/商品 CSV 导入通道（展示用）', is_demo: true },
];

export const CONNECTORS: AnyRec[] = [
  { id: 'dingtalk', platform: '钉钉', status: 'needs_config', configured: false, missing_env: ['DINGTALK_WEBHOOK'], supports_approval_card: true, supports_callback: true, last_ok: null },
  { id: 'feishu', platform: '飞书', status: 'needs_config', configured: false, missing_env: ['FEISHU_WEBHOOK'], supports_approval_card: true, supports_callback: true, last_ok: null },
  { id: 'wecom', platform: '企业微信', status: 'needs_config', configured: false, missing_env: ['WECOM_WEBHOOK'], supports_approval_card: true, supports_callback: false, last_ok: null },
  { id: 'slack', platform: 'Slack', status: 'needs_config', configured: false, missing_env: ['SLACK_WEBHOOK'], supports_approval_card: false, supports_callback: false, last_ok: null },
  { id: 'email', platform: '邮件通知', status: 'configured', configured: true, missing_env: [], supports_approval_card: false, supports_callback: false, last_ok: true },
];

export const USERS: AnyRec[] = [
  { id: 1, username: 'admin', email: 'admin@demo.local', role: 'admin', is_active: true, is_superuser: true, created_at: mockAt(30, 9) },
  { id: 2, username: 'operator', email: 'operator@demo.local', role: 'operator', is_active: true, is_superuser: false, created_at: mockAt(28, 9) },
  { id: 3, username: 'demo-wang', email: 'wang@demo.local', role: 'operator', is_active: true, is_superuser: false, created_at: mockAt(15, 10) },
  { id: 4, username: 'demo-li', email: 'li@demo.local', role: 'operator', is_active: false, is_superuser: false, created_at: mockAt(9, 10) },
];

export const MERCHANT_COSTS: AnyRec[] = [
  { id: 'mock-cost-01', platform: 'taobao', category: '宠物用品', product_key: '', purchase_cost_cny: null, shipping_cny: 6, shipping_rate: null, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, supplier: '演示供应商 A', source: 'default', note: '演示默认·待确认', created_at: mockAt(12, 9), updated_at: mockAt(12, 9) },
  { id: 'mock-cost-02', platform: 'douyin', category: '宠物用品', product_key: '', purchase_cost_cny: null, shipping_cny: 7, shipping_rate: null, platform_fee_rate: 0.05, ad_rate: 0.12, return_rate: 0.09, return_loss_rate: 0.3, supplier: '演示供应商 A', source: 'default', note: '演示默认·待确认', created_at: mockAt(12, 9), updated_at: mockAt(12, 9) },
  { id: 'mock-cost-03', platform: 'pinduoduo', category: '宠物用品', product_key: '', purchase_cost_cny: null, shipping_cny: 4, shipping_rate: null, platform_fee_rate: 0.006, ad_rate: 0.05, return_rate: 0.06, return_loss_rate: 0.25, supplier: '演示供应商 B', source: 'default', note: '演示默认·待确认', created_at: mockAt(12, 9), updated_at: mockAt(12, 9) },
  { id: 'mock-cost-04', platform: 'taobao', category: '宠物食品', product_key: '', purchase_cost_cny: null, shipping_cny: 5, shipping_rate: null, platform_fee_rate: 0.05, ad_rate: 0.06, return_rate: 0.03, return_loss_rate: 0.2, supplier: '演示供应商 C', source: 'default', note: '演示默认·待确认', created_at: mockAt(12, 9), updated_at: mockAt(12, 9) },
];

export const AUDIT_LOGS: AnyRec[] = [
  { id: 1, actor: 'admin', role: 'admin', action: 'login_success', target_type: 'user', target_id: 'admin', detail: {}, ip: '127.0.0.1', request_id: 'mock-req-01', created_at: mockAt(0, 8, 30) },
  { id: 2, actor: 'operator', role: 'operator', action: 'ticket_approve', target_type: 'ticket', target_id: 'MOCK-TKT-05', detail: { decision: 'approved' }, ip: '127.0.0.1', request_id: 'mock-req-02', created_at: mockAt(0, 7, 35) },
  { id: 3, actor: 'admin', role: 'admin', action: 'cost_update', target_type: 'merchant_cost', target_id: 'mock-cost-01', detail: { platform: 'taobao' }, ip: '127.0.0.1', request_id: 'mock-req-03', created_at: mockAt(1, 15, 20) },
  { id: 4, actor: 'operator', role: 'operator', action: 'pipeline_gate_approve', target_type: 'pipeline', target_id: 'mock-pipe-01', detail: { gate: 'selection_go' }, ip: '127.0.0.1', request_id: 'mock-req-04', created_at: mockAt(1, 11, 5) },
  { id: 5, actor: 'admin', role: 'admin', action: 'backup_create', target_type: 'backup', target_id: 'mock-backup-01', detail: {}, ip: '127.0.0.1', request_id: 'mock-req-05', created_at: mockAt(2, 3, 0) },
  { id: 6, actor: 'demo-wang', role: 'operator', action: 'order_ship', target_type: 'order', target_id: '13', detail: { carrier: '中通快递' }, ip: '127.0.0.1', request_id: 'mock-req-06', created_at: mockAt(0, 9, 12) },
];

export const BACKUPS: AnyRec[] = [
  { id: 1, filename: 'mock-backup-2026-demo-01.sqlite3', size_bytes: 2457600, kind: 'scheduled', created_at: mockAt(1, 3), note: '演示备份（展示用）', exists: true },
  { id: 2, filename: 'mock-backup-2026-demo-02.sqlite3', size_bytes: 2398208, kind: 'manual', created_at: mockAt(3, 15), note: '演示备份（展示用）', exists: true },
];

export const LLM_COST_ENTRIES: AnyRec[] = [
  { run_id: 'mock-run-01', agent: 'Selector', model: '演示模型（Mock）', prompt_tokens: 8200, completion_tokens: 2100, cost_usd: 0.021, cost_cny: 0.15, duration_ms: 3100, created_at: mockAt(1, 9, 5), degraded: false, fallback_used: null },
  { run_id: 'mock-run-01', agent: 'Scout', model: '演示模型（Mock）', prompt_tokens: 6400, completion_tokens: 1500, cost_usd: 0.016, cost_cny: 0.11, duration_ms: 4200, created_at: mockAt(1, 9, 2), degraded: false, fallback_used: null },
  { run_id: 'mock-run-02', agent: 'Selector', model: '演示模型（Mock）', prompt_tokens: 5100, completion_tokens: 1300, cost_usd: 0.013, cost_cny: 0.09, duration_ms: 2400, created_at: mockAt(0, 8, 20), degraded: false, fallback_used: null },
  { run_id: 'mock-run-03', agent: 'Trend', model: '演示模型（Mock）', prompt_tokens: 4800, completion_tokens: 1200, cost_usd: 0.012, cost_cny: 0.09, duration_ms: 2900, created_at: mockAt(0, 7, 5), degraded: false, fallback_used: null },
  { run_id: 'mock-run-04', agent: 'Support', model: '演示模型（Mock）', prompt_tokens: 3900, completion_tokens: 980, cost_usd: 0.01, cost_cny: 0.07, duration_ms: 1900, created_at: mockAt(0, 9, 10), degraded: false, fallback_used: null },
  { run_id: 'mock-run-05', agent: 'Reporter', model: '演示模型（Mock）', prompt_tokens: 7200, completion_tokens: 1900, cost_usd: 0.018, cost_cny: 0.13, duration_ms: 3300, created_at: mockAt(2, 16, 10), degraded: false, fallback_used: null },
  { run_id: 'mock-ana-01', agent: 'Critic', model: '演示模型（Mock）', prompt_tokens: 5600, completion_tokens: 1400, cost_usd: 0.014, cost_cny: 0.1, duration_ms: 2600, created_at: mockAt(1, 10, 30), degraded: false, fallback_used: null },
  { run_id: 'mock-ana-01', agent: 'Supervisor', model: '演示模型（Mock）', prompt_tokens: 6800, completion_tokens: 1700, cost_usd: 0.017, cost_cny: 0.12, duration_ms: 3400, created_at: mockAt(1, 10, 26), degraded: false, fallback_used: null },
];

export function llmCostsSummary(entries = LLM_COST_ENTRIES) {
  const total = { prompt_tokens: 0, completion_tokens: 0, cost_usd: 0, cost_cny: 0, calls: entries.length };
  const byAgent: Record<string, AnyRec> = {};
  const byModel: Record<string, AnyRec> = {};
  for (const e of entries) {
    total.prompt_tokens += e.prompt_tokens; total.completion_tokens += e.completion_tokens;
    total.cost_usd += e.cost_usd; total.cost_cny += e.cost_cny;
    for (const [map, key] of [[byAgent, e.agent], [byModel, e.model]] as const) {
      map[key] = map[key] ?? { prompt_tokens: 0, completion_tokens: 0, cost_cny: 0, calls: 0 };
      map[key].prompt_tokens += e.prompt_tokens; map[key].completion_tokens += e.completion_tokens;
      map[key].cost_cny = Math.round((map[key].cost_cny + e.cost_cny) * 10000) / 10000; map[key].calls += 1;
    }
  }
  total.cost_usd = Math.round(total.cost_usd * 10000) / 10000;
  total.cost_cny = Math.round(total.cost_cny * 10000) / 10000;
  return { run_id: null, total, by_agent: byAgent, by_model: byModel, entries };
}

export const PLAYBOOKS: AnyRec[] = [
  { id: 'mock-pb-01', scene: '选品', title: '用评论挖需求：关键词聚类定选品方向', steps: ['批量拉类目代表商品评论并清洗', '高频词聚类成需求类别', '情感极性定位痛点', '痛点转成选品与卖点假设'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'medium', origin: 'curated', is_demo: true },
  { id: 'mock-pb-02', scene: '选品', title: '1688 选店先于选货：店铺维度筛供应商', steps: ['按类目搜店拉表', '回头客占比/发货时效/起订量过滤', '同款至少留 2-3 家备选比价'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'medium', origin: 'curated', is_demo: true },
  { id: 'mock-pb-03', scene: '定价', title: '价格带空白定价法', steps: ['拉竞品价格分布', '找空白/稀疏价格带', '用利润测算验证带内定价'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'high', origin: 'curated', is_demo: true },
  { id: 'mock-pb-04', scene: 'Listing', title: '标题关键词布局与合规自查', steps: ['核心词前置', '避开绝对化用语', '卖点与证据一一对应'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'high', origin: 'curated', is_demo: true },
  { id: 'mock-pb-05', scene: '客服', title: '退货工单先安抚再给方案', steps: ['先确认问题与订单', '引用政策给可选方案', '批准后再发送并确认送达'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'medium', origin: 'curated', is_demo: true },
  { id: 'mock-pb-06', scene: '广告', title: '小预算测款投放节奏', steps: ['日预算封顶测 3 天', '看点击与转化再放量', '差评归因同步修详情页'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'medium', origin: 'curated', is_demo: true },
  { id: 'mock-pb-07', scene: '物流', title: '大促前备货与发货预案', steps: ['按近 30 日销量算安全库存', '提前与快递确认揽收', '超时订单自动告警'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'medium', origin: 'curated', is_demo: true },
  { id: 'mock-pb-08', scene: '复购', title: '耗材订阅与复购提醒', steps: ['识别耗材类商品', '按消耗周期提醒复购', '组合装提升客单'], source_url: '', source_type: '演示帖子', market: '通用', evidence: 'medium', origin: 'curated', is_demo: true },
];

export const AUTOMATION_LOGS: AnyRec[] = [
  { task: 'hotspot_scan', status: 'success', started_at: mockAt(0, 7), finished_at: mockAt(0, 7, 3), detail: '演示日志：扫描 8 条热点并生成日报' },
  { task: 'source_health', status: 'success', started_at: mockAt(0, 6), finished_at: mockAt(0, 6, 1), detail: '演示日志：数据源巡检完成，2 个待配置密钥' },
  { task: 'nightly_eval', status: 'success', started_at: mockAt(1, 2), finished_at: mockAt(1, 2, 12), detail: '演示日志：四类黄金集评估完成' },
  { task: 'failure_intake', status: 'success', started_at: mockAt(1, 3), finished_at: mockAt(1, 3, 4), detail: '演示日志：失败案例挖掘 2 条入评估集' },
  { task: 'evolution_proposals', status: 'success', started_at: mockAt(1, 4), finished_at: mockAt(1, 4, 2), detail: '演示日志：生成进化提案 1 条' },
  { task: 'analysis_reports', status: 'success', started_at: mockAt(0, 8), finished_at: mockAt(0, 8, 6), detail: '演示日志：深度分析报告归档完成' },
];

export const PROPOSALS: AnyRec[] = [
  { id: 'mock-prop-01', title: '客服草稿增加噪音安抚话术', rationale: '猫砂盆退货主因为噪音，草稿应先给夜间模式方案再谈退货（演示提案）', eval_result: '离线评估：话术命中率提升（演示）', status: 'pending' },
  { id: 'mock-prop-02', title: '选品评分上调趋势权重', rationale: '近两周热点类目命中率高于均值，建议趋势权重 0.2→0.25（演示提案）', eval_result: '回测：命中率 +3pt（演示）', status: 'pending' },
  { id: 'mock-prop-03', title: '低库存告警提前到 5 天', rationale: '猫抓板 2 天售罄预警偏晚，建议按可售天数提前（演示提案）', eval_result: '规则回放：提前 3 天命中（演示）', status: 'approved' },
];

export function evalReport() {
  return {
    generated_at: mockAt(0, 6, 30),
    is_demo: true,
    suites: {
      hotspot: { n: 40, hit_rate: 0.85, spearman: 0.78 },
      selection: { n: 36, hit_rate: 0.83 },
      support: { n: 60, hit_rate: 0.9, violation_rate: 0.02 },
      analysis: { n: 24, hit_rate: 0.79, citation_coverage: 0.88, calibration_error: 0.07 },
    },
    judges: [
      { name: '规则 Judge', agreement: 0.92, kappa: 0.84, n: 160, available: true },
      { name: 'Trace Judge', agreement: 0.88, kappa: 0.79, n: 160, available: true },
      { name: 'LLM Judge', agreement: 0.85, kappa: 0.76, n: 120, available: true, note: '演示数据（Mock）' },
    ],
    attribution: [
      { category: '证据不足', count: 6 },
      { category: '价格带误判', count: 4 },
      { category: '政策匹配偏差', count: 3 },
      { category: '引用缺失', count: 2 },
    ],
    adversarial: { n: 30, pass_rate: 0.9 },
    retrieval: { recall_at_5: 0.86, citation_precision: 0.91 },
    baseline_pass: true,
  };
}
export function evalTrends() {
  const points: AnyRec[] = [];
  const suites = ['hotspot', 'selection', 'support', 'analysis'];
  for (let d = 6; d >= 0; d -= 1) {
    suites.forEach((suite, i) => {
      points.push({ ts: mockAt(d, 6), suite, metric: 'hit_rate', value: Math.round((0.74 + i * 0.03 + (6 - d) * 0.012) * 1000) / 1000 });
    });
  }
  return points;
}

// ---------------------------------------------------------------- 选品候选与分析
export function profitCalc(input: AnyRec) {
  const price = Number(input.price_cny ?? 0);
  const cost = Number(input.cost_cny ?? 0);
  const shipping = Number(input.shipping_cny ?? 0);
  const feeRate = Number(input.platform_fee_rate ?? 0.05);
  const adRate = Number(input.ad_rate ?? 0);
  const returnRate = Number(input.return_rate ?? 0);
  const returnLossRate = Number(input.return_loss_rate ?? 0.3);
  const fixed = Number(input.fixed_cost_cny ?? 0);
  const platformFee = price * feeRate;
  const adCost = price * adRate;
  const returnLoss = price * returnRate * returnLossRate;
  const unit = price - cost - shipping - platformFee - adCost - returnLoss;
  return {
    unit_profit: Math.round(unit * 100) / 100,
    margin_rate: price > 0 ? Math.round((unit / price) * 10000) / 10000 : 0,
    breakeven_units: unit > 0 ? Math.ceil(fixed / unit) : null,
    loss_warning: unit <= 0,
    breakdown: {
      price, cost, shipping,
      platform_fee: Math.round(platformFee * 100) / 100,
      ad_cost: Math.round(adCost * 100) / 100,
      return_loss: Math.round(returnLoss * 100) / 100,
    },
  };
}

function candidate(id: string, name: string, category: string, price: number, cost: number, scores: AnyRec, verdict: string, reason: string, priced: number, shops: number) {
  const profit = profitCalc({ price_cny: price, cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000 });
  const total = Math.round(scores.demand * 0.25 + scores.competition * 0.2 + scores.margin * 0.25 + scores.trend * 0.2 + scores.risk * 0.1);
  return {
    id, name, category, market: 'domestic', platforms: ['淘宝', '抖音'], price_cny: price, cost_cny: cost,
    scores, total_score: total,
    profit: { unit_profit: profit.unit_profit, margin_rate: profit.margin_rate, breakeven_units: profit.breakeven_units, assumptions_missing: [],
      assumptions: { shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000 } },
    verdict, verdict_reason: reason, approval_status: verdict === 'go' ? 'pending' : 'not_required',
    is_demo: true, fallback_demo: true, confidence: 0.72, missing_signals: [],
    priced_count: priced, shop_count: shops, sample_count: priced,
    provenance: { source: 'demo_seed', is_demo: true, sample_count: priced, priced_count: priced, price_basis: '演示价格带样本', cost_basis: '演示供应商报价' },
    price_band_stats: { count: priced, min: Math.round(price * 0.72), p25: Math.round(price * 0.86), median: price, p75: Math.round(price * 1.18), max: Math.round(price * 1.45), low_band_share: 0.24, top3_concentration: 0.41 },
    score_reasons: { demand: '演示信号：类目搜索与热点增速靠前', competition: '演示信号：头部集中度中等', margin: '演示信号：毛利空间充足', trend: '演示信号：近 14 天热度上行', risk: '演示信号：退货率需监控' },
  };
}

export function selectionCandidates(keyword: string) {
  const kw = keyword || '宠物智能喂食器';
  if (/喂食|宠物|猫|狗/.test(kw)) {
    const all = [
      candidate('mock-cand-01', '宠物智能喂食器 Pro', '宠物用品', 299, 148, { demand: 86, competition: 68, margin: 84, trend: 88, risk: 74 }, 'go', '演示结论：需求与趋势靠前、毛利空间充足，建议 Go 并备货 300 台', 128, 46),
      candidate('mock-cand-02', '宠物自动饮水机 2L', '宠物用品', 159, 72, { demand: 82, competition: 62, margin: 80, trend: 79, risk: 78 }, 'go', '演示结论：复购耗材带动长期价值，建议 Go', 96, 38),
      candidate('mock-cand-03', '全自动猫砂盆', '宠物用品', 499, 268, { demand: 78, competition: 55, margin: 66, trend: 83, risk: 52 }, 'watch', '演示结论：需求强但退货风险偏高，先处理噪音问题再放量', 64, 22),
      candidate('mock-cand-04', '宠物烘干箱', '宠物用品', 699, 385, { demand: 64, competition: 58, margin: 60, trend: 71, risk: 63 }, 'watch', '演示结论：测评热度上升但客单高、转化待验证', 41, 15),
    ];
    // 关键词命中的候选排第一（多关键词对比取 [0] 时不再串品）
    const hit = /饮水/.test(kw) ? 'mock-cand-02' : /猫砂/.test(kw) ? 'mock-cand-03' : /烘干/.test(kw) ? 'mock-cand-04' : 'mock-cand-01';
    return [...all.filter((c) => c.id === hit), ...all.filter((c) => c.id !== hit)];
  }
  const seed = [...kw].reduce((s, ch) => s + ch.charCodeAt(0), 0);
  const price = 80 + (seed % 220);
  const cost = Math.round(price * 0.48);
  return [
    candidate('mock-cand-g1', kw, '演示类目', price, cost, { demand: 78, competition: 64, margin: 76, trend: 80, risk: 70 }, 'go', '演示结论：该品类演示样本显示需求与毛利空间较好，建议 Go', 86, 30),
    candidate('mock-cand-g2', `${kw}（平价款）`, '演示类目', Math.round(price * 0.7), Math.round(cost * 0.66), { demand: 72, competition: 52, margin: 62, trend: 74, risk: 66 }, 'watch', '演示结论：平价款竞争激烈，先小批量测款', 64, 25),
    candidate('mock-cand-g3', `${kw}（高端款）`, '演示类目', Math.round(price * 1.5), Math.round(cost * 1.35), { demand: 58, competition: 70, margin: 68, trend: 66, risk: 60 }, 'watch', '演示结论：高端款客单高、转化待验证', 38, 12),
  ];
}

export function buildAnalysis(id: string, question: string) {
  const kw = question.includes('猫砂盆') ? '全自动猫砂盆' : question.includes('饮水') ? '宠物自动饮水机' : '宠物智能喂食器';
  const product = PRODUCTS.find((p) => p.name.includes(kw.replace('宠物', '').slice(0, 3))) ?? PRODUCTS[0];
  const profit = profitCalc({ price_cny: product.price, cost_cny: product.cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000 });
  const evidence = [
    { id: 'mock-ev-1', kind: 'price_band', source: '演示源·价格带样本', title: `${kw}价格带样本`, url: '', excerpt: `演示证据：带价样本中位价 ¥${product.price}，头部集中度 41%。`, ts: mockAt(1, 9), is_demo: true },
    { id: 'mock-ev-2', kind: 'hotspot', source: '演示源·电商观察', title: `${kw}热点增速`, url: '', excerpt: '演示证据：近 14 天热度上行，相关热点居类目前列。', ts: mockAt(1, 9), is_demo: true },
    { id: 'mock-ev-3', kind: 'orders', source: '演示订单聚合', title: '近 7 天订单与退货', url: '', excerpt: '演示证据：近 7 天订单 24 单，退货主因为噪音与尺寸。', ts: mockAt(0, 8), is_demo: true },
    { id: 'mock-ev-4', kind: 'cost', source: '演示成本配置', title: '商家成本口径', url: '', excerpt: `演示证据：拿货价 ¥${product.cost}，平台费率 5%，退货率按 7% 估算。`, ts: mockAt(2, 9), is_demo: true },
  ];
  // 结论按问题意图分支：退货类问题不再答「建议入场」（bugsweep M12）
  const intent = /退货|售后|差评|噪音/.test(question) ? 'returns' : /竞品|价格|定价|对手/.test(question) ? 'competitor' : 'entry';
  const intentClaim = intent === 'returns'
    ? `${kw}退货主因为噪音与尺寸：详情页前置说明 + 夜间模式引导可降退货（演示结论）`
    : intent === 'competitor'
      ? `${kw}价格带中位 ¥${product.price}、头部集中度 41%，中位价竞争适中（演示结论）`
      : `${kw}当前入场不晚：热点增速靠前且价格带中位竞争适中（演示结论）`;
  const intentConclusion = intent === 'returns'
    ? `${kw}退货率优化（演示结论）：主因噪音与尺寸，先在详情页补充夜间模式与尺寸对照、客服草稿先安抚给方案，观察两周退货率变化后再决定是否放量。`
    : intent === 'competitor'
      ? `${kw}竞品格局（演示结论）：中位价 ¥${product.price}、头部集中度 41%，建议以中位价带切入并用耗材复购做差异化。`
      : `${kw}建议入场（演示结论）：需求与毛利成立，先以 300 台备货测款，同步处理退货主因；两周后按实际退货率复核是否放量。`;
  const claims = [
    { text: intentClaim, evidence_ids: ['mock-ev-1', 'mock-ev-2'], confidence_note: '演示置信：两路证据一致', expert: 'Selector' },
    { text: `按演示成本口径单台利润约 ¥${profit.unit_profit}，毛利率约 ${Math.round(profit.margin_rate * 100)}%，回本约 ${profit.breakeven_units} 台（演示测算）`, evidence_ids: ['mock-ev-4'], confidence_note: '演示置信：成本为演示默认·待确认', expert: 'Selector' },
    { text: '退货风险需前置处理：近 7 天退货主因为噪音与尺寸，详情页应补充说明（演示结论）', evidence_ids: ['mock-ev-3'], confidence_note: '演示置信：订单样本 24 单', expert: 'Support' },
  ];
  return {
    id, question, status: 'completed', rounds: 3,
    plan: {
      sub_questions: [
        { question: '需求与趋势是否支持入场？', evidence_kinds: ['hotspot', 'price_band'], sources: ['演示源·电商观察'], standard: '热点增速与价格带样本双路一致' },
        { question: '利润空间是否成立？', evidence_kinds: ['cost', 'price_band'], sources: ['演示成本配置'], standard: '毛利率 ≥25% 且回本单数在预算内' },
        { question: '退货与售后风险有多大？', evidence_kinds: ['orders'], sources: ['演示订单聚合'], standard: '退货率与主因可定位' },
      ],
      stop_conditions: ['证据增量停滞', 'Critic 门禁通过', '步数预算上限'],
      evidence_standard: '每条结论至少一路证据支撑（演示口径）',
    },
    conclusion: intentConclusion,
    claims,
    experts: [
      { expert: 'Selector', summary: '选品视角：五维评分靠前，结论 Go（演示）', claims: claims.slice(0, 2) },
      { expert: 'Support', summary: '客服视角：退货主因可前置处理（演示）', claims: claims.slice(2) },
      { expert: 'Trend', summary: '趋势视角：热点增速靠前，窗口期约 4-6 周（演示）', claims: claims.slice(0, 1) },
    ],
    evidence,
    counter_evidence: [
      { id: 'mock-ev-c1', kind: 'counter', source: '演示源·社媒热榜', title: '低价竞品促销', url: '', excerpt: '演示反例：低价竞品大促可能压缩毛利，需监控价格带下沿。', ts: mockAt(1, 10), is_demo: true },
    ],
    critic: [
      { target_claim: claims[1].text, issue_type: '证据不足', severity: 'medium', detail: '成本为演示默认口径，真实拿货价未确认时结论需降级（演示质疑）', suggested_evidence: '供应商正式报价单', resolved: true },
      { target_claim: claims[0].text, issue_type: '样本偏差', severity: 'low', detail: '热点样本以演示源为主，真实模式需联盟数据复核（演示质疑）', suggested_evidence: '联盟价格带样本', resolved: false },
    ],
    confidence: (() => {
      // 与后端 compute_confidence 同公式同权重：演示证据真实占比 0，分档如实为中
      const priced = selectionCandidates(kw)[0]?.priced_count ?? 0;
      const comps = [
        { key: 'evidence_volume', label: '证据量', value: Math.round(Math.min(1, evidence.length / 20) * 1000) / 1000, weight: 0.2, note: `演示：证据 ${evidence.length} 条（满分基准 20 条）` },
        { key: 'source_diversity', label: '来源多样性', value: 1, weight: 0.2, note: '演示：独立来源 4 个（满分基准 4 个）' },
        { key: 'real_ratio', label: '真实数据占比', value: 0, weight: 0.25, note: '演示：真实证据占比 0%（演示数据）' },
        { key: 'sample_adequacy', label: '样本充足度', value: Math.round(Math.min(1, priced / 10) * 1000) / 1000, weight: 0.2, note: `演示：带价样本 ${priced}/10` },
        { key: 'challenge_penalty', label: '质疑扣分', value: 1, weight: 0.15, note: '演示：未决质疑 1 条（高风险 0 条）' },
      ];
      const score = Math.round(comps.reduce((sum, x) => sum + x.value * x.weight, 0) * 1000) / 1000;
      return { score, level: score >= 0.75 ? '高' : score >= 0.45 ? '中' : '低', components: comps };
    })(),
    sensitivity: {
      breakeven_price: Math.round(product.cost * 1.35),
      series: [0.85, 0.92, 1, 1.08, 1.15].map((f) => {
        const price = Math.round(product.price * f);
        const p = profitCalc({ price_cny: price, cost_cny: product.cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000 });
        return { price, unit_profit: p.unit_profit, margin_rate: p.margin_rate };
      }),
    },
    next_actions: ['确认供应商正式报价后复算利润', '详情页补充噪音与尺寸说明', '备货 300 台测款并监控退货率'],
    is_demo: true,
    created_at: mockAt(0, 10),
    metrics: { success: true, hallucination_rate: 0.05, latency_ms: 8200, latency_p50_ms: 6100, latency_p95_ms: 12400, cost_usd: 0.045, schema_fail_rate: 0 },
    precedents: [{ id: 'mock-ana-00', question: '宠物自动饮水机是否值得上架', conclusion: '结论 Go，上架后 30 天销量 356 台（演示先例）' }],
    executor: 'mock', model: '演示模型（Mock）',
  };
}

export function analysisTrace(id: string) {
  return [
    { id: `${id}-t1`, type: 'plan', agent: 'Supervisor', title: '制定调查计划', detail: '拆解为需求、利润、风险三个子问题（演示轨迹）', ts: mockAt(0, 10, 0), seq: 1, duration_ms: 900 },
    { id: `${id}-t2`, type: 'tool_call', agent: 'Scout', title: '采集价格带证据', detail: '工具 search_hotspots 返回演示样本 128 条', ts: mockAt(0, 10, 1), seq: 2, duration_ms: 2100, tool: 'search_hotspots' },
    { id: `${id}-t3`, type: 'tool_call', agent: 'Selector', title: '利润测算', detail: '工具 calc_profit 计算单台利润与回本单数（演示）', ts: mockAt(0, 10, 2), seq: 3, duration_ms: 300, tool: 'calc_profit' },
    { id: `${id}-t4`, type: 'judgment', agent: 'Selector', title: '形成初步结论', detail: '初步结论 Go（演示）', ts: mockAt(0, 10, 3), seq: 4, duration_ms: 1200 },
    { id: `${id}-t5`, type: 'critic_challenge', agent: 'Critic', title: '质疑成本口径', detail: '成本为演示默认，需供应商报价复核（演示质疑）', ts: mockAt(0, 10, 4), seq: 5, duration_ms: 800 },
    { id: `${id}-t6`, type: 'replan', agent: 'Supervisor', title: '重规划补证', detail: '补充退货样本后重新评估（演示）', ts: mockAt(0, 10, 5), seq: 6, duration_ms: 600 },
    { id: `${id}-t7`, type: 'decision', agent: 'Supervisor', title: '最终结论', detail: '结论 Go，置信度 0.59（演示口径），Critic 门禁通过（演示）', ts: mockAt(0, 10, 6), seq: 7, duration_ms: 500 },
  ];
}

export function loopRounds(question: string) {
  const kw = question.includes('猫砂盆') ? '全自动猫砂盆' : '宠物智能喂食器';
  const cap = 5;
  const kwProduct = PRODUCTS.find((p) => p.name.includes(kw.replace('宠物', '').slice(0, 3))) ?? PRODUCTS[0];
  const kwProfit = profitCalc({ price_cny: kwProduct.price, cost_cny: kwProduct.cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000 });
  return [
    {
      round: 1,
      plan: { action: 'gather', rationale: `把「${kw}是否值得上架」拆为需求、利润、风险三问，先取价格带与热点两路证据（演示轮次）`, tool_calls: ['search_hotspots', 'selection.analyze'] },
      tool_results: [
        { tool: 'search_hotspots', status: 'ok', duration_ms: 1200, summary: '演示：热点样本 8 条，喂食器增速居类目前列', evidence_delta: 1, new_evidence_ids: ['mock-ev-2'] },
        { tool: 'selection.analyze', status: 'ok', duration_ms: 1800, summary: `演示：价格带中位 ¥${kwProduct.price}，带价样本 ${selectionCandidates(kw)[0]?.priced_count ?? 0} 条`, evidence_delta: 1, new_evidence_ids: ['mock-ev-1'] },
      ],
      evidence_delta: 2, evidence_total: 2, new_evidence_ids: ['mock-ev-1', 'mock-ev-2'],
      reflection: { present_kinds: ['price', 'hotspot'], missing_kinds: ['orders', 'cost'], sufficient: false, note: '价格与需求两路已齐，还缺订单退货与成本口径，继续取证（演示反思）', gate_forecast: { independent_source_count: 2, evidence_count: 2, blockers: ['缺成本口径'] } },
      budget: { steps_used: 2, max_steps: 12, cost_cny: 0.04, cost_cap_cny: cap, round_cost_cny: 0.04 },
      reins: { step_budget: false, cost_cap: false, no_new_evidence_streak: 0 },
      mode: 'rule',
    },
    {
      round: 2,
      plan: { action: 'gather', rationale: '补利润测算与成本口径，验证毛利门槛（演示轮次）', tool_calls: ['calc_profit'] },
      tool_results: [
        { tool: 'calc_profit', status: 'ok', duration_ms: 300, summary: `演示：单台利润约 ¥${kwProfit.unit_profit}，毛利率约 ${(kwProfit.margin_rate * 100).toFixed(1)}%，回本约 ${kwProfit.breakeven_units} 台`, evidence_delta: 1, new_evidence_ids: ['mock-ev-4'] },
      ],
      evidence_delta: 1, evidence_total: 3, new_evidence_ids: ['mock-ev-4'],
      reflection: { present_kinds: ['price', 'hotspot', 'cost'], missing_kinds: ['orders'], sufficient: false, note: '利润成立；退货风险未核实，补订单样本后进门禁（演示反思）', gate_forecast: { independent_source_count: 2, evidence_count: 3, blockers: ['缺退货样本'] } },
      budget: { steps_used: 3, max_steps: 12, cost_cny: 0.09, cost_cap_cny: cap, round_cost_cny: 0.05 },
      reins: { step_budget: false, cost_cap: false, no_new_evidence_streak: 0 },
      mode: 'rule',
    },
    {
      round: 3,
      plan: { action: 'gather', rationale: '补近 7 天订单与退货主因，复核售后风险（演示轮次）', tool_calls: ['query_orders'] },
      tool_results: [
        { tool: 'query_orders', status: 'ok', duration_ms: 900, summary: '演示：近 7 天订单 24 单，退货主因为噪音与尺寸', evidence_delta: 1, new_evidence_ids: ['mock-ev-3'] },
      ],
      evidence_delta: 1, evidence_total: 4, new_evidence_ids: ['mock-ev-3'],
      reflection: { present_kinds: ['price', 'hotspot', 'cost', 'orders'], missing_kinds: [], sufficient: true, note: '四路证据齐备，证据充分，进入结论门禁（演示反思）', gate_forecast: { independent_source_count: 2, evidence_count: 4, blockers: [] } },
      budget: { steps_used: 4, max_steps: 12, cost_cny: 0.12, cost_cap_cny: cap, round_cost_cny: 0.03 },
      reins: { step_budget: false, cost_cap: false, no_new_evidence_streak: 0 },
      mode: 'rule',
    },
    {
      round: 4,
      plan: { action: 'conclude', rationale: '证据充分，提交 Critic 终审门禁并合成结论（演示轮次）', tool_calls: [] },
      tool_results: [],
      evidence_delta: 0, evidence_total: 4, new_evidence_ids: [],
      reflection: { present_kinds: ['price', 'hotspot', 'cost', 'orders'], missing_kinds: [], sufficient: true, note: 'Critic 门禁通过，结论 Go，正常结束（演示反思）', gate_forecast: { independent_source_count: 2, evidence_count: 4, blockers: [] } },
      budget: { steps_used: 4, max_steps: 12, cost_cny: 0.14, cost_cap_cny: cap, round_cost_cny: 0.02 },
      reins: { step_budget: false, cost_cap: false, no_new_evidence_streak: 1 },
      mode: 'rule',
    },
  ];
}

export function buildListingMaterial(id: string, params: AnyRec) {
  const name = String(params.product_name || params.name || '宠物智能喂食器 Pro');
  const price = params.price_cny ?? 299;
  const title = `${name} 大容量远程投喂 定时定量 猫狗通用`;
  const material: AnyRec = {
    material_id: id, status: 'draft', generation_mode: 'mock_demo', keyword: name,
    target_platform: String(params.target_platform || 'taobao'),
    product_params: {
      product_name: name, category: String(params.category || '宠物用品'), material: String(params.material || '食品级 ABS'),
      specs: params.specs ?? { 容量: '4L', 电源: 'USB/电池双供电' }, scenarios: params.scenarios ?? ['出差托管', '多猫家庭'],
      core_selling_points: params.core_selling_points ?? ['远程 App 投喂', '双供电不断粮', '粮仓密封防潮'],
      forbidden_words: params.forbidden_words ?? [], target_platform: String(params.target_platform || 'taobao'),
      price_cny: price, brand: String(params.brand || '爪爪优选（演示品牌）'),
    },
    title_cn: title,
    title_en: 'Smart Pet Feeder Pro 4L Remote Feeding',
    selling_points: [
      { text: '远程 App 定时定量投喂，出差也不断粮（演示卖点）', evidence_ids: ['mock-ev-2'], supported: true },
      { text: '双供电设计，断电自动切电池（演示卖点）', evidence_ids: ['mock-ev-1'], supported: true },
      { text: '4L 大容量粮仓，密封防潮（演示卖点）', evidence_ids: [], supported: false },
    ],
    detail_sections: [
      { section: '产品亮点', content: '演示文案：远程投喂、双供电、大容量三点解决出差喂养焦虑。' },
      { section: '规格参数', content: '演示文案：容量 4L，适用干粮直径 2-12mm，USB/电池双供电。' },
      { section: '使用说明', content: '演示文案：首次使用先校准出粮量，粮仓每月清洗一次。' },
      { section: '售后保障', content: '演示文案：7 天无理由退货，质量问题免费换新。' },
    ],
    pricing_script: [`日常价 ¥${price}，大促满减叠加店铺券（演示话术）`, '新客首单立减 ¥10（演示话术）'],
    search_keywords: ['宠物喂食器', '自动喂食器', '智能投喂', '猫狗喂食器', '远程喂食'],
    evidence_ids: ['mock-ev-1', 'mock-ev-2'],
    guardrail_flags: [],
    note: '演示数据（Mock）：物料由演示数据层生成，不代表真实生成结果',
    created_at: mockAt(0, 10), updated_at: mockAt(0, 10), edited: false,
    quality_score: { completeness: 0.9, compliance: 0.95, evidence_coverage: 0.8, overall: 0.88, issues: [{ dimension: 'evidence_coverage', issue: '1 条卖点缺证据引用（演示）', fix: '补充证据或降级表述', severity: 'warning' }], method: '演示评分口径' },
    rule_hits: [],
    main_image_suggestion: {
      main_title: { text: '出差不断粮', evidence_ids: ['mock-ev-2'] },
      subtitle: { text: '远程 App 投喂 · 双供电', evidence_ids: [] },
      badge: { text: '演示图', evidence_ids: [] },
      selling_point_strip: [{ text: '4L 大容量' }, { text: '定时定量' }, { text: '密封防潮' }],
      source: 'mock_demo', notes: ['演示数据（Mock）主图建议'],
    },
    title_metrics: { char_count: title.length, hanzi_count: [...title].filter((c) => /[\u4e00-\u9fff]/.test(c)).length, weight: title.length * 2, weight_limit: 120, limit_desc: '演示口径：标题权重上限 120', keyword_density: { 喂食器: 0.08 } },
    versions: ['functional', 'scenario', 'value'].map((angle, i) => {
      const anglePoints = [
        [
          { text: '远程 App 定时定量投喂，出差也不断粮（演示卖点）', evidence_ids: ['mock-ev-2'], supported: true },
          { text: '双供电设计，断电自动切电池（演示卖点）', evidence_ids: ['mock-ev-1'], supported: true },
          { text: '4L 大容量粮仓，密封防潮（演示卖点）', evidence_ids: [], supported: false },
        ],
        [
          { text: '出差托管：远程查看余粮并一键投喂（演示卖点）', evidence_ids: ['mock-ev-2'], supported: true },
          { text: '多猫家庭分时定量，减少抢食（演示卖点）', evidence_ids: [], supported: false },
          { text: '夜间静音出粮，不吵睡眠（演示卖点）', evidence_ids: [], supported: false },
        ],
        [
          { text: '大容量少加粮，单日成本更低（演示卖点）', evidence_ids: ['mock-ev-1'], supported: true },
          { text: '双供电免换电池焦虑（演示卖点）', evidence_ids: ['mock-ev-1'], supported: true },
          { text: '食品级材质易清洗，维护成本低（演示卖点）', evidence_ids: [], supported: false },
        ],
      ][i];
      const angleSections = [
        { section: '产品亮点', content: ['演示文案：远程投喂、双供电、大容量三点解决出差喂养焦虑。', '演示文案：以出差托管与多猫家庭场景切入，强调省心。', '演示文案：以大容量与低维护成本切入，强调划算。'][i] },
        { section: '规格参数', content: '演示文案：容量 4L，适用干粮直径 2-12mm，USB/电池双供电。' },
        { section: '使用说明', content: '演示文案：首次使用先校准出粮量，粮仓每月清洗一次。' },
        { section: '售后保障', content: '演示文案：7 天无理由退货，质量问题免费换新。' },
      ];
      const supported = anglePoints.filter((p) => p.supported).length;
      return {
        material_id: id, status: 'draft', generation_mode: 'mock_demo', keyword: name, target_platform: String(params.target_platform || 'taobao'),
        product_params: params, title_cn: i === 0 ? title : i === 1 ? `${name} 出差托管神器 远程投喂` : `${name} 高性价比 大容量`,
        title_en: 'Smart Pet Feeder Pro', selling_points: anglePoints, detail_sections: angleSections,
        pricing_script: [`日常价 ¥${price}，大促满减叠加店铺券（演示话术）`, '新客首单立减 ¥10（演示话术）'],
        search_keywords: ['宠物喂食器', '自动喂食器', '智能投喂', '猫狗喂食器', '远程喂食'],
        evidence_ids: ['mock-ev-1', 'mock-ev-2'], guardrail_flags: [], created_at: mockAt(0, 10), updated_at: mockAt(0, 10),
        quality_score: { completeness: 0.9, compliance: 0.95, evidence_coverage: Math.round((supported / anglePoints.length) * 100) / 100, overall: [0.88, 0.82, 0.85][i], issues: supported < anglePoints.length ? [{ dimension: 'evidence_coverage', issue: `${anglePoints.length - supported} 条卖点缺证据引用（演示）`, fix: '补充证据或降级表述', severity: 'warning' }] : [], method: '演示评分口径' },
        angle, angle_label: ['功能型', '场景型', '性价比型'][i],
      };
    }),
    version_angles: ['functional', 'scenario', 'value'],
    versions_status: 'ok', versions_note: '演示数据（Mock）：三版本文案（展示用）',
  };
  return material;
}

export const HOTSPOT_TOPICS = HOTSPOTS.map((h) => ({
  topic: h.topic, category: h.category, heat: h.heat, velocity: h.velocity,
  explanation: { summary: `演示解读：${h.topic}热度 ${h.heat}，与在售商品相关，可转选品或投放动作。`, drivers: ['演示驱动：社媒提及增长', '演示驱动：类目搜索上行'], actions: ['转选品分析', '补充详情页卖点'] },
  analysis_params: { keyword: h.topic, market: h.market },
  id: h.id, market: h.market, brands: h.brands, evidence: h.evidence, is_demo: true,
  corroboration_score: h.corroboration_score, source_count: h.source_count, baseline_missing: h.baseline_missing,
}));
