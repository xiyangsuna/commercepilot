// Pages 展示版 Mock 路由（deep2-pages）：contract-mock 会话下的数据请求在此分发。
// 写操作在本地内存模拟并明示演示模式（响应带 demo 标记与中文说明），不落库、不冒充真实保存。
// 聚合数字全部由 store 现算，保证订单/工单/复盘/待批准计数自洽。
import {
  ALERTS, BRANDS, CAMPAIGNS, CUSTOMERS, HOTSPOTS, HYPOTHESES, ORDERS, ORDER_STATUS_LABELS,
  PIPELINES, PLATFORM_LABELS, POLICIES, PRICE_PROPOSALS, PRODUCTS, REASON_DICTIONARY, REVIEWS,
  RUNS, TICKETS, categoryAggregates, committedBySku, customerByKey, grossProfitOf, lowStockSkus,
  mockAt, mockDateStr, orderAmount, orderGoods, orderSettlement, paidOrders,
  pendingTicketCount, productById, productStock, reasonLabel, sumAmount, summaryKpis, trendSeries,
  type AnyRec, type MockOrder, type MockPipeline, type MockProduct, type MockReview, type MockRun, type MockTicket,
} from './data';
import {
  AGENTS, AUDIT_LOGS, AUTOMATION_LOGS, BACKUPS, CONNECTORS, HOTSPOT_TOPICS, LLM_COST_ENTRIES,
  MCP_SERVERS, MERCHANT_COSTS, PLAYBOOKS, PROMPTS, PROPOSALS, SKILLS, SOURCES, TOOLS, USERS,
  WORKFLOWS, agentPending, analysisTrace, buildAnalysis, buildListingMaterial, evalReport,
  evalTrends, llmCostsSummary, loopRounds, profitCalc, selectionCandidates, totalPendingApprovals,
} from './data-platform';
import { mockRole, mockUsername } from './session';

export interface MockResponse {
  status: number;
  json?: unknown;
  text?: string;
  contentType?: string;
}

const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;
const DEMO_NOTE = '演示数据（Mock）';

// ---------------------------------------------------------------- 内存 store
interface Store {
  orders: MockOrder[];
  tickets: MockTicket[];
  products: MockProduct[];
  priceProposals: AnyRec[];
  pipelines: MockPipeline[];
  runs: MockRun[];
  alerts: AnyRec[];
  campaigns: AnyRec[];
  hypotheses: AnyRec[];
  reviews: MockReview[];
  improvements: AnyRec[];
  users: AnyRec[];
  costs: AnyRec[];
  policies: AnyRec[];
  proposals: AnyRec[];
  backups: AnyRec[];
  materials: Map<string, AnyRec>;
  analyses: Map<string, AnyRec>;
  loops: Map<string, AnyRec>;
  chains: Map<string, AnyRec>;
  supervisorTodos: AnyRec[];
  notifications: AnyRec[];
  exports: AnyRec[];
  importBatches: AnyRec[];
  customerTags: Map<string, string[]>;
  customerNotes: Map<string, AnyRec[]>;
  suppliers: AnyRec[];
  purchases: AnyRec[];
  stocktakes: AnyRec[];
  transfers: AnyRec[];
  playbooks: AnyRec[];
  registrationEnabled: boolean;
  seq: number;
}

let store: Store | null = null;
function getStore(): Store {
  if (store) return store;
  const notifications: AnyRec[] = [];
  let nid = 1;
  for (const t of TICKETS.filter((x) => x.status === 'pending_approval')) {
    notifications.push({ id: nid++, kind: 'support', title: `客服草稿待批准：${t.id}`, body: '在客户中心客服处理中审阅后发送（演示通知）。', domain: 'customers', entity_ref: t.id, severity: 'medium', created_at: mockAt(t.daysAgo, t.hour, t.minute), read: false, read_at: null });
  }
  for (const a of ALERTS.filter((x) => x.status === 'open')) {
    notifications.push({ id: nid++, kind: 'alert', title: a.title, body: a.detail, domain: a.domain, entity_ref: a.entity_ref, severity: a.level === 'high' ? 'high' : 'medium', created_at: mockAt(a.daysAgo, 9), read: false, read_at: null });
  }
  notifications.push({ id: nid++, kind: 'report', title: '今日热点日报已生成', body: '宠物智能喂食器居首，点击查看可执行动作（演示通知）。', domain: 'hotspots', entity_ref: 'mock-hs-1', severity: 'low', created_at: mockAt(0, 7, 5), read: true, read_at: mockAt(0, 8) });
  store = {
    orders: clone(ORDERS), tickets: clone(TICKETS), products: clone(PRODUCTS),
    priceProposals: clone(PRICE_PROPOSALS), pipelines: clone(PIPELINES), runs: clone(RUNS),
    alerts: clone(ALERTS), campaigns: clone(CAMPAIGNS), hypotheses: clone(HYPOTHESES),
    reviews: clone(REVIEWS), improvements: [], users: clone(USERS), costs: clone(MERCHANT_COSTS),
    policies: clone(POLICIES), proposals: clone(PROPOSALS), backups: clone(BACKUPS),
    materials: new Map(), analyses: new Map(), loops: new Map(), chains: new Map(),
    supervisorTodos: [
      { id: 'mock-todo-01', title: '批准待审客服回复草稿', detail: '演示待办（Mock）：进入客服处理逐条批准后确认发送', kind: 'support', status: 'pending', daysAgo: 0 },
      { id: 'mock-todo-02', title: '复核待批准调价提议', detail: '演示待办（Mock）：猫砂盆、猫抓板、烘干箱调价待确认', kind: 'price', status: 'pending', daysAgo: 0 },
      { id: 'mock-todo-03', title: '复核低库存补货', detail: '演示待办（Mock）：猫抓板与烘干箱低于安全库存', kind: 'inventory', status: 'pending', daysAgo: 1 },
    ],
    notifications, exports: [
      { id: 'mock-exp-01', kind: 'orders', kind_label: '订单导出', filename: 'mock-orders-demo.csv', row_count: ORDERS.length, status: 'done', created_by: 'operator', created_at: mockAt(1, 15), downloaded_at: mockAt(1, 15, 5), download_count: 1, filters: {} },
      { id: 'mock-exp-02', kind: 'products', kind_label: '商品导出', filename: 'mock-products-demo.csv', row_count: PRODUCTS.length, status: 'done', created_by: 'admin', created_at: mockAt(2, 11), downloaded_at: null, download_count: 0, filters: {} },
    ],
    importBatches: [
      { id: 'mock-batch-01', target: 'orders', target_label: '订单', filename: '演示订单导入.csv', total_rows: 24, valid_rows: 24, invalid_rows: 0, committed_rows: 24, created_by: 'operator', created_at: mockAt(6, 9), errors: [] },
    ],
    customerTags: new Map([['cust-01', ['复购客']], ['cust-05', ['高客单']]]),
    customerNotes: new Map([['cust-01', [{ id: 'mock-note-01', text: '演示备注：对喂食器配件感兴趣，可推荐滤芯组合装', author: '演示运营', created_at: mockAt(2, 14) }]]]),
    suppliers: [
      { id: 'mock-sup-01', name: '演示供应商 A（深圳）', contact: '演示联系人·王工', categories: '宠物智能硬件', payment_terms: '月结 30 天', note: '演示供应商（展示用）', purchase_count: 6 },
      { id: 'mock-sup-02', name: '演示供应商 B（义乌）', contact: '演示联系人·李工', categories: '宠物日用品', payment_terms: '款到发货', note: '演示供应商（展示用）', purchase_count: 4 },
      { id: 'mock-sup-03', name: '演示供应商 C（广州）', contact: '演示联系人·陈工', categories: '宠物食品', payment_terms: '月结 15 天', note: '演示供应商（展示用）', purchase_count: 3 },
    ],
    purchases: [
      { id: 'mock-pur-01', supplier_id: 'mock-sup-01', supplier_name: '演示供应商 A（深圳）', sku_id: 'sku-1001a', sku_code: 'PF-PRO-WHT', product_name: '宠物智能喂食器 Pro', quantity: 300, unit_price: 148, total_amount: 44400, status: 'ordered', status_label: '已下单', source: 'mock_demo', note: '演示采购单', created_at: mockAt(2, 10), ordered_at: mockAt(2, 10), received_at: null },
      { id: 'mock-pur-02', supplier_id: 'mock-sup-02', supplier_name: '演示供应商 B（义乌）', sku_id: 'sku-1005a', sku_code: 'SB-CAT-01', product_name: '猫抓板瓦楞纸', quantity: 200, unit_price: 12, total_amount: 2400, status: 'received', status_label: '已到货', source: 'mock_demo', note: '演示采购单', created_at: mockAt(9, 10), ordered_at: mockAt(9, 10), received_at: mockAt(6, 10) },
    ],
    stocktakes: [
      { id: 'mock-st-01', status: 'completed', note: '演示盘点：月度盘点', created_at: mockAt(5, 9), completed_at: mockAt(5, 12), items: [], counted_count: 10, total_items: 10, summary: { adjusted_skus: 1, surplus_qty: 0, shortage_qty: 2, uncounted_skus: 0 } },
    ],
    transfers: [
      { id: 'mock-tr-01', sku_code: 'WP-80-01', product_name: '宠物湿巾 80 抽', quantity: 100, from_channel: 'taobao', to_channel: 'douyin', note: '演示调拨：大促备货', created_at: mockAt(3, 14) },
    ],
    playbooks: clone(PLAYBOOKS),
    registrationEnabled: true,
    seq: 100,
  };
  try {
    const saved = JSON.parse(localStorage.getItem('cp_mock_store_v1') ?? 'null') as AnyRec | null;
    if (saved && saved.version === 1) {
      if (Array.isArray(saved.tickets)) store.tickets = saved.tickets;
      if (Array.isArray(saved.orders)) store.orders = saved.orders;
      if (Array.isArray(saved.pipelines)) store.pipelines = saved.pipelines;
      if (Array.isArray(saved.priceProposals)) store.priceProposals = saved.priceProposals;
      if (Array.isArray(saved.runs)) store.runs = saved.runs;
      if (Array.isArray(saved.proposals)) store.proposals = saved.proposals;
      if (Array.isArray(saved.notifications)) store.notifications = saved.notifications;
      if (Array.isArray(saved.materials)) store.materials = new Map(saved.materials);
      if (Array.isArray(saved.chains)) store.chains = new Map(saved.chains);
      if (Array.isArray(saved.analyses)) store.analyses = new Map(saved.analyses);
      if (Array.isArray(saved.loops)) store.loops = new Map(saved.loops);
      if (typeof saved.seq === 'number') store.seq = saved.seq;
    }
  } catch { /* 演示持久化恢复失败时用默认数据集 */ }
  store.analyses.set('mock-ana-01', buildAnalysis('mock-ana-01', '宠物智能喂食器现在入场晚不晚'));
  store.analyses.set('mock-ana-02', buildAnalysis('mock-ana-02', '全自动猫砂盆退货率怎么降'));
  return store;
}

function nextId(prefix: string): string {
  const s = getStore();
  s.seq += 1;
  return `${prefix}-${s.seq}`;
}
const ok = (json: unknown, status = 200): MockResponse => ({ status, json });
const demoOk = (extra: AnyRec = {}): MockResponse => ok({ ok: true, demo: true, message: '演示模式：已在本地模拟，未保存到服务器', ...extra });
const textOk = (text: string, contentType = 'text/plain; charset=utf-8'): MockResponse => ({ status: 200, text, contentType });
const notFound = (message = '要找的内容不存在或已被删除'): MockResponse => ({ status: 404, json: { error: { code: 'not_found', message } } });
const forbidden = (): MockResponse => ({ status: 403, json: { error: { code: 'forbidden', message: '当前账号没有这个权限' } } });

function paginate<T>(items: T[], q: URLSearchParams, defaultSize = 20) {
  const page = Math.max(1, Number(q.get('page') ?? 1) || 1);
  const pageSize = Math.max(1, Number(q.get('page_size') ?? defaultSize) || defaultSize);
  const total = items.length;
  const start = (page - 1) * pageSize;
  return { items: items.slice(start, start + pageSize), total, page, page_size: pageSize, total_pages: Math.ceil(total / pageSize) };
}

// ---------------------------------------------------------------- 视图构建
const TRANSITIONS: Record<string, string[]> = {
  pending_pay: ['cancelled'], pending_ship: ['shipped', 'cancelled'], shipped: ['completed', 'refunding'],
  completed: ['refunding'], refunding: ['refunded'], refunded: [], cancelled: [],
};
function orderView(o: MockOrder): AnyRec {
  const p = productById(o.product_id);
  const c = customerByKey(o.customer_key);
  const goods = orderGoods(o);
  const amount = orderAmount(o);
  const settlement = orderSettlement(o);
  const paid = o.status !== 'pending_pay' && o.status !== 'cancelled';
  const shipped = ['shipped', 'completed', 'refunding', 'refunded'].includes(o.status);
  const dueHours = o.status === 'pending_ship' ? Math.max(0, 48 - (o.daysAgo * 24 + (12 - o.hour))) : null;
  return {
    id: o.id, platform: p?.platform ?? 'taobao', platform_label: PLATFORM_LABELS[p?.platform ?? 'taobao'],
    order_no: o.order_no, product_name: p?.name ?? '', sku: o.sku_code, quantity: o.quantity,
    amount, goods_amount: goods, freight_amount: o.freight, discount_amount: o.discount,
    buyer_nick: c.nick, buyer_masked: false, ordered_at: mockAt(o.daysAgo, o.hour),
    status: o.status, status_label: ORDER_STATUS_LABELS[o.status] ?? o.status,
    payment_status: paid ? 'paid' : 'unpaid', payment_status_label: paid ? '已付款' : '未付款',
    fulfillment_status: shipped ? 'shipped' : o.status === 'pending_ship' ? 'pending_ship' : 'not_shipped',
    fulfillment_status_label: shipped ? '已发货' : o.status === 'pending_ship' ? '待发货' : '未发货',
    allowed_transitions: TRANSITIONS[o.status] ?? [], province: c.province, city: c.city,
    source: 'mock_demo', import_batch_id: 'mock-batch-01',
    settlement_amount: settlement, settlement_status: settlement != null ? 'settled' : 'pending',
    settlement_status_label: settlement != null ? '已结算' : '待结算',
    reason_code: o.reason_code, reason_label: o.reason_code ? reasonLabel(o.reason_code) : '',
    archived: o.archived, ship_deadline_hours: 48,
    ship_due_at: o.status === 'pending_ship' ? mockAt(o.daysAgo - 2, o.hour) : null,
    ship_hours_left: dueHours, ship_overdue: o.status === 'pending_ship' && o.daysAgo >= 2,
  };
}
function orderDetail(o: MockOrder, s: Store): AnyRec {
  const base = orderView(o);
  const p = productById(o.product_id);
  const tickets = s.tickets.filter((t) => t.order_id === o.id).map((t) => ({ id: t.id, category: t.category, status: t.status, created_at: mockAt(t.daysAgo, t.hour, t.minute), text_excerpt: t.text.slice(0, 40) }));
  return {
    ...base,
    items: [{ product_name: p?.name ?? '', sku: o.sku_code, quantity: o.quantity, unit_price: o.unit_price, line_amount: orderGoods(o), amount_basis: '演示口径：单价×数量' }],
    amount_breakdown: { goods_amount: orderGoods(o), freight_amount: o.freight, discount_amount: o.discount, paid_amount: orderAmount(o), settlement_amount: orderSettlement(o), missing: [], basis: '演示数据（Mock）：金额由演示订单现算' },
    logistics: {
      shipments: o.carrier ? [{ id: o.id, carrier: o.carrier, tracking_no: o.tracking_no ?? '', shipped_at: mockAt(o.shippedDaysAgo ?? o.daysAgo, o.hour + 2) }] : [],
      latest: o.carrier ? { id: o.id, carrier: o.carrier, tracking_no: o.tracking_no ?? '', shipped_at: mockAt(o.shippedDaysAgo ?? o.daysAgo, o.hour + 2) } : null,
      note: o.carrier ? '演示物流轨迹（展示用）' : '尚未发货（演示订单）',
    },
    after_sales: { tickets, refund_reason_code: o.reason_code, refund_reason_label: o.reason_code ? reasonLabel(o.reason_code) : '', note: tickets.length ? '关联工单见客服处理（演示）' : '暂无售后工单（演示）' },
    operation_log: [
      { type: 'created', label: '订单创建', actor: '系统', note: '演示订单', created_at: mockAt(o.daysAgo, o.hour), internal: false },
      ...(o.carrier ? [{ type: 'shipped', label: '已发货', actor: '演示运营', note: `${o.carrier} ${o.tracking_no}`, created_at: mockAt(o.shippedDaysAgo ?? o.daysAgo, o.hour + 2), internal: false }] : []),
    ],
    notes: o.notes,
    risks: o.status === 'refunding' ? [{ type: 'refund', label: '退款处理中', detail: `退货原因：${reasonLabel(o.reason_code)}（演示）` }] : [],
    tags: [],
    shipments: o.carrier ? [{ id: o.id, carrier: o.carrier, tracking_no: o.tracking_no ?? '', shipped_at: mockAt(o.shippedDaysAgo ?? o.daysAgo, o.hour + 2) }] : [],
  };
}
function ordersSummary(list: MockOrder[]): AnyRec {
  const byStatus: Record<string, number> = {};
  const byLabel: Record<string, number> = {};
  for (const code of Object.keys(ORDER_STATUS_LABELS)) { byStatus[code] = 0; byLabel[ORDER_STATUS_LABELS[code]] = 0; }
  const byPlatformMap = new Map<string, AnyRec>();
  let settlement = 0;
  // 已付口径：销售额只计已付款订单（排除待付款/已取消），与后端 summary.paid_* 一致
  const paid = list.filter((o) => !['pending_pay', 'cancelled'].includes(o.status));
  for (const o of list) {
    byStatus[o.status] = (byStatus[o.status] ?? 0) + 1;
    byLabel[ORDER_STATUS_LABELS[o.status] ?? o.status] = (byLabel[ORDER_STATUS_LABELS[o.status] ?? o.status] ?? 0) + 1;
    settlement += orderSettlement(o) ?? 0;
    const p = productById(o.product_id);
    const plat = p?.platform ?? 'taobao';
    const cur = byPlatformMap.get(plat) ?? { platform: plat, platform_label: PLATFORM_LABELS[plat], order_count: 0, total_amount: 0, settlement_amount: 0, paid_count: 0, paid_amount: 0 };
    cur.order_count += 1; cur.total_amount += orderAmount(o); cur.settlement_amount += orderSettlement(o) ?? 0;
    if (!['pending_pay', 'cancelled'].includes(o.status)) { cur.paid_count += 1; cur.paid_amount += orderAmount(o); }
    byPlatformMap.set(plat, cur);
  }
  return {
    order_count: list.length, total_amount: sumAmount(list),
    paid_count: paid.length, paid_amount: sumAmount(paid),
    goods_amount: Math.round(list.reduce((s, o) => s + orderGoods(o), 0) * 100) / 100,
    goods_amount_coverage: 1, settlement_amount: Math.round(settlement * 100) / 100,
    by_status: byStatus, by_status_label: byLabel,
    by_platform: [...byPlatformMap.values()].map((x) => ({ ...x, count: x.order_count, amount: Math.round(x.total_amount * 100) / 100, total_amount: Math.round(x.total_amount * 100) / 100, settlement_amount: Math.round(x.settlement_amount * 100) / 100, paid_amount: Math.round(x.paid_amount * 100) / 100 })),
    basis: '演示数据（Mock）：筛选口径内演示订单现算汇总',
  };
}
function filterOrders(s: Store, q: URLSearchParams): MockOrder[] {
  let list = [...s.orders].sort((a, b) => a.daysAgo - b.daysAgo || b.hour - a.hour);
  const view = q.get('view') ?? '';
  const status = q.get('status') ?? '';
  const platform = q.get('platform') ?? '';
  const keyword = (q.get('q') ?? q.get('keyword') ?? '').trim();
  const from = q.get('date_from') ?? '';
  const to = q.get('date_to') ?? '';
  if (view === 'anomaly') {
    const ids = new Set(mockAnomalies(s).flatMap((a) => (a.order_ids as number[] | undefined) ?? (a.order_id != null ? [a.order_id as number] : [])));
    list = list.filter((o) => ids.has(o.id));
  } else if (view && view !== 'all') list = list.filter((o) => o.status === view);
  if (status) list = list.filter((o) => o.status === status);
  if (platform) list = list.filter((o) => productById(o.product_id)?.platform === platform);
  if (keyword) list = list.filter((o) => `${o.order_no}${productById(o.product_id)?.name ?? ''}${customerByKey(o.customer_key).nick}`.includes(keyword));
  if (from) list = list.filter((o) => mockDateStr(o.daysAgo) >= from);
  if (to) list = list.filter((o) => mockDateStr(o.daysAgo) <= to);
  return list;
}

const LIFECYCLE_LABELS: Record<string, string> = { new: '新品', growth: '成长期', mature: '成熟期', decline: '衰退期' };
const PRODUCT_STATUS_LABELS: Record<string, string> = { on_sale: '在售', off_sale: '下架', draft: '草稿' };
function productView(p: MockProduct, s: Store): AnyRec {
  const stock = productStock(p);
  const daily = p.sales30d / 30;
  return {
    id: p.id, name: p.name, category: p.category, platform: p.platform, platform_label: PLATFORM_LABELS[p.platform],
    url: '', image_url: '', price_cny: p.price, cost_cny: p.cost, stock,
    status: p.status, status_label: PRODUCT_STATUS_LABELS[p.status] ?? p.status,
    lifecycle: p.lifecycle, lifecycle_label: LIFECYCLE_LABELS[p.lifecycle] ?? p.lifecycle,
    source: 'mock_demo', source_label: DEMO_NOTE, selection_id: 'mock-cand-01', listing_id: p.id === 'mp-1001' ? 'mock-mat-01' : null,
    sales_30d: p.sales30d, sellable_days: daily > 0 ? Math.floor(stock / daily) : null,
    sellable_basis: '演示口径：在手库存÷近30日日均销量',
    created_at: mockAt(p.createdDaysAgo, 10), updated_at: mockAt(1, 10),
    _orders: s.orders.filter((o) => o.product_id === p.id).length,
  };
}
function productDetail(p: MockProduct, s: Store): AnyRec {
  const base = productView(p, s);
  delete base._orders;
  return {
    ...base,
    skus: p.skus.map((k) => ({ id: k.id, sku_code: k.sku_code, spec: k.spec, price_cny: k.price, cost_cny: k.cost, stock: k.stock })),
    price_history: [
      { old_price: Math.round(p.price * 1.08), new_price: p.price, source: 'mock_demo', source_label: '演示调价', sku_id: null, created_at: mockAt(9, 10) },
    ],
    operation_log: [
      { type: 'created', label: '商品创建', actor: '演示运营', detail: '演示商品（展示用）', created_at: mockAt(p.createdDaysAgo, 10), internal: false },
      { type: 'price', label: '价格调整', actor: '演示运营', detail: `售价调整为 ¥${p.price}（演示）`, created_at: mockAt(9, 10), internal: false },
    ],
    readiness: {
      checks: [
        { key: 'price', label: '价格已设置', passed: p.price > 0, detail: `售价 ¥${p.price}（演示）` },
        { key: 'cost', label: '成本已设置', passed: p.cost > 0, detail: `拿货价 ¥${p.cost}（演示）` },
        { key: 'stock', label: '库存充足', passed: productStock(p) >= 20, detail: `在手 ${productStock(p)} 件` },
        { key: 'listing', label: '物料已生成', passed: p.id === 'mp-1001', detail: p.id === 'mp-1001' ? '已生成演示物料' : '尚未生成物料（演示）' },
      ],
      passed: p.id === 'mp-1001' ? 4 : 3, total: 4, ready: p.id === 'mp-1001',
    },
    missing_fields: p.id === 'mp-1001' ? [] : ['上架物料'],
  };
}

function skuView(p: MockProduct, k: MockProduct['skus'][number], s: Store): AnyRec {
  const committed = committedBySku(s.orders).get(k.sku_code) ?? 0;
  const available = k.stock - committed;
  const inTransit = s.purchases.filter((x) => x.sku_id === k.id && x.status === 'ordered').reduce((sum, x) => sum + Number(x.quantity ?? 0), 0);
  const sales30 = Math.round(p.sales30d / p.skus.length);
  const daily = Math.round((sales30 / 30) * 100) / 100;
  return {
    id: k.id, sku_code: k.sku_code, product_name: p.name, spec: k.spec,
    quantity: k.stock, alert_threshold: k.threshold, warehouse: '演示仓（杭州）', channel: p.platform,
    source: 'mock_demo', created_at: mockAt(p.createdDaysAgo, 10), updated_at: mockAt(0, 9),
    low_stock: available < k.threshold, shortage_to_threshold: Math.max(0, k.threshold - available),
    on_hand: k.stock, available, committed, in_transit: inTransit,
    sales_qty_30d: sales30, daily_avg_30d: daily,
    sellable_days: daily > 0 ? Math.floor(k.stock / daily) : null,
    sellable_note: daily > 0 ? null : '暂无销量数据（演示）',
  };
}
function allSkuViews(s: Store): AnyRec[] {
  return s.products.flatMap((p) => p.skus.map((k) => skuView(p, k, s)));
}
function findSku(s: Store, id: string): { p: MockProduct; k: MockProduct['skus'][number] } | null {
  for (const p of s.products) {
    const k = p.skus.find((x) => x.id === id || x.sku_code === id);
    if (k) return { p, k };
  }
  return null;
}

function ticketView(t: MockTicket): AnyRec {
  const c = customerByKey(t.customer_key);
  return {
    id: t.id, customer: c.nick, text: t.text, category: t.category, priority: t.priority, status: t.status,
    policy_ids: t.policy_ids, draft: t.draft, created_at: mockAt(t.daysAgo, t.hour, t.minute),
    first_response_minutes: t.first_response_minutes, approved_by: t.approved_by,
    approved_at: t.approved_by ? mockAt(t.daysAgo, t.hour, t.minute + 5) : null,
    is_demo: true, final_reply: t.final_reply, draft_source: 'mock_demo', order_id: t.order_id, source: 'mock_demo',
    predicted_category: t.predicted_category ?? t.category, escalation_level: t.escalation_level ?? 0,
  };
}
function slaOf(tickets: MockTicket[]): AnyRec {
  const responded = tickets.filter((t) => t.first_response_minutes != null);
  const avg = responded.length ? Math.round((responded.reduce((s, t) => s + (t.first_response_minutes ?? 0), 0) / responded.length) * 10) / 10 : 0;
  return { avg_first_response_minutes: avg, timeout_count: tickets.filter((t) => t.status === 'pending_approval' && (t.escalation_level ?? 0) >= 1).length, total: tickets.length };
}

function customerAggregates(s: Store) {
  return CUSTOMERS.map((c) => {
    const orders = s.orders.filter((o) => o.customer_key === c.key && !['pending_pay', 'cancelled'].includes(o.status));
    const tickets = s.tickets.filter((t) => t.customer_key === c.key);
    const amount = sumAmount(orders);
    const refundOrders = orders.filter((o) => ['refunding', 'refunded'].includes(o.status)).length;
    const tags = s.customerTags.get(c.key) ?? [];
    const segments: string[] = [];
    if (orders.length >= 2) segments.push('repeat');
    if (amount >= 1000) segments.push('high_value');
    const riskLevel = refundOrders >= 1 && tickets.length >= 2 ? 'high' : refundOrders >= 1 || tickets.length >= 2 ? 'medium' : 'low';
    if (riskLevel !== 'low') segments.push('risk');
    if (tags.length) segments.push('tagged');
    const lastOrder = orders.sort((a, b) => a.daysAgo - b.daysAgo)[0];
    const lastTicket = tickets.sort((a, b) => a.daysAgo - b.daysAgo)[0];
    return {
      key: c.key, label: c.nick, identified: true,
      purchase_count: orders.length, purchase_amount: amount,
      avg_order_amount: orders.length ? Math.round((amount / orders.length) * 100) / 100 : null,
      last_order_at: lastOrder ? mockAt(lastOrder.daysAgo, lastOrder.hour) : null,
      consultation_count: tickets.length,
      last_consultation_at: lastTicket ? mockAt(lastTicket.daysAgo, lastTicket.hour, lastTicket.minute) : null,
      ticket_count: tickets.length, risk_level: riskLevel,
      risk_flags: refundOrders >= 1 ? [{ code: 'refund', label: '有退款记录', level: 'medium', basis: `近 7 天退款 ${refundOrders} 单（演示）` }] : [],
      tags, segments,
      segment_labels: segments.map((x) => ({ repeat: '复购客户', high_value: '高价值客户', risk: '风险客户', tagged: '已打标签' }[x] ?? x)),
      _orders: orders, _tickets: tickets, _refundOrders: refundOrders,
    };
  }).filter((x) => x.purchase_count > 0 || x.ticket_count > 0);
}

function runView(r: MockRun): AnyRec {
  return {
    run_id: r.run_id, goal: r.goal, status: r.status, engine_mode: 'mock_demo', executor: 'mock',
    steps: r.steps.map((st) => ({ ...st, guardrail_tripped: false, handoff_path: [] })),
    conclusions: r.conclusions, approvals: r.approvals,
    trace_id: `mock-trace-${r.run_id}`, thread_id: `mock-thread-${r.run_id}`, created_at: mockAt(r.daysAgo, r.hour),
  };
}
function pipelineView(p: MockPipeline): AnyRec {
  const stageLabels: Record<string, string> = { selection: '选品分析', sourcing: '货源确认', profit: '利润复核', listing: 'Listing 策略', launch: '开店可行性', calendar: '30 天日历' };
  const gateByStage: Record<string, string> = { selection: 'selection_go', listing: 'listing_final', launch: 'launch_plan' };
  return {
    id: p.id, category: p.category, market: p.market, budget_cny: p.budget, status: p.status,
    current_stage: p.current_stage, is_demo: true, created_at: mockAt(p.daysAgo, 10),
    stages: p.stages.map((st) => ({ key: st.key, label: stageLabels[st.key], status: st.status, artifact: st.artifact ?? null, gate_key: gateByStage[st.key] ?? null })),
    gates: (() => { let seenPending = false; return p.gates.map((g) => { if (g.status !== 'pending') return g; if (p.status === 'awaiting_approval' && !seenPending) { seenPending = true; return g; } return { ...g, status: 'upcoming' }; }); })(),
  };
}
function advancePipeline(p: MockPipeline): MockPipeline {
  const order = ['selection', 'sourcing', 'profit', 'listing', 'launch', 'calendar'];
  const gateByStage: Record<string, string> = { selection: 'selection_go', listing: 'listing_final', launch: 'launch_plan' };
  const idx = order.indexOf(p.current_stage);
  const cur = p.stages.find((st) => st.key === p.current_stage);
  if (!cur) return p;
  const gateKey = gateByStage[p.current_stage];
  const gate = gateKey ? p.gates.find((g) => g.key === gateKey) : undefined;
  if (gate && gate.status === 'pending') {
    cur.status = 'awaiting_approval';
    p.status = 'awaiting_approval';
    return p;
  }
  cur.status = 'done';
  if (!cur.artifact) cur.artifact = { title: `${p.category} · ${p.current_stage}`, summary: '演示阶段产出已生成', markdown: `# ${p.category}（演示）\n阶段 ${p.current_stage} 已完成。` };
  const next = order[idx + 1];
  if (!next) { p.status = 'completed'; return p; }
  p.current_stage = next;
  const nextStage = p.stages.find((st) => st.key === next);
  const nextGate = gateByStage[next] ? p.gates.find((g) => g.key === gateByStage[next]) : undefined;
  if (nextStage) nextStage.status = nextGate && nextGate.status === 'pending' ? 'awaiting_approval' : 'running';
  p.status = nextGate && nextGate.status === 'pending' ? 'awaiting_approval' : 'running';
  if (nextStage && nextStage.status === 'running') return advancePipeline(p);
  return p;
}

function summaryView(s: Store, market: string): AnyRec {
  const hotspots = HOTSPOTS.filter((h) => !market || market === 'both' || h.market === market);
  return {
    kpis: summaryKpis(s.tickets), trend_series: trendSeries(),
    top_hotspots: hotspots.slice(0, 5), engine_mode: 'mock_demo', is_demo: true,
  };
}
function approvalsView(s: Store): AnyRec {
  const groups: AnyRec[] = [];
  const priceItems = s.priceProposals.filter((p) => p.status === 'pending').map((p) => ({
    class: 'price_watch', class_label: '调价提议', id: p.id, title: `调价提议 · ${p.product_name}`,
    detail: `${p.basis}（¥${p.current_price} → ¥${p.suggested_price}）`, agent: 'Selector', created_at: mockAt(p.daysAgo, 9), age_days: p.daysAgo, expired: false,
  }));
  groups.push({ class: 'price_watch', class_label: '调价提议', count: priceItems.length, expired_count: 0, items: priceItems });
  const ticketItems = s.tickets.filter((t) => t.status === 'pending_approval').map((t) => ({
    class: 'support_drafts', class_label: '客服草稿', id: t.id, title: `工单回复草稿 · ${t.category}`,
    detail: t.draft, agent: 'Support', created_at: mockAt(t.daysAgo, t.hour, t.minute), age_days: t.daysAgo, expired: false,
  }));
  groups.push({ class: 'support_drafts', class_label: '客服草稿', count: ticketItems.length, expired_count: 0, items: ticketItems });
  const gateItems: AnyRec[] = [];
  for (const p of s.pipelines.filter((x) => x.status === 'awaiting_approval')) {
    const g = p.gates.find((x) => x.status === 'pending');
    if (g) gateItems.push({ class: 'pipeline_gates', class_label: '流水线审批门', id: p.id, title: `${g.label} · ${p.category}`, detail: `流水线当前阶段 ${p.current_stage}，等待审批（演示）`, agent: 'Listing', created_at: mockAt(p.daysAgo, 10), age_days: p.daysAgo, expired: false, gate: g.key });
  }
  groups.push({ class: 'pipeline_gates', class_label: '流水线审批门', count: gateItems.length, expired_count: 0, items: gateItems });
  const runItems = s.runs.filter((r) => r.status === 'awaiting_approval').map((r) => ({
    class: 'team_runs', class_label: '团队运行', id: r.run_id, title: r.goal, detail: r.conclusions, agent: 'Supervisor', created_at: mockAt(r.daysAgo, r.hour), age_days: r.daysAgo, expired: false,
  }));
  groups.push({ class: 'team_runs', class_label: '团队运行', count: runItems.length, expired_count: 0, items: runItems });
  const proposalItems = s.proposals.filter((p) => p.status === 'pending').map((p) => ({
    class: 'evolution_proposals', class_label: '进化提案', id: p.id, title: p.title, detail: p.rationale, agent: 'Supervisor', created_at: mockAt(1, 9), age_days: 1, expired: false,
  }));
  groups.push({ class: 'evolution_proposals', class_label: '进化提案', count: proposalItems.length, expired_count: 0, items: proposalItems });
  const total = groups.reduce((sum, g) => sum + g.count, 0);
  return { groups, total, expired_total: 0, expire_days: 7, demo: true };
}
function teamOverviewView(s: Store): AnyRec {
  const costs = llmCostsSummary();
  const agents = AGENTS.map((a) => {
    const pending = agentPending(a.id, s.tickets, s.priceProposals as typeof PRICE_PROPOSALS, s.pipelines, s.runs);
    const agentRuns = s.runs.filter((r) => r.steps.some((st) => st.agent === a.id));
    const todayOutputs = agentRuns.filter((r) => r.daysAgo === 0).length + (a.id === 'Trend' ? 1 : 0);
    const bucket = costs.by_agent[a.id];
    return {
      id: a.id, name: a.id, label: a.id, role: a.role, responsibilities: a.responsibilities,
      service_capabilities: a.service_capabilities, domain: a.domain, domains: [a.domain], responsibility: a.responsibilities, domain_label: a.domain_label,
      today_runs: agentRuns.filter((r) => r.daysAgo === 0).length, today_outputs: todayOutputs,
      pending_approvals: pending,
      status: { state: pending > 0 ? 'awaiting_approval' : todayOutputs > 0 ? 'running' : 'idle', last_run_at: agentRuns[0] ? mockAt(agentRuns[0].daysAgo, agentRuns[0].hour) : null, last_run_status: agentRuns[0]?.status ?? null, total_events: agentRuns.length * 3 },
      cost_today: { calls: bucket?.calls ?? 0, tokens_in: bucket?.prompt_tokens ?? 0, tokens_out: bucket?.completion_tokens ?? 0, cost_usd: 0, cost_cny: bucket?.cost_cny ?? 0 },
      current_action: pending > 0 ? `有 ${pending} 项待批准（演示）` : todayOutputs > 0 ? '今日已有产出（演示）' : '待命中（演示）',
      last_output: agentRuns[0]?.conclusions ?? '',
    };
  });
  const todayCompleted = s.runs.filter((r) => r.daysAgo === 0 && r.status === 'completed').length;
  return {
    date: mockDateStr(0), date_basis: '演示数据（Mock）：按演示数据集统计',
    agents, running: s.runs.filter((r) => r.status === 'awaiting_approval').map((r) => ({ id: r.run_id, goal: r.goal, status: r.status })),
    summary: {
      online_agents: agents.filter((a) => a.status.state !== 'idle').length,
      today_completed: todayCompleted, pending_approvals: totalPendingApprovals(s.tickets, s.priceProposals as typeof PRICE_PROPOSALS, s.pipelines, s.runs),
      today_cost_cny: costs.total.cost_cny, today_cost_usd: costs.total.cost_usd,
    },
    sources: [{ name: '演示数据集', status: 'mock' }], generated_at: mockAt(0, 10), demo: true,
  };
}
function residentView(s: Store, domain: string): AnyRec {
  const domainMap: Record<string, { agent: string; label: string; route: string }> = {
    selection: { agent: 'Selector', label: '商品中心', route: 'selection' },
    listing: { agent: 'Listing', label: '商品中心', route: 'listing' },
    products: { agent: 'Scout', label: '商品中心', route: 'products' },
    orders: { agent: 'Scout', label: '交易中心', route: 'orders' },
    inventory: { agent: 'Scout', label: '库存履约', route: 'inventory' },
    customers: { agent: 'Support', label: '客户中心', route: 'customers' },
    support: { agent: 'Support', label: '客户中心', route: 'support' },
    marketing: { agent: 'Trend', label: '营销中心', route: 'marketing' },
    hotspots: { agent: 'Trend', label: '市场洞察', route: 'hotspots' },
    review: { agent: 'Reporter', label: '数据分析', route: 'review' },
  };
  const meta = domainMap[domain] ?? { agent: 'Supervisor', label: '今日运营', route: 'today' };
  const agent = AGENTS.find((a) => a.id === meta.agent) ?? AGENTS[0];
  const pending: AnyRec[] = [];
  if (meta.agent === 'Support') {
    for (const t of s.tickets.filter((x) => x.status === 'pending_approval')) {
      pending.push({ type: 'ticket_approve', id: t.id, title: `工单草稿待批准 · ${t.text.slice(0, 18)}`, created_at: mockAt(t.daysAgo, t.hour, t.minute), source_agent: 'Support', action: { kind: 'ticket_approve', id: t.id, actionable: true, route: 'support' } });
    }
  }
  if (meta.agent === 'Selector') {
    for (const p of s.priceProposals.filter((x) => x.status === 'pending')) {
      pending.push({ type: 'price_watch', id: p.id, title: `调价提议 · ${p.product_name}`, created_at: mockAt(p.daysAgo, 9), source_agent: 'Selector', action: { kind: 'navigate', id: p.id, actionable: false, route: 'products' } });
    }
  }
  if (meta.agent === 'Listing') {
    for (const p of s.pipelines.filter((x) => x.status === 'awaiting_approval')) {
      const gate = p.gates.find((g) => g.status === 'pending');
      pending.push({ type: 'pipeline_gate', id: p.id, title: `${gate?.label ?? '审批门'} · ${p.category}`, created_at: mockAt(p.daysAgo, 10), source_agent: 'Listing', action: { kind: 'pipeline_gate', id: p.id, actionable: true, gate: gate?.key ?? '', route: 'listing' } });
    }
  }
  const outputs = s.runs.filter((r) => r.steps.some((st) => st.agent === meta.agent)).slice(0, 2).map((r) => ({
    kind: 'run', title: r.goal, at: mockAt(r.daysAgo, r.hour), summary: r.conclusions, ref: { kind: 'run', id: r.run_id, route: 'team' },
  }));
  return {
    domain: meta.route === 'selection' ? 'products' : domain, requested_domain: domain, domain_label: meta.label,
    agents: [{ id: agent.id, label: agent.id, role: agent.role, responsibilities: agent.responsibilities, state: pending.length ? 'awaiting_approval' : 'idle', today_outputs: outputs.length }],
    doing: null, doing_text: pending.length ? `${agent.id} 有 ${pending.length} 项待批准（演示）` : `${agent.id} 今日巡检完成（演示）`,
    sub_actions: [{ agent: 'Scout', label: '证据侦察', route: 'selection', detail: '采集价格带/商品/热点证据并标注来源（演示）' }],
    recent_outputs: outputs, outputs, pending, pending_count: pending.length,
    running: [], running_count: 0, visible: true,
    primary_action: { key: 'supervisor_today', label: '巡检生成今日编排', api: '/api/team/supervisor/today', method: 'POST', route: 'today' },
    demo: true,
  };
}

export { getStore, ok, demoOk, textOk, notFound, forbidden, paginate, orderView, orderDetail, ordersSummary, filterOrders, productView, productDetail, skuView, allSkuViews, findSku, ticketView, slaOf, customerAggregates, runView, pipelineView, advancePipeline, summaryView, approvalsView, teamOverviewView, residentView, nextId };
export type { Store };

// ---------------------------------------------------------------- 路由
type Ctx = { s: Store; method: string; path: string; q: URLSearchParams; body: AnyRec };
type Route = { pattern: RegExp; methods: string[]; handler: (ctx: Ctx, m: RegExpMatchArray) => MockResponse };
const routes: Route[] = [];
function route(pattern: RegExp, methods: string[], handler: Route['handler']) { routes.push({ pattern, methods, handler }); }
const R = (p: string) => new RegExp(`^${p}$`);

function healthView(): AnyRec {
  return {
    status: 'ok', engine_mode: 'llm-assisted', executor: 'mock', version: '0.2.0-mock', demo_data: true,
    model: '演示模型（Mock）',
    executor_detail: { executor: 'mock', model: '演示模型（Mock）', skill_versions: SKILLS.map((s) => `${s.name}@${s.version}`) },
    knowledge: { seed_present: true, playbook_count: PLAYBOOKS.length },
    automation: { enabled: true, switches: { hotspot_scan: true, nightly_eval: true, source_health: true, failure_intake: true, evolution: true, analysis_reports: true } },
    langfuse: { configured: true, host: 'https://cloud.langfuse.com', traces_url: 'https://cloud.langfuse.com', sdk: 'langfuse==3.15.0' },
    foundation: { auth_enabled: true, scheduler_heartbeat_at: mockAt(0, 10), backups: BACKUPS.length, last_backup_at: mockAt(1, 3) },
    mock: true, note: '演示数据（Mock）：Pages 静态展示模式，无真实后端连接',
  };
}

route(R('/api/health'), ['GET'], () => ok(healthView()));
route(R('/api/health/detail'), ['GET'], ({ s }) => ok({
  ...healthView(),
  checks: [
    { name: '演示数据层', status: 'ok', detail: 'Mock 数据集已加载（演示）' },
    { name: '订单数据', status: 'ok', detail: `演示订单 ${s.orders.length} 单` },
    { name: '工单队列', status: 'ok', detail: `待批准 ${pendingTicketCount(s.tickets)} 条（演示）` },
  ],
  uptime_s: 3600, demo: true,
}));
route(R('/api/auth/me'), ['GET'], () => ok({ username: mockUsername(), role: mockRole(), frontends: mockRole() === 'operator' ? ['ops'] : ['ops', 'admin'], demo: true }));
route(R('/api/auth/logout'), ['POST'], () => demoOk());
route(R('/api/auth/register/status'), ['GET'], ({ s }) => ok({ enabled: s.registrationEnabled, registration_enabled: s.registrationEnabled, demo: true }));
route(R('/api/auth/register'), ['POST'], () => ({ status: 403, json: { error: { code: 'forbidden', message: '演示模式下不开放注册，请使用演示账号登录' } } }));

route(R('/api/overview/bootstrap'), ['GET'], ({ s, q }) => ok({
  summary: summaryView(s, q.get('market') ?? ''),
  tickets: { items: s.tickets.map(ticketView), sla: slaOf(s.tickets) },
  runs: { items: s.runs.map((r) => ({ run_id: r.run_id, goal: r.goal, status: r.status, created_at: mockAt(r.daysAgo, r.hour), engine_mode: 'mock_demo' })), total: s.runs.length },
  hotspots: { items: HOTSPOTS, total: HOTSPOTS.length, page: 1, page_size: HOTSPOTS.length },
  demo: true,
}));
route(R('/api/overview/status'), ['GET'], ({ s }) => {
  const isAdmin = mockRole() !== 'operator';
  return ok({
    proposals: s.proposals,
    connectors: isAdmin ? connectorStatusView() : null,
    sources: isAdmin ? { items: SOURCES } : null,
    demo: true,
  });
});
route(R('/api/dashboard/summary'), ['GET'], ({ s, q }) => ok(summaryView(s, q.get('market') ?? '')));
route(R('/api/hotspots'), ['GET'], ({ q }) => {
  const market = q.get('market') ?? '';
  const list = HOTSPOTS.filter((h) => !market || h.market === market);
  return ok(paginate(list, q, 100));
});
route(R('/api/hotspots/deep/explained'), ['GET'], () => ok({ watchlist_configured: true, matched_count: HOTSPOT_TOPICS.length, items: HOTSPOT_TOPICS, demo: true }));
route(R('/api/hotspots/deep/topics'), ['POST'], ({ body }) => ok({
  mode: 'mock_demo', mode_note: '演示数据（Mock）：话题拆解为展示用演示结果',
  topics: [
    { topic: `${body.topic ?? '宠物用品'}·价格带机会`, angle: '价格带', summary: '演示拆解：中位价格带竞争适中，可做差异化定价', heat: 80 },
    { topic: `${body.topic ?? '宠物用品'}·内容种草`, angle: '内容', summary: '演示拆解：测评类内容转化较好', heat: 74 },
    { topic: `${body.topic ?? '宠物用品'}·售后痛点`, angle: '售后', summary: '演示拆解：噪音与尺寸是主要退货原因', heat: 68 },
  ],
}));
route(R('/api/hotspots/deep/card-action'), ['POST'], () => demoOk({ recorded: true }));
route(R('/api/hotspots/deep/seed'), ['POST'], () => demoOk({ seeded: true }));
route(R('/api/brands'), ['GET'], ({ q }) => {
  const market = q.get('market') ?? '';
  const items = BRANDS.filter((b) => !market || b.market === market);
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/brands/(.+)'), ['GET'], (_ctx, m) => {
  const name = decodeURIComponent(m[1]);
  const brand = BRANDS.find((b) => b.name === name) ?? BRANDS[0];
  return ok({
    ...brand,
    sentiment_trend: Array.from({ length: 7 }, (_, i) => ({ date: mockDateStr(6 - i), positive: Math.round((0.55 + i * 0.02) * 100) / 100, negative: Math.round((0.18 - i * 0.01) * 100) / 100 })),
    related_hotspots: HOTSPOTS.filter((h) => h.brands.includes(brand.name)).map((h) => ({ topic: h.topic, cooccurrence: 3 })),
    competitors: BRANDS.filter((b) => b.name !== brand.name).slice(0, 3).map((b) => ({ name: b.name, volume: b.volume, sov: b.sov, sentiment_positive: b.sentiment.positive, price_band: b.price_band })),
  });
});

// ---------------------------------------------------------------- 选品/利润
route(R('/api/selection/analyze'), ['POST'], ({ body }) => ok({
  candidates: selectionCandidates(String(body.keyword ?? '')),
  selection_status: 'offline_seed', missing_items: [], fallback_demo: true, use_real: false,
  data_status: 'mock_demo',
  data_notes: ['演示数据（Mock）：候选来自演示品类库，仅供展示选品流程，不代表真实市场数据'],
}));
route(R('/api/selection/profit'), ['POST'], ({ body }) => ok(profitCalc(body)));
route(R('/api/selection/deep/distribution'), ['POST'], ({ body }) => {
  const cands = selectionCandidates(String(body.keyword ?? '宠物智能喂食器'));
  const price = cands[0]?.price_cny ?? 299;
  const total = cands[0]?.priced_count ?? 85;
  const weights = [6, 14, 26, 22, 12, 0];
  const wSum = weights.reduce((a, b) => a + b, 0);
  let assigned = 0;
  const buckets = Array.from({ length: 6 }, (_, i) => {
    const low = Math.round(price * (0.5 + i * 0.18));
    const high = Math.round(price * (0.5 + (i + 1) * 0.18));
    const count = i === 5 ? 0 : i === 4 ? total - assigned : Math.round((weights[i] / wSum) * total);
    assigned += count;
    return { index: i, low, high, label: `¥${low}-${high}`, count, share: total ? Math.round((count / total) * 1000) / 1000 : 0, shop_count: Math.round(count * 0.6), kind: count === 0 ? 'blank' : i === 0 ? 'sparse' : 'occupied' };
  });
  return ok({
    status: 'ok', buckets,
    blank_bands: [{ low: buckets[5].low, high: buckets[5].high, label: buckets[5].label, count: 0, share: 0, position: '高价带', note: '演示：高价带无带价样本，差异化空间待验证' }],
    sparse_bands: [{ low: buckets[0].low, high: buckets[0].high, label: buckets[0].label, count: buckets[0].count, share: buckets[0].share, note: '演示：低价带以引流款为主' }],
    basis: { sample_total: total, priced_count: total, note: '演示数据（Mock）：价格带分布为展示用演示样本' },
    summary_lines: ['演示结论：中位价格带竞争最集中', '演示结论：高价带无样本，适合差异化定价'],
  });
});
route(R('/api/selection/deep/compare'), ['POST'], ({ body }) => {
  const keywords = Array.isArray(body.keywords) && body.keywords.length ? body.keywords.map(String) : ['宠物智能喂食器', '宠物自动饮水机', '全自动猫砂盆'];
  const rows = keywords.map((kw, i) => {
    const best = selectionCandidates(kw)[0];
    return {
      keyword: kw, rank: i + 1, rank_reason: '演示排序：按总分与毛利率综合', missing_items: [],
      sample_total: best.sample_count ?? 80, priced_total: best.priced_count ?? 60,
      best_candidate: { name: best.name, verdict: best.verdict, total_score: best.total_score, confidence: best.confidence, scores: best.scores, margin_rate: best.profit.margin_rate, unit_profit: best.profit.unit_profit, breakeven_units: best.profit.breakeven_units },
    };
  }).sort((a, b) => (b.best_candidate.total_score ?? 0) - (a.best_candidate.total_score ?? 0)).map((r, i) => ({ ...r, rank: i + 1 }));
  return ok({
    status: 'ok', rows, ranking: rows.map((r) => r.keyword),
    dimension_leaders: (() => { const demandRow = [...rows].sort((a, b) => (b.best_candidate.scores?.demand ?? 0) - (a.best_candidate.scores?.demand ?? 0))[0]; const marginRow = [...rows].sort((a, b) => (b.best_candidate.margin_rate ?? 0) - (a.best_candidate.margin_rate ?? 0))[0]; return { demand: { keyword: demandRow.keyword, score: demandRow.best_candidate.scores?.demand ?? 0 }, margin: { keyword: marginRow.keyword, margin_rate: marginRow.best_candidate.margin_rate ?? 0 } }; })(),
    recommendation: { keyword: rows[0].keyword, action: '优先推进', reason: '演示结论：总分与毛利空间领先' },
    insufficient_note: null, demo: true,
  });
});
// 退货率翻转点（毛利率跌破 25%）现算，与敏感度接口同一 profitCalc 口径
function mockReturnFlipPct(question: string): number {
  const cand = selectionCandidates(question.includes('猫砂盆') ? '全自动猫砂盆' : '宠物智能喂食器')[0];
  for (let i = 0; i <= 90; i += 1) {
    const rr = i / 100;
    const p = profitCalc({ price_cny: cand?.price_cny ?? 299, cost_cny: cand?.cost_cny ?? 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: rr, return_loss_rate: 0.3, fixed_cost_cny: 10000 });
    if (p.margin_rate < 0.25) return i;
  }
  return 90;
}
route(R('/api/selection/deep/sensitivity'), ['POST'], ({ body }) => {
  const price = Number(body.price_cny ?? 299);
  const cost = Number(body.cost_cny ?? 148);
  const calc = (patch: AnyRec) => profitCalc({ price_cny: price, cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000, ...patch });
  const base = calc({});
  const points = [0, 0.05, 0.1, 0.15, 0.2, 0.3].map((rr) => {
    const p = calc({ return_rate: rr });
    return { value: rr, margin_rate: p.margin_rate, verdict: p.margin_rate >= 0.25 ? 'go' : p.margin_rate >= 0.1 ? 'watch' : 'no_go' };
  });
  // 翻转点全部现算（与 points 同一 profitCalc 口径），不再硬编码三处不一
  const scanFlip = (values: number[], make: (v: number) => AnyRec, threshold: number) => {
    for (const v of values) { if (make(v).margin_rate < threshold) return v; }
    return null;
  };
  const rrValues = Array.from({ length: 91 }, (_, i) => Math.round(i * 0.01 * 100) / 100);
  const rrFlip = scanFlip(rrValues, (v) => calc({ return_rate: v }), 0.25);
  const rrBreakeven = scanFlip(rrValues, (v) => calc({ return_rate: v }), 0);
  const priceValues = Array.from({ length: Math.max(1, Math.floor(price)) }, (_, i) => price - i);
  const priceFlip = scanFlip(priceValues, (v) => calc({ price_cny: v }), 0.25);
  const costValues = Array.from({ length: 400 }, (_, i) => cost + i);
  const costFlip = scanFlip(costValues, (v) => calc({ cost_cny: v }), 0.25);
  const rrMaxForGo = rrFlip != null ? Math.round((rrFlip - 0.01) * 100) / 100 : null;
  return ok({
    status: 'ok',
    base: { verdict: base.margin_rate >= 0.25 ? 'go' : base.margin_rate >= 0.1 ? 'watch' : 'no_go', total_score: 82, profit: { margin_rate: base.margin_rate, unit_profit: base.unit_profit } },
    scans: {
      return_rate: { flip: rrFlip != null ? { value: rrFlip, from_verdict: 'go', to_verdict: 'watch' } : null, points },
      price: { flip: priceFlip != null ? { value: priceFlip, from_verdict: 'go', to_verdict: 'watch' } : null },
      cost: { flip: costFlip != null ? { value: costFlip, from_verdict: 'go', to_verdict: 'watch' } : null },
    },
    thresholds: { return_rate_max_for_go: rrMaxForGo, return_rate_breakeven: rrBreakeven, price_floor_for_go: priceFlip != null ? priceFlip + 1 : null, cost_ceiling_for_go: costFlip != null ? costFlip - 1 : null },
    summary_lines: [
      rrFlip != null ? `演示结论：退货率升至 ${(rrFlip * 100).toFixed(0)}% 以上结论翻转为 Watch` : '演示结论：退货率扫描范围内结论保持 Go',
      `演示结论：售价底线 ¥${priceFlip != null ? priceFlip + 1 : '—'}、成本上限 ¥${costFlip != null ? costFlip - 1 : '—'}`,
    ],
  });
});
route(R('/api/selection/deep/history'), ['GET'], ({ s, q }) => {
  const keyword = q.get('keyword') ?? '';
  const matched = s.hypotheses.filter((h) => !keyword || h.product.includes(keyword.replace('宠物', '').slice(0, 3)) || keyword.includes(h.product.slice(0, 3)));
  const cases = (matched.length ? matched : s.hypotheses).map((h) => {
    const product = PRODUCTS.find((p) => p.name.includes(h.product.slice(0, 4)));
    // outcome_status 与后端 _outcome_status 同口径：hit/miss/pending_outcome
    const outcomeStatus = h.status === 'verified_true' ? 'hit' : h.status === 'verified_false' ? 'miss' : 'pending_outcome';
    const actualGross = h.actual_margin_rate != null && h.actual_units != null && product
      ? Math.round(h.actual_units * product.price * h.actual_margin_rate) : null;
    return {
      case_id: `mock-case-${h.id}`, verdict: 'go', created_at: mockAt(h.daysAgo, 10),
      outcome_status: outcomeStatus, hit: outcomeStatus === 'hit' ? true : outcomeStatus === 'miss' ? false : null,
      conclusion_excerpt: h.conclusion,
      outcome: h.status === 'pending' ? null : { actual_gross_profit: actualGross, actual_units: h.actual_units, listed: true },
    };
  });
  const hit = cases.filter((c) => c.outcome_status === 'hit').length;
  const miss = cases.filter((c) => c.outcome_status === 'miss').length;
  const pending = cases.filter((c) => c.outcome_status === 'pending_outcome').length;
  return ok({
    status: 'ok', matched_count: cases.length, pending_count: pending, hit_count: hit, miss_count: miss,
    hit_rate: hit + miss > 0 ? Math.round((hit / (hit + miss)) * 1000) / 1000 : null,
    badge: { label: '演示历史结论', tone: 'info', detail: '演示数据（Mock）：历史结论回填为展示用演示记录' },
    cases,
  });
});
route(R('/api/selection/deep/bundle'), ['POST'], ({ body }) => {
  const bundleMargin = (price: number, cost: number) => profitCalc({ price_cny: price, cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate;
  const feeder = PRODUCTS.find((p) => p.id === 'mp-1001') ?? PRODUCTS[0];
  const drinker = PRODUCTS.find((p) => p.id === 'mp-1002') ?? PRODUCTS[1];
  const b1 = bundleMargin(319, feeder.cost + 18);
  const b2 = bundleMargin(429, feeder.cost + drinker.cost);
  return ok({
    status: 'ok', demo: true,
    bundles: [
      { name: `${body.keyword ?? '宠物智能喂食器'} + 滤芯组合装`, items: ['宠物智能喂食器 Pro', '滤芯 3 片装'], bundle_price: 319, margin_rate: b1, note: '演示组合：耗材带动复购（毛利率现算）' },
      { name: '喂食饮水套装', items: ['宠物智能喂食器 Pro', '宠物自动饮水机 2L'], bundle_price: 429, margin_rate: b2, note: '演示组合：套装提升客单（毛利率现算）' },
    ],
    summary_lines: [`演示结论：组合装毛利率 ${(Math.max(b1, b2) * 100).toFixed(1)}% 与单品同口径测算，建议大促主推套装`],
  });
});

// ---------------------------------------------------------------- 订单
route(R('/api/orders'), ['GET'], ({ s, q }) => {
  const list = filterOrders(s, q);
  const page = paginate(list, q, 20);
  const anomalyIds = new Set(mockAnomalies(s).flatMap((a) => (a.order_ids as number[] | undefined) ?? (a.order_id != null ? [a.order_id as number] : [])));
  const views = [{ key: 'all', label: '全部', count: s.orders.length }, ...Object.entries(ORDER_STATUS_LABELS).map(([key, label]) => ({ key, label, count: s.orders.filter((o) => o.status === key).length })), { key: 'anomaly', label: '异常', count: s.orders.filter((o) => anomalyIds.has(o.id)).length }];
  return ok({ items: page.items.map(orderView), total: page.total, page: page.page, page_size: page.page_size, total_pages: page.total_pages, views, summary: ordersSummary(list), demo: true });
});
route(R('/api/orders/reason-dictionary'), ['GET'], () => ok({ items: REASON_DICTIONARY, demo: true }));
route(R('/api/orders/reason-dictionary'), ['POST'], ({ body }) => demoOk({ item: { code: `mock-${String(body.label ?? 'reason').length}`, label: body.label } }));
route(R('/api/orders/reason-stats'), ['GET'], ({ s }) => {
  const stats = REASON_DICTIONARY.map((r) => ({ ...r, count: s.orders.filter((o) => o.reason_code === r.code).length })).filter((x) => x.count > 0);
  return ok({ items: stats, total: stats.reduce((sum, x) => sum + x.count, 0), demo: true, note: '演示数据（Mock）：退货原因统计由演示订单现算' });
});
route(R('/api/orders/adapters'), ['GET'], () => ok({
  items: Object.entries(PLATFORM_LABELS).slice(0, 4).map(([platform, label]) => ({ platform, platform_label: label, status: 'needs_config', note: '演示数据：真实模式需平台开放平台授权，当前可用 CSV 导入' })),
  note: '演示数据（Mock）：渠道直连未配置时请用 CSV 导入', demo: true,
}));
route(R('/api/orders/export/history'), ['GET'], ({ s }) => ok({ items: s.exports.filter((e) => e.kind === 'orders').map((e) => ({ id: e.id, filename: e.filename, row_count: e.row_count, filters: e.filters, created_at: e.created_at, basis: '演示导出' })), total: s.exports.filter((e) => e.kind === 'orders').length }));
route(R('/api/orders/export'), ['POST'], ({ s }) => {
  const rec = { id: nextId('mock-exp'), kind: 'orders', kind_label: '订单导出', filename: 'mock-orders-demo.csv', row_count: s.orders.length, status: 'done', created_by: mockUsername(), created_at: mockAt(0, 10), downloaded_at: null, download_count: 0, filters: {} };
  s.exports.unshift(rec);
  return ok({ id: rec.id, filename: rec.filename, row_count: rec.row_count, filters: {}, created_at: rec.created_at, basis: '演示导出（Mock）' });
});
route(R('/api/orders/export/(.+)/download'), ['GET'], ({ s }) => textOk(['订单号,商品,数量,金额,状态（演示数据）', ...s.orders.map((o) => `${o.order_no},${productById(o.product_id)?.name ?? ''},${o.quantity},${orderAmount(o)},${ORDER_STATUS_LABELS[o.status]}`)].join('\n'), 'text/csv; charset=utf-8'));
route(R('/api/orders/import'), ['POST'], () => demoOk({ imported: 0, errors: [], note: '演示模式：导入已本地模拟，未写入真实订单' }));
route(R('/api/orders'), ['POST'], ({ s, body }) => {
  const product = s.products.find((p) => p.name === body.product_name) ?? s.products[0];
  const o: MockOrder = { id: Math.max(...s.orders.map((x) => x.id)) + 1, order_no: `MOCK${2026121400 + s.orders.length + 1}`, product_id: product.id, sku_code: product.skus[0].sku_code, customer_key: 'cust-01', quantity: Number(body.quantity ?? 1), unit_price: Number(body.amount ?? product.price) / Math.max(1, Number(body.quantity ?? 1)), freight: 0, discount: 0, status: 'pending_ship', daysAgo: 0, hour: 10, reason_code: '', notes: [], archived: false };
  s.orders.unshift(o);
  return ok(orderView(o));
});
// 异常判定与后端 anomaly_scan 同口径：超时未发货（>48h）/ 地址异常 / 退款激增
function mockAnomalies(s: Store): AnyRec[] {
  const anomalies: AnyRec[] = [];
  const ageHours = (o: MockOrder) => o.daysAgo * 24 + (10 - o.hour);
  for (const o of s.orders) {
    const p = productById(o.product_id);
    const platform = p?.platform ?? 'taobao';
    if (o.status === 'pending_ship' && ageHours(o) > 48) {
      anomalies.push({
        type: 'overdue_ship', type_label: '超时未发货', severity: ageHours(o) > 96 ? 'high' : 'medium',
        order_id: o.id, order_no: o.order_no, platform, platform_label: PLATFORM_LABELS[platform] ?? platform,
        product_name: p?.name ?? '',
        evidence: { age_hours: Math.round(ageHours(o) * 10) / 10, threshold_hours: 48 },
        basis: `待发货且下单距今 ${Math.round(ageHours(o) * 10) / 10} 小时 > 阈值 48 小时（演示）`,
        suggestion: '优先安排发货；如缺货，主动联系买家说明并提供等待补偿或退款选项，避免投诉升级。',
      });
    }
    if (!['cancelled', 'refunded'].includes(o.status)) {
      const cust = CUSTOMERS.find((c) => c.key === o.customer_key);
      if (!cust?.province || !cust?.city) {
        anomalies.push({
          type: 'address_anomaly', type_label: '地址异常', severity: 'medium',
          order_id: o.id, order_no: o.order_no, platform, platform_label: PLATFORM_LABELS[platform] ?? platform,
          product_name: p?.name ?? '',
          evidence: { province: cust?.province ?? '', city: cust?.city ?? '', marks: [] },
          basis: '收货省市缺失或含异常标记，物流可能无法派送（演示）',
          suggestion: '发货前核对收货地址，联系买家确认省市信息后再出库。',
        });
      }
    }
  }
  const recent = s.orders.filter((o) => o.daysAgo < 7);
  const prior = s.orders.filter((o) => o.daysAgo >= 7 && o.daysAgo < 14);
  const rRef = recent.filter((o) => ['refunding', 'refunded'].includes(o.status));
  const pRef = prior.filter((o) => ['refunding', 'refunded'].includes(o.status));
  const rRate = recent.length ? rRef.length / recent.length : 0;
  const pRate = prior.length ? pRef.length / prior.length : 0;
  const spike = recent.length >= 3 && rRef.length > 0 && (prior.length && pRate > 0
    ? rRate >= pRate * 1.5 && rRate - pRate >= 0.05
    : rRef.length >= 2 && rRate >= 0.2);
  if (spike) {
    anomalies.push({
      type: 'refund_spike', type_label: '退款激增', severity: 'high',
      order_id: rRef[0]?.id ?? null, order_no: rRef[0]?.order_no ?? '', order_ids: rRef.map((o) => o.id),
      platform: '', platform_label: '全渠道', product_name: '',
      evidence: { window_days: 7, recent: { orders: recent.length, refunds: rRef.length, rate: Math.round(rRate * 10000) / 10000 }, prior: { orders: prior.length, refunds: pRef.length, rate: Math.round(pRate * 10000) / 10000 } },
      basis: `近 7 天退款率 ${(rRate * 100).toFixed(1)}% 显著高于前一周期 ${(pRate * 100).toFixed(1)}%（演示）`,
      suggestion: '复核退款主因类目，优先处理退款中订单并同步详情页说明。',
    });
  }
  return anomalies;
}
route(R('/api/orders/anomaly-scan'), ['POST'], ({ s }) => {
  const anomalies = mockAnomalies(s);
  return ok({ scanned: s.orders.length, anomalies, created: anomalies.length, demo: true, note: '演示数据（Mock）：异常扫描按后端同口径由演示订单现算' });
});
route(R('/api/orders/batch-ship'), ['POST'], ({ s, body }) => {
  const ids: number[] = Array.isArray(body.order_ids) ? body.order_ids.map(Number) : [];
  const results = ids.map((id) => {
    const o = s.orders.find((x) => x.id === id);
    if (o && o.status === 'pending_ship') { o.status = 'shipped'; o.carrier = String(body.carrier ?? '中通快递'); o.tracking_no = String((body.tracking_map ?? {})[String(id)] ?? `MOCKTRK${id}`); o.shippedDaysAgo = 0; return { order_id: id, ok: true, order_no: o.order_no }; }
    return { order_id: id, ok: false, order_no: o?.order_no ?? '', error: '订单状态不可发货（演示）' };
  });
  return ok({ total: results.length, success_count: results.filter((r) => r.ok).length, failed_count: results.filter((r) => !r.ok).length, results, duplicates: [], basis: '演示模式：批量发货已本地模拟', demo: true });
});
route(R('/api/orders/batch-archive'), ['POST'], ({ s, body }) => {
  const ids: number[] = Array.isArray(body.order_ids) ? body.order_ids.map(Number) : [];
  ids.forEach((id) => { const o = s.orders.find((x) => x.id === id); if (o) o.archived = body.archived !== false; });
  return demoOk({ updated: ids.length });
});
route(R('/api/orders/(\\d+)'), ['GET'], ({ s }, m) => {
  const o = s.orders.find((x) => x.id === Number(m[1]));
  return o ? ok(orderDetail(o, s)) : notFound('订单不存在（演示数据中无此单）');
});
route(R('/api/orders/(\\d+)/status'), ['PUT'], ({ s, body }, m) => {
  const o = s.orders.find((x) => x.id === Number(m[1]));
  if (!o) return notFound('订单不存在（演示数据中无此单）');
  o.status = String(body.status ?? o.status);
  return ok(orderView(o));
});
route(R('/api/orders/(\\d+)/ship'), ['POST'], ({ s, body }, m) => {
  const o = s.orders.find((x) => x.id === Number(m[1]));
  if (!o) return notFound('订单不存在（演示数据中无此单）');
  o.status = 'shipped'; o.carrier = String(body.carrier ?? '中通快递'); o.tracking_no = String(body.tracking_no ?? `MOCKTRK${o.id}`); o.shippedDaysAgo = 0;
  return ok(orderView(o));
});
route(R('/api/orders/(\\d+)/reason'), ['PUT'], ({ s, body }, m) => {
  const o = s.orders.find((x) => x.id === Number(m[1]));
  if (!o) return notFound('订单不存在（演示数据中无此单）');
  o.reason_code = String(body.reason_code ?? '');
  return ok(orderView(o));
});
route(R('/api/orders/(\\d+)/notes'), ['POST'], ({ s, body }, m) => {
  const o = s.orders.find((x) => x.id === Number(m[1]));
  if (!o) return notFound('订单不存在（演示数据中无此单）');
  o.notes.push({ id: o.notes.length + 1, author: String(body.author ?? '商家'), text: String(body.text ?? ''), created_at: mockAt(0, 10) });
  return demoOk({ notes: o.notes });
});
route(R('/api/orders/(\\d+)/anomaly-ticket'), ['POST'], ({ s, body }, m) => {
  const o = s.orders.find((x) => x.id === Number(m[1]));
  if (!o) return notFound('订单不存在（演示数据中无此单）');
  const t: MockTicket = { id: nextId('MOCK-TKT'), customer_key: o.customer_key, order_id: o.id, text: `订单异常跟进：${String(body.anomaly_type ?? 'overdue_ship')}（演示工单）`, category: 'order_status', priority: 'normal', status: 'pending_approval', policy_ids: ['POL-SHIP-01'], draft: '您好，您的订单我们正在加急处理，最新进展会第一时间同步给您。（演示回复草稿）', daysAgo: 0, hour: 10, minute: 30, first_response_minutes: 1, approved_by: null, final_reply: null };
  s.tickets.unshift(t);
  return demoOk({ ticket_id: t.id, ticket: ticketView(t) });
});

// ---------------------------------------------------------------- 商品
route(R('/api/products'), ['GET'], ({ s, q }) => {
  let list = s.products.map((p) => productView(p, s));
  const view = q.get('view') ?? '';
  const channel = q.get('channel') ?? '';
  const lifecycle = q.get('lifecycle') ?? '';
  const keyword = (q.get('q') ?? '').trim();
  if (view === 'on_sale' || view === 'off_sale' || view === 'draft') list = list.filter((x) => x.status === view);
  if (view === 'low_stock') list = list.filter((x) => (x.stock ?? 0) < 20);
  if (view === 'needs_price') list = list.filter((x) => x.price_cny == null);
  if (channel && channel !== 'all') list = list.filter((x) => x.platform === channel);
  if (lifecycle && lifecycle !== 'all') list = list.filter((x) => x.lifecycle === lifecycle);
  if (keyword) list = list.filter((x) => `${x.name}${x.category}`.includes(keyword));
  const page = paginate(list, q, 20);
  const channels = Object.entries(PLATFORM_LABELS).slice(0, 5).map(([value, label]) => ({ value, label, count: s.products.filter((p) => p.platform === value).length }));
  const views = [
    { key: 'all', label: '全部', count: s.products.length },
    { key: 'on_sale', label: '在售', count: s.products.filter((p) => p.status === 'on_sale').length },
    { key: 'off_sale', label: '下架', count: s.products.filter((p) => p.status === 'off_sale').length },
    { key: 'draft', label: '草稿', count: s.products.filter((p) => p.status === 'draft').length },
    { key: 'needs_price', label: '待补价', count: 0 },
    { key: 'low_stock', label: '库存预警', count: s.products.filter((p) => productStock(p) < 20).length },
  ];
  const byStatus: Record<string, number> = { on_sale: 0, off_sale: 0, draft: 0 };
  s.products.forEach((p) => { byStatus[p.status] = (byStatus[p.status] ?? 0) + 1; });
  return ok({ items: page.items.map(({ _orders, ...rest }: AnyRec) => rest), total: page.total, total_all: s.products.length, page: page.page, page_size: page.page_size, total_pages: page.total_pages, channels, views, summary: { by_status: byStatus, basis: '演示数据（Mock）：商品汇总由演示商品现算' }, demo: true });
});
route(R('/api/products/adapters'), ['GET'], () => ok({ items: Object.entries(PLATFORM_LABELS).slice(0, 4).map(([platform, label]) => ({ platform, platform_label: label, status: 'needs_config', note: '演示数据：真实模式需开放平台授权' })), note: '演示数据（Mock）：渠道直连未配置时请用 CSV 导入' }));
route(R('/api/products/price-history'), ['GET'], ({ s }) => ok({ items: s.products.map((p) => ({ product_id: p.id, product_name: p.name, old_price: Math.round(p.price * 1.08), new_price: p.price, source: 'mock_demo', source_label: '演示调价', created_at: mockAt(9, 10) })), total: s.products.length }));
route(R('/api/products/price-watch/proposals'), ['GET'], ({ s, q }) => {
  const status = q.get('status') ?? '';
  const items = s.priceProposals.filter((p) => !status || p.status === status).map((p) => ({
    id: p.id, product_id: p.product_id, product_name: p.product_name, channel_label: p.channel_label,
    current_price: p.current_price, suggested_price: p.suggested_price, basis: p.basis,
    evidence: { priced_count: 64, sample_source: '演示价格带样本', price_band: { min: Math.round(p.current_price * 0.72), p25: Math.round(p.current_price * 0.86), median: p.current_price, p75: Math.round(p.current_price * 1.18), max: Math.round(p.current_price * 1.45) } },
    margin_impact: (() => {
      const prod = productById(p.product_id);
      const cost = prod?.cost ?? Math.round(p.current_price * 0.5);
      const calc = (price: number) => profitCalc({ price_cny: price, cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate;
      return { status: 'ok', margin_rate_now: calc(p.current_price), margin_rate_suggested: calc(p.suggested_price), note: '演示测算（现算）' };
    })(),
    status: p.status, created_at: mockAt(p.daysAgo, 9),
  }));
  return ok({ items, pending_count: s.priceProposals.filter((p) => p.status === 'pending').length, demo: true });
});
route(R('/api/products/price-watch/scan'), ['POST'], ({ s }) => demoOk({ scanned: s.products.length, created: 0, note: '演示模式：调价巡检已本地模拟，未新增提议' }));
route(R('/api/products/price-watch/proposals/(.+)/(approve|reject)'), ['POST'], ({ s }, m) => {
  const p = s.priceProposals.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('调价提议不存在（演示数据中无此提议）');
  p.status = m[2] === 'approve' ? 'approved' : 'rejected';
  if (m[2] === 'approve') {
    const product = s.products.find((x) => x.id === p.product_id);
    if (product) { product.price = p.suggested_price; product.skus.forEach((k) => { k.price = p.suggested_price; }); }
  }
  return demoOk({ proposal: p });
});
route(R('/api/products/export/history'), ['GET'], ({ s }) => ok({ items: s.exports.filter((e) => e.kind === 'products').map((e) => ({ id: e.id, filename: e.filename, row_count: e.row_count, filters: e.filters, created_at: e.created_at, basis: '演示导出' })), total: s.exports.filter((e) => e.kind === 'products').length }));
route(R('/api/products/export'), ['POST'], ({ s }) => {
  const rec = { id: nextId('mock-exp'), kind: 'products', kind_label: '商品导出', filename: 'mock-products-demo.csv', row_count: s.products.length, status: 'done', created_by: mockUsername(), created_at: mockAt(0, 10), downloaded_at: null, download_count: 0, filters: {} };
  s.exports.unshift(rec);
  return ok({ id: rec.id, filename: rec.filename, row_count: rec.row_count, filters: {}, created_at: rec.created_at, basis: '演示导出（Mock）' });
});
route(R('/api/products/export/(.+)/download'), ['GET'], ({ s }) => textOk(['商品,类目,售价,库存,状态（演示数据）', ...s.products.map((p) => `${p.name},${p.category},${p.price},${productStock(p)},${PRODUCT_STATUS_LABELS[p.status]}`)].join('\n'), 'text/csv; charset=utf-8'));
route(R('/api/products/import'), ['POST'], () => demoOk({ imported: 0, errors: [], note: '演示模式：导入已本地模拟，未写入真实商品' }));
route(R('/api/products/from-selection'), ['POST'], ({ s, body }) => {
  const id = nextId('mp');
  const name = String(body.name ?? body.product_name ?? '演示新品');
  const price = Number(body.price_cny ?? body.price ?? 199);
  const product: MockProduct = { id, name, category: String(body.category ?? '宠物用品'), platform: String(body.platform ?? 'taobao'), price, cost: Number(body.cost_cny ?? Math.round(price * 0.5)), status: 'draft', lifecycle: 'new', sales30d: 0, createdDaysAgo: 0, skus: [{ id: `${id}-sku`, sku_code: `MOCK-${id.toUpperCase()}`, spec: '默认规格', price, cost: Number(body.cost_cny ?? Math.round(price * 0.5)), stock: 0, threshold: 10 }] };
  s.products.unshift(product);
  return demoOk({ product: productView(product, s), note: '演示模式：商品已在本地模拟创建（草稿），未保存到服务器' });
});
route(R('/api/products'), ['POST'], ({ s, body }) => {
  const id = nextId('mp');
  const price = Number(body.price_cny ?? body.price ?? 199);
  const product: MockProduct = { id, name: String(body.name ?? '演示新品'), category: String(body.category ?? '宠物用品'), platform: String(body.platform ?? 'taobao'), price, cost: Number(body.cost_cny ?? Math.round(price * 0.5)), status: 'draft', lifecycle: 'new', sales30d: 0, createdDaysAgo: 0, skus: [{ id: `${id}-sku`, sku_code: `MOCK-${id.toUpperCase()}`, spec: '默认规格', price, cost: Number(body.cost_cny ?? Math.round(price * 0.5)), stock: Number(body.stock ?? 0), threshold: 10 }] };
  s.products.unshift(product);
  return ok({ product: productView(product, s), deduplicated: false, dedupe_reason: null, demo: true, message: '演示模式：商品已在本地模拟创建，未保存到服务器' });
});
route(R('/api/products/batch-status'), ['POST'], ({ s, body }) => {
  const ids: string[] = Array.isArray(body.product_ids) ? body.product_ids.map(String) : [];
  ids.forEach((id) => { const p = s.products.find((x) => x.id === id); if (p) p.status = String(body.status ?? p.status); });
  return demoOk({ updated: ids.length });
});
route(R('/api/products/batch-price'), ['POST'], ({ s, body }) => {
  const items: AnyRec[] = Array.isArray(body.items) ? body.items : [];
  items.forEach((it) => { const p = s.products.find((x) => x.id === it.product_id); if (p) { p.price = Number(it.price_cny ?? p.price); p.skus.forEach((k) => { k.price = p.price; }); } });
  return demoOk({ updated: items.length });
});
route(R('/api/products/(.+)/skus/(.+)'), ['PUT'], ({ s, body }, m) => {
  const found = findSku(s, decodeURIComponent(m[2]));
  if (!found) return notFound('SKU 不存在（演示数据中无此 SKU）');
  if (body.price_cny != null) found.k.price = Number(body.price_cny);
  if (body.cost_cny != null) found.k.cost = Number(body.cost_cny);
  if (body.stock != null) found.k.stock = Number(body.stock);
  if (body.spec) found.k.spec = String(body.spec);
  return ok({ id: found.k.id, sku_code: found.k.sku_code, spec: found.k.spec, price_cny: found.k.price, cost_cny: found.k.cost, stock: found.k.stock, demo: true });
});
route(R('/api/products/(.+)/skus'), ['POST'], ({ s, body }, m) => {
  const p = s.products.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('商品不存在（演示数据中无此商品）');
  const sku = { id: nextId('sku'), sku_code: String(body.sku_code ?? `MOCK-${p.skus.length + 1}`), spec: String(body.spec ?? '新规格'), price: Number(body.price_cny ?? p.price), cost: Number(body.cost_cny ?? p.cost), stock: Number(body.stock ?? 0), threshold: 10 };
  p.skus.push(sku);
  return ok({ id: sku.id, sku_code: sku.sku_code, spec: sku.spec, price_cny: sku.price, cost_cny: sku.cost, stock: sku.stock, demo: true });
});
route(R('/api/products/(.+)/notes'), ['POST'], () => demoOk());
route(R('/api/products/(.+)'), ['GET'], ({ s }, m) => {
  const p = s.products.find((x) => x.id === decodeURIComponent(m[1]));
  return p ? ok(productDetail(p, s)) : notFound('商品不存在（演示数据中无此商品）');
});
route(R('/api/products/(.+)'), ['PUT'], ({ s, body }, m) => {
  const p = s.products.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('商品不存在（演示数据中无此商品）');
  if (body.name) p.name = String(body.name);
  if (body.price_cny != null) { p.price = Number(body.price_cny); p.skus.forEach((k) => { k.price = p.price; }); }
  if (body.cost_cny != null) p.cost = Number(body.cost_cny);
  if (body.status) p.status = String(body.status);
  if (body.category) p.category = String(body.category);
  return ok(productDetail(p, s));
});

// ---------------------------------------------------------------- 库存
route(R('/api/inventory'), ['GET'], ({ s, q }) => {
  let list = allSkuViews(s);
  const keyword = (q.get('q') ?? '').trim();
  const channel = q.get('channel') ?? '';
  if (q.get('low_only') === 'true') list = list.filter((x) => x.low_stock);
  if (channel) list = list.filter((x) => x.channel === channel);
  if (keyword) list = list.filter((x) => `${x.product_name}${x.sku_code}`.includes(keyword));
  const page = paginate(list, q, 20);
  const all = allSkuViews(s);
  return ok({
    ...page, low_stock_count: all.filter((x) => x.low_stock).length,
    total_quantity: all.reduce((sum, x) => sum + x.quantity, 0),
    total_available: all.reduce((sum, x) => sum + x.available, 0),
    total_in_transit: all.reduce((sum, x) => sum + x.in_transit, 0),
    channels: [...new Set(all.map((x) => x.channel))],
    layer_basis: '演示数据（Mock）：在手=演示台账；已占用=待发货演示订单；可用=在手−已占用',
    data_as_of: mockAt(0, 9), demo: true,
  });
});
route(R('/api/inventory/forecast'), ['GET'], ({ s, q }) => {
  const days = Number(q.get('days') ?? 30);
  const lead = Number(q.get('lead_time_days') ?? 7);
  const review = Number(q.get('review_days') ?? 7);
  const items = allSkuViews(s).map((x) => {
    const daily = x.daily_avg_30d;
    const safety = Math.ceil(daily * lead * 1.2);
    const target = Math.ceil(daily * (lead + review)) + safety;
    const reorder = Math.max(0, target - x.available - x.in_transit);
    const stockoutDays = daily > 0 ? Math.floor(x.available / daily) : null;
    return {
      sku_id: x.id, sku_code: x.sku_code, product_name: x.product_name, spec: x.spec, channel: x.channel,
      quantity: x.quantity, alert_threshold: x.alert_threshold, sales_qty_window: x.sales_qty_30d, daily_avg: daily,
      turnover_days: x.sellable_days, safety_stock: safety, target_stock: target,
      suggested_reorder_qty: reorder, projected_stockout_date: stockoutDays != null ? mockDateStr(-stockoutDays) : null,
      status: x.low_stock ? 'reorder' : 'ok',
    };
  });
  return ok({ ready: true, notice: '演示数据（Mock）：预测由演示销量现算', missing: [], basis: '演示口径：近30日日均销量×提前期', params: { days, lead_time_days: lead, review_days: review }, items, order_count_window: s.orders.length, unmatched_sales_lines: 0, unmatched_sales_qty: 0 });
});
route(R('/api/inventory/forecast/purchase-draft'), ['POST'], ({ s, body }) => {
  const found = findSku(s, String(body.sku_id ?? ''));
  if (!found) return notFound('SKU 不存在（演示数据中无此 SKU）');
  const qty = Number(body.quantity ?? 100);
  const purchase = { id: nextId('mock-pur'), supplier_id: 'mock-sup-01', supplier_name: '演示供应商 A（深圳）', sku_id: found.k.id, sku_code: found.k.sku_code, product_name: found.p.name, quantity: qty, unit_price: found.k.cost, total_amount: qty * found.k.cost, status: 'draft', status_label: '草稿', source: 'forecast', note: '演示模式：补货草稿已本地模拟', created_at: mockAt(0, 10), ordered_at: null, received_at: null };
  s.purchases.unshift(purchase);
  return ok(purchase);
});
route(R('/api/inventory/suppliers'), ['GET'], ({ s }) => ok({ items: s.suppliers, total: s.suppliers.length, demo: true }));
route(R('/api/inventory/suppliers'), ['POST'], ({ s, body }) => {
  const supplier = { id: nextId('mock-sup'), name: String(body.name ?? '演示供应商'), contact: String(body.contact ?? ''), categories: String(body.categories ?? ''), payment_terms: String(body.payment_terms ?? ''), note: String(body.note ?? ''), purchase_count: 0 };
  s.suppliers.unshift(supplier);
  return ok(supplier);
});
route(R('/api/inventory/suppliers/(.+)'), ['DELETE'], ({ s }, m) => {
  s.suppliers = s.suppliers.filter((x) => x.id !== decodeURIComponent(m[1]));
  return demoOk({ removed: true });
});
route(R('/api/inventory/purchases'), ['GET'], ({ s, q }) => {
  const status = q.get('status') ?? '';
  const items = s.purchases.filter((x) => !status || x.status === status);
  const statusCounts: Record<string, number> = {};
  s.purchases.forEach((x) => { statusCounts[x.status] = (statusCounts[x.status] ?? 0) + 1; });
  return ok({ items, total: items.length, status_counts: statusCounts, demo: true });
});
route(R('/api/inventory/purchases'), ['POST'], ({ s, body }) => {
  const found = findSku(s, String(body.sku_id ?? ''));
  const qty = Number(body.quantity ?? 0);
  const unit = body.unit_price != null ? Number(body.unit_price) : found?.k.cost ?? null;
  const purchase = { id: nextId('mock-pur'), supplier_id: body.supplier_id ?? 'mock-sup-01', supplier_name: s.suppliers.find((x) => x.id === body.supplier_id)?.name ?? '演示供应商 A（深圳）', sku_id: String(body.sku_id ?? ''), sku_code: found?.k.sku_code ?? '', product_name: found?.p.name ?? '', quantity: qty, unit_price: unit, total_amount: unit != null ? qty * unit : null, status: 'draft', status_label: '草稿', source: 'manual', note: String(body.note ?? '演示采购单'), created_at: mockAt(0, 10), ordered_at: null, received_at: null };
  s.purchases.unshift(purchase);
  return ok(purchase);
});
route(R('/api/inventory/purchases/(.+)/receive'), ['POST'], ({ s }, m) => {
  const purchase = s.purchases.find((x) => x.id === decodeURIComponent(m[1]));
  if (!purchase) return notFound('采购单不存在（演示数据中无此采购单）');
  purchase.status = 'received'; purchase.status_label = '已到货'; purchase.received_at = mockAt(0, 10);
  const found = findSku(s, purchase.sku_id);
  if (found) found.k.stock += Number(purchase.quantity ?? 0);
  return ok(purchase);
});
route(R('/api/inventory/purchases/(.+)'), ['PUT'], ({ s, body }, m) => {
  const purchase = s.purchases.find((x) => x.id === decodeURIComponent(m[1]));
  if (!purchase) return notFound('采购单不存在（演示数据中无此采购单）');
  Object.assign(purchase, body);
  if (body.status === 'ordered') { purchase.status_label = '已下单'; purchase.ordered_at = mockAt(0, 10); }
  return ok(purchase);
});
route(R('/api/inventory/stocktakes'), ['GET'], ({ s }) => ok({ items: s.stocktakes, total: s.stocktakes.length, demo: true }));
route(R('/api/inventory/stocktakes'), ['POST'], ({ s, body }) => {
  const items = allSkuViews(s).map((x, i) => ({ id: i + 1, sku_id: x.id, sku_code: x.sku_code, product_name: x.product_name, book_qty: x.quantity, counted_qty: null, diff: null }));
  const st = { id: nextId('mock-st'), status: 'counting', note: String(body.note ?? '演示盘点'), created_at: mockAt(0, 10), completed_at: null, items, counted_count: 0, total_items: items.length };
  s.stocktakes.unshift(st);
  return ok(st);
});
route(R('/api/inventory/stocktakes/(.+)/counted'), ['PUT'], ({ s, body }, m) => {
  const st = s.stocktakes.find((x) => x.id === decodeURIComponent(m[1]));
  if (!st) return notFound('盘点单不存在（演示数据中无此盘点单）');
  const item = (st.items as AnyRec[]).find((x) => x.sku_id === body.sku_id);
  if (item) { item.counted_qty = Number(body.counted_qty ?? 0); item.diff = item.counted_qty - item.book_qty; }
  st.counted_count = (st.items as AnyRec[]).filter((x) => x.counted_qty != null).length;
  return ok(st);
});
route(R('/api/inventory/stocktakes/(.+)/complete'), ['POST'], ({ s }, m) => {
  const st = s.stocktakes.find((x) => x.id === decodeURIComponent(m[1]));
  if (!st) return notFound('盘点单不存在（演示数据中无此盘点单）');
  st.status = 'completed'; st.completed_at = mockAt(0, 11);
  const items = st.items as AnyRec[];
  st.summary = { adjusted_skus: items.filter((x) => x.diff != null && x.diff !== 0).length, surplus_qty: items.reduce((sum, x) => sum + Math.max(0, x.diff ?? 0), 0), shortage_qty: items.reduce((sum, x) => sum + Math.max(0, -(x.diff ?? 0)), 0), uncounted_skus: items.filter((x) => x.counted_qty == null).length };
  return ok(st);
});
route(R('/api/inventory/stocktakes/(.+)'), ['GET'], ({ s }, m) => {
  const st = s.stocktakes.find((x) => x.id === decodeURIComponent(m[1]));
  return st ? ok(st) : notFound('盘点单不存在（演示数据中无此盘点单）');
});
route(R('/api/inventory/transfers'), ['GET'], ({ s }) => ok({ items: s.transfers, total: s.transfers.length, channels: ['taobao', 'pinduoduo', 'douyin', 'jd'], notice: '演示数据（Mock）：调拨记录为展示用演示数据', demo: true }));
route(R('/api/inventory/transfers'), ['POST'], ({ s, body }) => {
  const found = findSku(s, String(body.sku_id ?? ''));
  const transfer = { id: nextId('mock-tr'), sku_code: found?.k.sku_code ?? '', product_name: found?.p.name ?? '', quantity: Number(body.quantity ?? 0), from_channel: found?.p.platform ?? 'taobao', to_channel: String(body.to_channel ?? 'douyin'), note: String(body.note ?? '演示调拨'), created_at: mockAt(0, 10) };
  s.transfers.unshift(transfer);
  return ok(transfer);
});
route(R('/api/inventory/shipments'), ['GET'], ({ s }) => {
  const items = s.orders.filter((o) => o.carrier).map((o) => ({
    id: `mock-ship-${o.id}`, order_id: String(o.id), carrier: o.carrier ?? '', tracking_no: o.tracking_no ?? '',
    shipped_at: mockAt(o.shippedDaysAgo ?? o.daysAgo, o.hour + 2), status: o.status === 'completed' ? 'delivered' : 'in_transit',
    product_name: productById(o.product_id)?.name ?? '', sku_code: o.sku_code, quantity: o.quantity, source: 'mock_demo',
  }));
  return ok({ ready: true, notice: '演示数据（Mock）：发货记录由演示订单现算', items, total: items.length });
});
route(R('/api/inventory/deduct-by-order'), ['POST'], ({ s, body }) => {
  const pending = s.orders.filter((o) => o.status === 'pending_ship');
  return ok({ ready: true, dry_run: body.dry_run !== false, notice: '演示数据（Mock）：扣减预览由演示订单现算，未真实扣减', deducted: pending.map((o) => ({ sku_code: o.sku_code, quantity: o.quantity, order_id: o.id })), unmatched: [], already_deducted: [] });
});
route(R('/api/inventory/bulk-threshold'), ['POST'], ({ s, body }) => {
  const ids: string[] = Array.isArray(body.sku_ids) ? body.sku_ids.map(String) : [];
  let updated = 0;
  ids.forEach((id) => { const found = findSku(s, id); if (found) { found.k.threshold = Number(body.threshold ?? found.k.threshold); updated += 1; } });
  return ok({ updated, failed: [], notice: '演示模式：阈值已本地模拟更新', demo: true });
});
route(R('/api/inventory/import'), ['POST'], () => ok({ imported: 0, updated: 0, deduped: 0, failed: [], total_rows: 0, demo: true, notice: '演示模式：导入已本地模拟，未写入真实库存' }));
route(R('/api/inventory/exports'), ['GET'], ({ s }) => ok({ items: s.exports.filter((e) => e.kind === 'inventory').map((e) => ({ id: e.id, domain: 'inventory', filename: e.filename, rows: e.row_count, filter_desc: '演示导出', created_at: e.created_at, download_path: `/api/gap/exports/${e.id}/download` })), total: s.exports.filter((e) => e.kind === 'inventory').length }));
route(R('/api/inventory/exports'), ['POST'], ({ s }) => {
  const rec = { id: nextId('mock-exp'), kind: 'inventory', kind_label: '库存导出', filename: 'mock-inventory-demo.csv', row_count: allSkuViews(s).length, status: 'done', created_by: mockUsername(), created_at: mockAt(0, 10), downloaded_at: null, download_count: 0, filters: {} };
  s.exports.unshift(rec);
  return ok({ id: rec.id, domain: 'inventory', filename: rec.filename, rows: rec.row_count, filter_desc: '演示导出（Mock）', created_at: rec.created_at, download_path: `/api/gap/exports/${rec.id}/download` });
});
route(R('/api/inventory/(.+)/detail'), ['GET'], ({ s }, m) => {
  const found = findSku(s, decodeURIComponent(m[1]));
  if (!found) return notFound('SKU 不存在（演示数据中无此 SKU）');
  const view = skuView(found.p, found.k, s);
  return ok({
    sku: view, layer_basis: '演示数据（Mock）：数量口径由演示台账现算',
    timeline: [
      { at: mockAt(found.p.createdDaysAgo, 10), type: 'inbound', type_label: '入库', qty_before: 0, qty_after: found.k.stock + 20, qty_delta: found.k.stock + 20, note: '演示入库', ref: 'mock-pur-02' },
      { at: mockAt(1, 10), type: 'deduct', type_label: '订单扣减', qty_before: found.k.stock + 20, qty_after: found.k.stock, qty_delta: -20, note: '演示订单扣减', ref: 'mock-batch-01' },
    ],
    turnover: { ready: true, sales_qty_window: view.sales_qty_30d, daily_avg: view.daily_avg_30d, sellable_days: view.sellable_days, safety_stock: Math.ceil(view.daily_avg_30d * 7 * 1.2), target_stock: Math.ceil(view.daily_avg_30d * 14), basis: '演示口径：近30日销量' },
    restock: { status: view.low_stock ? 'reorder' : 'ok', suggested_reorder_qty: view.low_stock ? Math.max(50, view.shortage_to_threshold * 3) : 0, next_action: view.low_stock ? '建议生成补货草稿（演示）' : '库存健康，继续观察（演示）' },
    data_as_of: mockAt(0, 9), demo: true,
  });
});
route(R('/api/inventory'), ['POST'], ({ s, body }) => {
  const p = s.products[0];
  const sku = { id: nextId('sku'), sku_code: String(body.sku_code ?? `MOCK-${s.seq}`), spec: String(body.spec ?? '默认规格'), price: Number(body.price_cny ?? p.price), cost: Number(body.cost_cny ?? p.cost), stock: Number(body.quantity ?? 0), threshold: Number(body.alert_threshold ?? 10) };
  p.skus.push(sku);
  return ok(skuView(p, sku, s));
});
route(R('/api/inventory/(.+)'), ['PUT'], ({ s, body }, m) => {
  const found = findSku(s, decodeURIComponent(m[1]));
  if (!found) return notFound('SKU 不存在（演示数据中无此 SKU）');
  if (body.quantity != null) found.k.stock = Number(body.quantity);
  if (body.alert_threshold != null) found.k.threshold = Number(body.alert_threshold);
  if (body.spec) found.k.spec = String(body.spec);
  return ok(skuView(found.p, found.k, s));
});

// ---------------------------------------------------------------- 客户
route(R('/api/customers'), ['GET'], ({ s, q }) => {
  let list = customerAggregates(s);
  const keyword = (q.get('q') ?? '').trim();
  const segment = q.get('segment') ?? '';
  const risk = q.get('risk') ?? '';
  if (keyword) list = list.filter((x) => x.label.includes(keyword));
  if (segment) list = list.filter((x) => x.segments.includes(segment));
  if (risk) list = list.filter((x) => x.risk_level === risk);
  const page = paginate(list, q, 20);
  const segmentCounts: Record<string, number> = { repeat: 0, high_value: 0, risk: 0, tagged: 0, all: list.length };
  list.forEach((x) => x.segments.forEach((seg) => { segmentCounts[seg] = (segmentCounts[seg] ?? 0) + 1; }));
  return ok({
    items: page.items.map(({ _orders, _tickets, _refundOrders, ...rest }: AnyRec) => rest),
    total: page.total, page: page.page, page_size: page.page_size, total_pages: page.total_pages,
    notice: '演示数据（Mock）：客户档案由演示订单与工单聚合', orders_ready: true, orders_notice: null,
    order_count: s.orders.length, ticket_count: s.tickets.length, demo_tickets_excluded: 0,
    segment_counts: segmentCounts, segment_rules: '演示口径：复购=购买≥2；高价值=累计≥¥1000；风险=退款/高频咨询',
    segments_meta: { repeat: '复购客户', high_value: '高价值客户', risk: '风险客户', tagged: '已打标签' },
    unlinked_count: s.tickets.filter((t) => t.order_id == null).length, data_as_of: mockAt(0, 9), demo: true,
  });
});
route(R('/api/customers/unlinked-consultations'), ['GET'], ({ s, q }) => {
  const items = s.tickets.filter((t) => t.order_id == null).map((t) => ({
    ticket_id: t.id, category: t.category, status: t.status, text: t.text, order_id: null,
    created_at: mockAt(t.daysAgo, t.hour, t.minute), is_demo: true, unlinked_reason: '未关联订单（演示）',
  }));
  const page = paginate(items, q, 20);
  return ok({ ...page, notice: items.length ? '演示数据（Mock）：未关联咨询' : '演示数据（Mock）：暂无未关联咨询，工单均已关联演示订单', link_rule: '按订单号/买家昵称关联（演示口径）', data_as_of: mockAt(0, 9) });
});
route(R('/api/customers/exports'), ['GET'], ({ s }) => ok({ items: s.exports.filter((e) => e.kind === 'customers').map((e) => ({ id: e.id, domain: 'customers', filename: e.filename, rows: e.row_count, filter_desc: '演示导出', created_at: e.created_at, download_path: `/api/gap/exports/${e.id}/download` })), total: s.exports.filter((e) => e.kind === 'customers').length }));
route(R('/api/customers/exports'), ['POST'], ({ s }) => {
  const rec = { id: nextId('mock-exp'), kind: 'customers', kind_label: '客户导出', filename: 'mock-customers-demo.csv', row_count: customerAggregates(s).length, status: 'done', created_by: mockUsername(), created_at: mockAt(0, 10), downloaded_at: null, download_count: 0, filters: {} };
  s.exports.unshift(rec);
  return ok({ id: rec.id, domain: 'customers', filename: rec.filename, rows: rec.row_count, filter_desc: '演示导出（Mock）', created_at: rec.created_at, download_path: `/api/gap/exports/${rec.id}/download` });
});
route(R('/api/customers/(.+)/tags'), ['POST'], ({ s, body }, m) => {
  const key = decodeURIComponent(m[1]);
  const tags = s.customerTags.get(key) ?? [];
  const tag = String(body.tag ?? '').trim();
  if (tag && !tags.includes(tag)) tags.push(tag);
  s.customerTags.set(key, tags);
  return ok({ key, tags, demo: true });
});
route(R('/api/customers/(.+)/tags'), ['DELETE'], ({ s, q }, m) => {
  const key = decodeURIComponent(m[1]);
  const tag = q.get('tag') ?? '';
  const tags = (s.customerTags.get(key) ?? []).filter((t) => t !== tag);
  s.customerTags.set(key, tags);
  return ok({ key, tags, demo: true });
});
route(R('/api/customers/(.+)/notes'), ['POST'], ({ s, body }, m) => {
  const key = decodeURIComponent(m[1]);
  const notes = s.customerNotes.get(key) ?? [];
  const note = { id: nextId('mock-note'), text: String(body.text ?? ''), author: '演示运营', created_at: mockAt(0, 10) };
  notes.unshift(note);
  s.customerNotes.set(key, notes);
  return ok({ id: note.id, notes, demo: true });
});
route(R('/api/customers/(.+)'), ['GET'], ({ s }, m) => {
  const key = decodeURIComponent(m[1]);
  const agg = customerAggregates(s).find((x) => x.key === key);
  if (!agg) return notFound('客户不存在（演示数据中无此客户）');
  const { _orders, _tickets, _refundOrders, ...rest } = agg;
  const orders = (_orders as MockOrder[]).map((o) => ({
    id: String(o.id), platform: productById(o.product_id)?.platform ?? 'taobao', amount: orderAmount(o),
    created_at: mockAt(o.daysAgo, o.hour), status: o.status, is_refund: ['refunding', 'refunded'].includes(o.status),
    items: [{ product_name: productById(o.product_id)?.name ?? '', sku_code: o.sku_code, quantity: o.quantity }],
  }));
  const tickets = (_tickets as MockTicket[]).map((t) => ({ id: t.id, category: t.category, status: t.status, text: t.text, order_id: t.order_id != null ? String(t.order_id) : null, created_at: mockAt(t.daysAgo, t.hour, t.minute), is_demo: true }));
  const timeline = [
    ...orders.map((o) => ({ type: 'order', at: o.created_at, title: `订单 ${o.id}`, detail: `金额 ¥${o.amount}（演示）`, ref_id: o.id })),
    ...tickets.map((t) => ({ type: 'ticket', at: t.created_at, title: `工单 ${t.id}`, detail: t.text, ref_id: t.id })),
  ].sort((a, b) => String(b.at).localeCompare(String(a.at)));
  return ok({
    ...rest,
    profile: { key, label: agg.label, identified: true, sources: ['演示订单', '演示工单'], source_desc: '演示数据（Mock）：由演示订单买家与工单联系人聚合', first_activity_at: mockAt(6, 9), last_activity_at: agg.last_order_at, platforms: [...new Set((_orders as MockOrder[]).map((o) => productById(o.product_id)?.platform ?? 'taobao'))] },
    stats: { purchase_count: agg.purchase_count, purchase_amount: agg.purchase_amount, avg_order_amount: agg.avg_order_amount, last_purchase_at: agg.last_order_at, first_purchase_at: mockAt(6, 9), refund_order_count: _refundOrders, consultation_count: agg.consultation_count, ticket_count: agg.ticket_count, last_consultation_at: agg.last_consultation_at, basis: '演示数据（Mock）：由演示订单与工单现算' },
    risk_rules: '演示口径：退款/高频咨询计入风险', segment_rules: '演示口径：复购≥2、高价值≥¥1000',
    notes: s.customerNotes.get(key) ?? [], timeline, orders, tickets,
    orders_ready: true, orders_notice: null, data_as_of: mockAt(0, 9), demo: true,
  });
});

// ---------------------------------------------------------------- 评价
const SENTIMENT_LABELS: Record<string, string> = { positive: '好评', neutral: '中评', negative: '差评' };
const ATTRIBUTION_LABELS: Record<string, string> = { function: '功能体验', quality: '质量', usability: '易用性', noise: '噪音', size: '尺寸' };
function reviewView(r: MockReview, s: Store): AnyRec {
  const order = s.orders.find((o) => o.id === r.order_id);
  const p = productById(r.product_id);
  return {
    id: r.id, platform: p?.platform ?? 'taobao', platform_label: PLATFORM_LABELS[p?.platform ?? 'taobao'],
    product_name: p?.name ?? '', product_id: r.product_id, rating: r.rating, content: r.content,
    reviewed_at: mockAt(r.daysAgo, 12), buyer_nick: order ? customerByKey(order.customer_key).nick : '演示买家',
    sentiment: r.sentiment, sentiment_label: SENTIMENT_LABELS[r.sentiment] ?? r.sentiment,
    sentiment_basis: '演示口径：按评分与关键词判定', attribution: r.attribution, attribution_label: ATTRIBUTION_LABELS[r.attribution] ?? r.attribution,
    attribution_tags: [{ code: r.attribution, label: ATTRIBUTION_LABELS[r.attribution] ?? r.attribution, hits: [] }],
    status: r.status, status_label: { unhandled: '未处理', replied: '已回复', improved: '已改进' }[r.status] ?? r.status,
    created_at: mockAt(r.daysAgo, 12),
  };
}
route(R('/api/reviews'), ['GET'], ({ s, q }) => {
  let list = s.reviews.map((r) => reviewView(r, s));
  const platform = q.get('platform') ?? '';
  const sentiment = q.get('sentiment') ?? '';
  const attribution = q.get('attribution') ?? '';
  const status = q.get('status') ?? '';
  const keyword = (q.get('keyword') ?? '').trim();
  if (platform) list = list.filter((x) => x.platform === platform);
  if (sentiment) list = list.filter((x) => x.sentiment === sentiment);
  if (attribution) list = list.filter((x) => x.attribution === attribution);
  if (status) list = list.filter((x) => x.status === status);
  if (keyword) list = list.filter((x) => `${x.product_name}${x.content}`.includes(keyword));
  const dist = (key: 'sentiment' | 'attribution' | 'status', labels: Record<string, string>) => Object.entries(labels).map(([code, label]) => {
    const count = s.reviews.filter((r) => r[key] === code).length;
    return { code, label, count, share: s.reviews.length ? Math.round((count / s.reviews.length) * 1000) / 1000 : 0 };
  });
  return ok({
    items: list, total: list.length,
    sentiment_distribution: dist('sentiment', SENTIMENT_LABELS),
    attribution_distribution: dist('attribution', ATTRIBUTION_LABELS).filter((x) => x.count > 0),
    status_distribution: dist('status', { unhandled: '未处理', replied: '已回复', improved: '已改进' }),
    avg_rating: s.reviews.length ? Math.round((s.reviews.reduce((sum, r) => sum + r.rating, 0) / s.reviews.length) * 10) / 10 : null,
    notice: '演示数据（Mock）：评价由演示订单关联生成', demo: true,
  });
});
route(R('/api/reviews/import'), ['POST'], () => ok({ total_rows: 0, created: 0, deduped: 0, failed: [], fields_mapped: {}, demo: true, notice: '演示模式：导入已本地模拟' }));
route(R('/api/reviews/improvements'), ['GET'], ({ s }) => ok({ items: s.improvements, total: s.improvements.length, demo: true }));
route(R('/api/reviews/(\\d+)/improve-suggestion'), ['POST'], ({ s, body }, m) => {
  const r = s.reviews.find((x) => x.id === Number(m[1]));
  if (!r) return notFound('评价不存在（演示数据中无此评价）');
  const needs = r.sentiment !== 'positive';
  const actions = needs ? [{ target: productById(r.product_id)?.name ?? '', action: `针对「${ATTRIBUTION_LABELS[r.attribution] ?? r.attribution}」补充详情页说明并优化（演示建议）`, basis: `评价归因：${ATTRIBUTION_LABELS[r.attribution] ?? r.attribution}` }] : [];
  let todo = null;
  if (needs && body.create_todo) {
    const imp = { id: s.improvements.length + 1, review_id: r.id, attribution: r.attribution, todo_title: `改进：${ATTRIBUTION_LABELS[r.attribution] ?? r.attribution}问题`, todo_detail: actions[0].action, status: 'pending', created_at: mockAt(0, 10) };
    s.improvements.unshift(imp);
    r.status = 'improved';
    todo = { improvement_id: imp.id, title: imp.todo_title, detail: imp.todo_detail, priority: '中', written_to: '演示待办（本地模拟）', notice: '演示模式：已本地模拟写入待办' };
  }
  return ok({ review_id: r.id, needs_improvement: needs, actions, attribution_label: ATTRIBUTION_LABELS[r.attribution] ?? r.attribution, product_name: productById(r.product_id)?.name ?? '', notice: '演示数据（Mock）：修补建议由演示评价现算', todo });
});
route(R('/api/reviews/(\\d+)'), ['PUT'], ({ s, body }, m) => {
  const r = s.reviews.find((x) => x.id === Number(m[1]));
  if (!r) return notFound('评价不存在（演示数据中无此评价）');
  if (body.status) r.status = String(body.status);
  return ok(reviewView(r, s));
});

// ---------------------------------------------------------------- 售后
function aftersaleCases(s: Store): AnyRec[] {
  const cases: AnyRec[] = [];
  for (const o of s.orders.filter((x) => ['refunding', 'refunded'].includes(x.status))) {
    const tickets = s.tickets.filter((t) => t.order_id === o.id);
    const stage = o.status === 'refunded' ? 'refund' : 'return';
    cases.push({
      id: `mock-as-${o.id}`, kind: 'order', order_id: o.id, order_no: o.order_no,
      platform: productById(o.product_id)?.platform ?? 'taobao', platform_label: PLATFORM_LABELS[productById(o.product_id)?.platform ?? 'taobao'],
      buyer_label: customerByKey(o.customer_key).nick, product_name: productById(o.product_id)?.name ?? '', sku: o.sku_code,
      amount: orderAmount(o), refund_amount: orderAmount(o), order_status: o.status, order_status_label: ORDER_STATUS_LABELS[o.status],
      payment_status_label: '已付款', fulfillment_status_label: '已发货',
      stage, stage_label: stage === 'refund' ? '退款中' : '退货中',
      ticket_ids: tickets.map((t) => t.id), ticket_count: tickets.length, open_ticket_count: tickets.filter((t) => t.status === 'pending_approval').length,
      latest_at: mockAt(o.daysAgo, o.hour), ordered_at: mockAt(o.daysAgo, o.hour), is_demo: true,
      reason_code: o.reason_code, reason_label: reasonLabel(o.reason_code), reason_source: 'order', has_evidence: tickets.length > 0,
      evidence: tickets.map((t) => ({ ticket_id: t.id, text: t.text })), evidence_note: '演示数据（Mock）：售后案例由演示订单与工单现算',
    });
  }
  return cases;
}
route(R('/api/aftersale'), ['GET'], ({ s, q }) => {
  let items = aftersaleCases(s);
  const stage = q.get('stage') ?? '';
  const keyword = (q.get('keyword') ?? '').trim();
  if (stage && stage !== 'all') items = items.filter((x) => x.stage === stage);
  if (keyword) items = items.filter((x) => `${x.order_no}${x.product_name}${x.buyer_label}`.includes(keyword));
  const all = aftersaleCases(s);
  return ok({
    items, total: items.length,
    views: { all: all.length, refund: all.filter((x) => x.stage === 'refund').length, return: all.filter((x) => x.stage === 'return').length, negotiating: all.filter((x) => x.stage === 'negotiating').length },
    stage_labels: { refund: '退款中', return: '退货中', negotiating: '协商中' }, demo: true,
  });
});
route(R('/api/aftersale/(.+)/decide'), ['POST'], ({ s, body }, m) => {
  const caseId = decodeURIComponent(m[1]);
  const orderId = Number(caseId.replace('mock-as-', ''));
  const o = s.orders.find((x) => x.id === orderId);
  if (!o) return notFound('售后案例不存在（演示数据中无此案例）');
  const decision = String(body.decision ?? 'agree');
  if (decision === 'agree') o.status = 'refunded';
  const updated = aftersaleCases(s).find((x) => x.id === caseId) ?? null;
  return ok({ ok: true, decision, case: updated, message: '演示模式：售后处理已本地模拟，未保存到服务器', order_status: o.status, demo: true });
});
route(R('/api/aftersale/(.+)'), ['GET'], ({ s }, m) => {
  const caseId = decodeURIComponent(m[1]);
  const found = aftersaleCases(s).find((x) => x.id === caseId);
  if (!found) return notFound('售后案例不存在（演示数据中无此案例）');
  const o = s.orders.find((x) => x.id === found.order_id);
  return ok({
    ...found,
    order: o ? orderDetail(o, s) : null,
    timeline: [
      { at: mockAt(o?.daysAgo ?? 1, o?.hour ?? 9), kind: 'order', actor: '买家', text: `下单 ${found.product_name}（演示）` },
      { at: mockAt(0, 9), kind: 'aftersale', actor: '买家', text: `申请售后：${found.reason_label}（演示）` },
    ],
    available_actions: ['agree', 'reject', 'transfer'],
  });
});

// ---------------------------------------------------------------- 客服
route(R('/api/support/tickets'), ['GET'], ({ s }) => ok({ items: s.tickets.map(ticketView), sla: slaOf(s.tickets), demo: true }));
route(R('/api/support/triage'), ['POST'], ({ s, body }) => {
  const text = String(body.text ?? '');
  const rules: [RegExp, string, string, string][] = [
    [/退货|退款|退钱/, 'return', 'POL-RETURN-01', '您好，符合退货条件（政策《七天无理由退货》）。请在订单页提交退货申请，寄回后我们将及时处理退款。（演示回复草稿）'],
    [/地址|改地址/, 'address_change', 'POL-ADDR-01', '您好，订单未发货时可以修改收货地址，请把新地址发我，我马上为您修改。（演示回复草稿）'],
    [/发票/, 'invoice', 'POL-INVOICE-01', '您好，支持开具电子普通发票，请提供抬头与税号，3 个工作日内开具。（演示回复草稿）'],
    [/卡|坏|异响|故障|不出粮|声音/, 'quality', 'POL-QUALITY-01', '您好，很抱歉给您添麻烦了。我们先帮您排查，确属质量问题可免费换新或退货退款，运费由我们承担。（演示回复草稿）'],
    [/发货|物流|到哪|快递/, 'order_status', 'POL-SHIP-01', '您好，已为您查询物流进度：包裹正在运输中，可在订单页实时查看轨迹。（演示回复草稿）'],
  ];
  const hit = rules.find(([re]) => re.test(text)) ?? [null, 'pre_sale', 'POL-PRODUCT-01', '您好，感谢咨询。您问的问题我先确认一下，马上回复您详细说明。（演示回复草稿）'] as unknown as [RegExp, string, string, string];
  const t: MockTicket = { id: nextId('MOCK-TKT'), customer_key: 'cust-01', order_id: null, text, category: hit[1], priority: 'normal', status: 'pending_approval', policy_ids: [hit[2]], draft: hit[3], daysAgo: 0, hour: 10, minute: 40, first_response_minutes: 1, approved_by: null, final_reply: null, predicted_category: hit[1] };
  s.tickets.unshift(t);
  return ok({ ticket_id: t.id, category: t.category, priority: t.priority, matched_rules: [t.category], policy_ids: t.policy_ids, draft: t.draft, status: t.status, handoff_path: ['triage', `${t.category}_specialist`], guardrail_tripped: false, executor: 'mock', demo: true });
});
route(R('/api/support/tickets/(.+)/(approve|reject)'), ['POST'], ({ s, body }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  if (m[2] === 'approve') { t.status = 'pending_send'; t.approved_by = String(body.approver ?? '演示运营'); t.final_reply = t.draft; }
  else { t.status = 'rejected'; }
  return demoOk({ ticket: ticketView(t) });
});
route(R('/api/support/tickets/(.+)/confirm-sent'), ['POST'], ({ s }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  t.status = 'sent';
  return demoOk({ ticket: ticketView(t) });
});
route(R('/api/support/tickets/(.+)/resolve'), ['POST'], ({ s }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  t.status = 'resolved';
  return demoOk({ ticket: ticketView(t) });
});

function mockCategoryStats(s: Store): AnyRec {
  const perCategory: Record<string, AnyRec> = {};
  const confusion = new Map<string, number>();
  let corrections = 0;
  for (const t of s.tickets) {
    const predicted = t.predicted_category ?? t.category;
    const entry = perCategory[predicted] ?? { predicted_reviewed: 0, corrected_away: 0, corrected_to: 0, precision: 1 };
    entry.predicted_reviewed += 1;
    if (predicted !== t.category) {
      corrections += 1;
      entry.corrected_away += 1;
      const to = perCategory[t.category] ?? { predicted_reviewed: 0, corrected_away: 0, corrected_to: 0, precision: 1 };
      to.corrected_to += 1;
      perCategory[t.category] = to;
      const key = `${predicted}->${t.category}`;
      confusion.set(key, (confusion.get(key) ?? 0) + 1);
    }
    perCategory[predicted] = entry;
  }
  for (const entry of Object.values(perCategory)) {
    entry.precision = entry.predicted_reviewed ? Math.round(((entry.predicted_reviewed - entry.corrected_away) / entry.predicted_reviewed) * 1000) / 1000 : 1;
  }
  const total = s.tickets.length;
  return {
    total_reviewed: total, correction_count: corrections, correct_count: total - corrections,
    accuracy: total ? Math.round(((total - corrections) / total) * 1000) / 1000 : 1,
    confusion_pairs: [...confusion.entries()].map(([key, count]) => { const [original, corrected] = key.split('->'); return { original, corrected, count }; }),
    per_category: perCategory,
  };
}
route(R('/api/support/deep/overview'), ['GET'], ({ s }) => {
  const pending = s.tickets.filter((t) => t.status === 'pending_approval');
  const overdue = pending.filter((t) => (t.escalation_level ?? 0) >= 1).map((t) => ({
    ticket_id: t.id, status: t.status, category: t.category, age_minutes: Math.max(0, Math.round((Date.parse(mockAt(0, 10)) - Date.parse(mockAt(t.daysAgo, t.hour, t.minute))) / 60000)), level: t.escalation_level ?? 1, already_escalated: false, is_demo: true,
  }));
  const perCategory: Record<string, AnyRec> = {};
  for (const t of s.tickets) {
    perCategory[t.category] = perCategory[t.category] ?? { predicted_reviewed: 0, corrected_away: 0, corrected_to: 0, precision: 0.9 };
    perCategory[t.category].predicted_reviewed += 1;
  }
  return ok({
    pending_count: pending.length, pending_approval_count: pending.length,
    sent_count: s.tickets.filter((t) => t.status === 'sent' || t.status === 'resolved').length,
    demo_pending_count: pending.length, demo_total: s.tickets.length, real_total: 0,
    overdue, overdue_count: overdue.length, escalated_ticket_ids: overdue.map((x) => x.ticket_id),
    category_stats: mockCategoryStats(s),
    policies: s.policies.map((p) => ({ id: p.id, category: p.category, title: p.title, version: p.version, updated_by: '演示管理员', updated_at: mockAt(2, 9) })),
    similarity_threshold: 0.6, demo: true, note: '演示数据（Mock）：客服概览由演示工单现算',
  });
});
route(R('/api/support/deep/category-stats'), ['GET'], ({ s }) => {
  const perCategory: Record<string, AnyRec> = {};
  for (const t of s.tickets) {
    perCategory[t.category] = perCategory[t.category] ?? { predicted_reviewed: 0, corrected_away: 0, corrected_to: 0, precision: 0.9 };
    perCategory[t.category].predicted_reviewed += 1;
  }
  return ok({ ...mockCategoryStats(s), demo: true });
});
route(R('/api/support/deep/batch-decide'), ['POST'], ({ s, body }) => {
  const ids: string[] = Array.isArray(body.ticket_ids) ? body.ticket_ids.map(String) : [];
  const decision = String(body.decision ?? 'approve');
  const results = ids.map((id) => {
    const t = s.tickets.find((x) => x.id === id);
    if (!t) return { ticket_id: id, ok: false, status: null, error: '工单不存在（演示）' };
    t.status = decision === 'approve' ? 'pending_send' : 'rejected';
    if (decision === 'approve') { t.approved_by = '演示运营'; t.final_reply = typeof body.final_text === 'string' && body.final_text ? body.final_text : t.draft; }
    return { ticket_id: id, ok: true, status: t.status, error: null };
  });
  return ok({ decision, total: results.length, success_count: results.filter((r) => r.ok).length, failure_count: results.filter((r) => !r.ok).length, results, demo: true });
});
route(R('/api/support/deep/escalations/scan'), ['POST'], ({ s }) => {
  const overdue = s.tickets.filter((t) => t.status === 'pending_approval' && (t.escalation_level ?? 0) >= 1);
  return ok({ created: 0, scanned_overdue: overdue.length, skipped_existing: overdue.length, notify: { any_sent: false, summary_status: 'needs_config' }, demo: true, note: '演示模式：升级扫描已本地模拟，通知渠道未配置不发送' });
});
route(R('/api/support/deep/tickets/(.+)/buyer-profile'), ['GET'], ({ s }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  const agg = customerAggregates(s).find((x) => x.key === t.customer_key);
  const order = t.order_id != null ? s.orders.find((o) => o.id === t.order_id) : undefined;
  return ok({
    identified: true, buyer_label: customerByKey(t.customer_key).nick, missing_reason: null,
    level_label: (agg?.purchase_amount ?? 0) >= 1000 ? '高价值客户' : '普通客户', level_basis: '演示口径：累计购买金额',
    order_count: agg?.purchase_count ?? 0, total_amount: agg?.purchase_amount ?? 0,
    recent_orders: ((agg?._orders as MockOrder[] | undefined) ?? []).slice(0, 3).map((o) => ({ id: o.id, order_no: o.order_no, platform_label: PLATFORM_LABELS[productById(o.product_id)?.platform ?? 'taobao'], product_name: productById(o.product_id)?.name ?? '', amount: orderAmount(o), status_label: ORDER_STATUS_LABELS[o.status], ordered_at: mockAt(o.daysAgo, o.hour) })),
    recent_consultations: ((agg?._tickets as MockTicket[] | undefined) ?? []).slice(0, 3).map((x) => ({ ticket_id: x.id, category_label: x.category, status_label: x.status, text: x.text, created_at: mockAt(x.daysAgo, x.hour, x.minute) })),
    risk_flags: agg?.risk_flags.map((f: AnyRec) => ({ kind: f.code, label: f.label, detail: f.basis })) ?? [],
    linked_order: order ? { id: order.id, order_no: order.order_no, platform_label: PLATFORM_LABELS[productById(order.product_id)?.platform ?? 'taobao'], product_name: productById(order.product_id)?.name ?? '', amount: orderAmount(order), status_label: ORDER_STATUS_LABELS[order.status] } : null,
    demo_tickets_excluded: 0, demo: true,
  });
});
route(R('/api/support/deep/tickets/(.+)/timeline'), ['GET'], ({ s }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  const events: AnyRec[] = [
    { at: mockAt(t.daysAgo, t.hour, t.minute), kind: 'buyer_message', actor: '买家', text: t.text, ticket_id: t.id },
    { at: mockAt(t.daysAgo, t.hour, t.minute + 2), kind: 'draft', actor: 'Support Agent', text: `已生成回复草稿（政策 ${t.policy_ids.join('、')}）`, status_label: '待批准', ticket_id: t.id },
  ];
  if (t.approved_by) events.push({ at: mockAt(t.daysAgo, t.hour, t.minute + 6), kind: 'approved', actor: t.approved_by, text: '草稿已批准', status_label: '已批准', ticket_id: t.id });
  if (t.status === 'sent' || t.status === 'resolved') events.push({ at: mockAt(t.daysAgo, t.hour, t.minute + 9), kind: 'sent', actor: '演示运营', text: t.final_reply ?? t.draft, status_label: '已发送', ticket_id: t.id });
  return ok({ ticket_id: t.id, events, buyer_reply_count: 1, demo: true });
});
route(R('/api/support/deep/tickets/(.+)/similar'), ['GET'], ({ s }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  const recs = s.tickets.filter((x) => x.id !== t.id && x.category === t.category).map((x, i) => ({
    ticket_id: x.id, similarity: Math.round((0.82 - i * 0.07) * 100) / 100, category: x.category, status: x.status,
    source_text: x.text, reply_text: x.final_reply ?? x.draft, policy_ids: x.policy_ids, policy_version: 2,
    created_at: mockAt(x.daysAgo, x.hour, x.minute), is_demo: true,
  }));
  return ok({ ticket_id: t.id, recommendations: recs, threshold: 0.6, best_similarity: recs[0]?.similarity ?? 0, candidate_count: recs.length, demo: true });
});
route(R('/api/support/deep/tickets/(.+)/reuse'), ['POST'], ({ s, body }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  const source = s.tickets.find((x) => x.id === String(body.source_ticket_id ?? ''));
  if (!t || !source) return notFound('工单不存在（演示数据中无此工单）');
  t.draft = source.final_reply ?? source.draft;
  return ok({ ...ticketView(t), reuse_of: { ticket_id: source.id, similarity: 0.82 }, demo: true });
});
route(R('/api/support/deep/tickets/(.+)/recategorize'), ['POST'], ({ s, body }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  const isCorrection = t.category !== String(body.category ?? t.category);
  t.category = String(body.category ?? t.category);
  return ok({ ticket: ticketView(t), correction: { is_correction: isCorrection }, demo: true });
});
route(R('/api/support/deep/tickets/(.+)'), ['GET'], ({ s }, m) => {
  const t = s.tickets.find((x) => x.id === decodeURIComponent(m[1]));
  if (!t) return notFound('工单不存在（演示数据中无此工单）');
  const policyRefs = t.policy_ids.map((id) => { const p = s.policies.find((x) => x.id === id); return { id, title: p?.title ?? null, version: p?.version ?? null }; });
  return ok({
    ...ticketView(t),
    policy_names: policyRefs.map((r) => r.title).filter(Boolean), policy_refs: policyRefs,
    predicted_category: t.predicted_category ?? t.category, reuse_of: null,
    escalation_level: t.escalation_level ?? 0, final_reply: t.final_reply,
    status_history: [
      { status: 'pending_approval', at: mockAt(t.daysAgo, t.hour, t.minute), by: 'Support Agent', note: '草稿生成（演示）' },
      ...(t.approved_by ? [{ status: 'approved', at: mockAt(t.daysAgo, t.hour, t.minute + 5), by: t.approved_by, note: '批准发送（演示）' }] : []),
    ],
    demo: true,
  });
});
route(R('/api/support/policies'), ['GET'], ({ s, q }) => {
  const category = q.get('category') ?? '';
  const items = s.policies.filter((p) => !category || p.category === category).map((p) => ({ ...p, created_by: '演示管理员', updated_by: '演示管理员', created_at: mockAt(20, 9), updated_at: mockAt(2, 9) }));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/support/policies'), ['POST'], ({ s, body }) => {
  const policy = { id: nextId('POL-MOCK'), category: String(body.category ?? 'pre_sale'), title: String(body.title ?? '演示政策'), text: String(body.text ?? ''), version: 1, status: 'active' };
  s.policies.unshift(policy);
  return ok({ ...policy, created_by: mockUsername(), updated_by: mockUsername(), created_at: mockAt(0, 10), updated_at: mockAt(0, 10), demo: true });
});
route(R('/api/support/policies/(.+)/versions'), ['GET'], ({ s }, m) => {
  const p = s.policies.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('政策不存在（演示数据中无此政策）');
  return ok({ items: [{ version: p.version, text: p.text, updated_by: '演示管理员', updated_at: mockAt(2, 9) }, { version: Math.max(1, p.version - 1), text: `${p.text}（上一版演示）`, updated_by: '演示管理员', updated_at: mockAt(15, 9) }], total: 2, demo: true });
});
route(R('/api/support/policies/(.+)'), ['GET'], ({ s }, m) => {
  const p = s.policies.find((x) => x.id === decodeURIComponent(m[1]));
  return p ? ok({ ...p, created_by: '演示管理员', updated_by: '演示管理员', created_at: mockAt(20, 9), updated_at: mockAt(2, 9) }) : notFound('政策不存在（演示数据中无此政策）');
});
route(R('/api/support/policies/(.+)'), ['PUT'], ({ s, body }, m) => {
  const p = s.policies.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('政策不存在（演示数据中无此政策）');
  if (body.title) p.title = String(body.title);
  if (body.text) p.text = String(body.text);
  p.version += 1;
  return ok({ ...p, updated_by: mockUsername(), updated_at: mockAt(0, 10), demo: true });
});
route(R('/api/support/policies/(.+)'), ['DELETE'], ({ s }, m) => {
  s.policies = s.policies.filter((x) => x.id !== decodeURIComponent(m[1]));
  return demoOk({ deleted: true });
});

// ---------------------------------------------------------------- 营销
const CAMPAIGN_TYPES: Record<string, string> = { major_sale: '大促', regular: '日常促销', clearance: '清仓', new_launch: '新品首发' };
const CAMPAIGN_STATUSES: Record<string, string> = { preparing: '筹备中', ongoing: '进行中', ended: '已结束', cancelled: '已取消' };
function campaignEffect(s: Store, c: AnyRec): AnyRec {
  const window = s.orders.filter((o) => o.daysAgo <= c.startDaysAgo && o.daysAgo >= Math.max(0, c.endDaysAgo) && !['pending_pay', 'cancelled'].includes(o.status));
  const sales = sumAmount(window);
  const gross = Math.round(window.reduce((sum, o) => sum + grossProfitOf(o), 0) * 100) / 100;
  return {
    has_order_data: window.length > 0, order_count: window.length, sales_cny: sales,
    discount_cost_cny: Math.round(window.reduce((sum, o) => sum + o.discount, 0) * 100) / 100,
    gross_profit_cny: gross, gross_partial: false, note: '演示数据（Mock）：效果由活动窗口内演示订单现算',
  };
}
function campaignView(s: Store, c: AnyRec): AnyRec {
  return {
    id: c.id, name: c.name, platform: c.platform, start_date: mockDateStr(c.startDaysAgo), end_date: mockDateStr(c.endDaysAgo),
    campaign_type: c.campaign_type, campaign_type_label: CAMPAIGN_TYPES[c.campaign_type] ?? c.campaign_type,
    target_gmv_cny: c.target_gmv_cny, target_orders: c.target_orders, status: c.status,
    status_label: CAMPAIGN_STATUSES[c.status] ?? c.status, note: c.note,
    created_at: mockAt(Math.max(0, c.startDaysAgo), 9), updated_at: mockAt(1, 9),
    effect: campaignEffect(s, c), plans: [],
  };
}
route(R('/api/marketing/campaigns'), ['GET'], ({ s, q }) => {
  let list = s.campaigns.map((c) => campaignView(s, c));
  const status = q.get('status') ?? '';
  const platform = q.get('platform') ?? '';
  const keyword = (q.get('q') ?? '').trim();
  if (status) list = list.filter((x) => x.status === status);
  if (platform) list = list.filter((x) => x.platform === platform);
  if (keyword) list = list.filter((x) => x.name.includes(keyword));
  const page = paginate(list, q, 20);
  const statusCounts: Record<string, number> = { preparing: 0, ongoing: 0, ended: 0, cancelled: 0, all: s.campaigns.length };
  s.campaigns.forEach((c) => { statusCounts[c.status] = (statusCounts[c.status] ?? 0) + 1; });
  return ok({ ...page, status_counts: statusCounts, campaign_types: CAMPAIGN_TYPES, campaign_statuses: CAMPAIGN_STATUSES, effect_basis: '演示数据（Mock）：效果为活动窗口内演示订单聚合', demo: true });
});
route(R('/api/marketing/campaigns'), ['POST'], ({ s, body }) => {
  const c = { id: nextId('mock-camp'), name: String(body.name ?? '演示活动'), platform: String(body.platform ?? 'taobao'), startDaysAgo: 0, endDaysAgo: -7, campaign_type: String(body.campaign_type ?? 'regular'), target_gmv_cny: body.target_gmv_cny ?? null, target_orders: body.target_orders ?? null, status: 'preparing', note: String(body.note ?? '演示活动') };
  s.campaigns.unshift(c);
  return ok(campaignView(s, c));
});
route(R('/api/marketing/campaigns/(.+)/effect-review'), ['GET'], ({ s }, m) => {
  const c = s.campaigns.find((x) => x.id === decodeURIComponent(m[1]));
  if (!c) return notFound('活动不存在（演示数据中无此活动）');
  const effect = campaignEffect(s, c);
  const units = s.orders.filter((o) => o.daysAgo <= c.startDaysAgo && o.daysAgo >= Math.max(0, c.endDaysAgo)).reduce((sum, o) => sum + o.quantity, 0);
  return ok({
    campaign_id: c.id, campaign_name: c.name, platform: c.platform, start_date: mockDateStr(c.startDaysAgo), end_date: mockDateStr(c.endDaysAgo), status: c.status,
    target_gmv_cny: c.target_gmv_cny, target_orders: c.target_orders, has_order_data: effect.has_order_data,
    window: `${mockDateStr(c.startDaysAgo)} ~ ${mockDateStr(c.endDaysAgo)}`, data_as_of: mockAt(0, 9),
    aggregates: { order_count: effect.order_count, sales_cny: effect.sales_cny, units, avg_order_value_cny: effect.order_count ? Math.round((effect.sales_cny / effect.order_count) * 100) / 100 : null, basis: '演示数据（Mock）：窗口内演示订单聚合' },
    discount: { estimable: true, discount_cost_cny: effect.discount_cost_cny, triggered_orders: effect.order_count, scheme_labels: ['满减（演示）'], basis: '演示口径：订单优惠金额合计' },
    gross: { available: true, partial: false, gross_profit_cny: effect.gross_profit_cny, gross_margin_rate: effect.sales_cny ? Math.round((effect.gross_profit_cny / effect.sales_cny) * 1000) / 1000 : null, product_cost_cny: Math.round((effect.sales_cny - effect.gross_profit_cny) * 100) / 100, cost_coverage_rate: 1, missing_products: [], margin_impact_cny: null, basis: '演示口径：商家成本配置', next_action: '继续监控退货率（演示）' },
    attainment: { gmv_rate: c.target_gmv_cny ? Math.round((effect.sales_cny / c.target_gmv_cny) * 1000) / 1000 : null, orders_rate: c.target_orders ? Math.round((effect.order_count / c.target_orders) * 1000) / 1000 : null },
    note: '演示数据（Mock）：活动效果复盘由演示订单现算', next_action: '大促后复盘退货主因（演示）',
  });
});
route(R('/api/marketing/campaigns/(.+)'), ['GET'], ({ s }, m) => {
  const c = s.campaigns.find((x) => x.id === decodeURIComponent(m[1]));
  return c ? ok(campaignView(s, c)) : notFound('活动不存在（演示数据中无此活动）');
});
route(R('/api/marketing/campaigns/(.+)'), ['PUT'], ({ s, body }, m) => {
  const c = s.campaigns.find((x) => x.id === decodeURIComponent(m[1]));
  if (!c) return notFound('活动不存在（演示数据中无此活动）');
  Object.assign(c, { name: body.name ?? c.name, status: body.status ?? c.status, note: body.note ?? c.note, target_gmv_cny: body.target_gmv_cny ?? c.target_gmv_cny, target_orders: body.target_orders ?? c.target_orders });
  return ok(campaignView(s, c));
});
route(R('/api/marketing/campaigns/(.+)'), ['DELETE'], ({ s }, m) => {
  s.campaigns = s.campaigns.filter((x) => x.id !== decodeURIComponent(m[1]));
  return demoOk({ deleted: true });
});
route(R('/api/marketing/reference-calendar'), ['GET'], () => ok({
  items: [
    { key: 'new-year', name: '年货节', window: '1 月上旬', platforms: ['淘宝', '京东'], tip: '演示节点：宠物食品囤货需求上升', is_reference: true },
    { key: '618', name: '618 大促', window: '5 月下旬-6 月中旬', platforms: ['全平台'], tip: '演示节点：提前 3 周备货', is_reference: true },
    { key: 'double11', name: '双十一', window: '10 月下旬-11 月中旬', platforms: ['全平台'], tip: '演示节点：智能硬件主推期', is_reference: true },
    { key: 'double12', name: '双十二', window: '12 月上旬', platforms: ['淘宝', '拼多多'], tip: '演示节点：清仓与复购提醒', is_reference: true },
  ],
  total: 4, note: '演示数据（Mock）：营销节点为展示用参考日历', demo: true,
}));
route(R('/api/marketing/promo/calc'), ['POST'], ({ body }) => {
  const price = Number(body.price_cny ?? 299);
  const qty = Number(body.quantity ?? 1);
  const cost = Number(body.cost_cny ?? 148);
  const scheme = (key: string, label: string, received: number) => {
    const p = profitCalc({ price_cny: received / Math.max(1, qty), cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 });
    return { key, label, triggered: true, received_cny: Math.round(received * 100) / 100, unit_profit: p.unit_profit, margin_rate: p.margin_rate, warnings: p.margin_rate < 0.2 ? ['毛利率偏低（演示提示）'] : [], notes: [] };
  };
  const total = price * qty;
  return ok({
    status: 'ok', price_cny: price, quantity: qty, order_total_cny: total, cost_note: '演示口径：成本为演示默认·待确认',
    assumptions_missing: [], missing_items: [],
    baseline: scheme('baseline', '无优惠', total),
    schemes: [scheme('full_reduction', '满 299 减 30', total >= 299 ? total - 30 : total), scheme('discount', '9 折', total * 0.9), scheme('bundle', '组合装立减', total - 20)],
    combined: scheme('combined', '叠加最优', Math.min(total - 30, total * 0.9) - 10),
    warnings: [], note: '演示数据（Mock）：促销测算由演示参数现算',
    agent_advice: { basis_label: '演示建议', summary: '满减方案毛利更稳，9 折转化更高（演示）', recommended: 'full_reduction', risks: ['退货率上升会侵蚀毛利（演示）'], actions: ['大促前确认成本口径'] },
  });
});
route(R('/api/marketing/pricing/suggest'), ['POST'], ({ body }) => {
  const cost = Number(body.cost_cny ?? 148);
  const suggested = Math.round(cost * 2.02);
  return ok({ suggested_price: suggested, range: { low: Math.round(cost * 1.7), high: Math.round(cost * 2.4) }, basis: '演示数据（Mock）：按演示成本与类目毛利目标测算', margin_rate: profitCalc({ price_cny: suggested, cost_cny: cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate, demo: true });
});
route(R('/api/marketing/promo/plans'), ['GET'], ({ q }) => {
  const campaignId = q.get('campaign_id') ?? '';
  const feeder = PRODUCTS.find((p) => p.id === 'mp-1001') ?? PRODUCTS[0];
  const calcM = (price: number) => profitCalc({ price_cny: price, cost_cny: feeder.cost, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate;
  const items = [{ id: 'mock-plan-01', name: '大促满减方案（演示）', campaign_id: 'mock-camp-01', campaign_name: '年终大促·宠物专场', status: 'active', cost_note: '演示口径', created_at: mockAt(3, 10), summary: { baseline_margin_rate: calcM(feeder.price), schemes: [{ label: '满 299 减 30', margin_rate: calcM(feeder.price - 30) }], combined_margin_rate: calcM(feeder.price - 40) } }].filter((x) => !campaignId || x.campaign_id === campaignId);
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/marketing/promo/plans'), ['POST'], ({ body }) => ok({ id: nextId('mock-plan'), name: String(body.name ?? '演示方案'), campaign_id: body.campaign_id ?? null, campaign_name: null, status: 'draft', cost_note: '演示口径', created_at: mockAt(0, 10), summary: { baseline_margin_rate: profitCalc({ price_cny: 299, cost_cny: 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate, schemes: [], combined_margin_rate: null }, demo: true }));
route(R('/api/marketing/promo/plans/(.+)'), ['DELETE'], () => demoOk({ deleted: true }));
route(R('/api/marketing/ads/import'), ['POST'], () => ok({ imported: 0, skipped: 0, errors: [], demo: true, notice: '演示模式：广告导入已本地模拟' }));
route(R('/api/marketing/ads/diagnosis'), ['GET'], () => ok({
  status: 'ok', has_data: true, note: '演示数据（Mock）：广告诊断为展示用演示结果',
  overall: { impressions: 48200, clicks: 3210, ctr: 0.0666, orders: 96, conversion_rate: 0.0299, spend_cny: 1850, roi: 2.4 },
  benchmark: { category: '宠物用品', reference: { ctr: { low: 0.03, high: 0.08 }, conversion_rate: { low: 0.015, high: 0.04 } }, note: '演示基准（展示用）' },
  plans: [{ plan_name: '喂食器搜索计划（演示）', platform: 'taobao', category: '宠物用品', funnel: { impressions: 48200, clicks: 3210, orders: 96 }, benchmark_compare: { ctr: '高于基准中位（演示）' }, actions: [{ level: '中', plan: '喂食器搜索计划（演示）', issue: '晚间转化偏低', suggestion: '晚间加投短视频素材（演示建议）' }] }],
  actions: [{ level: '中', plan: '喂食器搜索计划（演示）', issue: '晚间转化偏低', suggestion: '晚间加投短视频素材（演示建议）' }],
  action_counts: { 高: 0, 中: 1, 低: 0 }, demo: true,
}));

// ---------------------------------------------------------------- 复盘/假设/告警
route(R('/api/review/cases'), ['GET'], ({ s }) => ok({
  items: s.hypotheses.map((h) => ({
    id: `mock-case-${h.id}`, product: h.product, conclusion: h.conclusion, verdict: 'go',
    outcome_status: h.status, actual_margin_rate: h.actual_margin_rate, actual_units: h.actual_units,
    created_at: mockAt(h.daysAgo, 10), is_demo: true,
  })),
  total: s.hypotheses.length, demo: true,
}));
route(R('/api/review/deep/category-review'), ['GET'], ({ s }) => {
  const cats = categoryAggregates(s.orders).map((c) => {
    const related = s.hypotheses.filter((h) => c.category === '宠物用品' || h.product.includes('猫粮'));
    const hits = related.filter((h) => h.status === 'verified_true').length;
    const judged = related.filter((h) => h.status !== 'pending').length;
    const hitRate = judged > 0 ? Math.round((hits / judged) * 1000) / 1000 : null;
    const strength = (c.gross_margin_rate ?? 0) >= 0.25 && (hitRate == null || hitRate >= 0.5) ? '强类目' : (c.gross_margin_rate ?? 0) < 0.1 ? '弱类目' : '中类目';
    return { category: c.category, gross_profit: c.gross_profit, gross_margin_rate: c.gross_margin_rate, refund_rate: c.refund_rate, hit_rate: hitRate, hit_sample_size: judged, strength, amount: c.amount };
  });
  return ok({ categories: cats, unmapped_cases: 0, sampled_go_cases: s.hypotheses.length, strength_rule: '演示口径：强类目=毛利率≥25% 且命中率≥50%', note: '演示数据（Mock）：类目复盘由演示订单与结论回填现算', demo: true });
});
route(R('/api/review/deep/attribution'), ['GET', 'POST'], ({ s, q, body }) => {
  const productName = String(q.get('product') ?? body.product ?? '宠物智能喂食器 Pro');
  const product = s.products.find((p) => p.name.includes(productName.slice(0, 4))) ?? s.products[0];
  const orders = s.orders.filter((o) => o.product_id === product.id && !['pending_pay', 'cancelled'].includes(o.status));
  const actual = Math.round(orders.reduce((sum, o) => sum + grossProfitOf(o), 0) * 100) / 100;
  const predicted = Math.round(actual * 1.12 * 100) / 100;
  const variance = Math.round((actual - predicted) * 100) / 100;
  return ok({
    computable: orders.length > 0, product: product.name, predicted_profit: predicted, actual_profit: actual, variance,
    dominant_label: '退货率高于预测',
    factors: { return_rate: Math.round(variance * 0.55 * 100) / 100, price: Math.round(variance * 0.2 * 100) / 100, ad_cost: Math.round(variance * 0.15 * 100) / 100, cost: Math.round(variance * 0.1 * 100) / 100 },
    factor_labels: { return_rate: '退货率偏差', price: '售价偏差', ad_cost: '广告费偏差', cost: '成本偏差' },
    missing: [], note: '演示数据（Mock）：利润归因由演示订单现算', demo: true,
  });
});
function weeklyMarkdown(s: Store): string {
  const window = s.orders.filter((o) => o.daysAgo < 7 && !['pending_pay', 'cancelled'].includes(o.status));
  const sales = sumAmount(window);
  const gross = Math.round(window.reduce((sum, o) => sum + grossProfitOf(o), 0) * 100) / 100;
  const refunds = window.filter((o) => ['refunding', 'refunded'].includes(o.status)).length;
  const cats = categoryAggregates(s.orders);
  const hits = s.hypotheses.filter((h) => h.status === 'verified_true').length;
  const judged = s.hypotheses.filter((h) => h.status !== 'pending').length;
  return [
    `# CommercePilot 周复盘报告（${mockDateStr(6)} ~ ${mockDateStr(0)}）`,
    '',
    '> 演示数据（Mock）：本报告由演示订单与结论回填现算，不代表真实经营结果。',
    '',
    '## 销售概览（窗口内）',
    `- 订单 ${window.length} 单，销售额 ¥${sales}，毛利约 ¥${gross}`,
    `- 退款 ${refunds} 单，退款率 ${window.length ? Math.round((refunds / window.length) * 1000) / 10 : 0}%`,
    '',
    '## 类目复盘',
    ...cats.map((c) => `- ${c.category}：销售额 ¥${c.amount}，毛利率 ${c.gross_margin_rate != null ? Math.round(c.gross_margin_rate * 100) : '-'}%，退款率 ${Math.round(c.refund_rate * 1000) / 10}%`),
    '',
    '## 结论命中率',
    `- 已验证结论 ${judged} 条，命中 ${hits} 条，命中率 ${judged ? Math.round((hits / judged) * 100) : 0}%（演示样本）`,
    '',
    '## 客服周报',
    `- 工单 ${s.tickets.length} 单，待批准 ${pendingTicketCount(s.tickets)} 单，平均首次响应 ${slaOf(s.tickets).avg_first_response_minutes} 分钟`,
    '',
    '## 下周动作',
    '- 处理猫砂盆噪音退货：详情页补充夜间模式说明',
    '- 猫抓板与烘干箱补货，避免低库存断货',
    '- 喂食器备货 300 台并监控退货率',
  ].join('\n');
}
route(R('/api/review/deep/weekly'), ['GET'], ({ s }) => ok({ generated_at: mockAt(0, 9), window_days: 7, date_from: mockDateStr(6), date_to: mockDateStr(0), markdown: weeklyMarkdown(s), demo: true }));
route(R('/api/review/deep/weekly/push'), ['POST'], () => ok({ pushed: false, status: 'needs_config', note: '演示模式：推送渠道未配置，报告已在本地生成（演示）', demo: true }));
route(R('/api/review/deep/conclusions/draft'), ['GET'], ({ s }) => ok({
  items: [
    { title: '宠物用品为强类目，继续加码智能硬件', body: '演示结论：近 7 天宠物用品毛利居首，喂食器与饮水机结论命中，建议维持备货节奏。', category: '宠物用品', evidence: { orders: s.orders.length } },
    { title: '猫砂盆退货主因是噪音，需前置处理', body: '演示结论：退货 2 单均与噪音相关，详情页补充夜间模式说明并评估降价。', category: '宠物用品', evidence: { refunds: 2 } },
  ],
  demo: true,
}));
route(R('/api/review/deep/conclusions'), ['GET'], ({ s }) => ok({ items: s.hypotheses.map((h) => ({ id: h.id, title: h.conclusion, status: h.status, created_at: mockAt(h.daysAgo, 10) })), total: s.hypotheses.length, demo: true }));
route(R('/api/review/deep/conclusions/approve'), ['POST'], () => demoOk({ deposited: true, note: '演示模式：结论已本地模拟沉淀为知识条目' }));
route(R('/api/hypotheses'), ['GET'], ({ s, q }) => {
  const status = q.get('status') ?? '';
  const items = s.hypotheses.filter((h) => !status || status === 'all' || h.status === status).map((h) => hypothesisView(h, s));
  const summary: Record<string, number> = { pending: 0, verified_true: 0, verified_false: 0, insufficient_data: 0, overdue_pending: 0 };
  s.hypotheses.forEach((h) => { summary[h.status] = (summary[h.status] ?? 0) + 1; });
  return ok({ items, total: items.length, summary, notice: '演示数据（Mock）：结论验证由演示订单回填现算', demo: true });
});
function hypothesisView(h: AnyRec, s: Store): AnyRec {
  const product = s.products.find((p) => p.name.includes(h.product.slice(0, 4)));
  const orders = product ? s.orders.filter((o) => o.product_id === product.id && !['pending_pay', 'cancelled'].includes(o.status)) : [];
  const actualAmount = sumAmount(orders);
  const actualUnits = orders.reduce((sum, o) => sum + o.quantity, 0);
  const gross = orders.reduce((sum, o) => sum + grossProfitOf(o), 0);
  const actualMargin = actualAmount > 0 ? Math.round((gross / actualAmount) * 1000) / 1000 : null;
  return {
    id: h.id, source_type: h.source_type, source_type_label: h.source_type === 'selection' ? '选品结论' : '深度分析',
    source_id: h.source_id, product: h.product, conclusion: h.conclusion,
    expected_margin_rate: h.expected_margin_rate, expected_units: h.expected_units,
    verify_deadline: mockDateStr(h.deadlineDaysAgo), status: h.status,
    status_label: ({ pending: '待验证', verified_true: '已命中', verified_false: '未命中', insufficient_data: '数据不足' } as Record<string, string>)[h.status] ?? h.status,
    actual_margin_rate: h.actual_margin_rate ?? actualMargin, actual_units: h.actual_units ?? actualUnits, actual_amount: actualAmount,
    overdue: h.status === 'pending' && h.deadlineDaysAgo > 0,
    verification: h.status === 'pending' ? null : {
      checks: [
        { metric: '毛利率', expected: h.expected_margin_rate ?? 0, actual: h.actual_margin_rate ?? actualMargin ?? 0, rule: '实际≥预期×0.9', passed: h.status === 'verified_true' },
        { metric: '销量', expected: h.expected_units ?? 0, actual: h.actual_units ?? actualUnits, rule: '实际≥预期×0.9', passed: h.status === 'verified_true' },
      ],
      missing: [], actuals: { basis: '演示数据（Mock）：由演示订单现算', margin_basis: '演示成本口径', cost_coverage: 1 },
    },
    created_at: mockAt(h.daysAgo, 10), verified_at: h.status === 'pending' ? null : mockAt(1, 10),
  };
}
route(R('/api/hypotheses'), ['POST'], ({ s, body }) => {
  const h = { id: Math.max(0, ...s.hypotheses.map((x) => x.id)) + 1, product: String(body.product ?? '演示商品'), source_type: 'manual', source_id: 'manual', conclusion: String(body.conclusion ?? '演示结论'), expected_margin_rate: body.expected_margin_rate ?? null, expected_units: body.expected_units ?? null, status: 'pending', actual_margin_rate: null, actual_units: null, daysAgo: 0, deadlineDaysAgo: -30 };
  s.hypotheses.unshift(h);
  return ok(hypothesisView(h, s));
});
route(R('/api/hypotheses/sync-conclusions'), ['POST'], ({ s }) => ok({ created: 0, skipped_existing: s.hypotheses.length, skipped_invalid: 0, sources: [{ source: 'selection', label: '选品结论', available: true, scanned: s.runs.length, created: 0, note: '演示模式：结论已同步（本地模拟）' }], demo: true }));
route(R('/api/hypotheses/(\\d+)/verify'), ['POST'], ({ s }, m) => {
  const h = s.hypotheses.find((x) => x.id === Number(m[1]));
  if (!h) return notFound('假设不存在（演示数据中无此假设）');
  if (h.status === 'pending') { h.status = 'verified_true'; h.actual_margin_rate = h.expected_margin_rate != null ? Math.round(h.expected_margin_rate * 1.05 * 1000) / 1000 : 0.3; h.actual_units = h.expected_units != null ? Math.round(h.expected_units * 1.02) : 100; }
  return ok(hypothesisView(h, s));
});
route(R('/api/hypotheses/(\\d+)/expectations'), ['PUT'], ({ s, body }, m) => {
  const h = s.hypotheses.find((x) => x.id === Number(m[1]));
  if (!h) return notFound('假设不存在（演示数据中无此假设）');
  if (body.expected_margin_rate != null) h.expected_margin_rate = Number(body.expected_margin_rate);
  if (body.expected_units != null) h.expected_units = Number(body.expected_units);
  return ok(hypothesisView(h, s));
});
route(R('/api/reports/objects'), ['GET'], ({ s }) => {
  const items: AnyRec[] = [
    ...[...s.analyses.values()].map((a) => ({ object_id: a.id, type: 'analysis', type_label: '深度分析', title: a.question, source: 'mock_demo', created_at: a.created_at, summary: a.conclusion })),
    ...s.pipelines.map((p) => ({ object_id: p.id, type: 'pipeline', type_label: '开店流水线', title: `${p.category}开店计划`, source: 'mock_demo', created_at: mockAt(p.daysAgo, 10), summary: `当前阶段 ${p.current_stage}（演示）` })),
    { object_id: 'mock-weekly', type: 'weekly', type_label: '周复盘', title: '本周经营复盘', source: 'mock_demo', created_at: mockAt(0, 9), summary: '演示周报：销售与结论命中汇总' },
  ];
  return ok({ items, total: items.length, sources: [{ source: 'mock_demo', label: '演示数据集', available: true, count: items.length, note: '演示数据（Mock）' }], notice: '演示数据（Mock）：报告对象为展示用演示记录', demo: true });
});
route(R('/api/reports/daily'), ['GET'], ({ s }) => {
  const av = approvalsView(s);
  const breakdown = av.groups.map((g: AnyRec) => `${g.class_label} ${g.count}`).join('、');
  const todayPaid = paidOrders(s.orders.filter((o) => o.daysAgo === 0));
  return ok({
    date: mockDateStr(0),
    markdown: ['# 今日运营日报（演示数据）', '', `- 待批准事项 ${av.total} 项（${breakdown}）`, `- 今日已付订单 ${todayPaid.length} 单，销售额 ¥${sumAmount(todayPaid)}（已付口径）`, '- 热点首位：宠物智能喂食器走红（演示）', '- 动作：批准客服草稿、处理低库存补货、复核猫砂盆退货'].join('\n'),
    demo: true,
  });
});
const ALERT_LEVEL_LABELS: Record<string, string> = { high: '高', medium: '中', low: '低' };
const ALERT_DOMAIN_LABELS: Record<string, string> = { inventory: '库存履约', orders: '交易中心', products: '商品中心', market: '市场洞察', sources: '数据分析' };
function alertView(a: AnyRec): AnyRec {
  return {
    id: a.id, rule_code: a.rule_code, rule_label: a.rule_label, level: a.level, level_label: ALERT_LEVEL_LABELS[a.level] ?? a.level,
    domain: a.domain, domain_label: ALERT_DOMAIN_LABELS[a.domain] ?? a.domain, title: a.title, detail: a.detail,
    evidence: { demo: true }, suggested_action: a.rule_code === 'low_stock' ? '生成补货草稿' : a.rule_code === 'refund_spike' ? '复核退货原因并补充详情页' : '查看详情并处理',
    entity_ref: a.entity_ref, status: a.status, status_label: ({ open: '待处理', acked: '已确认', closed: '已关闭' } as Record<string, string>)[a.status] ?? a.status,
    todo_ref: a.todo_ref ?? null, created_at: mockAt(a.daysAgo, 9), updated_at: mockAt(a.daysAgo, 9),
  };
}
route(R('/api/alerts'), ['GET'], ({ s, q }) => {
  let list = s.alerts.map(alertView);
  const status = q.get('status') ?? '';
  const level = q.get('level') ?? '';
  const domain = q.get('domain') ?? '';
  if (status) list = list.filter((x) => x.status === status);
  if (level) list = list.filter((x) => x.level === level);
  if (domain) list = list.filter((x) => x.domain === domain);
  const limit = Number(q.get('limit') ?? 0);
  if (limit > 0) list = list.slice(0, limit);
  const byStatus: Record<string, number> = { open: 0, acked: 0, closed: 0 };
  const byLevel: Record<string, number> = { high: 0, medium: 0, low: 0 };
  const byDomain: Record<string, number> = {};
  s.alerts.forEach((a) => { byStatus[a.status] = (byStatus[a.status] ?? 0) + 1; byLevel[a.level] = (byLevel[a.level] ?? 0) + 1; byDomain[a.domain] = (byDomain[a.domain] ?? 0) + 1; });
  return ok({
    items: list,
    summary: { total: s.alerts.length, by_status: byStatus, by_level: byLevel, by_domain: byDomain, open_high: s.alerts.filter((a) => a.status === 'open' && a.level === 'high').length },
    rules: [
      { code: 'low_stock', label: '库存低水位', domain: 'inventory', domain_label: '库存履约' },
      { code: 'refund_spike', label: '订单退款率突升', domain: 'orders', domain_label: '交易中心' },
      { code: 'price_change', label: '商品价格异动', domain: 'products', domain_label: '商品中心' },
      { code: 'hotspot_velocity', label: '热点速度异常', domain: 'market', domain_label: '市场洞察' },
      { code: 'source_failure', label: '数据源失效', domain: 'sources', domain_label: '数据分析' },
    ],
    notice: '演示数据（Mock）：告警由演示库存/订单/热点现算', demo: true,
  });
});
route(R('/api/alerts/scan'), ['POST'], ({ s }) => {
  const low = lowStockSkus(s.orders);
  return ok({
    scan_id: s.seq + 1, scanned_at: mockAt(0, 10),
    rules: [
      { rule_code: 'low_stock', rule_label: '库存低水位', status: 'ok', hits: low.length, created: 0, refreshed: low.length, note: '演示扫描：低库存 SKU 已在告警列表' },
      { rule_code: 'refund_spike', rule_label: '订单退款率突升', status: 'ok', hits: 1, created: 0, refreshed: 1, note: '演示扫描：猫砂盆退货已告警' },
      { rule_code: 'price_change', rule_label: '商品价格异动', status: 'ok', hits: 0, created: 0, refreshed: 0, note: null },
      { rule_code: 'hotspot_velocity', rule_label: '热点速度异常', status: 'ok', hits: 1, created: 0, refreshed: 1, note: null },
      { rule_code: 'source_failure', rule_label: '数据源失效', status: 'ok', hits: 0, created: 0, refreshed: 0, note: null },
    ],
    created: 0, refreshed: low.length + 2, notice: '演示数据（Mock）：扫描已本地模拟，未新增告警', demo: true,
  });
});
route(R('/api/alerts/(\\d+)/ack'), ['PUT'], ({ s, body }, m) => {
  const a = s.alerts.find((x) => x.id === Number(m[1]));
  if (!a) return notFound('告警不存在（演示数据中无此告警）');
  a.status = body.action === 'close' ? 'closed' : 'acked';
  return ok(alertView(a));
});
route(R('/api/alerts/(\\d+)/to-todo'), ['POST'], ({ s }, m) => {
  const a = s.alerts.find((x) => x.id === Number(m[1]));
  if (!a) return notFound('告警不存在（演示数据中无此告警）');
  a.todo_ref = nextId('mock-todo');
  return ok({ alert_id: a.id, todo: { title: a.title, detail: a.detail, priority: a.level === 'high' ? '高' : '中', domain: a.domain }, written_to: '演示待办（本地模拟）', notice: '演示模式：待办已本地模拟写入', demo: true });
});

// ---------------------------------------------------------------- Agent 团队
function findRun(s: Store, id: string): MockRun | undefined {
  const decoded = decodeURIComponent(id);
  return s.runs.find((r) => r.run_id === decoded || `run:${r.run_id}` === decoded);
}
function runListItem(r: MockRun): AnyRec {
  return { run_id: r.run_id, goal: r.goal, status: r.status, created_at: mockAt(r.daysAgo, r.hour), engine_mode: 'mock_demo' };
}
function decideRun(r: MockRun, approve: boolean): void {
  r.status = 'completed';
  r.approvals.forEach((a) => { if (a.status === 'pending') a.status = approve ? 'approved' : 'rejected'; });
}
function decideApprovalId(s: Store, rawId: string, approve: boolean, cls = ''): boolean {
  const id = decodeURIComponent(String(rawId));
  const ticket = s.tickets.find((x) => x.id === id);
  if (ticket && ticket.status === 'pending_approval') { ticket.status = approve ? 'pending_send' : 'rejected'; return true; }
  const price = s.priceProposals.find((x) => x.id === id);
  if (price && price.status === 'pending') {
    price.status = approve ? 'approved' : 'rejected';
    if (approve) { const product = s.products.find((x) => x.id === price.product_id); if (product) { product.price = price.suggested_price; product.skus.forEach((sk) => { sk.price = price.suggested_price; }); } }
    return true;
  }
  const proposal = s.proposals.find((x) => x.id === id);
  if (proposal && proposal.status === 'pending') { proposal.status = approve ? 'approved' : 'rejected'; return true; }
  const run = findRun(s, id.startsWith('run:') ? id.slice(4) : id);
  if (run && run.status === 'awaiting_approval') { decideRun(run, approve); return true; }
  let pipeline: MockPipeline | undefined;
  let gateKey = '';
  if (id.startsWith('gate:')) { const parts = id.split(':'); pipeline = s.pipelines.find((x) => x.id === parts[1]); gateKey = parts[2] ?? ''; }
  else if (cls === 'pipeline_gates') pipeline = s.pipelines.find((x) => x.id === id);
  if (pipeline) {
    const gate = pipeline.gates.find((g) => g.status === 'pending' && (!gateKey || g.key === gateKey)) ?? pipeline.gates.find((g) => g.status === 'pending');
    if (gate) { gate.status = approve ? 'approved' : 'rejected'; if (approve) advancePipeline(pipeline); return true; }
  }
  return false;
}
route(R('/api/team/overview'), ['GET'], ({ s }) => ok(teamOverviewView(s)));
route(R('/api/team/approvals'), ['GET'], ({ s }) => ok(approvalsView(s)));
route(R('/api/team/resident/([^/]+)'), ['GET'], ({ s }, m) => ok(residentView(s, decodeURIComponent(m[1]))));
route(R('/api/team/runs'), ['GET'], ({ s }) => ok({ items: s.runs.map(runListItem), total: s.runs.length, demo: true }));
route(R('/api/team/run'), ['POST'], ({ s, body }) => {
  const run_id = nextId('mock-run');
  const goal = String(body.goal ?? body.question ?? '演示任务：评估宠物类目本周机会');
  const run: MockRun = {
    run_id, goal, status: 'awaiting_approval', daysAgo: 0, hour: 10,
    steps: [
      { agent: 'Scout', action: '市场侦察：汇总演示热点与竞品信号', duration_ms: 2600, evidence: '演示证据：8 条热点、演示价格带样本', conclusion: '喂食器热度居首' },
      { agent: 'Selector', action: '选品评估：五维评分与利润测算', duration_ms: 3100, evidence: '演示证据：毛利率约 42%', conclusion: '结论 Go（演示）' },
      { agent: 'Critic', action: '质疑审查：退货率口径复核', duration_ms: 1800, evidence: '演示证据：类目退货率 6%-9%', conclusion: '保守复算仍为 Go（演示）' },
    ],
    conclusions: '宠物智能喂食器 Pro 建议 Go，待商家批准进入上架流水线（演示结论）。',
    approvals: [{ type: 'selection_go', status: 'pending', ref_id: run_id }],
  };
  s.runs.unshift(run);
  return ok({ ...runView(run), id: run_id, demo: true, note: '演示模式：团队运行已本地模拟' });
});
route(R('/api/team/runs/([^/]+)/resume'), ['POST'], ({ s, body }, m) => {
  const r = findRun(s, m[1]);
  if (!r) return notFound('运行不存在（演示数据中无此运行）');
  const approve = body.decision === 'approve' || body.approve === true || body.decision === 'approved';
  const reject = body.decision === 'reject' || body.approve === false || body.decision === 'rejected';
  if (approve || reject) decideRun(r, approve);
  return ok(runView(r));
});
route(R('/api/team/runs/([^/]+)/replay'), ['GET'], ({ s }, m) => {
  const r = findRun(s, m[1]);
  if (!r) return notFound('运行不存在（演示数据中无此运行）');
  const steps = r.steps.map((st, i) => ({
    seq: i + 1, sequence: i + 1, index: i, idx: i,
    kind: st.agent === 'Critic' ? 'critic' : 'agent', agent: st.agent,
    action: st.action, title: st.action, label: st.action, summary: st.conclusion,
    output: st.conclusion, conclusion: st.conclusion, detail: st.conclusion, output_summary: st.conclusion,
    evidence: [st.evidence], duration_ms: st.duration_ms, tokens: 800 + i * 150, cost_cny: Math.round((0.03 + i * 0.01) * 100) / 100, error: null,
  }));
  return ok({ run_id: r.run_id, title: r.goal, goal: r.goal, status: r.status, steps, duration_ms: steps.reduce((sum, x) => sum + x.duration_ms, 0), tokens: steps.reduce((sum, x) => sum + x.tokens, 0), demo: true });
});
route(R('/api/team/runs/([^/]+)'), ['GET'], ({ s }, m) => {
  const r = findRun(s, m[1]);
  return r ? ok(runView(r)) : notFound('运行不存在（演示数据中无此运行）');
});
route(R('/api/team/approvals/batch-decide'), ['POST'], ({ s, body }) => {
  const ids: string[] = Array.isArray(body.ids) ? body.ids.map(String) : body.id ? [String(body.id)] : [];
  const cls = String(body.class_ ?? body.class ?? '');
  const approve = body.decision === 'approve' || body.decision === 'approved' || body.approve === true || (body.decision == null && body.approve !== false);
  let decided = 0;
  ids.forEach((id) => { if (decideApprovalId(s, id, approve, cls)) decided += 1; });
  return ok({ decided, total: ids.length, demo: true, note: '演示模式：批量批准已本地模拟' });
});
route(R('/api/team/running'), ['GET'], ({ s }) => {
  const tasks: AnyRec[] = [];
  [...s.loops.values()].filter((l) => l.status === 'running').forEach((l) => tasks.push({ id: l.id, kind: 'loop_analysis', title: `自主循环分析：${l.question}`, label: `自主循环分析：${l.question}`, agent: 'Supervisor', current_stage: 'evidence', progress: Math.min(90, 25 + Number(l.polls ?? 0) * 20), started_at: l.started_at, elapsed_ms: 4500 }));
  s.chains.forEach((c) => { if (c.status === 'running') tasks.push({ id: c.id, kind: 'chain_analysis', title: '六阶段深度分析链条', label: '六阶段深度分析链条', agent: 'Supervisor', current_stage: c.current_stage ?? 'evidence', progress: 60, started_at: c.started_at, elapsed_ms: 6200 }); });
  return ok({ tasks, items: tasks, count: tasks.length, demo: true });
});
route(R('/api/team/channels'), ['GET'], ({ s }) => {
  const defs: Record<string, string> = { taobao: '淘宝', pinduoduo: '拼多多', douyin: '抖音', jd: '京东' };
  return ok({
    items: Object.entries(defs).map(([channel, label]) => {
      const orders = s.orders.filter((o) => productById(o.product_id)?.platform === channel).length;
      const products = s.products.filter((p) => p.platform === channel && p.status === 'on_sale').length;
      const configured = channel === 'taobao';
      return { id: channel, channel, platform: channel, label, name: label, status: configured ? 'connected' : 'needs_config', state: configured ? 'connected' : 'needs_config', configured, adapter_status: configured ? 'connected' : 'needs_config', products, orders, note: '演示数据（Mock）：渠道统计按演示订单与商品计' };
    }),
    demo: true,
  });
});
route(R('/api/team/graph'), ['GET'], () => {
  const nodes = AGENTS.map((a, i) => ({ id: a.id, label: a.id, name: a.id, agent: a.id, role: a.role, domain: a.domain, status: 'idle', responsibility: a.responsibilities, last_run: 'mock-run-01', x: (i % 3) * 240, y: Math.floor(i / 3) * 120 }));
  const edges = [
    { source: 'Supervisor', target: 'Scout', label: '派单' }, { source: 'Supervisor', target: 'Selector', label: '派单' },
    { source: 'Scout', target: 'Trend', label: '信号' }, { source: 'Scout', target: 'Brand', label: '信号' },
    { source: 'Trend', target: 'Selector', label: '热点解读' }, { source: 'Brand', target: 'Selector', label: '品牌判断' },
    { source: 'Selector', target: 'Listing', label: '选品结论' }, { source: 'Critic', target: 'Selector', label: '质疑' },
    { source: 'Critic', target: 'Support', label: '抽检' }, { source: 'Support', target: 'Reporter', label: '周报素材' },
    { source: 'Selector', target: 'Reporter', label: '结论回填' },
  ].map((e) => ({ ...e, from: e.source, to: e.target }));
  return ok({ nodes, edges, graph: { nodes, edges }, graphs: [{ nodes, edges }], agents: AGENTS.map((a) => ({ id: a.id, name: a.id, label: a.id, role: a.role })), demo: true });
});
route(R('/api/team/pipelines'), ['GET'], () => {
  const defs: Array<{ id: string; name: string; steps: Array<{ key: string; label: string; agent: string; done: boolean; output: string }> }> = [
    { id: 'selection', name: '选品决策链路', steps: [{ key: 'scout', label: '市场侦察', agent: 'Scout', done: true, output: '已汇总演示热点与价格带' }, { key: 'profit', label: '利润测算', agent: 'Selector', done: true, output: '喂食器毛利率约 42%（演示）' }, { key: 'critic', label: '质疑审查', agent: 'Critic', done: true, output: '保守退货率复算仍为 Go（演示）' }] },
    { id: 'launch', name: '上架流水线', steps: [{ key: 'listing', label: '物料生成', agent: 'Listing', done: true, output: '标题与卖点已生成（演示）' }, { key: 'review', label: '物料终审', agent: 'Critic', done: false, output: '等待人工批准（演示）' }, { key: 'plan', label: '上架计划', agent: 'Supervisor', done: false, output: '等待终审通过后排期（演示）' }] },
    { id: 'support', name: '客服处理链路', steps: [{ key: 'triage', label: '工单分诊', agent: 'Support', done: true, output: '4 条草稿已生成（演示）' }, { key: 'approve', label: '人工批准', agent: 'Supervisor', done: false, output: '批准后确认发送（演示）' }] },
  ];
  return ok({
    items: defs.map((d) => ({
      id: d.id, name: d.name, title: d.name, status: d.steps.every((st) => st.done) ? 'completed' : 'running', created_at: mockAt(0, 9),
      steps: d.steps.map((st) => ({ key: st.key, label: st.label, action: st.label, title: st.label, task: st.label, agent: st.agent, status: st.done ? 'completed' : 'pending', detail: st.output, output: st.output, conclusion: st.output, summary: st.output, output_summary: st.output })),
    })),
    demo: true,
  });
});
function agentPendingItems(s: Store, agentId: string): AnyRec[] {
  if (agentId === 'Support') return s.tickets.filter((t) => t.status === 'pending_approval').map((t) => ({ id: t.id, type: 'support_drafts', title: `工单草稿 · ${t.category}`, detail: t.draft, status: t.status, created_at: mockAt(t.daysAgo, t.hour, t.minute) }));
  if (agentId === 'Selector') return s.priceProposals.filter((p) => p.status === 'pending').map((p) => ({ id: p.id, type: 'price_watch', title: `调价提议 · ${p.product_name}`, detail: `${p.basis}（¥${p.current_price} → ¥${p.suggested_price}）`, status: p.status, created_at: mockAt(p.daysAgo, 9) }));
  if (agentId === 'Listing') return s.pipelines.filter((p) => p.status === 'awaiting_approval').flatMap((p) => { const g = p.gates.find((x) => x.status === 'pending'); return g ? [{ id: p.id, type: 'pipeline_gates', title: `${g.label} · ${p.category}`, detail: `当前阶段 ${p.current_stage}（演示）`, status: g.status, gate: g.key, created_at: mockAt(p.daysAgo, 10) }] : []; });
  if (agentId === 'Supervisor') return s.runs.filter((r) => r.status === 'awaiting_approval').map((r) => ({ id: r.run_id, type: 'team_runs', title: r.goal, detail: r.conclusions, status: r.status, created_at: mockAt(r.daysAgo, r.hour) }));
  return [];
}
function agentWorkbenchView(s: Store, agentId: string): AnyRec | null {
  const agent = AGENTS.find((a) => a.id === agentId);
  if (!agent) return null;
  const pendingItems = agentPendingItems(s, agentId);
  const pendingCount = agentPending(agentId, s.tickets, s.priceProposals as typeof PRICE_PROPOSALS, s.pipelines, s.runs);
  const costs = LLM_COST_ENTRIES.filter((c) => c.agent === agent.id);
  const byModel: Record<string, AnyRec> = {};
  costs.forEach((c) => { const cur = byModel[c.model] ?? { model: c.model, calls: 0, tokens: 0, tokens_in: 0, tokens_out: 0, cost_cny: 0 }; cur.calls += 1; cur.tokens += Number(c.prompt_tokens ?? 0) + Number(c.completion_tokens ?? 0); cur.tokens_in += Number(c.prompt_tokens ?? 0); cur.tokens_out += Number(c.completion_tokens ?? 0); cur.cost_cny = Math.round((cur.cost_cny + c.cost_cny) * 10000) / 10000; byModel[c.model] = cur; });
  const artifacts: AnyRec[] = [];
  if (agentId === 'Selector') artifacts.push(...s.priceProposals.map((p) => ({ id: p.id, kind: 'price_proposal', title: `${p.product_name} 调价提议 ${p.current_price} → ${p.suggested_price}`, status: p.status, created_at: mockAt(p.daysAgo, 10) })));
  if (agentId === 'Listing') artifacts.push(...[...s.materials.values()].map((m) => ({ id: m.id, kind: 'listing_material', title: m.title_cn, status: 'generated', created_at: mockAt(0, 10) })));
  if (agentId === 'Support') artifacts.push(...s.tickets.filter((t) => t.status === 'pending_approval').map((t) => ({ id: t.id, kind: 'support_draft', title: t.text, status: t.status, created_at: mockAt(t.daysAgo, t.hour, t.minute) })));
  const workRecords = s.runs.flatMap((r) => r.steps.filter((st) => st.agent === agent.id).map((st, i) => ({ id: `${r.run_id}-${i}`, title: st.action, action: st.action, summary: st.conclusion, conclusion: st.conclusion, evidence: st.evidence, duration_ms: st.duration_ms, status: 'completed', created_at: mockAt(r.daysAgo, r.hour) })));
  return {
    agent: { id: agent.id, name: agent.id, label: agent.id, role: agent.role, responsibilities: agent.responsibilities, responsibility: agent.responsibilities, service_capabilities: agent.service_capabilities, domain: agent.domain, domains: [agent.domain], domain_label: agent.domain_label, status: pendingCount > 0 ? 'awaiting_approval' : 'idle', today_outputs: workRecords.length, pending_approvals: pendingCount, current_action: pendingCount > 0 ? `有 ${pendingCount} 项待批准（演示）` : '今日巡检完成（演示）', last_output: workRecords[0]?.conclusion ?? '', today_cost_cny: Object.values(byModel).reduce((sum, x) => sum + Number(x.cost_cny ?? 0), 0) },
    work_records: workRecords, records: workRecords, artifacts,
    pending_approvals: pendingItems, pending: pendingItems, approvals: pendingItems, pending_items: pendingItems, pending_count: pendingCount,
    runs: s.runs.filter((r) => r.steps.some((st) => st.agent === agent.id)).map((r) => ({ id: r.run_id, run_id: r.run_id, goal: r.goal, status: r.status, status_label: r.status === 'completed' ? '已完成' : '待批准', created_at: mockAt(r.daysAgo, r.hour) })),
    costs: { by_model: Object.values(byModel), by_day: costs.map((c) => ({ date: String(c.created_at).slice(0, 10), cost_cny: c.cost_cny })) },
    demo: true,
  };
}
route(R('/api/team/agents/([^/]+)/workbench'), ['GET'], ({ s }, m) => {
  const wb = agentWorkbenchView(s, decodeURIComponent(m[1]));
  return wb ? ok(wb) : notFound('Agent 不存在（演示数据中无此 Agent）');
});
route(R('/api/team/supervisor/today'), ['POST'], ({ s }) => {
  const created: AnyRec[] = [];
  if (pendingTicketCount(s.tickets) > 0) created.push({ id: nextId('mock-todo'), title: `批准 ${pendingTicketCount(s.tickets)} 条客服草稿`, kind: 'support', status: 'pending' });
  if (s.priceProposals.some((p) => p.status === 'pending')) created.push({ id: nextId('mock-todo'), title: '复核待批准调价提议', kind: 'price', status: 'pending' });
  created.push({ id: nextId('mock-todo'), title: '复核低库存补货（猫抓板、烘干箱）', kind: 'inventory', status: 'pending' });
  created.forEach((t) => s.supervisorTodos.unshift({ ...t, detail: '演示待办（Mock）', daysAgo: 0 }));
  return ok({ created, created_count: created.length, demo: true, note: '演示模式：主管今日待办已本地生成' });
});
route(R('/api/team/supervisor/todos'), ['GET'], ({ s }) => ok({
  items: s.supervisorTodos.map((t) => ({ id: t.id, title: t.title, detail: t.detail, kind: t.kind, status: t.status, created_at: mockAt(t.daysAgo ?? 0, 9) })),
  total: s.supervisorTodos.length, demo: true,
}));
route(R('/api/team/supervisor/todos/([^/]+)/(approve|reject)'), ['POST'], ({ s }, m) => {
  const todo = s.supervisorTodos.find((x) => x.id === decodeURIComponent(m[1]));
  if (!todo) return notFound('待办不存在（演示数据中无此待办）');
  todo.status = m[2] === 'approve' ? 'approved' : 'rejected';
  return ok({ id: todo.id, status: todo.status, demo: true });
});
route(R('/api/team/proposals/([^/]+)/ignore'), ['POST'], ({ s }, m) => {
  const p = s.proposals.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('提议不存在（演示数据中无此提议）');
  p.status = 'ignored';
  return demoOk({ id: p.id, status: p.status });
});

// ---------------------------------------------------------------- 深度分析
function storeAnalysis(s: Store, question: string): AnyRec {
  const id = nextId('mock-ana');
  const a = buildAnalysis(id, question);
  s.analyses.set(id, a);
  return a;
}
route(R('/api/analysis/start'), ['POST'], ({ s, body }) => ok(storeAnalysis(s, String(body.question ?? '演示分析问题'))));
route(R('/api/analysis/deep/start'), ['POST'], ({ s, body }) => ok(storeAnalysis(s, String(body.question ?? body.goal ?? '演示分析问题'))));
route(R('/api/analysis/deep/templates'), ['GET'], () => ok({
  templates: [
    { id: 'tpl-selection', name: '选品 go/no-go 深度评估', goal: '判断候选商品是否值得上架', question: '宠物智能喂食器 Pro 是否值得上架并备货？', sub_questions: ['需求强度与价格带如何？', '按当前成本毛利是否达标？', '退货风险与竞品压力如何？'], evidence_categories: ['market', 'profit', 'reviews'], gates: ['selection_go'] },
    { id: 'tpl-price', name: '调价影响评估', goal: '评估调价对毛利与转化的影响', question: '全自动猫砂盆从 499 降到 469 是否值得？', sub_questions: ['降价后毛利变化？', '退货率敏感性？'], evidence_categories: ['profit', 'orders'], gates: ['price_watch'] },
    { id: 'tpl-launch', name: '上架前终检', goal: '上架前检查物料与库存准备', question: '喂食器上架物料与备货是否就绪？', sub_questions: ['物料质量分是否达标？', '库存水位是否安全？'], evidence_categories: ['listing', 'inventory'], gates: ['listing_final'] },
  ],
  demo: true,
}));
route(R('/api/analysis/deep/templates/(.+)/apply'), ['POST'], () => ok({
  template_id: 'tpl-selection', goal: '判断候选商品是否值得上架', question: '宠物智能喂食器 Pro 是否值得上架并备货？',
  sub_questions: ['需求强度与价格带如何？', '按当前成本毛利是否达标？', '退货风险与竞品压力如何？'],
  evidence_categories: ['market', 'profit', 'reviews'], gates: ['selection_go'], demo: true,
}));
route(R('/api/analysis/deep/(.+)/evidence-chain'), ['GET'], ({ s }, m) => {
  const a = s.analyses.get(decodeURIComponent(m[1]));
  if (!a) return notFound('分析不存在（演示数据中无此分析）');
  return ok({
    evidence_chain: {
      analysis_id: a.id, verdict: a.conclusion,
      claims: a.claims.map((c: AnyRec, i: number) => ({
        claim_id: `clm-${i + 1}`, text: c.text, confidence: c.confidence,
        supporting: a.evidence.slice(0, 2).map((e: AnyRec) => ({ evidence_id: e.id, source: e.source, summary: e.summary, strength: e.strength })),
        opposing: a.counter_evidence.slice(0, 1).map((e: AnyRec) => ({ evidence_id: e.id, source: e.source, summary: e.summary, strength: e.strength })),
        critic: a.critic[0]?.challenge ?? '',
      })),
      note: '演示数据（Mock）：证据链为展示用演示证据',
    },
    demo: true,
  });
});
route(R('/api/analysis/deep/(.+)/sensitivity-chart'), ['GET'], ({ s }, m) => {
  const a = s.analyses.get(decodeURIComponent(m[1]));
  if (!a) return notFound('分析不存在（演示数据中无此分析）');
  const base = profitCalc({ price_cny: 299, cost_cny: 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 });
  const mkVar = (variable: string, label: string, unit: string, fn: (v: number) => number, values: number[]) => ({
    variable, label, unit, base_value: values[2],
    points: values.map((v) => ({ value: v, margin_rate: fn(v) })),
    flip: { threshold: null, note: '演示范围内未翻转（Mock）' },
  });
  return ok({
    sensitivity_chart: {
      analysis_id: a.id, base_margin_rate: base.margin_rate, flip_margin_threshold: 0.25,
      variables: [
        mkVar('price', '售价', '元', (v) => profitCalc({ price_cny: v, cost_cny: 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate, [249, 279, 299, 329, 359]),
        mkVar('cost', '成本', '元', (v) => profitCalc({ price_cny: 299, cost_cny: v, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate, [128, 138, 148, 168, 188]),
        mkVar('return_rate', '退货率', '%', (v) => profitCalc({ price_cny: 299, cost_cny: 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: v / 100, return_loss_rate: 0.3, fixed_cost_cny: 0 }).margin_rate, [3, 5, 7, 10, 15]),
      ],
      note: '演示数据（Mock）：敏感性由演示利润模型现算',
    },
    demo: true,
  });
});
route(R('/api/analysis/deep/(.+)/export'), ['GET'], ({ s }, m) => {
  const a = s.analyses.get(decodeURIComponent(m[1]));
  if (!a) return notFound('分析不存在（演示数据中无此分析）');
  return textOk(`# 深度分析报告（演示数据）\n\n问题：${a.question}\n\n结论：${a.conclusion}\n\n置信度：${a.confidence.score}\n\n（演示数据 Mock，本地生成）\n`);
});
function chainKeyword(question: string): string {
  return question.includes('猫砂盆') ? '全自动猫砂盆' : question.includes('饮水') ? '宠物自动饮水机' : '宠物智能喂食器';
}
function chainUnderstanding(question: string): AnyRec {
  const kw = chainKeyword(question);
  return {
    question,
    restated: `判断「${kw}」是否值得入场上架，并给出备货量与风险动作（演示理解）`,
    keyword: kw,
    decision_type: 'selection_go_no_go',
    decision_label: '选品入场判断',
    matched_keywords: [kw, '宠物用品'],
    missing_info: [{ item: '供应商正式报价', impact: '成本为演示默认口径，结论需标注待确认' }],
    assumptions: ['演示数据（Mock）：成本、销量与价格带为演示口径', '毛利门槛 25%'],
  };
}
function chainSubQuestions(kw: string): AnyRec[] {
  return [
    {
      id: 'sq-1', question: `${kw}的需求与趋势是否支持入场？`,
      evidence_needed: ['热点增速与多源印证', '价格带样本（中位价/集中度）'], evidence_types: ['hotspot', 'price'],
      tools: [{ name: 'search_hotspots', description: '热点与趋势信号（演示）' }, { name: 'selection.analyze', description: '选品价格带样本（演示）' }],
      evidence_standard: { min_real_samples: 20, min_independent_sources: 2 }, rationale: '需求与竞争格局决定入场窗口（演示计划）',
    },
    {
      id: 'sq-2', question: '按当前成本口径，利润空间是否成立？',
      evidence_needed: ['商家成本配置（拿货价/费率）', '利润测算（单件利润/回本单数）'], evidence_types: ['cost', 'price'],
      tools: [{ name: 'calc_profit', description: '利润测算（演示）' }],
      evidence_standard: { min_real_samples: 1, min_independent_sources: 1 }, rationale: '毛利门槛 25% 是 go/no-go 硬线（演示计划）',
    },
    {
      id: 'sq-3', question: '退货与售后风险有多大、主因是什么？',
      evidence_needed: ['近 7 天订单与退货聚合', '退货主因分布'], evidence_types: ['orders'],
      tools: [{ name: 'query_orders', description: '订单聚合（演示）' }],
      evidence_standard: { min_real_samples: 10, min_independent_sources: 1 }, rationale: '退货主因决定详情页与备货策略（演示计划）',
    },
  ];
}
function chainPlanView(question: string, subs?: AnyRec[]): AnyRec {
  const kw = chainKeyword(question);
  return {
    decision_type: 'selection_go_no_go',
    decision_label: '选品入场判断',
    keyword: kw,
    sub_questions: subs && subs.length ? subs : chainSubQuestions(kw),
    evidence_checklist: [
      { kind: 'price', description: '价格带样本：中位价与头部集中度', standard: '带价样本 ≥20（演示口径）', tool: 'selection.analyze' },
      { kind: 'hotspot', description: '热点增速与多源印证', standard: '独立来源 ≥2（演示口径）', tool: 'search_hotspots' },
      { kind: 'cost', description: '商家成本口径与利润测算', standard: '毛利率 ≥25%（演示口径）', tool: 'calc_profit' },
      { kind: 'orders', description: '近 7 天订单与退货聚合', standard: '退货主因可定位（演示口径）', tool: 'query_orders' },
    ],
    confirmed_by_user: Boolean(subs && subs.length),
    editable_note: '演示数据（Mock）：子问题可增删改，执行按确认版计划取证',
  };
}
route(R('/api/analysis/chain/plan'), ['POST'], ({ body }) => {
  const question = String(body.question ?? '演示分析问题');
  return ok({ understanding: chainUnderstanding(question), plan: chainPlanView(question), question, demo: true });
});
function chainEvidenceView(a: AnyRec): AnyRec[] {
  // 证据数字全部由演示源数据现算，与热点/订单/选品页同源（bugsweep M7）
  const cand = selectionCandidates(chainKeyword(a.question))[0];
  const hs = HOTSPOTS[0];
  const paid = paidOrders(ORDERS);
  const refunds = paid.filter((o) => ['refunding', 'refunded'].includes(o.status)).length;
  const meta: Record<string, AnyRec> = {
    'mock-ev-1': { kind: 'price', kind_label: '价格证据', platform: 'taobao', platform_label: '淘宝', tool: 'selection.analyze', tool_label: '选品分析', sample_count: cand?.priced_count ?? 128, key_numbers: { median: cand?.price_cny ?? 299, priced_count: cand?.priced_count ?? 128, top3_share: 0.41 }, key_number_labels: { median: '中位价', priced_count: '带价样本数', top3_share: '头部三家占比' }, sub_question_ids: ['sq-1', 'sq-2'], independent: true },
    'mock-ev-2': { kind: 'hotspot', kind_label: '热点证据', platform: 'douyin', platform_label: '抖音', tool: 'search_hotspots', tool_label: '热点搜索', sample_count: HOTSPOTS.length, key_numbers: { velocity: hs.velocity, heat: hs.heat }, key_number_labels: { velocity: '增长速度', heat: '热度' }, sub_question_ids: ['sq-1'], independent: true },
    'mock-ev-3': { kind: 'orders', kind_label: '订单证据', platform: 'taobao', platform_label: '淘宝', tool: 'query_orders', tool_label: '订单查询', sample_count: ORDERS.length, key_numbers: { sales: ORDERS.length, return_rate_est: paid.length ? Math.round((refunds / paid.length) * 1000) / 1000 : 0 }, key_number_labels: { sales: '订单数', return_rate_est: '退款占比（已付口径）' }, sub_question_ids: ['sq-3'], independent: false },
    'mock-ev-4': { kind: 'cost', kind_label: '成本证据', platform: '1688', platform_label: '1688', tool: 'calc_profit', tool_label: '利润测算', sample_count: 1, key_numbers: { cost_cny: cand?.cost_cny ?? 148, margin_rate: cand?.profit.margin_rate ?? 0 }, key_number_labels: { cost_cny: '成本（元）', margin_rate: '毛利率' }, sub_question_ids: ['sq-2'], independent: false },
  };
  return (a.evidence as AnyRec[]).map((e) => {
    const m = meta[e.id] ?? { kind: e.kind, kind_label: '演示证据', platform: 'taobao', platform_label: '淘宝', tool: 'search_hotspots', tool_label: '热点搜索', sample_count: 1, key_numbers: {}, key_number_labels: {}, sub_question_ids: ['sq-1'], independent: false };
    return {
      id: e.id, kind: m.kind, kind_label: m.kind_label, title: e.title, source: e.source, source_label: e.source,
      platform: m.platform, platform_label: m.platform_label, url: e.url ?? '', fetched_at: e.ts ?? mockAt(0, 9),
      is_demo: true, sample_count: m.sample_count, key_numbers: m.key_numbers, key_number_labels: m.key_number_labels,
      tool: m.tool, tool_label: m.tool_label, sub_question_ids: m.sub_question_ids,
      detail: { excerpt: e.excerpt, note: '演示数据（Mock）：证据为展示用演示样本' },
      detail_labeled: { 摘要: e.excerpt, 口径: '演示数据（Mock）' },
      independent: m.independent,
    };
  });
}
function chainRunView(s: Store, c: AnyRec): AnyRec {
  const stageKeys = ['understand', 'plan', 'gather', 'experts', 'critic', 'synthesize'];
  const labels: Record<string, string> = { understand: '问题理解', plan: '调查计划', gather: '证据收集', experts: '专家分析', critic: 'Critic 质疑', synthesize: '结论合成' };
  const done = c.status === 'completed' ? 6 : Math.min(6, c.polls * 2);
  const a = [...s.analyses.values()][0];
  const evidence = a ? chainEvidenceView(a) : [];
  const stages = stageKeys.map((key, i) => ({
    stage: key, label: labels[key], seq: i + 1,
    status: i < done ? 'completed' : i === done && c.status === 'running' ? 'running' : 'pending',
    started_at: i <= done ? mockAt(0, 10, i) : null,
    finished_at: i < done ? mockAt(0, 10, i + 1) : null,
    duration_ms: i < done ? 800 + i * 200 : null,
    input: null,
    output: key === 'experts' ? { caliber_note: '演示专家口径（Mock）' } : { note: '演示数据（Mock）' },
    evidence_refs: key === 'gather' ? evidence.map((e) => e.id) : [],
    error: null,
  }));
  const completed = c.status === 'completed' && Boolean(a);
  const expertLabels: Record<string, string> = { Selector: '选品专家', Support: '客服影响专家', Trend: '趋势专家' };
  return {
    run_id: c.id, id: c.id, question: c.question, market: c.market, budget_cny: c.budget_cny ?? 10000,
    status: c.status, decision_type: 'selection_go_no_go', keyword: chainKeyword(c.question),
    understanding: chainUnderstanding(c.question),
    plan: chainPlanView(c.question, c.sub_questions),
    created_at: c.started_at, updated_at: mockAt(0, 10), stages,
    evidence: done >= 3 ? evidence : [],
    tool_calls: done >= 3 ? [
      { tool: 'search_hotspots', status: 'ok', duration_ms: 1200 },
      { tool: 'selection.analyze', status: 'ok', duration_ms: 1800 },
      { tool: 'calc_profit', status: 'ok', duration_ms: 300 },
      { tool: 'query_orders', status: 'ok', duration_ms: 900 },
    ] : [],
    findings: completed ? (a.claims as AnyRec[]).map((cl, i) => ({
      id: `mock-finding-${i + 1}`, expert: cl.expert ?? 'Selector', expert_label: expertLabels[cl.expert] ?? '选品专家',
      kind: 'finding', title: String(cl.text).slice(0, 26), text: cl.text, evidence_ids: cl.evidence_ids ?? [],
      caliber: 'rule', caliber_note: '演示规则专家口径（Mock）', metrics: {}, speculated: false,
    })) : [],
    critic_pairs: completed ? (a.critic as AnyRec[]).map((cr, i) => ({
      challenge_id: `mock-ch-${i + 1}`,
      challenge: { id: `mock-ch-${i + 1}`, target_claim: cr.target_claim, issue_type: cr.issue_type, severity: cr.severity, detail: cr.detail, suggested_evidence: cr.suggested_evidence, resolved: cr.resolved },
      response: {
        challenge_id: `mock-ch-${i + 1}`,
        stance: cr.resolved ? 'accepted' : 'needs_evidence',
        text: cr.resolved ? '接受质疑：结论已标注成本为演示默认口径，真实报价确认后复算（演示回应）' : '需补证：真实模式以联盟样本复核，演示结论维持并标注（演示回应）',
        evidence_ids: (a.claims[i]?.evidence_ids ?? []) as string[],
        effect: cr.resolved ? '结论降级标注，不改判定' : '置信度下调，判定维持',
      },
    })) : [],
    conclusion: completed ? {
      verdict: 'go', verdict_label: '建议入场（演示）', conclusion: a.conclusion,
      confidence: (() => {
        // 与后端 compute_confidence 同公式同权重（演示证据真实占比为 0，分档如实为中）
        const evTotal = evidence.length;
        const sources = new Set(evidence.map((e) => e.source)).size;
        const priced = selectionCandidates(chainKeyword(c.question))[0]?.priced_count ?? 0;
        const comps = {
          evidence_volume: { value: Math.round(Math.min(1, evTotal / 20) * 1000) / 1000, weight: 0.2, detail: `证据 ${evTotal} 条（满分基准 20 条）` },
          source_diversity: { value: Math.round(Math.min(1, sources / 4) * 1000) / 1000, weight: 0.2, detail: `独立来源 ${sources} 个（满分基准 4 个）` },
          real_ratio: { value: 0, weight: 0.25, detail: `真实证据占比 0%（真实 0/${evTotal}，演示数据）` },
          sample_adequacy: { value: Math.round(Math.min(1, priced / 10) * 1000) / 1000, weight: 0.2, detail: `带价样本 ${priced}/10` },
          challenge_penalty: { value: 1, weight: 0.15, detail: '未决质疑 1 条（高风险 0 条）' },
        };
        const score = Math.round(Object.values(comps).reduce((sum, x) => sum + x.value * x.weight, 0) * 1000) / 1000;
        return { score, level: score >= 0.75 ? '高' : score >= 0.45 ? '中' : '低', real_ratio: 0, components: comps };
      })(),
      gate: { passed: true, reasons: [], independent_source_count: 2, independent_sources: ['演示源·价格带样本', '演示源·电商观察'], priced_count: selectionCandidates(chainKeyword(c.question))[0]?.priced_count ?? 0, critic_completed: true, rule: '演示门禁：证据≥3 路、独立来源≥2、Critic 已跑完' },
      missing_items: [],
      sensitivity: (() => {
        const cand = selectionCandidates(chainKeyword(c.question))[0];
        const p = profitCalc({ price_cny: Math.round((cand?.price_cny ?? 299) * 0.92), cost_cny: cand?.cost_cny ?? 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000 });
        const calc = (patch: AnyRec) => profitCalc({ price_cny: cand?.price_cny ?? 299, cost_cny: cand?.cost_cny ?? 148, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.08, return_rate: 0.07, return_loss_rate: 0.3, fixed_cost_cny: 10000, ...patch });
        const scan = (vals: number[], make: (v: number) => AnyRec, th: number) => { for (const v of vals) { if (make(v).margin_rate < th) return v; } return null; };
        const rrVals = Array.from({ length: 91 }, (_, i) => Math.round(i * 0.01 * 100) / 100);
        const rrFlip = scan(rrVals, (v) => calc({ return_rate: v }), 0.25);
        const rrBe = scan(rrVals, (v) => calc({ return_rate: v }), 0);
        const priceFlip = scan(Array.from({ length: Math.max(1, Math.floor(cand?.price_cny ?? 299)) }, (_, i) => (cand?.price_cny ?? 299) - i), (v) => calc({ price_cny: v }), 0.25);
        const costFlip = scan(Array.from({ length: 400 }, (_, i) => (cand?.cost_cny ?? 148) + i), (v) => calc({ cost_cny: v }), 0.25);
        return { status: 'ok', summary_lines: [`售价下探 8% 时毛利率约 ${(p.margin_rate * 100).toFixed(1)}%（演示敏感度现算）`], thresholds: { return_rate_max_for_go: rrFlip != null ? Math.round((rrFlip - 0.01) * 100) / 100 : null, return_rate_breakeven: rrBe, price_floor_for_go: priceFlip != null ? priceFlip + 1 : null, cost_ceiling_for_go: costFlip != null ? costFlip - 1 : null } };
      })(),
      sensitivity_chart: null,
      next_actions: a.next_actions,
      risks_and_unknowns: ['真实拿货价未确认（演示默认口径）', '低价竞品促销可能压缩毛利'],
      data_status: 'demo',
    } : null,
    error: null, is_demo: true,
  };
}
route(R('/api/analysis/chain/start'), ['POST'], ({ s, body }) => {
  const id = nextId('mock-chain');
  s.chains.set(id, { id, question: String(body.question ?? '演示分析问题'), market: String(body.market ?? '宠物用品'), budget_cny: Number(body.budget_cny ?? 10000) || 10000, sub_questions: Array.isArray(body.sub_questions) ? body.sub_questions : undefined, status: 'running', polls: 0, started_at: mockAt(0, 10) });
  return ok({ run_id: id, id, status: 'running', demo: true });
});
route(R('/api/analysis/chain/runs'), ['GET'], ({ s }) => ok({
  runs: [...s.chains.values()].map((c) => ({ run_id: c.id, id: c.id, question: c.question, market: c.market, status: c.status, decision_type: 'selection_go_no_go', keyword: chainKeyword(c.question), verdict: c.status === 'completed' ? 'go' : null, verdict_label: c.status === 'completed' ? '建议入场（演示）' : null, created_at: c.started_at })),
  demo: true,
}));
route(R('/api/analysis/chain/(.+)'), ['GET'], ({ s }, m) => {
  const c = s.chains.get(decodeURIComponent(m[1]));
  if (!c) return notFound('链条运行不存在（演示数据中无此运行）');
  if (c.status === 'running') {
    c.polls += 1;
    if (c.polls >= 3) c.status = 'completed';
  }
  return ok(chainRunView(s, c));
});
route(R('/api/analysis/(.+)/trace'), ['GET'], ({ s }, m) => {
  const a = s.analyses.get(decodeURIComponent(m[1]));
  if (!a) return notFound('分析不存在（演示数据中无此分析）');
  return ok({ analysis_id: a.id, events: analysisTrace(a.id), demo: true });
});
route(R('/api/analysis/(.+)/followup'), ['POST'], ({ s, body }, m) => {
  const a = s.analyses.get(decodeURIComponent(m[1]));
  if (!a) return notFound('分析不存在（演示数据中无此分析）');
  return ok({
    analysis_id: a.id, question: String(body.question ?? '演示追问'),
    answer: `演示回答（Mock）：基于当前演示证据，结论维持 go；敏感度现算显示退货率升至 ${mockReturnFlipPct(a.question)}% 以上结论翻转为 Watch，届时需重新评估备货量。`,
    evidence_ids: a.evidence.map((e: AnyRec) => e.id), confidence: 0.59, demo: true,
  });
});
route(R('/api/analysis/(.+)'), ['GET'], ({ s }, m) => {
  const a = s.analyses.get(decodeURIComponent(m[1]));
  return a ? ok(a) : notFound('分析不存在（演示数据中无此分析）');
});
route(R('/api/loop/analysis/start'), ['POST'], ({ s, body }) => {
  const id = nextId('mock-loop');
  s.loops.set(id, { id, question: String(body.question ?? '演示循环分析问题'), market: String(body.market ?? '宠物用品'), status: 'running', polls: 0, started_at: mockAt(0, 10), budget_cny: Number(body.budget_cny ?? 1) });
  return ok({ run_id: id, status: 'running', demo: true });
});
route(R('/api/loop/runs/(.+)'), ['GET'], ({ s }, m) => {
  const loop = s.loops.get(decodeURIComponent(m[1]));
  if (!loop) return notFound('循环运行不存在（演示数据中无此运行）');
  const allRounds = loopRounds(loop.question);
  if (loop.status === 'running') {
    loop.polls += 1;
    if (loop.polls >= allRounds.length) loop.status = 'completed';
  }
  const visible = Math.min(loop.polls, allRounds.length);
  const completed = loop.status === 'completed';
  const rounds = allRounds.slice(0, Math.max(visible, completed ? allRounds.length : 0));
  const lastBudget = rounds.length ? rounds[rounds.length - 1].budget : null;
  return ok({
    run_id: loop.id, task_kind: 'loop_analysis', question: loop.question, status: loop.status,
    mode: 'rule', stop_reason: completed ? 'sufficient' : null,
    steps: lastBudget?.steps_used ?? 0, max_steps: 12,
    cost_cny: lastBudget?.cost_cny ?? 0, cost_cap_cny: loop.budget_cny,
    rounds,
    conclusion: completed ? {
      verdict: 'go', verdict_label: '建议 go（演示）',
      conclusion: `演示结论（Mock）：证据充足，宠物智能喂食器 Pro 建议上架并备货 300 台；敏感度现算退货率升至 ${mockReturnFlipPct(loop.question)}% 时结论翻转，届时复评。`,
      confidence: { score: 0.59, level: '中', calibrated_score: 0.59 },
      gate: { passed: true, reasons: [] },
      loop: { mode_label: '规则版循环（演示）', within_budget: true, degraded: false, degrade_reason: null },
    } : null,
    gate: completed ? { passed: true, reasons: [] } : null, error: null, is_demo: true,
  });
});

// ---------------------------------------------------------------- 开店流水线/上架物料
route(R('/api/pipeline/start'), ['POST'], ({ s, body }) => {
  const id = nextId('mock-pipe');
  const pipeline: MockPipeline = {
    id, category: String(body.category ?? body.product_name ?? '宠物智能喂食器'), market: String(body.market ?? 'both'),
    budget: Number(body.budget_cny ?? body.budget ?? 10000), status: 'awaiting_approval', current_stage: 'selection', daysAgo: 0,
    stages: ['selection', 'sourcing', 'profit', 'listing', 'launch', 'calendar'].map((key) => ({ key, status: key === 'selection' ? 'awaiting_approval' : 'pending' })),
    gates: [
      { key: 'selection_go', label: '选品 Go 审批', status: 'pending' },
      { key: 'listing_final', label: 'Listing 定稿审批', status: 'pending' },
      { key: 'launch_plan', label: '开店计划审批', status: 'pending' },
    ],
  };
  advancePipeline(pipeline);
  s.pipelines.unshift(pipeline);
  return ok(pipelineView(pipeline));
});
route(R('/api/pipeline/(.+)/export'), ['GET'], ({ s }, m) => {
  const p = s.pipelines.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('流水线不存在（演示数据中无此流水线）');
  return textOk(`# 开店计划（演示数据）\n\n品类：${p.category}\n商品：${p.category}\n状态：${p.status}\n当前阶段：${p.current_stage}\n\n（演示数据 Mock，本地生成）\n`);
});
route(R('/api/pipeline/(.+)/approve'), ['POST'], ({ s, body }, m) => {
  const p = s.pipelines.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('流水线不存在（演示数据中无此流水线）');
  const gate = p.gates.find((g) => g.key === String(body.gate ?? '') && g.status === 'pending');
  if (gate) {
    gate.status = body.approve === false ? 'rejected' : 'approved';
        if (body.approve === false) p.status = 'blocked';
    else advancePipeline(p);
  }
  return ok(pipelineView(p));
});
route(R('/api/pipeline/(.+)/advance'), ['POST'], ({ s }, m) => {
  const p = s.pipelines.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('流水线不存在（演示数据中无此流水线）');
  advancePipeline(p);
  return ok(pipelineView(p));
});
route(R('/api/pipeline/(.+)'), ['GET'], ({ s }, m) => {
  const p = s.pipelines.find((x) => x.id === decodeURIComponent(m[1]));
  return p ? ok(pipelineView(p)) : notFound('流水线不存在（演示数据中无此流水线）');
});
function makeMaterial(s: Store, params: AnyRec): AnyRec {
  const id = nextId('mock-mat');
  const material = buildListingMaterial(id, params);
  s.materials.set(id, material);
  return material;
}
route(R('/api/listing/materials/from-selection'), ['POST'], ({ s, body }) => {
  const candidates = selectionCandidates(String(body.keyword ?? '宠物'));
  const candidate = candidates.find((c) => c.id === body.candidate_id) ?? candidates[0];
  const material = makeMaterial(s, { product_name: candidate?.name ?? String(body.product_name ?? '宠物智能喂食器 Pro'), category: candidate?.category ?? '宠物用品', price_cny: candidate?.price_cny ?? 299, candidate_id: candidate?.id });
  return ok(material);
});
route(R('/api/listing/materials'), ['POST'], ({ s, body }) => {
  const material = makeMaterial(s, body);
  return ok(material);
});
route(R('/api/listing/materials/(.+)/export'), ['GET'], ({ s }, m) => {
  const material = s.materials.get(decodeURIComponent(m[1]));
  if (!material) return notFound('物料不存在（演示数据中无此物料）');
  return textOk(`# ${material.title_cn}\n\n${material.title_en}\n\n## 卖点\n${material.selling_points.map((x: string) => `- ${x}`).join('\n')}\n\n## 详情\n${material.detail_sections.map((d: AnyRec) => `### ${d.heading}\n${d.body}`).join('\n\n')}\n\n（演示数据 Mock，本地生成）\n`);
});
route(R('/api/listing/materials/(.+)/versions'), ['GET'], ({ s }, m) => {
  const material = s.materials.get(decodeURIComponent(m[1]));
  if (!material) return notFound('物料不存在（演示数据中无此物料）');
  return ok({ versions: material.versions, versions_status: material.versions_status, versions_note: material.versions_note, demo: true });
});
route(R('/api/listing/materials/(.+)'), ['GET'], ({ s }, m) => {
  const material = s.materials.get(decodeURIComponent(m[1]));
  return material ? ok(material) : notFound('物料不存在（演示数据中无此物料）');
});
route(R('/api/listing/materials/(.+)'), ['PUT'], ({ s, body }, m) => {
  const material = s.materials.get(decodeURIComponent(m[1]));
  if (!material) return notFound('物料不存在（演示数据中无此物料）');
  Object.assign(material, body, { id: material.id, edited: true });
  return ok(material);
});
route(R('/api/listing/quality/evaluate'), ['POST'], ({ body }) => ok({
  score: 88, passed: true,
  dimensions: [
    { key: 'title', label: '标题', score: 90, note: '核心词齐全（演示）' },
    { key: 'selling_points', label: '卖点', score: 86, note: '五条卖点覆盖主要场景（演示）' },
    { key: 'compliance', label: '合规', score: 92, note: '未发现违禁表述（演示）' },
  ],
  suggestions: ['补充夜间模式噪音说明以降低退货（演示建议）'], demo: true, title: String(body.title_cn ?? ''),
}));
route(R('/api/listing/rules/check'), ['POST'], ({ body }) => {
  const text = `${String(body.title_cn ?? '')}${String(body.detail ?? '')}`;
  const banned = ['第一', '最', '绝对', '国家级'].filter((w) => text.includes(w));
  return ok({
    hits: banned.map((w) => ({ rule: `违禁词「${w}」`, severity: 'medium', snippet: w, suggestion: '替换为客观表述（演示建议）' })),
    passed: banned.length === 0, total: banned.length, demo: true, note: '演示数据（Mock）：规则检查为展示用演示结果',
  });
});

// ---------------------------------------------------------------- 平台/治理/任务等扩展域
const extraState: AnyRec = {
  sources: clone(SOURCES),
  mcpServers: clone(MCP_SERVERS),
  skills: clone(SKILLS),
  prompts: clone(PROMPTS),
  workflows: clone(WORKFLOWS),
  agents: clone(AGENTS),
  prefs: { theme: 'light', language: 'zh-CN', timezone: 'Asia/Shanghai', density: 'comfortable', notify_channel: 'in_app', demo: true },
  brand: { site_name: '爪爪优选宠物用品店（演示）', logo_text: '爪爪优选', theme_color: '#2563eb', slogan: '演示店铺 · 宠物智能用品精选' },
  securityPolicy: { login_fail_limit: 5, login_lock_seconds: 900, password_min_length: 8, password_require_letter_digit: true, session_ttl_hours: 24, ip_whitelist_enabled: false, ip_whitelist: [] as string[], anomaly_alert_enabled: true, anomaly_fail_threshold: 10, sensitive_confirm_enabled: true },
  departments: [
    { id: 'dept-ops', name: '运营部', member_count: 2, description: '商品、订单与营销运营（演示）' },
    { id: 'dept-support', name: '客服部', member_count: 1, description: '客服工单与售后处理（演示）' },
    { id: 'dept-product', name: '商品部', member_count: 1, description: '选品、库存与上架物料（演示）' },
  ],
  roles: [
    { id: 'role-admin', name: '管理员', description: '全部治理权限（演示）', permissions: ['users:write', 'costs:write', 'policies:write', 'models:write', 'audit:read'] },
    { id: 'role-operator', name: '运营', description: '日常运营权限（演示）', permissions: ['orders:read', 'products:write', 'support:approve', 'reports:read'] },
  ],
  terminals: [] as AnyRec[],
  publications: [
    { id: 'mock-pub-01', slug: 'demo-weekly-review', kind: 'report', kind_label: '经营周报', title: '演示经营周报', status: 'published', expired: false, expires_at: mockAt(-7, 10), views: 42, created_by: 'admin', created_at: mockAt(1, 10), share_path: '/share/demo-weekly-review' },
    { id: 'mock-pub-02', slug: 'demo-hotspot-brief', kind: 'hotspot', kind_label: '热点日报', title: '演示热点日报', status: 'draft', expired: false, expires_at: null, views: 0, created_by: 'operator', created_at: mockAt(0, 8), share_path: '/share/demo-hotspot-brief' },
  ],
  quotas: [
    { scope_type: 'user', scope_id: 'admin', monthly_calls: 2000, monthly_tokens: 2000000, monthly_cost_cny: 200, over_action: 'warn', over_action_label: '超额提醒' },
    { scope_type: 'user', scope_id: 'operator', monthly_calls: 1000, monthly_tokens: 1000000, monthly_cost_cny: 100, over_action: 'throttle', over_action_label: '超额限速' },
  ],
  webhooks: [
    { id: 1, name: '演示审批回调', url: 'https://example.com/demo/webhook', event: 'approval.created', events: ['approval.created'], secret_prefix: 'mock••••demo', enabled: true, status: 'enabled', created_at: mockAt(3, 10), last_status: '演示：未真实发送', last_result: '演示：未真实发送' },
  ],
  tokens: [
    { id: 1, name: '演示只读令牌', masked: 'mock••••demo', scopes: ['read'], created_by: 'admin', created_at: mockAt(5, 10), expires_at: mockAt(-25, 10), last_used_at: mockAt(0, 9), status: 'active', status_label: '有效（演示）' },
  ],
  shopSettings: { shop_name: '爪爪优选宠物用品店（演示）', shop_intro: '演示店铺：宠物智能用品与日用品', contact_email: 'demo@demo.local', service_hours: '09:00-21:00', default_carrier: '中通快递', return_address: '演示退货地址（展示用）', auto_reply_enabled: true, low_stock_alert_enabled: true },
  tcSuites: [
    { id: 'suite-analysis', label: '深度分析专家套件', description: '调查计划、证据、专家与 Critic 质疑（演示）', loop_kind: 'analysis', agents: ['Supervisor', 'Scout', 'Selector', 'Critic'], skills: ['selection-scoring'], tools: ['analyze_selection', 'search_hotspots'], model_route: 'mock', enabled: true, is_preset: true },
    { id: 'suite-selection', label: '选品决策套件', description: '候选评分、利润测算与结论门禁（演示）', loop_kind: 'selection', agents: ['Scout', 'Selector', 'Critic'], skills: ['selection-scoring', 'price-watch'], tools: ['analyze_selection', 'calc_profit'], model_route: 'mock', enabled: true, is_preset: true },
    { id: 'suite-support', label: '客服处理套件', description: '工单分诊、政策匹配与草稿批准（演示）', loop_kind: 'support', agents: ['Support', 'Critic'], skills: ['support-triage'], tools: ['triage_ticket'], model_route: 'mock', enabled: true, is_preset: true },
    { id: 'suite-office', label: '办公效率套件', description: '报告、表格、纪要与问答（演示）', loop_kind: 'office', agents: ['Reporter'], skills: ['weekly-review'], tools: ['query_orders'], model_route: 'mock', enabled: true, is_preset: false },
  ],
  tcTemplates: [
    { id: 'tpl-selection-go', label: '选品 Go/No-Go', suite_id: 'suite-selection', instruction_hint: '评估候选商品是否值得上架', scaffold: '目标：{{keyword}}；预算：{{budget}}；输出结论与证据' },
    { id: 'tpl-weekly', label: '经营周报', suite_id: 'suite-office', instruction_hint: '汇总近 7 天经营数据', scaffold: '汇总订单、类目毛利与下周动作' },
    { id: 'tpl-support', label: '客服草稿复核', suite_id: 'suite-support', instruction_hint: '复核待批准客服草稿', scaffold: '逐条检查政策引用与语气' },
  ],
  tcTasks: [] as AnyRec[],
  tcImports: [
    { id: 'mock-skill-import-01', name: 'demo-price-watch', version: '0.1.0', status: 'pending', review: { passed: true, checks: [{ name: '结构检查', passed: true, detail: '演示检查通过' }, { name: '工具检查', passed: true, detail: '仅声明演示工具' }, { name: '安全检查', passed: true, detail: '未发现真实密钥' }] }, created_at: mockAt(1, 11) },
  ],
  tcSchedules: [
    { id: 'mock-schedule-01', name: '每日热点日报', instruction: '生成今日热点日报并给出可执行动作', suite_id: 'suite-analysis', suite_label: '深度分析专家套件', template_id: 'tpl-weekly', period_kind: 'daily', period: '07:30', period_label: '每日 07:30', push_channel: 'in_app', enabled: true, last_run_at: mockAt(0, 7, 30), last_status: 'completed', last_task_id: 'mock-task-01', next_run_at: mockAt(-1, 7, 30), run_count: 12, success_count: 12, fail_count: 0, scheduler_sync: { registered: true, reason: '演示调度已登记' } },
    { id: 'mock-schedule-02', name: '每周经营复盘', instruction: '生成经营周复盘', suite_id: 'suite-office', suite_label: '办公效率套件', template_id: 'tpl-weekly', period_kind: 'weekly', period: '周一 09:00', period_label: '每周一 09:00', push_channel: 'in_app', enabled: true, last_run_at: mockAt(2, 9), last_status: 'completed', last_task_id: 'mock-task-02', next_run_at: mockAt(-5, 9), run_count: 3, success_count: 3, fail_count: 0, scheduler_sync: { registered: true, reason: '演示调度已登记' } },
  ],
  tcRuns: [] as AnyRec[],
  imBindings: [
    { id: 'mock-im-binding-01', platform: 'dingtalk', channel_id: 'demo-group', channel_name: '演示运营群', suite_id: 'suite-support', suite_label: '客服处理套件', owner_sender_id: 'demo-owner', allowed_users: ['demo-owner'], require_mention: true, approval_mode: 'card', enabled: true, adapter: 'mock', adapter_note: '演示适配器，不真实连接' },
  ],
  imEvents: [
    { id: 'mock-im-event-01', platform: 'dingtalk', channel_id: 'demo-group', sender_id: 'demo-owner', sender_name: '演示运营', text: '复核今天的客服草稿', kind: 'task', task_id: 'mock-task-01', detail: '演示事件已本地模拟', created_at: mockAt(0, 9) },
  ],
  imOutbox: [
    { id: 'mock-im-out-01', platform: 'dingtalk', channel_id: 'demo-group', task_id: 'mock-task-01', kind: 'approval_card', payload: { title: '客服草稿待批准（演示）' }, status: 'queued_demo', adapter: 'mock', created_at: mockAt(0, 9, 1) },
  ],
  officeOutputs: [
    { id: 'mock-office-out-01', title: '演示经营周报摘要', status: 'pending', content: '本周宠物用品类目毛利居首，猫砂盆需关注退货率（演示）。', created_at: mockAt(0, 10) },
    { id: 'mock-office-out-02', title: '演示热点动作清单', status: 'approved', content: '喂食器加码、湿巾组合装促销、猫砂盆补充噪音说明（演示）。', created_at: mockAt(0, 8) },
  ],
  officeActions: [
    { id: 'mock-office-act-01', title: '补充猫砂盆详情页噪音说明', owner: '演示运营', status: 'pending', due: mockDateStr(-1) },
    { id: 'mock-office-act-02', title: '复核猫抓板补货单', owner: '演示商品', status: 'doing', due: mockDateStr(0) },
  ],
  officeReports: new Map<string, AnyRec>(),
  officeDecks: new Map<string, AnyRec>(),
  officeSheets: new Map<string, AnyRec>(),
  officeMinutes: new Map<string, AnyRec>(),
  notifyDeliveries: [
    { id: 'mock-delivery-01', event_kind: 'approval.created', platform: 'slack', status: 'skipped', attempts: 0, max_attempts: 3, next_retry_at: null, last_error_zh: '演示：平台未配置，未真实发送', category_zh: '未配置', task_id: 'mock-task-01', created_at: mockAt(0, 9), updated_at: mockAt(0, 9) },
    { id: 'mock-delivery-02', event_kind: 'report.daily', platform: 'email', status: 'sent', attempts: 1, max_attempts: 3, next_retry_at: null, last_error_zh: '', category_zh: '演示发送', task_id: 'mock-task-02', created_at: mockAt(0, 7, 35), updated_at: mockAt(0, 7, 35) },
  ],
  notifyInbound: [
    { platform: 'dingtalk', event_type: 'approval.callback', task_id: 'mock-task-01', decision: 'approved', actor: '演示运营', handled: true, detail: '演示回调已本地模拟处理', created_at: mockAt(0, 9, 5) },
  ],
  pmLinks: [
    { id: 'mock-pm-link-01', platform: 'notion', action_id: 'mock-task-01', action_kind: 'support', action_kind_label: '客服处理', title: '复核客服草稿（演示）', external_id: 'demo-notion-page', external_url: 'https://example.com/demo/notion', project_id: 'demo-project', station_status: 'pending', station_status_label: '待批准', external_status: '进行中（演示）', created_at: mockAt(0, 9), last_synced_at: mockAt(0, 9, 5) },
  ],
  pmLogs: [
    { id: 'mock-pm-log-01', platform: 'notion', action: 'sync', link_id: 'mock-pm-link-01', ok: true, detail: '演示同步完成，未真实请求外部平台', error: '', attempts: 1, target: 'demo-project', created_at: mockAt(0, 9, 5) },
  ],
  versionAssets: [] as AnyRec[],
  versionApprovals: [] as AnyRec[],
  modelRoutes: { selection: 'mock', support: 'mock', analysis: 'mock', hotspot: 'mock', listing: 'mock', review: 'mock' },
};
extraState.tcTasks = [
  { id: 'mock-task-01', title: '复核今日客服草稿', instruction: '复核待批准客服草稿并给出处理建议', template_id: 'tpl-support', suite_id: 'suite-support', route: { suite_id: 'suite-support', suite_label: '客服处理套件', template_id: 'tpl-support', matched_rule: '客服关键词', route_source: 'rule', llm_used: false, llm_note: '演示路由', confidence: 0.92, fallback_note: '', loop_kind: 'support', agents: ['Support', 'Critic'], skills: ['support-triage'], disabled_skills: [], tools: ['triage_ticket'] }, status: 'completed', loop_run_id: 'mock-run-04', result: { verdict: 'needs_approval', verdict_label: '待人工批准', conclusion: '4 条草稿待批准（演示）', loop_run_id: 'mock-run-04', loop_status: 'awaiting_approval', mode: 'mock_demo', stop_reason: 'approval_gate', steps: [], evidence_count: 4, gate_passed: true, gate_reasons: [], draft_excerpt: '演示草稿摘要', ticket_id: 'MOCK-TKT-01', requires_approval: true, approval_note: '演示模式：批准后本地模拟' }, approval_status: 'pending', source: 'manual', created_by: 'operator', created_at: mockAt(0, 9), finished_at: mockAt(0, 9, 2), error: null, attachments: [] },
  { id: 'mock-task-02', title: '生成经营周报', instruction: '汇总近 7 天订单与类目毛利', template_id: 'tpl-weekly', suite_id: 'suite-office', route: { suite_id: 'suite-office', suite_label: '办公效率套件', template_id: 'tpl-weekly', matched_rule: '周报模板', route_source: 'template', llm_used: false, llm_note: '演示路由', confidence: 0.88, fallback_note: '', loop_kind: 'office', agents: ['Reporter'], skills: ['weekly-review'], disabled_skills: [], tools: ['query_orders'] }, status: 'completed', loop_run_id: 'mock-run-05', result: { verdict: 'go', verdict_label: '已完成', conclusion: '周报已生成（演示）', loop_run_id: 'mock-run-05', loop_status: 'completed', mode: 'mock_demo', stop_reason: 'completed', steps: [], evidence_count: 24, gate_passed: true, gate_reasons: [], draft_excerpt: '演示周报摘要', ticket_id: null, requires_approval: false, approval_note: '' }, approval_status: 'approved', source: 'schedule', created_by: 'admin', created_at: mockAt(2, 9), finished_at: mockAt(2, 9, 5), error: null, attachments: [] },
];
extraState.tcRuns = [
  { id: 'mock-schedule-run-01', schedule_id: 'mock-schedule-01', task_id: 'mock-task-01', status: 'completed', detail: '演示运行完成', started_at: mockAt(0, 7, 30), finished_at: mockAt(0, 7, 32) },
];

function bodyStr(body: AnyRec, key: string, fallback = ''): string { return String(body[key] ?? fallback); }
function bodyNum(body: AnyRec, key: string, fallback = 0): number { const n = Number(body[key]); return Number.isFinite(n) ? n : fallback; }
function csvText(headers: string[], rows: Array<Array<string | number>>): string {
  const esc = (v: string | number) => `"${String(v).replaceAll('"', '""')}"`;
  return [headers.map(esc).join(','), ...rows.map((r) => r.map(esc).join(','))].join('\n') + '\n';
}
function usageAgg(calls: number, tokensIn: number, tokensOut: number, costCny: number): AnyRec {
  return { calls, tokens_in: tokensIn, tokens_out: tokensOut, tokens: tokensIn + tokensOut, cost_cny: Math.round(costCny * 10000) / 10000, cost_usd: Math.round(costCny / 7.2 * 10000) / 10000 };
}
function connectorStatusView(): AnyRec {
  const connectors = CONNECTORS.map((c) => ({ ...c, last_result: c.configured ? { ok: true, detail: '演示连接器状态' } : null }));
  return {
    connectors,
    configured_count: connectors.filter((c: AnyRec) => c.configured).length,
    total: connectors.length,
    url_approval_enabled: false,
    domestic_mcp: extraState.mcpServers.map((m: AnyRec) => ({ id: m.id, name: m.name, status: m.status, env: null, tools: TOOLS.filter((t) => t.server_id === m.id).map((t) => t.name), apply: '演示数据：真实模式按平台文档配置', verified: '演示' })),
    pending_approvals: totalPendingApprovals(getStore().tickets, getStore().priceProposals as typeof PRICE_PROPOSALS, getStore().pipelines, getStore().runs),
    demo: true,
  };
}
function chainHealthView(): AnyRec {
  return {
    checked_at: new Date().toISOString(), ok: true, demo: true,
    checks: {
      bridge: { ok: true, source_healthy: true, latency_ms: 42, note: '演示数据（Mock）：源头健康示意' },
      tools: { ok: true, registered: 12, smoke: { ok: true, latency_ms: 18, detail: '冒烟调用成功（演示）' } },
      last_run: { ok: true, has_run: true, status: 'completed', stop_reason: 'sufficient', steps: 4, created_at: new Date().toISOString() },
      llm: { ok: true, mode_label: '演示模式（Mock）', executor: 'mock' },
    },
  };
}

function llmStatusView(): AnyRec {
  return { enabled: true, mode: 'llm', mode_label: '演示模式（Mock）', provider: 'mock', model: '演示模型（Mock）', base_url: null, max_cost_cny_per_run: 5, timeout_s: 60, max_retries: 1, gateway: 'mock', fallbacks: [], missing: [], note: '演示数据（Mock）：不调用真实模型' };
}
function auditView(a: AnyRec): AnyRec {
  return { id: a.id, actor: a.actor, role: a.role, action: a.action, target_type: a.target_type, target_id: a.target_id, detail: a.detail, ip: a.ip, request_id: a.request_id, created_at: a.created_at, sensitive: ['reset_password', 'user_disable', 'backup_restore'].includes(a.action) };
}
function userView(u: AnyRec): AnyRec {
  return { id: u.id, username: u.username, email: u.email, role: u.role, is_active: u.is_active, is_superuser: u.is_superuser, created_at: u.created_at, last_login_at: u.last_login_at ?? mockAt(0, 8), demo: true };
}
function findUser(s: Store, id: string): AnyRec | undefined { return s.users.find((u) => String(u.id) === id || u.username === decodeURIComponent(id)); }

route(R('/api/knowledge/playbooks'), ['GET'], ({ s, q }) => {
  const kw = (q.get('q') ?? '').toLowerCase(); const scene = q.get('scene') ?? ''; const market = q.get('market') ?? '';
  const items = s.playbooks.filter((p) => (!kw || `${p.title} ${p.scene}`.toLowerCase().includes(kw)) && (!scene || p.scene === scene) && (!market || p.market === market || p.market === '通用'));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/knowledge/import'), ['POST'], ({ s, body }) => {
  const item = { id: nextId('mock-pb'), scene: bodyStr(body, 'scene', '选品'), title: bodyStr(body, 'title', '演示导入 Playbook'), steps: Array.isArray(body.steps) ? body.steps : ['演示步骤：先核对证据', '演示步骤：再给出动作'], source_url: bodyStr(body, 'source_url', 'https://example.com/demo/import'), source_type: '演示导入', market: bodyStr(body, 'market', '通用'), evidence: 'medium', origin: 'imported', is_demo: true };
  s.playbooks.unshift(item);
  return ok(item);
});
route(R('/api/eval/report'), ['GET'], () => ok(evalReport()));
route(R('/api/eval/trends'), ['GET'], () => ok({ points: evalTrends(), demo: true }));
route(R('/api/automation/logs'), ['GET'], () => ok({ items: AUTOMATION_LOGS, demo: true }));
route(R('/api/automation/proposals'), ['GET'], ({ s }) => ok({ items: s.proposals, proposals: s.proposals, demo: true }));
route(R('/api/automation/proposals/([^/]+)/decide'), ['POST'], ({ s, body }, m) => {
  const p = s.proposals.find((x) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('提案不存在（演示数据中无此提案）');
  p.status = body.decision === 'reject' || body.approve === false ? 'rejected' : 'approved';
  return demoOk({ id: p.id, status: p.status });
});
route(R('/api/automation/drift'), ['GET'], () => {
  const report = evalReport();
  return ok({
    thresholds: { hit_rate_drop: 0.05, citation_precision_drop: 0.04, recall_at_5_drop: 0.04 },
    latest_alerts: [{ metric: 'analysis.hit_rate', label: '分析命中率', prev: 0.81, now: report.suites.analysis.hit_rate, delta: -0.02, threshold: 0.05, critical_threshold: 0.1, severity: 'warn', reasons: ['演示数据：样本量偏小，波动在阈值内'] }],
    alert_summary: { total: 1, critical: 0, warn: 1 }, has_nightly_history: true, demo: true,
  });
});
route(R('/api/automation/proposals/gate-stats'), ['GET'], ({ s }) => {
  const byStatus: Record<string, number> = {};
  s.proposals.forEach((p) => { byStatus[p.status] = (byStatus[p.status] ?? 0) + 1; });
  const report = evalReport();
  return ok({ by_status: byStatus, gate_block_rule_distribution: { evidence_volume: 1, traceable_examples: 1, fix_specificity: 0, auto_eval_floor: 0, known_pattern: 1, no_duplicate_pending: 0, rejected_cooldown: 0, type_completeness: 0 }, auto_eval_floors: { recall_at_5: report.retrieval.recall_at_5, citation_precision: report.retrieval.citation_precision, top1_hit_rate: 0.78 }, demo: true });
});

route(R('/api/merchant/costs'), ['GET'], ({ s, q }) => {
  const platform = q.get('platform') ?? ''; const category = q.get('category') ?? '';
  const items = s.costs.filter((c) => (!platform || c.platform === platform) && (!category || c.category === category));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/merchant/costs/import'), ['POST'], ({ s, body }) => {
  const rows = Array.isArray(body.rows) ? body.rows : [];
  const configs = rows.slice(0, 5).map((r: AnyRec) => ({ id: nextId('mock-cost'), platform: r.platform ?? 'taobao', category: r.category ?? '宠物用品', product_key: r.product_key ?? '', purchase_cost_cny: r.purchase_cost_cny ?? null, shipping_cny: r.shipping_cny ?? 6, shipping_rate: null, platform_fee_rate: r.platform_fee_rate ?? 0.05, ad_rate: r.ad_rate ?? 0.08, return_rate: r.return_rate ?? 0.07, return_loss_rate: r.return_loss_rate ?? 0.3, supplier: r.supplier ?? '演示供应商', source: 'mock_demo', note: '演示导入·待确认', created_at: mockAt(0, 10), updated_at: mockAt(0, 10) }));
  s.costs.push(...configs);
  return ok({ imported: configs.length, skipped: Math.max(0, rows.length - configs.length), errors: [], configs, demo: true });
});
route(R('/api/merchant/costs'), ['POST'], ({ s, body }) => {
  const id = String(body.id ?? nextId('mock-cost'));
  const existing = s.costs.find((c) => c.id === id);
  const item = { ...(existing ?? {}), ...body, id, source: body.source ?? 'mock_demo', note: body.note ?? '演示默认·待确认', updated_at: mockAt(0, 10), created_at: existing?.created_at ?? mockAt(0, 10) };
  if (existing) Object.assign(existing, item); else s.costs.push(item);
  return ok(item);
});
route(R('/api/merchant/costs/([^/]+)'), ['DELETE'], ({ s }, m) => {
  const idx = s.costs.findIndex((c) => c.id === decodeURIComponent(m[1]));
  if (idx >= 0) s.costs.splice(idx, 1);
  return demoOk({ deleted: idx >= 0 });
});

route(R('/api/auth/users'), ['GET'], ({ s }) => ok({ items: s.users.map(userView), total: s.users.length, demo: true }));
route(R('/api/auth/users'), ['POST'], ({ s, body }) => {
  const id = Math.max(0, ...s.users.map((u) => Number(u.id) || 0)) + 1;
  const user = { id, username: bodyStr(body, 'username', `demo-user-${id}`), email: bodyStr(body, 'email', `demo${id}@demo.local`), role: bodyStr(body, 'role', 'operator'), is_active: true, is_superuser: false, created_at: mockAt(0, 10) };
  s.users.push(user);
  return ok({ id: user.id, username: user.username, role: user.role, demo: true, message: '演示模式：用户已本地模拟创建' });
});
function patchUser(s: Store, id: string, body: AnyRec): MockResponse {
  const u = findUser(s, id);
  if (!u) return notFound('用户不存在（演示数据中无此用户）');
  if (body.role) u.role = String(body.role);
  if (body.email) u.email = String(body.email);
  if (typeof body.is_active === 'boolean') u.is_active = body.is_active;
  if (typeof body.disabled === 'boolean') u.is_active = !body.disabled;
  return ok(userView(u));
}
route(R('/api/auth/users/([^/]+)'), ['PATCH', 'PUT'], ({ s, body }, m) => patchUser(s, m[1], body));
route(R('/api/accounts/users/([^/]+)'), ['PATCH', 'PUT'], ({ s, body }, m) => patchUser(s, m[1], body));
route(R('/api/accounts/users/([^/]+)/reset-password'), ['POST'], ({ s }, m) => {
  const u = findUser(s, m[1]);
  if (!u) return notFound('用户不存在（演示数据中无此用户）');
  return ok({ reset: true, username: u.username, demo: true, message: '演示模式：未真实重置密码' });
});
route(R('/api/accounts/settings/registration'), ['GET'], ({ s }) => ok({ registration_enabled: s.registrationEnabled, source: 'mock_demo', updated_by: mockUsername(), updated_at: mockAt(0, 10), demo: true }));
route(R('/api/accounts/settings/registration'), ['PUT', 'POST'], ({ s, body }) => { s.registrationEnabled = body.registration_enabled !== false && body.enabled !== false; return ok({ registration_enabled: s.registrationEnabled, source: 'mock_demo', updated_by: mockUsername(), updated_at: mockAt(0, 10), demo: true }); });
route(R('/api/audit/logs'), ['GET'], ({ q }) => {
  const action = q.get('action') ?? ''; const actor = q.get('actor') ?? ''; const limit = Math.max(1, Number(q.get('limit') ?? 50) || 50);
  const items = AUDIT_LOGS.map(auditView).filter((a) => (!action || a.action === action) && (!actor || a.actor === actor)).slice(0, limit);
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/admin/backups'), ['GET'], ({ s }) => ok({ items: s.backups, keep: 7, demo: true }));
route(R('/api/admin/backups'), ['POST'], ({ s }) => {
  const item = { id: Math.max(0, ...s.backups.map((b) => Number(b.id) || 0)) + 1, filename: `mock-backup-demo-${Date.now()}.sqlite3`, size_bytes: 2500000, kind: 'manual', created_at: mockAt(0, 10), note: '演示备份（展示用）', exists: true };
  s.backups.unshift(item);
  return ok(item);
});
route(R('/api/admin/backups/restore'), ['POST'], () => demoOk({ restored: true, message: '演示模式：未真实恢复备份' }));
route(R('/api/llm/status'), ['GET'], () => ok(llmStatusView()));
route(R('/api/observability/chain-health'), ['GET'], () => ok(chainHealthView()));
route(R('/api/observability/chain-health/run'), ['POST'], () => ok(chainHealthView()));
route(R('/api/llm/costs'), ['GET'], ({ q }) => {
  const limit = Math.max(1, Number(q.get('limit') ?? 50) || 50);
  const summary = llmCostsSummary(LLM_COST_ENTRIES.slice(0, limit));
  return ok({ ...summary, demo: true });
});
route(R('/api/platform/limits'), ['GET'], () => ok({ demo: true, notice: DEMO_NOTE, max_cost_cny_per_run: 5, max_cost_cny_per_day: 50, max_tokens_per_run: 120000, max_tool_calls_per_run: 40, max_loop_rounds: 6, rate_limit_per_minute: 60, approval_required_for_send: true, switches: { hotspot_scan: true, nightly_eval: true, evolution: true } }));
route(R('/api/sources'), ['GET'], () => ok({ items: extraState.sources, total: extraState.sources.length, demo: true }));
route(R('/api/sources/import'), ['POST'], ({ body }) => {
  const item = { id: nextId('mock-src'), name: bodyStr(body, 'name', '演示导入数据源'), platform: bodyStr(body, 'platform', 'csv'), tier: 'A', method: '演示导入', status: 'available', health_status: 'connected', last_checked: mockAt(0, 10), last_success_at: mockAt(0, 10), last_count: 0, ttl_minutes: 60, detail: '演示数据：导入源（展示用）', is_demo: true };
  extraState.sources.push(item);
  return ok(item);
});
function refreshSource(id?: string): AnyRec {
  const list = id ? extraState.sources.filter((x: AnyRec) => x.id === decodeURIComponent(id)) : extraState.sources;
  list.forEach((x: AnyRec) => { if (x.health_status === 'connected') { x.last_checked = mockAt(0, 10); x.last_success_at = mockAt(0, 10); x.last_count = (x.last_count ?? 0) + 1; } });
  return { refreshed: list.length, items: list, demo: true, note: '演示模式：数据源刷新已本地模拟' };
}
route(R('/api/sources/refresh'), ['POST'], () => ok(refreshSource()));
route(R('/api/sources/([^/]+)/refresh'), ['POST'], (_ctx, m) => ok(refreshSource(m[1])));
route(R('/api/connectors/status'), ['GET'], () => ok(connectorStatusView()));

// ---------------------------------------------------------------- Agent 平台（MCP/Skill/Agent/工具/提示词/工作流）
function toolView(t: AnyRec): AnyRec {
  const server = extraState.mcpServers.find((m: AnyRec) => m.id === t.server_id);
  const errorRate = t.call_count ? Math.round((t.error_count / t.call_count) * 10000) / 10000 : 0;
  return {
    ...t,
    id: t.name,
    input_schema: t.input_schema ?? { type: 'object', properties: { query: { type: 'string', description: '演示参数' } } },
    source: 'mock_demo', enabled: t.enabled !== false, authorized: true,
    server_status: server?.status ?? 'connected', server_enabled: server?.enabled !== false,
    error_rate: errorRate, last_called_at: t.call_count ? mockAt(0, 9) : null,
    health: t.executable ? 'healthy' : 'needs_config', stats_note: '演示统计（Mock）',
  };
}
function serverView(m: AnyRec): AnyRec {
  const tools = TOOLS.filter((t) => t.server_id === m.id).map(toolView);
  return { ...m, tool_count: tools.length, tools, env: m.env ?? {}, env_names: m.env_names ?? [], tools_note: '演示数据（Mock）：工具清单为展示用', apply: '演示数据：真实模式按平台文档配置' };
}
function skillView(sk: AnyRec): AnyRec {
  return {
    ...sk,
    prompt_points: sk.prompt_points ?? ['先核对证据来源', '结论必须带置信度与边界', '发送类动作必须人工批准'],
    eval_cases: sk.eval_cases ?? [{ name: '演示黄金案例', input: '演示输入', expected: '演示期望输出' }],
    input_schema: sk.input_schema ?? { type: 'object', properties: { instruction: { type: 'string' } } },
    output_schema: sk.output_schema ?? { type: 'object', properties: { conclusion: { type: 'string' }, confidence: { type: 'number' } } },
    schema_source: 'mock_demo', error: sk.error ?? null,
  };
}
function agentPlatformView(a: AnyRec): AnyRec {
  const toolsByAgent: Record<string, string[]> = { Supervisor: ['request_approval', 'query_orders'], Scout: ['search_hotspots', 'query_orders'], Trend: ['search_hotspots'], Brand: ['search_hotspots'], Selector: ['analyze_selection', 'calc_profit'], Support: ['triage_ticket'], Reporter: ['query_orders', 'query_inventory'], Critic: ['analyze_selection'], Listing: ['generate_listing'] };
  const tools = toolsByAgent[a.id] ?? [];
  return {
    id: a.id, role: a.role, responsibilities: a.responsibilities, service_capabilities: a.service_capabilities,
    default_tools: tools, tools, tools_configured: true, model_pref: '演示模型（Mock）', current_version: 'mock-v1',
    config_updated_at: mockAt(1, 10), config_updated_by: 'admin',
    model_routing: { provider: 'mock', model: '演示模型（Mock）', scene: a.domain, fallback: '演示规则模式' },
    domain: a.domain, domain_label: a.domain_label, demo: true,
  };
}
function promptView(p: AnyRec): AnyRec {
  return { ...p, created_by: p.created_by ?? 'admin', updated_by: p.updated_by ?? 'admin', created_at: p.created_at ?? mockAt(6, 10) };
}
function workflowView(w: AnyRec): AnyRec {
  return { ...w, schedule: w.schedule ?? null, last_run: { id: `mock-wf-run-${w.id}`, status: 'completed', started_at: mockAt(0, 8), finished_at: mockAt(0, 8, 5), summary: '演示运行完成' } };
}
route(R('/api/platform/mcp/servers'), ['GET'], ({ q }) => {
  const kw = (q.get('q') ?? '').toLowerCase(); const status = q.get('status') ?? '';
  const items = extraState.mcpServers.map(serverView).filter((m: AnyRec) => (!kw || `${m.name} ${m.id}`.toLowerCase().includes(kw)) && (!status || m.status === status));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/platform/mcp/servers'), ['POST'], ({ body }) => {
  const item = { id: bodyStr(body, 'id', nextId('mock-mcp')), name: bodyStr(body, 'name', '演示 MCP 服务'), kind: bodyStr(body, 'kind', 'connector'), status: 'needs_config', detail: '演示数据：新建 MCP 需在真实模式配置', enabled: false, transport: bodyStr(body, 'transport', 'http'), source: 'mock_demo' };
  extraState.mcpServers.push(item);
  return ok(serverView(item));
});
route(R('/api/platform/mcp/servers/([^/]+)/tools/([^/]+)/toggle'), ['POST'], ({ body }, m) => {
  const tool = TOOLS.find((t) => t.name === decodeURIComponent(m[2]) && t.server_id === decodeURIComponent(m[1]));
  if (!tool) return notFound('工具不存在（演示数据中无此工具）');
  tool.enabled = typeof body.enabled === 'boolean' ? body.enabled : tool.enabled === false;
  return demoOk({ server_id: decodeURIComponent(m[1]), tool: tool.name, enabled: tool.enabled });
});
route(R('/api/platform/mcp/servers/([^/]+)/tools/([^/]+)/try'), ['POST'], ({ body }, m) => {
  const tool = TOOLS.find((t) => t.name === decodeURIComponent(m[2]) && t.server_id === decodeURIComponent(m[1]));
  if (!tool) return notFound('工具不存在（演示数据中无此工具）');
  return ok({ ok: true, tool: tool.name, result: { demo: true, summary: `演示试调用 ${tool.name} 成功，未真实执行外部动作`, input: body }, latency_ms: tool.avg_latency_ms ?? 120, demo: true });
});
route(R('/api/platform/mcp/servers/([^/]+)/toggle'), ['POST'], ({ body }, m) => {
  const server = extraState.mcpServers.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!server) return notFound('MCP 服务不存在（演示数据中无此服务）');
  server.enabled = typeof body.enabled === 'boolean' ? body.enabled : !server.enabled;
  server.status = server.enabled ? 'connected' : 'disabled';
  return demoOk({ id: server.id, enabled: server.enabled, status: server.status });
});
route(R('/api/platform/mcp/servers/([^/]+)'), ['GET'], (_ctx, m) => {
  const server = extraState.mcpServers.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!server) return notFound('MCP 服务不存在（演示数据中无此服务）');
  const view = serverView(server);
  return ok({ server: view, tools: view.tools, total: view.tools.length, authorized: view.tools.filter((t: AnyRec) => t.authorized).length, enabled_tool_count: view.tools.filter((t: AnyRec) => t.enabled).length, metrics_basis: '演示统计（Mock）', policy_note: '演示模式：工具调用不产生真实外部动作', note: DEMO_NOTE, demo: true });
});
route(R('/api/platform/skills/import/preview'), ['POST'], ({ body }) => ok({ name: bodyStr(body, 'name', 'demo-imported-skill'), valid: true, checks: [{ name: '结构检查', passed: true, detail: '演示预览通过' }, { name: '工具检查', passed: true, detail: '仅演示工具' }, { name: '安全检查', passed: true, detail: '未发现真实密钥' }], demo: true }));
route(R('/api/platform/skills/import'), ['POST'], ({ body }) => {
  const item = { name: bodyStr(body, 'name', nextId('demo-skill')), version: bodyStr(body, 'version', '0.1.0'), title: bodyStr(body, 'title', '演示导入技能'), description: bodyStr(body, 'description', '演示导入技能（展示用）'), category: bodyStr(body, 'category', '通用'), tools: Array.isArray(body.tools) ? body.tools : ['query_orders'], eval_case_count: 3, valid: true, source: 'imported', enabled: false };
  extraState.skills.push(item);
  return ok(skillView(item));
});
route(R('/api/platform/skills'), ['GET'], ({ q }) => {
  const kw = (q.get('q') ?? '').toLowerCase();
  const items = extraState.skills.map(skillView).filter((x: AnyRec) => !kw || `${x.name} ${x.title} ${x.category}`.toLowerCase().includes(kw));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/platform/skills/([^/]+)/toggle'), ['POST'], ({ body }, m) => {
  const sk = extraState.skills.find((x: AnyRec) => x.name === decodeURIComponent(m[1]));
  if (!sk) return notFound('技能不存在（演示数据中无此技能）');
  sk.enabled = typeof body.enabled === 'boolean' ? body.enabled : !sk.enabled;
  return demoOk({ name: sk.name, enabled: sk.enabled });
});
route(R('/api/platform/skills/([^/]+)/try'), ['POST'], ({ body }, m) => {
  const sk = extraState.skills.find((x: AnyRec) => x.name === decodeURIComponent(m[1]));
  if (!sk) return notFound('技能不存在（演示数据中无此技能）');
  return ok({ ok: true, skill: sk.name, output: { conclusion: '演示试运行完成：结论带证据与置信度（Mock）', confidence: 0.8, input: body }, demo: true });
});
route(R('/api/platform/skills/([^/]+)/logs'), ['GET'], (_ctx, m) => {
  const sk = extraState.skills.find((x: AnyRec) => x.name === decodeURIComponent(m[1]));
  if (!sk) return notFound('技能不存在（演示数据中无此技能）');
  return ok({ items: [{ id: `${sk.name}-log-01`, status: 'success', detail: '演示日志：技能试运行通过', created_at: mockAt(0, 9) }], total: 1, demo: true });
});
route(R('/api/platform/skills/([^/]+)'), ['GET'], (_ctx, m) => {
  const sk = extraState.skills.find((x: AnyRec) => x.name === decodeURIComponent(m[1]));
  if (!sk) return notFound('技能不存在（演示数据中无此技能）');
  const view = skillView(sk);
  return ok({ skill: view, declared_tools: view.tools.map((name: string) => toolView(TOOLS.find((t) => t.name === name) ?? { name, description: '演示工具', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['read'], idempotent: true, audit: true, executable: true, timeout_s: 10, max_retries: 1, call_count: 0, error_count: 0, avg_latency_ms: 100 })), recent_logs: [{ status: 'success', detail: '演示日志：最近试运行通过', created_at: mockAt(0, 9) }], policy_note: '演示模式：技能试运行不产生真实外部动作', note: DEMO_NOTE, demo: true });
});
route(R('/api/platform/agents'), ['GET'], () => ok({ items: extraState.agents.map(agentPlatformView), total: extraState.agents.length, demo: true }));
route(R('/api/platform/agents/([^/]+)/config'), ['PUT', 'POST'], ({ body }, m) => {
  const a = extraState.agents.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!a) return notFound('Agent 不存在（演示数据中无此 Agent）');
  Object.assign(a, body);
  return ok(agentPlatformView(a));
});
route(R('/api/platform/agents/([^/]+)/try'), ['POST'], ({ body }, m) => {
  const a = extraState.agents.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!a) return notFound('Agent 不存在（演示数据中无此 Agent）');
  return ok({ ok: true, agent: a.id, output: { conclusion: `${a.id} 演示试运行完成（Mock）`, confidence: 0.8, input: body }, demo: true });
});
route(R('/api/platform/agents/([^/]+)'), ['GET'], ({ s }, m) => {
  const a = extraState.agents.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!a) return notFound('Agent 不存在（演示数据中无此 Agent）');
  const view = agentPlatformView(a);
  const toolDetails = view.tools.map((name: string) => toolView(TOOLS.find((t) => t.name === name) ?? { name, description: '演示工具', server_id: 'mock-mcp-core', server_name: '演示核心 MCP', permission_scope: ['read'], idempotent: true, audit: true, executable: true, timeout_s: 10, max_retries: 1, call_count: 0, error_count: 0, avg_latency_ms: 100 }));
  return ok({ agent: view, tool_details: toolDetails, triable_tools: toolDetails.filter((t: AnyRec) => t.executable), recent_runs: s.runs.filter((r) => r.steps.some((st) => st.agent === a.id)).map(runListItem), versions: [{ version: 'mock-v1', created_at: mockAt(1, 10), note: '演示配置版本' }], metrics_basis: '演示统计（Mock）', policy_note: '演示模式：配置变更仅本地模拟', demo: true });
});
route(R('/api/platform/tools'), ['GET'], ({ q }) => {
  const kw = (q.get('q') ?? '').toLowerCase();
  const items = TOOLS.map(toolView).filter((t: AnyRec) => !kw || `${t.name} ${t.description} ${t.category}`.toLowerCase().includes(kw));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/platform/tools/([^/]+)/try'), ['POST'], ({ body }, m) => {
  const tool = TOOLS.find((t) => t.name === decodeURIComponent(m[1]));
  if (!tool) return notFound('工具不存在（演示数据中无此工具）');
  return ok({ ok: true, tool: tool.name, result: { demo: true, summary: `演示试调用 ${tool.name} 成功，未真实执行外部动作`, input: body }, latency_ms: tool.avg_latency_ms ?? 120, demo: true });
});
route(R('/api/platform/tools/([^/]+)'), ['GET'], (_ctx, m) => {
  const tool = TOOLS.find((t) => t.name === decodeURIComponent(m[1]));
  if (!tool) return notFound('工具不存在（演示数据中无此工具）');
  return ok({ tool: toolView(tool), recent_calls: [{ id: `${tool.name}-call-01`, status: 'success', latency_ms: tool.avg_latency_ms ?? 120, created_at: mockAt(0, 9), summary: '演示调用记录' }], metrics_basis: '演示统计（Mock）', policy_note: '演示模式：工具试调用不产生真实外部动作', sample_args: { query: '演示参数' }, demo: true });
});
route(R('/api/platform/prompts'), ['GET'], ({ q }) => {
  const scene = q.get('scene') ?? '';
  const items = extraState.prompts.map(promptView).filter((p: AnyRec) => !scene || p.scene === scene);
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/platform/prompts'), ['POST'], ({ body }) => {
  const item = { id: nextId('mock-prompt'), scene: bodyStr(body, 'scene', '通用'), name: bodyStr(body, 'name', '演示提示词模板'), template: bodyStr(body, 'template', '演示模板：{{input}}'), variables: Array.isArray(body.variables) ? body.variables : ['input'], version: 1, source: 'custom', is_default: false, created_by: mockUsername(), updated_by: mockUsername(), created_at: mockAt(0, 10), updated_at: mockAt(0, 10) };
  extraState.prompts.push(item);
  return ok(promptView(item));
});
route(R('/api/platform/prompts/([^/]+)/preview'), ['POST'], ({ body }, m) => {
  const p = extraState.prompts.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('提示词不存在（演示数据中无此模板）');
  let rendered = String(p.template);
  Object.entries(body.variables ?? body).forEach(([k, v]) => { rendered = rendered.replaceAll(`{{${k}}}`, String(v)); });
  return ok({ prompt_id: p.id, rendered, preview: rendered, demo: true, note: '演示模式：预览仅本地渲染' });
});
route(R('/api/platform/prompts/([^/]+)'), ['GET'], (_ctx, m) => {
  const p = extraState.prompts.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('提示词不存在（演示数据中无此模板）');
  const view = promptView(p);
  return ok({ prompt: view, history: [{ version: view.version, updated_at: view.updated_at, updated_by: view.updated_by, note: '演示版本' }], variable_details: view.variables.map((v: string) => ({ name: v, label: v, required: true, example: '演示值' })), policy_note: '演示模式：模板变更仅本地模拟', note: DEMO_NOTE, demo: true });
});
route(R('/api/platform/prompts/([^/]+)'), ['PUT', 'POST'], ({ body }, m) => {
  const p = extraState.prompts.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!p) return notFound('提示词不存在（演示数据中无此模板）');
  Object.assign(p, body, { id: p.id, version: Number(p.version ?? 1) + 1, updated_at: mockAt(0, 10), updated_by: mockUsername() });
  return ok(promptView(p));
});
route(R('/api/platform/workflows'), ['GET'], () => ok({ items: extraState.workflows.map(workflowView), total: extraState.workflows.length, demo: true }));
route(R('/api/platform/workflows/([^/]+)/trigger'), ['POST'], ({ body }, m) => {
  const w = extraState.workflows.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!w) return notFound('工作流不存在（演示数据中无此工作流）');
  return ok({ ok: true, workflow_id: w.id, run: { id: nextId('mock-wf-run'), status: 'completed', started_at: mockAt(0, 10), finished_at: mockAt(0, 10, 5), summary: '演示触发完成（Mock）', params: body }, demo: true });
});
route(R('/api/platform/workflows/([^/]+)'), ['GET'], (_ctx, m) => {
  const w = extraState.workflows.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!w) return notFound('工作流不存在（演示数据中无此工作流）');
  const view = workflowView(w);
  return ok({ workflow: view, chain: view.steps.map((step: string, i: number) => ({ index: i + 1, name: step, status: 'completed', detail: '演示步骤完成' })), gates: view.gates.map((g: string) => ({ key: g, label: g, status: 'approved' })), runs: [view.last_run], policy_note: '演示模式：触发仅本地模拟', note: DEMO_NOTE, demo: true });
});
route(R('/api/platform/usage'), ['GET'], () => {
  const costs = llmCostsSummary();
  return ok({
    by_agent: Object.entries(costs.by_agent).map(([agent, v]: [string, AnyRec]) => ({ agent, calls: v.calls, tokens_in: v.prompt_tokens, tokens_out: v.completion_tokens, tokens: v.prompt_tokens + v.completion_tokens, cost_cny: v.cost_cny })),
    by_model: Object.entries(costs.by_model).map(([model, v]: [string, AnyRec]) => ({ model, calls: v.calls, tokens_in: v.prompt_tokens, tokens_out: v.completion_tokens, tokens: v.prompt_tokens + v.completion_tokens, cost_cny: v.cost_cny })),
    by_tool: TOOLS.map((t) => ({ tool: t.name, calls: t.call_count, errors: t.error_count, error_rate: t.call_count ? Math.round((t.error_count / t.call_count) * 10000) / 10000 : 0, avg_latency_ms: t.avg_latency_ms })),
    totals: { calls: costs.total.calls, tokens: costs.total.prompt_tokens + costs.total.completion_tokens, cost_cny: costs.total.cost_cny, cost_usd: costs.total.cost_usd },
    metrics_basis: '演示统计（Mock）：按演示 LLM 成本条目汇总', note: DEMO_NOTE, demo: true,
  });
});
route(R('/api/platform/config-status'), ['GET'], () => {
  const items: AnyRec[] = [
    ...extraState.sources.map((x: AnyRec) => ({ key: x.id, name: x.name, category: '数据源', status: x.health_status, env_names: x.health_status === 'needs_key' ? ['DEMO_API_KEY'] : [], impact: '影响真实价格/销量证据', detail: x.detail, entry: 'admin/sources' })),
    ...CONNECTORS.map((c) => ({ key: c.id, name: c.platform, category: '通知连接器', status: c.status, env_names: c.missing_env, impact: '影响审批卡与日报推送', detail: c.configured ? '演示连接器已配置' : '演示连接器未配置，真实模式需填写 Webhook', entry: 'admin/connectors' })),
    ...extraState.mcpServers.map((m: AnyRec) => ({ key: m.id, name: m.name, category: 'MCP', status: m.status, env_names: m.env_names ?? [], impact: '影响工具调用', detail: m.detail, entry: 'admin/platform' })),
  ];
  return ok({ items, total: items.length, needs_config_count: items.filter((i) => i.status !== 'connected' && i.status !== 'configured' && i.status !== 'available').length, note: '演示数据（Mock）：配置状态为展示口径', demo: true });
});

// ---------------------------------------------------------------- 治理后台（用户/组织/安全/终端/用量/审计/开放平台）
function govUsageForUser(username: string): { month: AnyRec; today: AnyRec } {
  const entries = LLM_COST_ENTRIES.filter((e) => String(e.created_at).startsWith(mockDateStr(0)));
  const factor = username === 'admin' ? 0.5 : username === 'operator' ? 0.3 : 0.1;
  const todayCalls = Math.max(1, Math.round(entries.length * factor));
  const todayTokens = Math.round(entries.reduce((sum, e) => sum + e.prompt_tokens + e.completion_tokens, 0) * factor);
  const todayCost = Math.round(entries.reduce((sum, e) => sum + e.cost_cny, 0) * factor * 10000) / 10000;
  return { today: usageAgg(todayCalls, Math.round(todayTokens * 0.75), Math.round(todayTokens * 0.25), todayCost), month: usageAgg(todayCalls * 12, Math.round(todayTokens * 9), Math.round(todayTokens * 3), todayCost * 12) };
}
function terminalItems(s: Store): AnyRec[] {
  if (!extraState.terminals.length) {
    extraState.terminals = s.users.filter((u) => u.is_active).map((u, i) => ({ session_id: `mock-session-${u.id}`, user_id: u.id, username: u.username, role: u.role, ip: '127.0.0.1', ip_source: '演示', device: i === 0 ? 'Chrome / Windows（演示）' : 'Safari / iOS（演示）', created_at: mockAt(0, 8), expires_at: mockAt(-1, 8), last_seen_at: mockAt(0, 10), last_login_at: mockAt(0, 8), flagged: false, flag_note: '' }));
  }
  return extraState.terminals;
}
function govOverviewView(s: Store): AnyRec {
  const costs = llmCostsSummary();
  const todayEntries = LLM_COST_ENTRIES.filter((e) => String(e.created_at).startsWith(mockDateStr(0)));
  const approvals = approvalsView(s);
  return {
    today: mockDateStr(0), basis: '演示数据（Mock）：治理指标按演示数据集现算',
    metrics: {
      user_count: s.users.length, active_user_count: s.users.filter((u) => u.is_active).length,
      today_calls: todayEntries.length, today_tokens: todayEntries.reduce((sum, e) => sum + e.prompt_tokens + e.completion_tokens, 0), today_cost_cny: Math.round(todayEntries.reduce((sum, e) => sum + e.cost_cny, 0) * 10000) / 10000,
      month_calls: costs.total.calls * 4, month_cost_cny: Math.round(costs.total.cost_cny * 4 * 10000) / 10000,
      pending_governance: approvals.total, active_sessions: terminalItems(s).length, anomaly_alerts: s.alerts.filter((a) => a.status === 'open').length,
    },
    pending_items: approvals.groups.flatMap((g: AnyRec) => g.items.slice(0, 2).map((it: AnyRec) => ({ kind: g.class, level: 'medium', title: it.title, route: g.class === 'support_drafts' ? 'support' : g.class === 'price_watch' ? 'products' : 'team' }))),
    demo: true,
  };
}
route(R('/api/governance/overview'), ['GET'], ({ s }) => ok(govOverviewView(s)));
route(R('/api/governance/users/([^/]+)/detail'), ['GET'], ({ s }, m) => {
  const u = findUser(s, m[1]);
  if (!u) return notFound('用户不存在（演示数据中无此用户）');
  const usage = govUsageForUser(u.username);
  const loginItems = [
    { action: 'login_success', ip: '127.0.0.1', created_at: mockAt(0, 8), reason: '演示登录成功' },
    { action: 'login_success', ip: '127.0.0.1', created_at: mockAt(1, 9), reason: '演示登录成功' },
  ];
  return ok({
    user: userView(u),
    membership: { dept_name: u.role === 'admin' ? '运营部' : '客服部', custom_role: '', data_scope_label: u.role === 'admin' ? '全店可见' : '本部门可见', department_id: u.role === 'admin' ? 'dept-ops' : 'dept-support', department_name: u.role === 'admin' ? '运营部' : '客服部', role_id: u.role === 'admin' ? 'role-admin' : 'role-operator', role_name: u.role === 'admin' ? '管理员' : '运营' },
    login_history: { items: loginItems, total: loginItems.length },
    usage_month: usage.month, usage_today: usage.today,
    sessions: terminalItems(s).filter((t) => t.username === u.username),
    permission_points: u.role === 'admin' ? ['users:write', 'costs:write', 'policies:write', 'models:write', 'audit:read'] : ['orders:read', 'products:write', 'support:approve', 'reports:read'],
    demo: true,
  });
});
route(R('/api/governance/prefs'), ['GET'], () => ok({ prefs: extraState.prefs, is_default: true, options: { themes: ['light', 'dark', 'system'], languages: ['zh-CN', 'en-US'], timezones: ['Asia/Shanghai', 'UTC'], channels: ['in_app', 'email', 'dingtalk'] }, demo: true }));
route(R('/api/governance/prefs'), ['PUT', 'POST'], ({ body }) => { Object.assign(extraState.prefs, body.prefs ?? body); return ok({ prefs: extraState.prefs, is_default: false, demo: true }); });
route(R('/api/governance/brand'), ['GET'], () => ok({ brand: extraState.brand, is_default: true, demo: true }));
route(R('/api/governance/brand'), ['PUT', 'POST'], ({ body }) => { Object.assign(extraState.brand, body.brand ?? body); return ok({ brand: extraState.brand, is_default: false, demo: true }); });
route(R('/api/governance/org'), ['GET'], ({ s }) => {
  const deptId = (id: string) => Math.max(1, extraState.departments.findIndex((d: AnyRec) => d.id === id) + 1);
  const departments = extraState.departments.map((d: AnyRec, i: number) => ({ id: i + 1, name: d.name, parent_id: 0, member_count: s.users.filter((u) => (u.role === 'admin' ? 'dept-ops' : 'dept-support') === d.id).length, created_at: mockAt(20, 9) }));
  const points = [
    { key: 'users:write', label: '用户管理' }, { key: 'costs:write', label: '商家成本' }, { key: 'policies:write', label: '客服政策' },
    { key: 'models:write', label: '模型配置' }, { key: 'audit:read', label: '审计查看' }, { key: 'orders:read', label: '订单查看' },
    { key: 'products:write', label: '商品维护' }, { key: 'support:approve', label: '客服批准' }, { key: 'reports:read', label: '报表查看' },
  ];
  return ok({
    overview: { org_name: '爪爪优选宠物用品店（演示）', boundary: '演示数据（Mock）：单商家单组织，部门与角色为展示口径', departments, total_users: s.users.length, unassigned_count: 0, dept_count: departments.length },
    departments,
    members: { items: s.users.map((u) => ({ user_id: u.id, username: u.username, role: u.role, is_active: u.is_active, dept_id: deptId(u.role === 'admin' ? 'dept-ops' : 'dept-support'), dept_name: u.role === 'admin' ? '运营部' : '客服部', custom_role: '', data_scope: u.role === 'admin' ? 'all' : 'dept', data_scope_label: u.role === 'admin' ? '全店可见' : '本部门可见', created_at: u.created_at })), total: s.users.length },
    roles: extraState.roles,
    matrix: {
      points,
      builtin_roles: [
        { name: 'owner', label: '店主', builtin: true, locked: true, permissions: points.map((p) => p.key), note: '演示内置角色：全量权限' },
        { name: 'admin', label: '管理员', builtin: true, locked: false, permissions: ['users:write', 'costs:write', 'policies:write', 'models:write', 'audit:read', 'orders:read', 'products:write', 'support:approve', 'reports:read'], note: '演示内置角色' },
        { name: 'operator', label: '运营', builtin: true, locked: false, permissions: ['orders:read', 'products:write', 'support:approve', 'reports:read'], note: '演示内置角色' },
      ],
      custom_roles: [{ id: 1, name: '演示审计员', permissions: ['audit:read', 'reports:read'], created_by: 'admin', created_at: mockAt(4, 10), builtin: false }],
      boundary: '演示数据（Mock）：权限矩阵为展示口径',
    },
    demo: true,
  });
});
route(R('/api/governance/org/departments'), ['POST'], ({ body }) => { const item = { id: nextId('dept'), name: bodyStr(body, 'name', '演示部门'), member_count: 0, description: bodyStr(body, 'description', '演示部门') }; extraState.departments.push(item); return ok({ id: extraState.departments.length, name: item.name, parent_id: Number(body.parent_id ?? 0), member_count: 0, created_at: mockAt(0, 10), demo: true }); });
route(R('/api/governance/org/departments/([^/]+)'), ['DELETE', 'PUT', 'POST'], ({ body }, m) => {
  const idx = extraState.departments.findIndex((d: AnyRec, i: number) => d.id === decodeURIComponent(m[1]) || String(i + 1) === decodeURIComponent(m[1]));
  if (idx < 0) return notFound('部门不存在（演示数据中无此部门）');
  if (body.name) extraState.departments[idx].name = String(body.name);
  return demoOk({ id: decodeURIComponent(m[1]), department: extraState.departments[idx] });
});
route(R('/api/governance/org/members/([^/]+)'), ['PUT', 'POST'], ({ s, body }, m) => {
  const u = findUser(s, m[1]);
  if (!u) return notFound('用户不存在（演示数据中无此用户）');
  return ok({ user_id: u.id, username: u.username, role: u.role, is_active: u.is_active, dept_id: Number(body.dept_id ?? body.department_id ?? 1), dept_name: '演示部门', custom_role: String(body.custom_role ?? ''), data_scope: String(body.data_scope ?? 'dept'), data_scope_label: body.data_scope === 'all' ? '全店可见' : body.data_scope === 'self' ? '仅本人可见' : '本部门可见', demo: true });
});
route(R('/api/governance/org/roles'), ['POST'], ({ body }) => { const item = { id: nextId('role'), name: bodyStr(body, 'name', '演示角色'), description: bodyStr(body, 'description', '演示角色'), permissions: Array.isArray(body.permissions) ? body.permissions : ['orders:read'] }; extraState.roles.push(item); return ok(item); });
route(R('/api/governance/org/roles/([^/]+)'), ['PUT', 'POST', 'DELETE'], ({ body }, m) => {
  const role = extraState.roles.find((r: AnyRec) => r.id === decodeURIComponent(m[1]));
  if (!role) return notFound('角色不存在（演示数据中无此角色）');
  Object.assign(role, body, { id: role.id });
  return ok(role);
});
route(R('/api/governance/security/policy'), ['GET'], () => ok({ policy: extraState.securityPolicy, is_default: true, updated_by: 'admin', updated_at: mockAt(1, 10), effective: { login_fail_limit: extraState.securityPolicy.login_fail_limit, login_lock_seconds: extraState.securityPolicy.login_lock_seconds, session_ttl_hours: extraState.securityPolicy.session_ttl_hours, ip_whitelist: extraState.securityPolicy.ip_whitelist_enabled ? extraState.securityPolicy.ip_whitelist.join('、') || '已开启（演示）' : '未开启', note: '演示数据（Mock）：安全策略为展示口径' }, sensitive_actions: [{ key: 'reset_password', label: '重置密码' }, { key: 'user_disable', label: '停用用户' }, { key: 'backup_restore', label: '恢复备份' }, { key: 'model_config', label: '模型配置' }], demo: true }));
route(R('/api/governance/security/policy'), ['PUT', 'POST'], ({ body }) => { Object.assign(extraState.securityPolicy, body.policy ?? body); return ok({ policy: extraState.securityPolicy, is_default: false, updated_by: mockUsername(), updated_at: mockAt(0, 10), effective: { login_fail_limit: extraState.securityPolicy.login_fail_limit, login_lock_seconds: extraState.securityPolicy.login_lock_seconds, session_ttl_hours: extraState.securityPolicy.session_ttl_hours, ip_whitelist: extraState.securityPolicy.ip_whitelist_enabled ? extraState.securityPolicy.ip_whitelist.join('、') || '已开启（演示）' : '未开启', note: '演示模式：安全策略已本地模拟保存' }, sensitive_actions: [{ key: 'reset_password', label: '重置密码' }, { key: 'user_disable', label: '停用用户' }, { key: 'backup_restore', label: '恢复备份' }, { key: 'model_config', label: '模型配置' }], demo: true }); });
route(R('/api/governance/security/alerts'), ['GET'], ({ s }) => ok({ items: s.alerts.map((a) => ({ id: `mock-sec-${a.id}`, kind: a.rule_code, level: a.level === 'high' ? '高' : '中', actor: '演示系统', ip: '127.0.0.1', title: a.title, detail: a.detail, status: a.status, created_at: mockAt(a.daysAgo ?? 0, 9), demo: true })), enabled: true, total: s.alerts.length, demo: true }));
route(R('/api/governance/terminals'), ['GET'], ({ s }) => ok({ items: terminalItems(s), total: terminalItems(s).length, demo: true }));
route(R('/api/governance/terminals/([^/]+)/kick'), ['POST'], ({ s }, m) => {
  const items = terminalItems(s); const idx = items.findIndex((t) => t.session_id === decodeURIComponent(m[1]));
  if (idx >= 0) items.splice(idx, 1);
  return demoOk({ kicked: idx >= 0, session_id: decodeURIComponent(m[1]) });
});
route(R('/api/governance/terminals/([^/]+)/flag'), ['POST'], ({ s, body }, m) => {
  const item = terminalItems(s).find((t) => t.session_id === decodeURIComponent(m[1]));
  if (!item) return notFound('终端不存在（演示数据中无此会话）');
  item.flagged = body.flagged !== false; item.flag_note = bodyStr(body, 'note', '演示标记');
  return ok(item);
});
route(R('/api/governance/employees'), ['GET'], ({ s }) => {
  const costs = llmCostsSummary();
  const items = extraState.agents.map((a: AnyRec) => {
    const view = agentPlatformView(a);
    const runs = s.runs.filter((r) => r.steps.some((st) => st.agent === a.id));
    const bucket = costs.by_agent[a.id];
    return { id: a.id, name: a.id, role: a.role, responsibilities: a.responsibilities, capabilities: a.service_capabilities, skills: SKILLS.filter((sk) => sk.tools.some((t: string) => view.tools.includes(t))).map((sk) => sk.name), model: '演示模型（Mock）', model_mode: 'mock', tools: view.tools, tool_count: view.tools.length, enabled: true, work_status: agentPending(a.id, s.tickets, s.priceProposals as typeof PRICE_PROPOSALS, s.pipelines, s.runs) > 0 ? 'awaiting_approval' : 'idle', performance: { trace_events: runs.length * 3, llm_calls: bucket?.calls ?? 0, tokens: (bucket?.prompt_tokens ?? 0) + (bucket?.completion_tokens ?? 0), cost_cny: bucket?.cost_cny ?? 0, cost_usd: Math.round(((bucket?.cost_cny ?? 0) / 7.2) * 10000) / 10000, runs: runs.length, completed_runs: runs.filter((r) => r.status === 'completed').length }, config_version: 1 };
  });
  const totalRuns = s.runs.length; const completed = s.runs.filter((r) => r.status === 'completed').length;
  return ok({ items, team_performance: { total_runs: totalRuns, completed_runs: completed, pass_rate: totalRuns ? Math.round((completed / totalRuns) * 10000) / 10000 : 0 }, demo: true });
});
route(R('/api/governance/employees/([^/]+)/toggle'), ['POST'], ({ body }, m) => {
  const a = extraState.agents.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!a) return notFound('数字员工不存在（演示数据中无此员工）');
  a.enabled = typeof body.enabled === 'boolean' ? body.enabled : a.enabled === false;
  return demoOk({ id: a.id, enabled: a.enabled });
});
route(R('/api/governance/assets'), ['GET'], () => {
  const items = [
    ...extraState.skills.map((sk: AnyRec) => ({ key: `skill:${sk.name}`, kind: 'skill', kind_label: '技能', name: sk.title, version: sk.version, status: sk.enabled ? 'online' : 'offline', refs: sk.tools, updated_at: mockAt(1, 10) })),
    ...extraState.prompts.map((p: AnyRec) => ({ key: `prompt:${p.id}`, kind: 'prompt', kind_label: '提示词', name: p.name, version: `v${p.version}`, status: 'online', refs: [p.scene], updated_at: p.updated_at })),
    ...extraState.workflows.map((w: AnyRec) => ({ key: `workflow:${w.id}`, kind: 'workflow', kind_label: '工作流', name: w.name, version: 'mock-v1', status: w.enabled ? 'online' : 'offline', refs: w.gates, updated_at: mockAt(1, 10) })),
  ];
  return ok({ items, total: items.length, kinds: ['skill', 'prompt', 'workflow'], online_count: items.filter((i) => i.status === 'online').length, basis: '演示数据（Mock）', demo: true });
});
route(R('/api/governance/assets/([^/]+)/status'), ['POST'], ({ body }, m) => demoOk({ key: decodeURIComponent(m[1]), status: bodyStr(body, 'status', 'online') }));
route(R('/api/governance/publish'), ['GET'], () => ok({ items: extraState.publications, total: extraState.publications.length, demo: true }));
route(R('/api/governance/publish'), ['POST'], ({ body }) => {
  const item = { id: nextId('mock-pub'), slug: bodyStr(body, 'slug', nextId('demo-page')), kind: bodyStr(body, 'kind', 'report'), kind_label: bodyStr(body, 'kind_label', '演示发布'), title: bodyStr(body, 'title', '演示发布页'), status: 'draft', expired: false, expires_at: null, views: 0, created_by: mockUsername(), created_at: mockAt(0, 10), share_path: `/share/${bodyStr(body, 'slug', 'demo-page')}`, sanitized_hits: 0 };
  extraState.publications.unshift(item);
  return ok(item);
});
route(R('/api/governance/publish/([^/]+)/status'), ['POST'], ({ body }, m) => {
  const item = extraState.publications.find((p: AnyRec) => p.id === decodeURIComponent(m[1]));
  if (!item) return notFound('发布不存在（演示数据中无此发布）');
  item.status = bodyStr(body, 'status', 'published');
  return ok(item);
});
route(R('/api/governance/usage/summary'), ['GET'], ({ s }) => {
  const costs = llmCostsSummary();
  const total = usageAgg(costs.total.calls, costs.total.prompt_tokens, costs.total.completion_tokens, costs.total.cost_cny);
  const todayEntries = LLM_COST_ENTRIES.filter((e) => String(e.created_at).startsWith(mockDateStr(0)));
  const today = usageAgg(todayEntries.length, todayEntries.reduce((sum, e) => sum + e.prompt_tokens, 0), todayEntries.reduce((sum, e) => sum + e.completion_tokens, 0), todayEntries.reduce((sum, e) => sum + e.cost_cny, 0));
  return ok({
    total, today,
    by_user: s.users.map((u) => ({ user_id: u.id, username: u.username, ...govUsageForUser(u.username).month })),
    by_dept: extraState.departments.map((d: AnyRec, i: number) => ({ department_id: d.id, department_name: d.name, ...usageAgg(20 + i * 5, 30000 + i * 5000, 9000 + i * 1000, 0.4 + i * 0.1) })),
    by_agent: Object.entries(costs.by_agent).map(([agent, v]: [string, AnyRec]) => ({ agent, ...usageAgg(v.calls, v.prompt_tokens, v.completion_tokens, v.cost_cny) })),
    by_model: Object.entries(costs.by_model).map(([model, v]: [string, AnyRec]) => ({ model, ...usageAgg(v.calls, v.prompt_tokens, v.completion_tokens, v.cost_cny) })),
    attributed_ratio: 1, basis: '演示数据（Mock）：用量按演示成本条目归属', demo: true,
  });
});
function quotaView(q: AnyRec, s: Store): AnyRec {
  const used = q.scope_type === 'user' ? govUsageForUser(String(q.scope_id)).month : usageAgg(40, 50000, 15000, 0.8);
  const exceededDims: string[] = [];
  if (used.calls > q.monthly_calls) exceededDims.push('calls');
  if (used.tokens > q.monthly_tokens) exceededDims.push('tokens');
  if (used.cost_cny > q.monthly_cost_cny) exceededDims.push('cost_cny');
  const near = !exceededDims.length && (used.calls > q.monthly_calls * 0.8 || used.tokens > q.monthly_tokens * 0.8 || used.cost_cny > q.monthly_cost_cny * 0.8);
  void s;
  return { ...q, used, exceeded: exceededDims.length > 0, near_limit: near, exceeded_dims: exceededDims, bridge_disabled: false, throttled: q.over_action === 'throttle' && exceededDims.length > 0 };
}
route(R('/api/governance/usage/quotas'), ['GET'], ({ s }) => ok({ items: extraState.quotas.map((q: AnyRec) => quotaView(q, s)), demo: true }));
route(R('/api/governance/usage/quotas'), ['PUT', 'POST'], ({ s, body }) => {
  const item = { scope_type: bodyStr(body, 'scope_type', 'user'), scope_id: bodyStr(body, 'scope_id', 'operator'), monthly_calls: bodyNum(body, 'monthly_calls', 1000), monthly_tokens: bodyNum(body, 'monthly_tokens', 1000000), monthly_cost_cny: bodyNum(body, 'monthly_cost_cny', 100), over_action: bodyStr(body, 'over_action', 'warn'), over_action_label: bodyStr(body, 'over_action_label', '超额提醒') };
  const idx = extraState.quotas.findIndex((q: AnyRec) => q.scope_type === item.scope_type && q.scope_id === item.scope_id);
  if (idx >= 0) extraState.quotas[idx] = item; else extraState.quotas.push(item);
  return ok(quotaView(item, s));
});
route(R('/api/governance/usage/quotas'), ['DELETE'], ({ q }) => {
  const scopeType = q.get('scope_type') ?? ''; const scopeId = q.get('scope_id') ?? '';
  extraState.quotas = extraState.quotas.filter((x: AnyRec) => !(x.scope_type === scopeType && x.scope_id === scopeId));
  return demoOk({ deleted: true });
});
route(R('/api/governance/stats'), ['GET'], ({ s }) => {
  const series = trendSeries().slice(-7).map((p: AnyRec) => { const runs = s.runs.filter((r) => mockDateStr(r.daysAgo) === p.date).length; const costs = LLM_COST_ENTRIES.filter((e) => mockDateStr(e.daysAgo ?? 0) === p.date); return { date: p.date, orders: p.orders, amount: p.amount, runs, calls: costs.length, cost_cny: Number(costs.reduce((sum, e) => sum + Number(e.cost_cny ?? 0), 0).toFixed(2)) }; });
  return ok({ series, feature_usage: [{ action: '选品分析', count: 18 }, { action: '客服草稿', count: 26 }, { action: '深度分析', count: 9 }, { action: '热点日报', count: 12 }], active_users: s.users.length, basis: '演示数据（Mock）：按演示订单与运行记录聚合', total_runs: s.runs.length, total_users: s.users.length, total_cost_cny: Number(LLM_COST_ENTRIES.reduce((sum, e) => sum + Number(e.cost_cny ?? 0), 0).toFixed(2)), total_calls: LLM_COST_ENTRIES.length, demo: true });
});
route(R('/api/governance/audit/search'), ['GET'], ({ q }) => {
  const kw = (q.get('q') ?? '').toLowerCase(); const action = q.get('action') ?? ''; const actor = q.get('actor') ?? '';
  const items = AUDIT_LOGS.map(auditView).filter((a) => (!kw || `${a.actor} ${a.action} ${a.target_id}`.toLowerCase().includes(kw)) && (!action || a.action === action) && (!actor || a.actor === actor));
  return ok({ items, total: items.length, sensitive_count: items.filter((a: AnyRec) => a.sensitive || /password|secret|token|key|密钥|密码/i.test(`${a.action} ${a.target_type}`)).length, demo: true });
});
route(R('/api/governance/audit/export.csv'), ['GET'], () => textOk(csvText(['id', 'actor', 'action', 'target_type', 'target_id', 'created_at'], AUDIT_LOGS.map((a) => [a.id, a.actor, a.action, a.target_type, a.target_id, a.created_at])), 'text/csv; charset=utf-8'));
route(R('/api/governance/stats/report.csv'), ['GET'], () => textOk(csvText(['date', 'orders', 'amount'], trendSeries().map((p: AnyRec) => [p.date, p.orders, p.amount])), 'text/csv; charset=utf-8'));
route(R('/api/governance/usage/report.csv'), ['GET'], () => textOk(csvText(['agent', 'model', 'calls', 'cost_cny'], LLM_COST_ENTRIES.map((e) => [e.agent, e.model, 1, e.cost_cny])), 'text/csv; charset=utf-8'));
route(R('/api/governance/openplatform'), ['GET'], () => ok({
  tokens: { items: extraState.tokens },
  webhooks: { items: extraState.webhooks, events: ['approval.created', 'report.daily', 'alert.high', 'order.shipped'] },
  docs: {
    title: 'CommercePilot 开放 API（演示）',
    auth: '演示数据（Mock）：真实模式使用 Bearer 令牌鉴权，列表永不回显明文。',
    endpoints: [
      { method: 'GET', path: '/api/overview/bootstrap', desc: '运营总览聚合（演示文档）', example: 'curl -H "Authorization: Bearer <token>" /api/overview/bootstrap' },
      { method: 'POST', path: '/api/team/run', desc: '发起团队运行（演示文档）', example: 'curl -X POST -H "Authorization: Bearer <token>" /api/team/run' },
      { method: 'GET', path: '/api/orders', desc: '订单列表（演示文档）', example: 'curl -H "Authorization: Bearer <token>" "/api/orders?page=1"' },
    ],
    webhook_signature: 'HMAC-SHA256 签名头 X-CommercePilot-Signature（演示说明）',
  },
  token_scopes: ['read', 'write_draft', 'approval'],
  note: '演示数据（Mock）：开放平台为展示口径，令牌与密钥均为演示占位',
  demo: true,
}));
route(R('/api/governance/webhooks'), ['POST'], ({ body }) => {
  const item = { id: Math.max(0, ...extraState.webhooks.map((x: AnyRec) => Number(x.id) || 0)) + 1, name: bodyStr(body, 'name', '演示 Webhook'), url: bodyStr(body, 'url', 'https://example.com/demo/webhook'), event: bodyStr(body, 'event', 'approval.created'), events: Array.isArray(body.events) ? body.events : [bodyStr(body, 'event', 'approval.created')], secret_prefix: 'mock••••demo', enabled: true, status: 'enabled', created_at: mockAt(0, 10), last_status: '演示：未真实发送', last_result: '演示：未真实发送', signing_secret_once: 'mock-demo-secret-仅演示', note: '演示模式：未真实发送' };
  extraState.webhooks.unshift(item);
  return ok(item);
});
route(R('/api/governance/webhooks/([^/]+)/toggle'), ['POST'], (_ctx, m) => { const h = extraState.webhooks.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!h) return notFound('Webhook 不存在（演示数据中无此 Webhook）'); h.enabled = !h.enabled; h.status = h.enabled ? 'enabled' : 'disabled'; return ok(h); });
route(R('/api/governance/webhooks/([^/]+)/test'), ['POST'], (_ctx, m) => { const h = extraState.webhooks.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!h) return notFound('Webhook 不存在（演示数据中无此 Webhook）'); h.last_result = '演示测试完成，未真实发送'; h.last_status = h.last_result; return ok({ id: h.id, ok: true, status: 'mock_demo', detail: h.last_result, demo: true }); });
route(R('/api/governance/webhooks/([^/]+)/delete'), ['POST', 'DELETE'], (_ctx, m) => { extraState.webhooks = extraState.webhooks.filter((x: AnyRec) => x.id !== decodeURIComponent(m[1])); return demoOk({ deleted: true }); });
route(R('/api/governance/integrations'), ['GET'], () => ok({
  items: [
    ...CONNECTORS.map((c) => ({ id: c.id, name: c.platform, platform: c.platform, kind: 'notify', status: c.status, config_entry: 'admin/connectors', sync_record: c.configured ? '演示同步正常' : '演示：待配置' })),
    ...extraState.sources.map((x: AnyRec) => ({ id: x.id, name: x.name, platform: x.platform, kind: 'data_source', status: x.health_status, config_entry: 'admin/sources', sync_record: x.last_checked ? `演示检查 ${x.last_checked}` : '演示：未检查' })),
  ],
  demo: true,
}));

// ---------------------------------------------------------------- 缺口补齐（通知/导出导入/设置/令牌/活动）
route(R('/api/gap/notifications/unread-count'), ['GET'], ({ s }) => ok({ unread_count: s.notifications.filter((n) => !n.read).length, demo: true }));
route(R('/api/gap/notifications/read-all'), ['POST'], ({ s }) => { let marked = 0; s.notifications.forEach((n) => { if (!n.read) { n.read = true; n.read_at = mockAt(0, 10); marked += 1; } }); return ok({ marked, demo: true }); });
route(R('/api/gap/notifications/([^/]+)/read'), ['POST'], ({ s }, m) => {
  const n = s.notifications.find((x) => String(x.id) === decodeURIComponent(m[1]));
  if (!n) return notFound('通知不存在（演示数据中无此通知）');
  const changed = !n.read; n.read = true; n.read_at = mockAt(0, 10);
  return ok({ changed, notification: n, demo: true });
});
route(R('/api/gap/notifications'), ['GET'], ({ s, q }) => {
  const unreadOnly = q.get('unread_only') === 'true'; const kind = q.get('kind') ?? '';
  const all = s.notifications.filter((n) => (!unreadOnly || !n.read) && (!kind || n.kind === kind));
  const page = paginate(all, q, 20);
  return ok({ ...page, unread_count: s.notifications.filter((n) => !n.read).length, kinds: [...new Set(s.notifications.map((n) => n.kind))], notice: '演示数据（Mock）：通知为本地模拟', demo: true });
});
const EXPORT_KINDS = [{ kind: 'orders', label: '订单导出' }, { kind: 'products', label: '商品导出' }, { kind: 'customers', label: '客户导出' }, { kind: 'inventory', label: '库存导出' }];
function exportRows(s: Store, kind: string): { headers: string[]; rows: Array<Array<string | number>> } {
  if (kind === 'products') return { headers: ['id', 'name', 'price', 'status'], rows: s.products.map((p) => [p.id, p.name, p.price, p.status]) };
  if (kind === 'customers') return { headers: ['key', 'label', 'orders', 'amount'], rows: customerAggregates(s).map((c: AnyRec) => [c.key, c.label, c.purchase_count, c.purchase_amount]) };
  if (kind === 'inventory') return { headers: ['sku_code', 'product_name', 'stock', 'threshold'], rows: allSkuViews(s).map((x: AnyRec) => [x.sku_code, x.product_name, x.stock, x.safety_stock]) };
  return { headers: ['order_no', 'product_name', 'amount', 'status'], rows: s.orders.map((o) => { const v = orderView(o); return [v.order_no, v.product_name, v.amount, v.status]; }) };
}
route(R('/api/gap/exports'), ['GET'], ({ s }) => ok({ items: s.exports, total: s.exports.length, notice: '演示数据（Mock）：导出文件为本地生成', kinds: EXPORT_KINDS, demo: true }));
route(R('/api/gap/exports'), ['POST'], ({ s, body }) => {
  const kind = bodyStr(body, 'kind', 'orders');
  const data = exportRows(s, kind);
  const item = { id: nextId('mock-exp'), kind, kind_label: EXPORT_KINDS.find((k) => k.kind === kind)?.label ?? '演示导出', filename: `mock-${kind}-demo.csv`, row_count: data.rows.length, status: 'done', created_by: mockUsername(), created_at: mockAt(0, 10), downloaded_at: null, download_count: 0, filters: body.filters ?? {} };
  s.exports.unshift(item);
  return ok(item);
});
route(R('/api/gap/exports/([^/]+)/download'), ['GET'], ({ s }, m) => {
  const item = s.exports.find((x) => x.id === decodeURIComponent(m[1]));
  if (!item) return notFound('导出不存在（演示数据中无此导出）');
  item.download_count = Number(item.download_count ?? 0) + 1; item.downloaded_at = mockAt(0, 10);
  const data = exportRows(s, item.kind);
  return textOk(csvText(data.headers, data.rows), 'text/csv; charset=utf-8');
});
route(R('/api/gap/exports/([^/]+)'), ['DELETE'], ({ s }, m) => { const idx = s.exports.findIndex((x) => x.id === decodeURIComponent(m[1])); if (idx >= 0) s.exports.splice(idx, 1); return demoOk({ deleted: idx >= 0 }); });
const IMPORT_TARGETS = [{ target: 'orders', target_label: '订单', fields: ['order_no', 'product_name', 'amount'] }, { target: 'products', target_label: '商品', fields: ['name', 'price', 'category'] }, { target: 'inventory', target_label: '库存', fields: ['sku_code', 'stock'] }, { target: 'customers', target_label: '客户', fields: ['name', 'phone', 'city'] }];
function parseCsvPreview(csvTextValue: string): { headers: string[]; rows: string[][] } {
  const lines = csvTextValue.split(/\r?\n/).filter((x) => x.trim());
  if (!lines.length) return { headers: [], rows: [] };
  const split = (line: string) => line.split(',').map((x) => x.trim().replace(/^"|"$/g, ''));
  return { headers: split(lines[0]), rows: lines.slice(1).map(split) };
}
route(R('/api/gap/imports/preview'), ['POST'], ({ body }) => {
  const target = bodyStr(body, 'target', 'orders');
  const meta = IMPORT_TARGETS.find((t) => t.target === target) ?? IMPORT_TARGETS[0];
  const parsed = parseCsvPreview(bodyStr(body, 'csv_text', 'order_no,product_name,amount\nMOCK-DEMO,宠物智能喂食器 Pro,299'));
  const headers = parsed.headers.length ? parsed.headers : meta.fields;
  const mapping: Record<string, string> = {};
  meta.fields.forEach((f) => { mapping[f] = headers.includes(f) ? f : ''; });
  const invalid = parsed.rows.filter((r) => r.some((c) => c === '')).length;
  return ok({ target, target_label: meta.target_label, headers, mapping, fields: meta.fields, total_rows: parsed.rows.length, valid_rows: parsed.rows.length - invalid, invalid_rows: invalid, preview: parsed.rows.slice(0, 5).map((r) => Object.fromEntries(headers.map((h, i) => [h, r[i] ?? '']))), errors: invalid ? [{ row: 2, message: '演示校验：存在空字段' }] : [], unmapped_required: meta.fields.filter((f) => !mapping[f]), notice: '演示数据（Mock）：导入预览仅本地模拟', demo: true });
});
route(R('/api/gap/imports/commit'), ['POST'], ({ s, body }) => {
  const target = bodyStr(body, 'target', 'orders');
  const meta = IMPORT_TARGETS.find((t) => t.target === target) ?? IMPORT_TARGETS[0];
  const parsed = parseCsvPreview(bodyStr(body, 'csv_text', ''));
  const total = parsed.rows.length || Number(body.total_rows ?? 0);
  const batch = { id: nextId('mock-batch'), target, target_label: meta.target_label, filename: bodyStr(body, 'filename', '演示导入.csv'), total_rows: total, valid_rows: total, invalid_rows: 0, committed_rows: total, created_by: mockUsername(), created_at: mockAt(0, 10), errors: [] };
  s.importBatches.unshift(batch);
  return ok({ batch_id: batch.id, target, target_label: meta.target_label, total_rows: total, valid_rows: total, invalid_rows: 0, committed_rows: total, failed_rows: 0, errors: [], demo: true, message: '演示模式：导入已本地模拟，未写入真实店铺' });
});
route(R('/api/gap/imports/batches'), ['GET'], ({ s }) => ok({ items: s.importBatches, total: s.importBatches.length, targets: IMPORT_TARGETS, demo: true }));
route(R('/api/gap/activity'), ['GET'], ({ s, q }) => {
  const targetType = q.get('target_type') ?? ''; const targetId = q.get('target_id') ?? ''; const limit = Math.max(1, Number(q.get('limit') ?? 20) || 20);
  const auditItems = AUDIT_LOGS.map((a) => ({ at: a.created_at, actor: a.actor, action_label: a.action, detail: `${a.target_type}:${a.target_id}（演示）`, source: 'audit', target_type: a.target_type, target_id: a.target_id }));
  const orderItems = s.orders.slice(0, 5).map((o) => ({ at: mockAt(o.daysAgo, o.hour), actor: '演示系统', action_label: '订单状态更新', detail: `${o.order_no} ${o.status}（演示）`, source: 'orders', target_type: 'order', target_id: String(o.id) }));
  const items = [...auditItems, ...orderItems].filter((x) => (!targetType || targetType === 'global' || x.target_type === targetType) && (!targetId || x.target_id === targetId)).slice(0, limit);
  return ok({ items, total: items.length, notice: '演示数据（Mock）', target_label: targetType || '全部活动', demo: true });
});
route(R('/api/gap/settings'), ['GET'], () => ok({ settings: extraState.shopSettings, is_default: true, meta: { shop_name: { label: '店铺名称', source: 'mock_demo' }, default_carrier: { label: '默认快递', source: 'mock_demo' } }, options: { carriers: ['中通快递', '圆通速递', '顺丰速运'], service_hours: ['09:00-21:00', '08:00-22:00'] }, notice: '演示数据（Mock）：店铺设置为展示口径', demo: true }));
route(R('/api/gap/settings'), ['PUT', 'POST'], ({ body }) => { Object.assign(extraState.shopSettings, body.settings ?? body); return ok({ settings: extraState.shopSettings, is_default: false, meta: {}, options: { carriers: ['中通快递', '圆通速递', '顺丰速运'] }, notice: '演示模式：设置已本地模拟保存', demo: true }); });
route(R('/api/gap/backups'), ['GET'], ({ s }) => ok({ items: s.backups, total: s.backups.length, last_backup_at: s.backups[0]?.created_at ?? null, notice: '演示数据（Mock）', demo: true }));
route(R('/api/gap/backups'), ['POST'], ({ s }) => { const item = { id: Math.max(0, ...s.backups.map((b) => Number(b.id) || 0)) + 1, filename: `mock-backup-demo-${Date.now()}.sqlite3`, size_bytes: 2500000, kind: 'manual', created_at: mockAt(0, 10), note: '演示备份（展示用）', exists: true }; s.backups.unshift(item); return ok(item); });
route(R('/api/gap/backups/restore'), ['POST'], () => demoOk({ restored: true, message: '演示模式：未真实恢复备份' }));
route(R('/api/gap/tokens'), ['GET'], () => ok({ items: extraState.tokens, total: extraState.tokens.length, demo: true }));
route(R('/api/gap/tokens'), ['POST'], ({ body }) => {
  const item = { id: Math.max(0, ...extraState.tokens.map((x: AnyRec) => Number(x.id) || 0)) + 1, name: bodyStr(body, 'name', '演示令牌'), masked: 'mock••••demo', scopes: Array.isArray(body.scopes) ? body.scopes : ['read'], created_by: mockUsername(), created_at: mockAt(0, 10), expires_at: mockAt(-30, 10), last_used_at: null, status: 'active', status_label: '有效（演示）' };
  extraState.tokens.unshift(item);
  return ok({ ...item, token: 'mock-demo-token-仅演示', notice: '演示令牌仅展示用，不是真实密钥' });
});
route(R('/api/gap/tokens/([^/]+)'), ['DELETE'], (_ctx, m) => { extraState.tokens = extraState.tokens.filter((x: AnyRec) => x.id !== decodeURIComponent(m[1])); return demoOk({ deleted: true }); });
route(R('/api/gap/integrations/status'), ['GET'], () => {
  const items = [
    ...extraState.sources.map((x: AnyRec) => ({ id: x.id, name: x.name, platform: x.platform, status: x.health_status, impact: '影响真实证据采集', detail: x.detail, config_entry: 'admin/sources', needs_key: x.health_status === 'needs_key' })),
    ...CONNECTORS.map((c) => ({ id: c.id, name: c.platform, platform: c.platform, status: c.status, impact: '影响通知推送', detail: c.configured ? '演示连接器已配置' : '演示连接器待配置', config_entry: 'admin/connectors', needs_key: !c.configured })),
  ];
  return ok({ items, total: items.length, needs_key_count: items.filter((i) => i.needs_key).length, demo: true });
});

// ---------------------------------------------------------------- 任务中心（新任务/专家套件/技能/连接器/定时/IM）
function tcRoute(body: AnyRec): AnyRec {
  const instruction = `${bodyStr(body, 'instruction')} ${bodyStr(body, 'title')}`.toLowerCase();
  const template = extraState.tcTemplates.find((t: AnyRec) => t.id === body.template_id);
  let suite = extraState.tcSuites.find((x: AnyRec) => x.id === (body.suite_id ?? template?.suite_id));
  let matched = template ? '模板匹配' : '关键词匹配';
  if (!suite) {
    if (/客服|工单|回复|support/.test(instruction)) { suite = extraState.tcSuites.find((x: AnyRec) => x.id === 'suite-support'); matched = '客服关键词'; }
    else if (/周报|报告|办公|office/.test(instruction)) { suite = extraState.tcSuites.find((x: AnyRec) => x.id === 'suite-office'); matched = '办公关键词'; }
    else if (/选品|商品|利润|selection/.test(instruction)) { suite = extraState.tcSuites.find((x: AnyRec) => x.id === 'suite-selection'); matched = '选品关键词'; }
    else suite = extraState.tcSuites[0];
  }
  return { suite_id: suite.id, suite_label: suite.label, template_id: template?.id ?? body.template_id ?? null, matched_rule: matched, route_source: body.suite_id ? 'user' : template ? 'template' : 'rule', llm_used: false, llm_note: '演示路由：规则匹配（Mock）', confidence: 0.9, fallback_note: '', loop_kind: suite.loop_kind, agents: suite.agents, skills: suite.skills, disabled_skills: [], tools: suite.tools };
}
function tcTaskView(t: AnyRec): AnyRec { return { ...t, demo: true }; }
route(R('/api/taskcenter/overview'), ['GET'], ({ s }) => ok({
  suites: { total: extraState.tcSuites.length, enabled: extraState.tcSuites.filter((x: AnyRec) => x.enabled !== false).length },
  skills: { total: extraState.skills.length, enabled: extraState.skills.filter((x: AnyRec) => x.enabled !== false).length },
  tasks: { total: extraState.tcTasks.length, pending_approval: extraState.tcTasks.filter((t: AnyRec) => t.approval_status === 'pending').length, running: extraState.tcTasks.filter((t: AnyRec) => ['queued', 'running'].includes(t.status)).length },
  schedules: { total: extraState.tcSchedules.length, enabled: extraState.tcSchedules.filter((x: AnyRec) => x.enabled !== false).length },
  im_bindings: { total: extraState.imBindings.length, enabled: extraState.imBindings.filter((x: AnyRec) => x.enabled !== false).length },
  connectors: { im_configured: extraState.imBindings.filter((x: AnyRec) => x.configured).length, data_source_total: CONNECTORS.length + extraState.sources.length },
  templates: extraState.tcTemplates.length,
  pending_approvals: totalPendingApprovals(s.tickets, s.priceProposals as typeof PRICE_PROPOSALS, s.pipelines, s.runs), demo: true }));
route(R('/api/taskcenter/tasks'), ['GET'], ({ q }) => { const limit = Math.max(1, Number(q.get('limit') ?? 50) || 50); return ok({ items: extraState.tcTasks.slice(0, limit).map(tcTaskView), total: extraState.tcTasks.length, demo: true }); });
route(R('/api/taskcenter/tasks'), ['POST'], ({ s, body }) => {
  const routeInfo = tcRoute(body);
  const needsApproval = routeInfo.loop_kind === 'support' || routeInfo.loop_kind === 'selection';
  const task = {
    id: nextId('mock-task'), title: bodyStr(body, 'title', bodyStr(body, 'instruction', '演示任务').slice(0, 24)), instruction: bodyStr(body, 'instruction', '演示任务指令'), template_id: body.template_id ?? routeInfo.template_id, suite_id: routeInfo.suite_id, route: routeInfo,
    status: 'completed', loop_run_id: s.runs[0]?.run_id ?? 'mock-run-01',
    result: { verdict: needsApproval ? 'needs_approval' : 'go', verdict_label: needsApproval ? '待人工批准' : '已完成', conclusion: '演示任务已完成：结论带证据、置信度与审批边界（Mock）', loop_run_id: s.runs[0]?.run_id ?? 'mock-run-01', loop_status: needsApproval ? 'awaiting_approval' : 'completed', mode: 'mock_demo', stop_reason: needsApproval ? 'approval_gate' : 'completed', steps: [{ agent: 'Supervisor', action: '演示编排', status: 'completed' }], evidence_count: 4, gate_passed: true, gate_reasons: [], draft_excerpt: '演示结果摘要', ticket_id: routeInfo.loop_kind === 'support' ? 'MOCK-TKT-01' : null, requires_approval: needsApproval, approval_note: needsApproval ? '演示模式：批准后本地模拟' : '' },
    approval_status: needsApproval ? 'pending' : 'approved', source: bodyStr(body, 'source', 'manual'), created_by: mockUsername(), created_at: mockAt(0, 10), finished_at: mockAt(0, 10, 3), error: null, attachments: Array.isArray(body.attachments) ? body.attachments : [],
  };
  extraState.tcTasks.unshift(task);
  return ok(tcTaskView(task));
});
route(R('/api/taskcenter/tasks/([^/]+)/decide'), ['POST'], ({ body }, m) => {
  const task = extraState.tcTasks.find((t: AnyRec) => t.id === decodeURIComponent(m[1]));
  if (!task) return notFound('任务不存在（演示数据中无此任务）');
  const approve = body.decision === 'approve' || body.decision === 'approved' || body.approve === true;
  task.approval_status = approve ? 'approved' : 'rejected'; task.status = approve ? 'completed' : 'rejected';
  return ok(tcTaskView(task));
});
route(R('/api/taskcenter/suites'), ['GET'], () => ok({ items: extraState.tcSuites, agents: AGENTS.map((a) => ({ id: a.id, label: a.id, role: a.role })), tools: TOOLS.map((t) => ({ name: t.name, label: t.name, description: t.description })), total: extraState.tcSuites.length, demo: true }));
route(R('/api/taskcenter/suites'), ['POST'], ({ body }) => { const item = { id: nextId('suite'), label: bodyStr(body, 'label', '演示专家套件'), description: bodyStr(body, 'description', '演示套件'), loop_kind: bodyStr(body, 'loop_kind', 'analysis'), agents: Array.isArray(body.agents) ? body.agents : ['Supervisor'], skills: Array.isArray(body.skills) ? body.skills : [], tools: Array.isArray(body.tools) ? body.tools : [], model_route: 'mock', enabled: true, is_preset: false }; extraState.tcSuites.push(item); return ok(item); });
route(R('/api/taskcenter/suites/([^/]+)/toggle'), ['POST'], ({ body }, m) => { const item = extraState.tcSuites.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!item) return notFound('套件不存在（演示数据中无此套件）'); item.enabled = typeof body.enabled === 'boolean' ? body.enabled : !item.enabled; return demoOk({ id: item.id, enabled: item.enabled }); });
route(R('/api/taskcenter/suites/([^/]+)'), ['PATCH', 'PUT', 'POST'], ({ body }, m) => { const item = extraState.tcSuites.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!item) return notFound('套件不存在（演示数据中无此套件）'); Object.assign(item, body, { id: item.id }); return ok(item); });
route(R('/api/taskcenter/suites/([^/]+)'), ['DELETE'], (_ctx, m) => { extraState.tcSuites = extraState.tcSuites.filter((x: AnyRec) => x.id !== decodeURIComponent(m[1])); return demoOk({ deleted: true }); });
route(R('/api/taskcenter/templates'), ['GET'], () => ok({ items: extraState.tcTemplates, total: extraState.tcTemplates.length, demo: true }));
route(R('/api/taskcenter/route-preview'), ['POST'], ({ body }) => ok(tcRoute(body)));
route(R('/api/taskcenter/skills/imports/([^/]+)/decide'), ['POST'], ({ body }, m) => {
  const item = extraState.tcImports.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!item) return notFound('导入不存在（演示数据中无此导入）');
  item.status = body.decision === 'reject' || body.approve === false ? 'rejected' : 'approved';
  if (item.status === 'approved' && !extraState.skills.some((sk: AnyRec) => sk.name === item.name)) extraState.skills.push({ name: item.name, version: item.version, title: '演示导入技能', description: '演示导入技能（展示用）', category: '导入', tools: ['calc_profit'], eval_case_count: 3, valid: true, source: 'imported', enabled: true });
  return ok(item);
});
route(R('/api/taskcenter/skills/imports'), ['GET'], () => ok({ items: extraState.tcImports, total: extraState.tcImports.length, demo: true }));
route(R('/api/taskcenter/skills/import'), ['POST'], ({ body }) => {
  const item = { id: nextId('mock-skill-import'), name: bodyStr(body, 'name', nextId('demo-skill')), version: bodyStr(body, 'version', '0.1.0'), status: 'pending', review: { passed: true, checks: [{ name: '结构检查', passed: true, detail: '演示检查通过' }, { name: '工具检查', passed: true, detail: '仅演示工具' }, { name: '安全检查', passed: true, detail: '未发现真实密钥' }] }, created_at: mockAt(0, 10) };
  extraState.tcImports.unshift(item);
  return ok(item);
});
route(R('/api/taskcenter/skills/([^/]+)/toggle'), ['POST'], ({ body }, m) => { const sk = extraState.skills.find((x: AnyRec) => x.name === decodeURIComponent(m[1])); if (!sk) return notFound('技能不存在（演示数据中无此技能）'); sk.enabled = typeof body.enabled === 'boolean' ? body.enabled : !sk.enabled; return demoOk({ name: sk.name, enabled: sk.enabled }); });
route(R('/api/taskcenter/skills/([^/]+)/trial'), ['POST'], (_ctx, m) => {
  const sk = extraState.skills.find((x: AnyRec) => x.name === decodeURIComponent(m[1]));
  if (!sk) return notFound('技能不存在（演示数据中无此技能）');
  return ok({ skill: sk.name, source: 'mock_demo', passed: 3, total: 3, skipped: 0, pass_rate: 1, error: null, trial_note: '演示试运行：3 个演示案例全部通过（Mock）', details: [{ case: '演示案例 1', status: 'passed', note: '证据引用完整' }, { case: '演示案例 2', status: 'passed', note: '结论带置信度' }, { case: '演示案例 3', status: 'passed', note: '审批门正确触发' }], demo: true });
});
route(R('/api/taskcenter/skills'), ['GET'], () => ok({ items: extraState.skills.map((sk: AnyRec) => ({ ...skillView(sk), source_label: sk.source === 'builtin' ? '内置演示技能' : '导入演示技能' })), source_note: '演示数据（Mock）：技能库为展示口径', total: extraState.skills.length, demo: true }));
route(R('/api/taskcenter/schedules/runs/([^/]+)/replay'), ['GET'], ({ s }, m) => {
  const run = extraState.tcRuns.find((x: AnyRec) => x.id === decodeURIComponent(m[1])) ?? extraState.tcRuns[0];
  const rounds = loopRounds('演示定时任务回放');
  return ok({ run, replay: { rounds: rounds.map((r: AnyRec) => ({ round: r.round, plan: r.plan, evidence_total: r.evidence_total, evidence_delta: r.evidence_delta, reflection: r.reflection, tool_results: r.tool_results, tool_calls: r.plan.tool_calls, budget: r.budget })), stop_reason: 'sufficient' }, replay_note: '演示回放（Mock）：轮次为展示用演示数据', demo: true, run_count: s.runs.length });
});
route(R('/api/taskcenter/schedules/([^/]+)/run-now'), ['POST'], ({ s }, m) => {
  const schedule = extraState.tcSchedules.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!schedule) return notFound('定时任务不存在（演示数据中无此任务）');
  const taskId = nextId('mock-task');
  const run = { id: nextId('mock-schedule-run'), schedule_id: schedule.id, task_id: taskId, status: 'completed', detail: '演示立即运行完成', started_at: mockAt(0, 10), finished_at: mockAt(0, 10, 2) };
  extraState.tcRuns.unshift(run);
  schedule.run_count += 1; schedule.success_count += 1; schedule.last_run_at = run.started_at; schedule.last_status = 'completed'; schedule.last_task_id = taskId;
  void s;
  return ok({ status: 'completed', run, task_id: taskId, demo: true });
});
route(R('/api/taskcenter/schedules/([^/]+)/runs'), ['GET'], (_ctx, m) => ok({ items: extraState.tcRuns.filter((r: AnyRec) => r.schedule_id === decodeURIComponent(m[1])), total: extraState.tcRuns.filter((r: AnyRec) => r.schedule_id === decodeURIComponent(m[1])).length, demo: true }));
route(R('/api/taskcenter/schedules/([^/]+)/toggle'), ['POST'], ({ body }, m) => { const item = extraState.tcSchedules.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!item) return notFound('定时任务不存在（演示数据中无此任务）'); item.enabled = typeof body.enabled === 'boolean' ? body.enabled : !item.enabled; return demoOk({ id: item.id, enabled: item.enabled }); });
route(R('/api/taskcenter/schedules'), ['GET'], () => ok({ items: extraState.tcSchedules, total: extraState.tcSchedules.length, demo: true }));
route(R('/api/taskcenter/schedules'), ['POST'], ({ body }) => {
  const routeInfo = tcRoute(body);
  const item = { id: nextId('mock-schedule'), name: bodyStr(body, 'name', '演示定时任务'), instruction: bodyStr(body, 'instruction', '演示定时指令'), suite_id: routeInfo.suite_id, suite_label: routeInfo.suite_label, template_id: body.template_id ?? routeInfo.template_id, period_kind: bodyStr(body, 'period_kind', 'daily'), period: bodyStr(body, 'period', '09:00'), period_label: bodyStr(body, 'period_label', '每日 09:00'), push_channel: bodyStr(body, 'push_channel', 'in_app'), enabled: true, last_run_at: null, last_status: null, last_task_id: null, next_run_at: mockAt(-1, 9), run_count: 0, success_count: 0, fail_count: 0, scheduler_sync: { registered: true, reason: '演示调度已登记' } };
  extraState.tcSchedules.unshift(item);
  return ok(item);
});
route(R('/api/taskcenter/schedules/([^/]+)'), ['PATCH', 'PUT', 'POST'], ({ body }, m) => { const item = extraState.tcSchedules.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!item) return notFound('定时任务不存在（演示数据中无此任务）'); Object.assign(item, body, { id: item.id }); return ok(item); });
route(R('/api/taskcenter/schedules/([^/]+)'), ['DELETE'], (_ctx, m) => { extraState.tcSchedules = extraState.tcSchedules.filter((x: AnyRec) => x.id !== decodeURIComponent(m[1])); return demoOk({ deleted: true }); });
route(R('/api/taskcenter/connectors/([^/]+)/([^/]+)/test'), ['POST'], (_ctx, m) => {
  const kind = decodeURIComponent(m[1]); const id = decodeURIComponent(m[2]);
  const im = CONNECTORS.find((c) => c.id === id);
  const source = extraState.sources.find((x: AnyRec) => x.id === id);
  const configured = im ? im.configured : source?.health_status === 'connected';
  return ok({ id, ok: Boolean(configured), status: configured ? 'connected' : 'needs_config', detail: configured ? '演示连接测试通过（Mock）' : '演示模式：未真实连接，真实模式需完成配置', adapter: kind === 'im' ? 'mock-im' : 'mock-data', demo: true });
});
route(R('/api/taskcenter/connectors'), ['GET'], () => ok({
  im: CONNECTORS.map((c) => ({ id: c.id, label: c.platform, status: c.status, configured: c.configured, missing_env: c.missing_env, supports_approval_card: c.supports_approval_card, supports_callback: c.supports_callback, adapter: 'mock', adapter_note: '演示适配器，不真实连接', config_entry: 'admin/connectors' })),
  data_sources: extraState.sources.map((x: AnyRec) => ({ id: x.id, label: x.name, platform: x.platform, status: x.health_status, detail: x.detail, last_checked: x.last_checked, config_entry: 'admin/sources' })),
  im_configured_count: CONNECTORS.filter((c) => c.configured).length, data_source_total: extraState.sources.length, note: '演示数据（Mock）：连接器状态为展示口径', demo: true,
}));
route(R('/api/taskcenter/im/platforms'), ['GET'], () => ok({ items: CONNECTORS.map((c) => ({ id: c.id, label: c.platform, status: c.status, configured: c.configured, supports_approval_card: c.supports_approval_card, supports_callback: c.supports_callback })), demo: true }));
route(R('/api/taskcenter/im/bindings'), ['GET'], () => ok({ items: extraState.imBindings, total: extraState.imBindings.length, demo: true }));
route(R('/api/taskcenter/im/bindings'), ['POST'], ({ body }) => {
  const suite = extraState.tcSuites.find((x: AnyRec) => x.id === body.suite_id) ?? extraState.tcSuites[0];
  const item = { id: nextId('mock-im-binding'), platform: bodyStr(body, 'platform', 'dingtalk'), channel_id: bodyStr(body, 'channel_id', 'demo-group'), channel_name: bodyStr(body, 'channel_name', '演示群聊'), suite_id: suite.id, suite_label: suite.label, owner_sender_id: bodyStr(body, 'owner_sender_id', 'demo-owner'), allowed_users: Array.isArray(body.allowed_users) ? body.allowed_users : ['demo-owner'], require_mention: body.require_mention !== false, approval_mode: bodyStr(body, 'approval_mode', 'card'), enabled: true, adapter: 'mock', adapter_note: '演示适配器，不真实连接' };
  extraState.imBindings.unshift(item);
  return ok(item);
});
route(R('/api/taskcenter/im/bindings/([^/]+)'), ['PATCH', 'PUT', 'POST'], ({ body }, m) => { const item = extraState.imBindings.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!item) return notFound('绑定不存在（演示数据中无此绑定）'); Object.assign(item, body, { id: item.id }); return ok(item); });
route(R('/api/taskcenter/im/bindings/([^/]+)'), ['DELETE'], (_ctx, m) => { extraState.imBindings = extraState.imBindings.filter((x: AnyRec) => x.id !== decodeURIComponent(m[1])); return demoOk({ deleted: true }); });
route(R('/api/taskcenter/im/events'), ['GET'], () => ok({ items: extraState.imEvents, total: extraState.imEvents.length, demo: true }));
route(R('/api/taskcenter/im/outbox'), ['GET'], () => ok({ items: extraState.imOutbox, total: extraState.imOutbox.length, demo: true }));
route(R('/api/taskcenter/im/simulate'), ['POST'], ({ body }) => {
  const binding = extraState.imBindings.find((x: AnyRec) => x.platform === body.platform && x.channel_id === body.channel_id) ?? extraState.imBindings[0];
  const sender = bodyStr(body, 'sender_id', 'demo-owner');
  const accepted = binding && binding.enabled && binding.allowed_users.includes(sender);
  const taskId = accepted ? nextId('mock-task') : null;
  const event = { id: nextId('mock-im-event'), platform: bodyStr(body, 'platform', binding?.platform ?? 'dingtalk'), channel_id: bodyStr(body, 'channel_id', binding?.channel_id ?? 'demo-group'), sender_id: sender, sender_name: bodyStr(body, 'sender_name', '演示用户'), text: bodyStr(body, 'text', '演示 IM 指令'), kind: accepted ? 'task' : 'rejected', task_id: taskId, detail: accepted ? '演示事件已本地模拟建任务' : '演示拒绝：发送者不在允许名单', created_at: mockAt(0, 10) };
  extraState.imEvents.unshift(event);
  if (accepted) {
    extraState.tcTasks.unshift({ id: taskId, title: event.text.slice(0, 24), instruction: event.text, template_id: null, suite_id: binding.suite_id, route: tcRoute({ instruction: event.text, suite_id: binding.suite_id }), status: 'completed', loop_run_id: 'mock-run-04', result: { verdict: 'needs_approval', verdict_label: '待人工批准', conclusion: '演示 IM 任务已完成，等待批准（Mock）', loop_run_id: 'mock-run-04', loop_status: 'awaiting_approval', mode: 'mock_demo', stop_reason: 'approval_gate', steps: [], evidence_count: 3, gate_passed: true, gate_reasons: [], draft_excerpt: '演示 IM 结果摘要', ticket_id: null, requires_approval: true, approval_note: '演示模式：批准后本地模拟' }, approval_status: 'pending', source: 'im', created_by: sender, created_at: mockAt(0, 10), finished_at: mockAt(0, 10, 2), error: null, attachments: [] });
    extraState.imOutbox.unshift({ id: nextId('mock-im-out'), platform: event.platform, channel_id: event.channel_id, task_id: taskId, kind: 'approval_card', payload: { title: '演示审批卡片' }, status: 'queued_demo', adapter: 'mock', created_at: mockAt(0, 10, 1) });
  }
  return ok({ accepted: Boolean(accepted), reason: accepted ? '演示授权通过' : '演示拒绝：发送者不在允许名单', kind: accepted ? 'task' : 'rejected', adapter: 'mock', task: accepted ? { id: taskId, status: 'completed', approval_status: 'pending', result: { verdict_label: '待人工批准' } } : null, demo: true });
});

// ---------------------------------------------------------------- 办公能力包
function officeReportMarkdown(s: Store, kind: string, title: string): string {
  const paid = paidOrders(s.orders);
  const amount = sumAmount(paid);
  const profit = Math.round(paid.reduce((sum, o) => sum + grossProfitOf(o), 0) * 100) / 100;
  const cats = categoryAggregates(s.orders).slice(0, 3).map((c: AnyRec) => `- ${c.category}：订单 ${c.orders} 单，金额 ¥${c.amount}，毛利 ¥${c.profit}`).join('\n');
  return `# ${title}（演示数据）\n\n## 概览\n近 7 天已支付订单 ${paid.length} 单，金额 ¥${amount}，演示毛利 ¥${profit}。\n\n## 类目表现\n${cats}\n\n## 待处理\n待批准客服草稿 ${pendingTicketCount(s.tickets)} 条，待批准调价 ${s.priceProposals.filter((p) => p.status === 'pending').length} 条。\n\n## 结论\n${kind === 'selection' ? '宠物智能喂食器建议 Go，猫砂盆需先处理噪音退货（演示）。' : '宠物用品类目保持强势，下周关注低库存与退货率（演示）。'}\n`;
}
route(R('/api/office/overview'), ['GET'], () => ok({ pending_outputs: extraState.officeOutputs.filter((x: AnyRec) => x.status === 'pending').length, pending_actions: extraState.officeActions.filter((x: AnyRec) => x.status !== 'done').length, outputs: extraState.officeOutputs, actions: extraState.officeActions, connectors: [{ id: 'mock-office-qwen', platform: '千问办公（演示）', status: 'needs_config', note: '演示连接器，真实模式需配置', office_alignment: '文档/表格/PPT/纪要' }, { id: 'mock-office-doubao', platform: '豆包工作（演示）', status: 'needs_config', note: '演示连接器，真实模式需配置', office_alignment: '问答/报告' }, { id: 'mock-office-email', platform: '邮件（演示）', status: 'configured', note: '演示连接器已配置', office_alignment: '通知' }], demo: true }));
route(R('/api/office/connectors'), ['GET'], () => ok({ connectors: [{ id: 'mock-office-qwen', platform: '千问办公（演示）', status: 'needs_config', note: '演示连接器，真实模式需配置', office_alignment: '文档/表格/PPT/纪要' }, { id: 'mock-office-doubao', platform: '豆包工作（演示）', status: 'needs_config', note: '演示连接器，真实模式需配置', office_alignment: '问答/报告' }, { id: 'mock-office-workbuddy', platform: 'WorkBuddy（演示）', status: 'needs_config', note: '演示连接器，真实模式需配置', office_alignment: '任务/审批' }, { id: 'mock-office-email', platform: '邮件（演示）', status: 'configured', note: '演示连接器已配置', office_alignment: '通知' }], demo: true }));
route(R('/api/office/connectors/([^/]+)/probe'), ['POST'], (_ctx, m) => ok({ id: decodeURIComponent(m[1]), ok: true, message: '演示探测完成：未真实连接外部办公平台（Mock）', demo: true }));
route(R('/api/office/actions'), ['GET'], () => ok({ items: extraState.officeActions, total: extraState.officeActions.length, demo: true }));
route(R('/api/office/outputs'), ['GET'], () => ok({ items: extraState.officeOutputs, total: extraState.officeOutputs.length, demo: true }));
route(R('/api/office/outputs/([^/]+)/decide'), ['POST'], ({ body }, m) => { const item = extraState.officeOutputs.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!item) return notFound('产出不存在（演示数据中无此产出）'); item.status = body.decision === 'reject' || body.approve === false ? 'rejected' : 'approved'; return ok(item); });
route(R('/api/office/reports'), ['POST'], ({ s, body }) => {
  const kind = bodyStr(body, 'kind', 'weekly'); const title = bodyStr(body, 'title', kind === 'selection' ? '演示选品报告' : '演示经营周报');
  const item = { id: nextId('mock-report'), title, kind, mode_label: '演示模式（Mock）', markdown: officeReportMarkdown(s, kind, title), created_at: mockAt(0, 10) };
  extraState.officeReports.set(item.id, item);
  return ok(item);
});
route(R('/api/office/reports/([^/]+)/outline'), ['POST'], ({ body }, m) => ok({ id: decodeURIComponent(m[1]), outline: [{ title: '概览', summary: '演示大纲：经营概览' }, { title: '证据', summary: '演示大纲：订单与热点证据' }, { title: '分析', summary: '演示大纲：类目与利润分析' }, { title: '动作', summary: '演示大纲：下周可执行动作' }], topic: bodyStr(body, 'topic', '演示报告'), demo: true }));
route(R('/api/office/reports/([^/]+)/download'), ['GET'], ({ s, q }, m) => { const item = extraState.officeReports.get(decodeURIComponent(m[1])) ?? { title: '演示经营周报', markdown: officeReportMarkdown(s, 'weekly', '演示经营周报') }; const format = q.get('format') ?? 'md'; return textOk(format === 'md' ? item.markdown : `${item.title}\n\n演示模式：${format} 为展示占位文本，未生成真实二进制文件。\n\n${item.markdown}`); });
route(R('/api/office/decks'), ['POST'], ({ s, body }) => { const item = { id: nextId('mock-deck'), title: bodyStr(body, 'title', '演示经营汇报'), outline: ['封面：演示经营汇报', '概览：订单与毛利', '类目：宠物用品居首', '动作：补货与退货处理'], markdown: officeReportMarkdown(s, 'weekly', '演示经营汇报'), created_at: mockAt(0, 10) }; extraState.officeDecks.set(item.id, item); return ok(item); });
route(R('/api/office/decks/([^/]+)/download'), ['GET'], (_ctx, m) => { const item = extraState.officeDecks.get(decodeURIComponent(m[1])); return textOk(`演示 PPT 占位（Mock）\n\n${item?.title ?? '演示经营汇报'}\n\n${(item?.outline ?? ['演示大纲']).join('\n')}\n`); });
function officeSheetView(body: AnyRec, s: Store): AnyRec {
  const csv = bodyStr(body, 'csv_text', '');
  const parsed = parseCsvPreview(csv);
  const totalRows = parsed.rows.length || s.products.length;
  const anomalies = parsed.rows.map((r, i) => ({ r, i })).filter(({ r }) => r.some((c) => c === '' || Number(c) < 0)).slice(0, 5).map(({ i }) => ({ row: i + 2, column: '演示列', note: '演示异常：空值或负数' }));
  const pivots = categoryAggregates(s.orders).map((c: AnyRec) => ({ group_by: '类目', measure: '金额', rows: [{ key: c.category, sum: c.amount }] }));
  return { id: nextId('mock-sheet'), sheet_kind: bodyStr(body, 'sheet_kind', 'sales'), analysis: { total_rows: totalRows, cleaned_rows: Math.max(0, totalRows - anomalies.length), duplicate_rows: 0, anomaly_count: anomalies.length, mode_label: '演示模式（Mock）', pivots, anomalies, chart_suggestions: [{ type: 'bar', x: '类目', y: '金额' }, { type: 'line', x: '日期', y: '订单数' }] }, demo: true };
}
route(R('/api/office/sheets/text'), ['POST'], ({ s, body }) => { const item = officeSheetView(body, s); extraState.officeSheets.set(item.id, item); return ok(item); });
route(R('/api/office/sheets'), ['POST'], ({ s, body }) => { const item = officeSheetView(body, s); extraState.officeSheets.set(item.id, item); return ok(item); });
route(R('/api/office/sheets/([^/]+)/backfill'), ['POST'], (_ctx, m) => ok({ id: decodeURIComponent(m[1]), import_path: '演示导入路径（Mock）', backfilled_rows: 0, demo: true, message: '演示模式：未真实回填到店铺数据' }));
route(R('/api/office/minutes'), ['POST'], ({ body }) => {
  const text = bodyStr(body, 'text', '决定：猫砂盆补充噪音说明；行动：运营本周完成详情页更新');
  const item = { id: nextId('mock-minutes'), mode_label: '演示模式（Mock）', decisions: ['猫砂盆补充噪音说明（演示）', '猫抓板提前补货（演示）'], actions: [{ title: '更新猫砂盆详情页', owner: '演示运营', due: mockDateStr(-1) }, { title: '提交猫抓板补货单', owner: '演示商品', due: mockDateStr(0) }], source_text: text, created_at: mockAt(0, 10) };
  extraState.officeMinutes.set(item.id, item);
  return ok(item);
});
route(R('/api/office/minutes/([^/]+)/confirm-actions'), ['POST'], (_ctx, m) => {
  const item = extraState.officeMinutes.get(decodeURIComponent(m[1]));
  if (!item) return notFound('纪要不存在（演示数据中无此纪要）');
  item.actions.forEach((a: AnyRec) => extraState.officeActions.unshift({ id: nextId('mock-office-act'), title: a.title, owner: a.owner, status: 'pending', due: a.due }));
  return demoOk({ confirmed: item.actions.length, actions: extraState.officeActions });
});
route(R('/api/office/qa'), ['POST'], ({ s, body }) => {
  const q = bodyStr(body, 'question', '演示问题');
  const paid = paidOrders(s.orders);
  const answer = /退货|猫砂盆/.test(q) ? '演示回答：猫砂盆退货主因为噪音，建议先补充夜间模式说明并批准降价提议（Mock）。' : /库存|补货/.test(q) ? '演示回答：猫抓板与烘干箱低于安全库存，建议优先补货（Mock）。' : `演示回答：近 7 天已支付订单 ${paid.length} 单，宠物用品类目毛利居首（Mock）。`;
  return ok({ answer, mode_label: '演示模式（Mock）', citations: [{ title: '演示订单聚合', source_url: 'https://example.com/demo/orders' }, { title: '演示客服政策库', source_url: 'https://example.com/demo/policies' }], demo: true });
});
route(R('/api/office/tasks'), ['POST'], ({ s, body }) => {
  const kind = bodyStr(body, 'task_kind', 'report');
  const item = { id: nextId('mock-office-out'), title: bodyStr(body, 'title', kind === 'sheet' ? '演示表格分析产出' : '演示办公任务产出'), status: 'pending', content: officeReportMarkdown(s, 'weekly', '演示办公任务'), created_at: mockAt(0, 10) };
  extraState.officeOutputs.unshift(item);
  return ok({ task: { id: nextId('mock-office-task'), kind, status: 'completed', demo: true }, output: item, demo: true });
});

// ---------------------------------------------------------------- 通知连接器 / 项目连接器
const NOTIFY_PLATFORMS = [
  { platform: 'slack', label: 'Slack', group: '国际协作', configured: false, fields: [{ key: 'webhook_url', label: 'Webhook URL', required: true, secret: true, help: '演示字段，真实模式填写 Slack Webhook', placeholder: 'https://hooks.slack.com/services/…', input_type: 'password' }, { key: 'channel', label: '频道', required: false, secret: false, help: '演示频道', placeholder: '#ops', input_type: 'text' }] },
  { platform: 'dingtalk', label: '钉钉', group: '国内协作', configured: false, fields: [{ key: 'webhook_url', label: 'Webhook URL', required: true, secret: true, help: '演示字段，真实模式填写钉钉机器人 Webhook', placeholder: 'https://oapi.dingtalk.com/robot/send?access_token=…', input_type: 'password' }, { key: 'secret', label: '加签密钥', required: false, secret: true, help: '演示字段', placeholder: 'SEC…', input_type: 'password' }] },
  { platform: 'feishu', label: '飞书', group: '国内协作', configured: false, fields: [{ key: 'webhook_url', label: 'Webhook URL', required: true, secret: true, help: '演示字段，真实模式填写飞书机器人 Webhook', placeholder: 'https://open.feishu.cn/open-apis/bot/v2/hook/…', input_type: 'password' }] },
  { platform: 'wecom', label: '企业微信', group: '国内协作', configured: false, fields: [{ key: 'webhook_url', label: 'Webhook URL', required: true, secret: true, help: '演示字段，真实模式填写企微机器人 Webhook', placeholder: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…', input_type: 'password' }] },
  { platform: 'email', label: '邮件通知', group: '通用', configured: true, fields: [{ key: 'to', label: '收件邮箱', required: true, secret: false, help: '演示邮箱', placeholder: 'ops@demo.local', input_type: 'email' }] },
  { platform: 'telegram', label: 'Telegram', group: '国际协作', configured: false, fields: [{ key: 'bot_token', label: 'Bot Token', required: true, secret: true, help: '演示字段', placeholder: '123456:ABC…', input_type: 'password' }, { key: 'chat_id', label: 'Chat ID', required: true, secret: false, help: '演示 Chat ID', placeholder: '-100…', input_type: 'text' }] },
  { platform: 'discord', label: 'Discord', group: '国际协作', configured: false, fields: [{ key: 'webhook_url', label: 'Webhook URL', required: true, secret: true, help: '演示字段', placeholder: 'https://discord.com/api/webhooks/…', input_type: 'password' }] },
  { platform: 'teams', label: 'Microsoft Teams', group: '国际协作', configured: false, fields: [{ key: 'webhook_url', label: 'Webhook URL', required: true, secret: true, help: '演示字段', placeholder: 'https://outlook.office.com/webhook/…', input_type: 'password' }] },
];
function notifyPlatformView(p: AnyRec): AnyRec {
  const configured = Boolean(p.configured);
  const config: Record<string, AnyRec> = {};
  p.fields.forEach((f: AnyRec) => { config[f.key] = { value: f.secret ? '' : configured ? '演示已配置' : '', set: configured, source: configured ? 'mock_demo' : 'unset' }; });
  return {
    platform: p.platform, label: p.label, group: p.group, status: configured ? 'configured' : 'needs_config', configured,
    missing: configured ? [] : p.fields.filter((f: AnyRec) => f.required).map((f: AnyRec) => f.key), enabled: configured,
    capabilities: { send_text: true, send_card: ['dingtalk', 'feishu', 'slack', 'teams'].includes(p.platform), approval_mode: ['dingtalk', 'feishu'].includes(p.platform) ? 'card' : 'link', approval_callback: ['dingtalk', 'feishu'].includes(p.platform), create_task: ['feishu', 'dingtalk'].includes(p.platform), rate_limit_note: '演示平台：真实模式按平台限流' },
    borrow: '演示数据：真实模式借用平台官方 Webhook/API', callback_path: `/api/notify/callback/${p.platform}`, config_fields: p.fields, config,
    last_result: configured ? { ok: true, status: 'sent', detail_zh: '演示发送成功（Mock）', category_zh: '演示', platform_code: 'mock', attempts: 1, target: '演示目标' } : null,
  };
}
route(R('/api/notify/platforms'), ['GET'], () => {
  const platforms = NOTIFY_PLATFORMS.map(notifyPlatformView);
  return ok({ platforms, configured_count: platforms.filter((p: AnyRec) => p.configured).length, total: platforms.length, rules: { approval_created: true, report_daily: true, alert_high: true, quiet_hours: '22:00-08:00' }, delivery_counts: { sent: extraState.notifyDeliveries.filter((d: AnyRec) => d.status === 'sent').length, retry_wait: extraState.notifyDeliveries.filter((d: AnyRec) => d.status === 'retry_wait').length, skipped: extraState.notifyDeliveries.filter((d: AnyRec) => d.status === 'skipped').length }, encryption: { enabled: true, note: '演示数据：真实模式密钥加密保存' }, demo: true });
});
route(R('/api/notify/platforms/([^/]+)/config'), ['PUT', 'POST'], ({ body }, m) => {
  const p = NOTIFY_PLATFORMS.find((x) => x.platform === decodeURIComponent(m[1]));
  if (!p) return notFound('通知平台不存在（演示数据中无此平台）');
  p.configured = body.enabled !== false;
  return ok(notifyPlatformView(p));
});
route(R('/api/notify/platforms/([^/]+)/test'), ['POST'], (_ctx, m) => {
  const p = NOTIFY_PLATFORMS.find((x) => x.platform === decodeURIComponent(m[1]));
  if (!p) return notFound('通知平台不存在（演示数据中无此平台）');
  const delivery = { id: nextId('mock-delivery'), event_kind: 'test', platform: p.platform, status: p.configured ? 'sent' : 'skipped', attempts: 1, max_attempts: 3, next_retry_at: null, last_error_zh: p.configured ? '' : '演示：平台未配置，未真实发送', category_zh: p.configured ? '演示发送' : '未配置', task_id: null, created_at: mockAt(0, 10), updated_at: mockAt(0, 10) };
  extraState.notifyDeliveries.unshift(delivery);
  return ok({ ok: Boolean(p.configured), status: delivery.status, detail_zh: p.configured ? '演示测试发送成功，未真实发送（Mock）' : '演示模式：平台未配置，未真实发送', category_zh: delivery.category_zh, platform_code: 'mock', attempts: 1, target: '演示目标', demo: true });
});
route(R('/api/notify/rules'), ['PUT', 'POST'], ({ body }) => ok({ rules: body.rules ?? body, demo: true, message: '演示模式：通知规则已本地模拟保存' }));
route(R('/api/notify/deliveries'), ['GET'], () => ok({ items: extraState.notifyDeliveries, total: extraState.notifyDeliveries.length, demo: true }));
route(R('/api/notify/deliveries/([^/]+)/retry'), ['POST'], (_ctx, m) => {
  const d = extraState.notifyDeliveries.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!d) return notFound('投递不存在（演示数据中无此投递）');
  d.attempts = Number(d.attempts ?? 0) + 1; d.status = d.platform === 'email' ? 'sent' : 'retry_wait'; d.updated_at = mockAt(0, 10); d.next_retry_at = d.status === 'retry_wait' ? mockAt(0, 10, 5) : null;
  return ok(d);
});
route(R('/api/notify/retries/run'), ['POST'], () => { let retried = 0; extraState.notifyDeliveries.forEach((d: AnyRec) => { if (d.status === 'retry_wait') { d.attempts += 1; d.updated_at = mockAt(0, 10); retried += 1; } }); return demoOk({ retried }); });
route(R('/api/notify/inbound'), ['GET'], () => ok({ items: extraState.notifyInbound, total: extraState.notifyInbound.length, demo: true }));

const PM_PLATFORMS = [
  { platform: 'notion', label: 'Notion', fields: [{ key: 'token', label: 'Integration Token', secret: true, required: true, placeholder: 'secret_…', hint: '演示字段，真实模式填写 Notion 集成令牌' }, { key: 'database_id', label: '数据库 ID', secret: false, required: false, placeholder: '演示数据库 ID', hint: '演示字段' }] },
  { platform: 'jira', label: 'Jira', fields: [{ key: 'base_url', label: '站点地址', secret: false, required: true, placeholder: 'https://example.atlassian.net', hint: '演示字段' }, { key: 'api_token', label: 'API Token', secret: true, required: true, placeholder: '演示令牌', hint: '演示字段' }] },
  { platform: 'trello', label: 'Trello', fields: [{ key: 'api_key', label: 'API Key', secret: true, required: true, placeholder: '演示 Key', hint: '演示字段' }, { key: 'token', label: 'Token', secret: true, required: true, placeholder: '演示令牌', hint: '演示字段' }] },
  { platform: 'teambition', label: 'Teambition', fields: [{ key: 'token', label: '访问令牌', secret: true, required: true, placeholder: '演示令牌', hint: '演示字段' }] },
  { platform: 'feishu', label: '飞书项目', fields: [{ key: 'app_id', label: 'App ID', secret: false, required: true, placeholder: 'cli_…', hint: '演示字段' }, { key: 'app_secret', label: 'App Secret', secret: true, required: true, placeholder: '演示密钥', hint: '演示字段' }] },
  { platform: 'dingtalk', label: '钉钉项目', fields: [{ key: 'app_key', label: 'App Key', secret: false, required: true, placeholder: 'ding…', hint: '演示字段' }, { key: 'app_secret', label: 'App Secret', secret: true, required: true, placeholder: '演示密钥', hint: '演示字段' }] },
];
function pmConfigView(p: AnyRec): AnyRec {
  const configured = p.platform === 'notion';
  return {
    platform: p.platform, label: p.label, status: configured ? 'configured' : 'needs_config', missing: configured ? [] : p.fields.filter((f: AnyRec) => f.required).map((f: AnyRec) => f.key),
    fields: p.fields.map((f: AnyRec) => ({ ...f, value: '', masked: configured ? 'mock••••demo' : '', configured })),
    default_project_id: configured ? 'demo-project' : '', default_project_name: configured ? '演示运营项目' : '', sync_enabled: configured, webhook_enabled: false, poll_enabled: configured, conflict_policy: 'station_wins', sync_mode: 'manual',
  };
}
route(R('/api/pm/configs'), ['GET'], () => ok({ items: PM_PLATFORMS.map(pmConfigView), configs: PM_PLATFORMS.map(pmConfigView), demo: true }));
route(R('/api/pm/configs'), ['POST'], ({ body }) => { const p = PM_PLATFORMS.find((x) => x.platform === body.platform) ?? PM_PLATFORMS[0]; return ok(pmConfigView(p)); });
route(R('/api/pm/configs/([^/]+)/test'), ['POST'], (_ctx, m) => { const p = PM_PLATFORMS.find((x) => x.platform === decodeURIComponent(m[1])); if (!p) return notFound('项目平台不存在（演示数据中无此平台）'); const configured = p.platform === 'notion'; return ok({ ok: configured, detail: configured ? '演示连接测试通过（Mock）' : '演示模式：未真实连接，真实模式需完成配置', recovery: configured ? '' : '在真实模式填写平台令牌后重试', demo: true }); });
route(R('/api/pm/configs/([^/]+)'), ['PUT', 'POST'], ({ body }, m) => { const p = PM_PLATFORMS.find((x) => x.platform === decodeURIComponent(m[1])); if (!p) return notFound('项目平台不存在（演示数据中无此平台）'); void body; return ok(pmConfigView(p)); });
route(R('/api/pm/configs/([^/]+)'), ['DELETE'], (_ctx, m) => demoOk({ platform: decodeURIComponent(m[1]), deleted: true }));
route(R('/api/pm/links'), ['GET'], () => ok({ items: extraState.pmLinks, total: extraState.pmLinks.length, demo: true }));
route(R('/api/pm/links'), ['POST'], ({ body }) => { const item = { id: nextId('mock-pm-link'), platform: bodyStr(body, 'platform', 'notion'), action_id: bodyStr(body, 'action_id', 'mock-task-01'), action_kind: bodyStr(body, 'action_kind', 'task'), action_kind_label: bodyStr(body, 'action_kind_label', '演示任务'), title: bodyStr(body, 'title', '演示项目任务'), external_id: nextId('demo-external'), external_url: 'https://example.com/demo/pm', project_id: bodyStr(body, 'project_id', 'demo-project'), station_status: 'pending', station_status_label: '待批准', external_status: '进行中（演示）', created_at: mockAt(0, 10), last_synced_at: mockAt(0, 10) }; extraState.pmLinks.unshift(item); return ok(item); });
route(R('/api/pm/links/([^/]+)/comment'), ['POST'], ({ body }, m) => { const link = extraState.pmLinks.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!link) return notFound('项目链接不存在（演示数据中无此链接）'); extraState.pmLogs.unshift({ id: nextId('mock-pm-log'), platform: link.platform, action: 'comment', link_id: link.id, ok: true, detail: `演示评论已本地模拟：${bodyStr(body, 'comment', '演示评论')}`, error: '', attempts: 1, target: link.project_id, created_at: mockAt(0, 10) }); return ok({ ok: true, detail: '演示评论已本地模拟，未真实发送到外部平台', demo: true }); });
route(R('/api/pm/links/([^/]+)/sync'), ['POST'], (_ctx, m) => { const link = extraState.pmLinks.find((x: AnyRec) => x.id === decodeURIComponent(m[1])); if (!link) return notFound('项目链接不存在（演示数据中无此链接）'); link.last_synced_at = mockAt(0, 10); extraState.pmLogs.unshift({ id: nextId('mock-pm-log'), platform: link.platform, action: 'sync', link_id: link.id, ok: true, detail: '演示同步完成，未真实请求外部平台', error: '', attempts: 1, target: link.project_id, created_at: mockAt(0, 10) }); return ok({ ok: true, detail: '演示同步完成（Mock）', link, demo: true }); });
route(R('/api/pm/sync-logs'), ['GET'], () => ok({ items: extraState.pmLogs, total: extraState.pmLogs.length, demo: true }));
route(R('/api/pm/action-queue'), ['GET'], ({ s }) => {
  const approvals = approvalsView(s);
  const items = approvals.groups.flatMap((g: AnyRec) => g.items.map((it: AnyRec) => ({ id: it.id, kind: g.class, kind_label: g.class_label, title: it.title, detail: it.detail, agent: it.agent, created_at: it.created_at, expired: false })));
  return ok({ items, total: items.length, demo: true });
});
route(R('/api/pm/tasks/create-from-action'), ['POST'], ({ body }) => {
  const platform = bodyStr(body, 'platform', 'notion');
  const item = { id: nextId('mock-pm-link'), platform, action_id: bodyStr(body, 'action_id', 'mock-task-01'), action_kind: bodyStr(body, 'action_kind', 'task'), action_kind_label: bodyStr(body, 'action_kind_label', '演示任务'), title: bodyStr(body, 'title', '演示项目任务'), external_id: nextId('demo-external'), external_url: 'https://example.com/demo/pm', project_id: bodyStr(body, 'project_id', 'demo-project'), station_status: 'pending', station_status_label: '待批准', external_status: '进行中（演示）', created_at: mockAt(0, 10), last_synced_at: mockAt(0, 10) };
  extraState.pmLinks.unshift(item);
  extraState.pmLogs.unshift({ id: nextId('mock-pm-log'), platform, action: 'create_task', link_id: item.id, ok: true, detail: '演示任务已本地模拟创建，未真实请求外部平台', error: '', attempts: 1, target: item.project_id, created_at: mockAt(0, 10) });
  return ok({ ok: true, link: item, detail: '演示任务已本地模拟创建（Mock）', demo: true });
});
route(R('/api/pm/([^/]+)/projects'), ['GET'], (_ctx, m) => {
  const platform = decodeURIComponent(m[1]);
  const items = [{ id: 'demo-project', name: '演示运营项目', url: 'https://example.com/demo/project' }, { id: 'demo-support', name: '演示客服项目', url: 'https://example.com/demo/support' }];
  return ok({ ok: true, detail: '演示项目列表（Mock）', platform, items, data: { items }, demo: true });
});
route(R('/api/pm/([^/]+)/poll'), ['POST'], (_ctx, m) => {
  const platform = decodeURIComponent(m[1]);
  extraState.pmLogs.unshift({ id: nextId('mock-pm-log'), platform, action: 'poll', link_id: null, ok: true, detail: '演示轮询完成，未真实请求外部平台', error: '', attempts: 1, target: platform, created_at: mockAt(0, 10) });
  return ok({ ok: true, synced: extraState.pmLinks.filter((x: AnyRec) => x.platform === platform).length, total: extraState.pmLinks.length, detail: '演示轮询完成（Mock）', demo: true });
});

// ---------------------------------------------------------------- 版本中心 / 模型供应商
const VERSION_TYPES = [
  { type: 'prompt', label: '提示词', reserved: false, gate_suites: ['analysis'] },
  { type: 'skill', label: '技能', reserved: false, gate_suites: ['support', 'selection'] },
  { type: 'agent_config', label: 'Agent 配置', reserved: false, gate_suites: ['analysis'] },
  { type: 'knowledge', label: '知识库', reserved: false, gate_suites: ['hotspot'] },
  { type: 'eval_set', label: '评估集', reserved: true, gate_suites: ['hotspot', 'selection', 'support', 'analysis'] },
  { type: 'support_policy', label: '客服政策', reserved: false, gate_suites: ['support'] },
  { type: 'merchant_cost', label: '商家成本', reserved: false, gate_suites: ['selection'] },
];
function versionAssets(s: Store): AnyRec[] {
  if (extraState.versionAssets.length) return extraState.versionAssets;
  const make = (asset_type: string, asset_id: string, name: string, content: AnyRec, source_version = 'mock-v1'): AnyRec => {
    const currentId = `${asset_type}-${asset_id}-v1`;
    const draftId = `${asset_type}-${asset_id}-v2`;
    return {
      asset_type, type_label: VERSION_TYPES.find((t) => t.type === asset_type)?.label ?? asset_type, asset_id, name, source_version,
      current_version: 'v1', current_version_id: currentId, content_hash: `mock-hash-${asset_id}-v1`, version_count: 2, draft_count: 1, pending_count: 1, drift: false, reserved: VERSION_TYPES.find((t) => t.type === asset_type)?.reserved ?? false, updated_at: mockAt(1, 10),
      source_content: content,
      versions: [
        { id: currentId, asset_type, asset_id, version: 'v1', content_hash: `mock-hash-${asset_id}-v1`, content, status: 'published', status_label: '已发布', author: 'admin', note: '演示当前版本', created_at: mockAt(3, 10), published_at: mockAt(3, 11), published_by: 'admin', gate: { passed: true, checks: [{ name: '演示门禁', passed: true, detail: '通过' }], blocked_reasons: [] }, approval_id: null, rollback_of: null, is_current: true, warnings: [] },
        { id: draftId, asset_type, asset_id, version: 'v2', content_hash: `mock-hash-${asset_id}-v2`, content: { ...content, note: '演示草稿：补充边界说明' }, status: 'pending', status_label: '待批准', author: 'operator', note: '演示草稿版本', created_at: mockAt(0, 9), published_at: null, published_by: null, gate: { passed: true, checks: [{ name: '演示门禁', passed: true, detail: '通过' }], blocked_reasons: [] }, approval_id: `mock-vap-${asset_id}`, rollback_of: null, is_current: false, warnings: [] },
      ],
    };
  };
  extraState.versionAssets = [
    ...extraState.prompts.slice(0, 2).map((p: AnyRec) => make('prompt', p.id, p.name, { template: p.template, scene: p.scene })),
    ...extraState.skills.slice(0, 2).map((sk: AnyRec) => make('skill', sk.name, sk.title, { version: sk.version, tools: sk.tools, description: sk.description })),
    make('agent_config', 'Selector', 'Selector Agent 配置', { tools: ['analyze_selection', 'calc_profit'], model: '演示模型（Mock）' }),
    make('knowledge', 'mock-pb-01', '用评论挖需求 Playbook', { steps: PLAYBOOKS[0].steps }),
    make('eval_set', 'golden-demo', '演示黄金评估集', { suites: ['hotspot', 'selection', 'support', 'analysis'], n: 160 }),
    ...s.policies.slice(0, 2).map((p: AnyRec) => make('support_policy', p.id, p.title ?? p.id, { body: p.body ?? p.text ?? '演示政策' })),
    ...s.costs.slice(0, 1).map((c: AnyRec) => make('merchant_cost', c.id, '淘宝宠物用品成本', { platform: c.platform, category: c.category, shipping_cny: c.shipping_cny })),
  ];
  extraState.versionApprovals = extraState.versionAssets.flatMap((a: AnyRec) => a.versions.filter((v: AnyRec) => v.status === 'pending').map((v: AnyRec) => ({ id: v.approval_id, version_id: v.id, asset_type: a.asset_type, asset_id: a.asset_id, version: v.version, status: 'pending', requested_by: v.author, requested_at: v.created_at, type_label: a.type_label, title: a.name })));
  return extraState.versionAssets;
}
function findVersionAsset(s: Store, type: string, id: string): AnyRec | undefined { return versionAssets(s).find((a) => a.asset_type === decodeURIComponent(type) && a.asset_id === decodeURIComponent(id)); }
function assetListItem(a: AnyRec): AnyRec { const { versions: _v, source_content: _c, ...rest } = a; return rest; }
route(R('/api/versioning/assets'), ['GET'], ({ s }) => ok({ items: versionAssets(s).map(assetListItem), types: VERSION_TYPES, demo: true }));
route(R('/api/versioning/assets/([^/]+)/([^/]+)/versions'), ['POST'], ({ s, body }, m) => {
  const asset = findVersionAsset(s, m[1], m[2]);
  if (!asset) return notFound('资产不存在（演示数据中无此资产）');
  const version = { id: `${asset.asset_type}-${asset.asset_id}-v${asset.versions.length + 1}`, asset_type: asset.asset_type, asset_id: asset.asset_id, version: `v${asset.versions.length + 1}`, content_hash: `mock-hash-${asset.asset_id}-${Date.now()}`, content: body.content ?? { note: '演示新版本' }, status: 'draft', status_label: '草稿', author: mockUsername(), note: bodyStr(body, 'note', '演示新版本'), created_at: mockAt(0, 10), published_at: null, published_by: null, gate: null, approval_id: null, rollback_of: null, is_current: false, warnings: [] };
  asset.versions.unshift(version); asset.version_count = asset.versions.length; asset.draft_count += 1;
  return ok({ version, demo: true });
});
route(R('/api/versioning/assets/([^/]+)/([^/]+)/rollback'), ['POST'], ({ s, body }, m) => {
  const asset = findVersionAsset(s, m[1], m[2]);
  if (!asset) return notFound('资产不存在（演示数据中无此资产）');
  const target = asset.versions.find((v: AnyRec) => v.id === body.version_id || v.version === body.version) ?? asset.versions[asset.versions.length - 1];
  asset.versions.forEach((v: AnyRec) => { v.is_current = v.id === target.id; if (v.id === target.id) { v.status = 'published'; v.status_label = '已发布'; v.published_at = mockAt(0, 10); v.published_by = mockUsername(); } });
  asset.current_version = target.version; asset.current_version_id = target.id; asset.content_hash = target.content_hash;
  return ok({ message: '演示模式：回滚已本地模拟', asset: assetListItem(asset), demo: true });
});
route(R('/api/versioning/assets/([^/]+)/([^/]+)'), ['GET'], ({ s }, m) => {
  const asset = findVersionAsset(s, m[1], m[2]);
  if (!asset) return notFound('资产不存在（演示数据中无此资产）');
  const current = asset.versions.find((v: AnyRec) => v.is_current) ?? asset.versions[0];
  return ok({ asset_type: asset.asset_type, type_label: asset.type_label, asset_id: asset.asset_id, name: asset.name, source_version: asset.source_version, current, source_content: asset.source_content, drift: asset.drift, versions: asset.versions, gate_suites: VERSION_TYPES.find((t) => t.type === asset.asset_type)?.gate_suites ?? [], reserved: asset.reserved, demo: true });
});
route(R('/api/versioning/versions/([^/]+)/submit'), ['POST'], ({ s }, m) => {
  const assets = versionAssets(s);
  for (const asset of assets) {
    const version = asset.versions.find((v: AnyRec) => v.id === decodeURIComponent(m[1]));
    if (version) {
      version.status = 'pending'; version.status_label = '待批准'; version.gate = { passed: true, checks: [{ name: '演示门禁', passed: true, detail: '通过' }], blocked_reasons: [] }; version.approval_id = nextId('mock-vap');
      extraState.versionApprovals.unshift({ id: version.approval_id, version_id: version.id, asset_type: asset.asset_type, asset_id: asset.asset_id, version: version.version, status: 'pending', requested_by: mockUsername(), requested_at: mockAt(0, 10), type_label: asset.type_label, title: asset.name });
      return ok({ blocked: false, message: '演示模式：版本已提交审批（Mock）', gate: version.gate, version, demo: true });
    }
  }
  return notFound('版本不存在（演示数据中无此版本）');
});
route(R('/api/versioning/approvals'), ['GET'], ({ s }) => { versionAssets(s); return ok({ items: extraState.versionApprovals, total: extraState.versionApprovals.length, demo: true }); });
route(R('/api/versioning/approvals/([^/]+)/decide'), ['POST'], ({ s, body }, m) => {
  const approval = extraState.versionApprovals.find((x: AnyRec) => x.id === decodeURIComponent(m[1]));
  if (!approval) return notFound('审批不存在（演示数据中无此审批）');
  const approve = body.decision === 'approve' || body.decision === 'approved' || body.approve === true;
  approval.status = approve ? 'approved' : 'rejected';
  const asset = findVersionAsset(s, approval.asset_type, approval.asset_id);
  const version = asset?.versions.find((v: AnyRec) => v.id === approval.version_id);
  if (asset && version) {
    if (approve) { asset.versions.forEach((v: AnyRec) => { v.is_current = v.id === version.id; }); version.status = 'published'; version.status_label = '已发布'; version.published_at = mockAt(0, 10); version.published_by = mockUsername(); asset.current_version = version.version; asset.current_version_id = version.id; asset.content_hash = version.content_hash; }
    else { version.status = 'rejected'; version.status_label = '已拒绝'; }
    asset.pending_count = asset.versions.filter((v: AnyRec) => v.status === 'pending').length;
  }
  return ok({ message: approve ? '演示模式：版本已批准发布（Mock）' : '演示模式：版本已拒绝（Mock）', approval, demo: true });
});
route(R('/api/versioning/diff'), ['GET'], ({ s, q }) => {
  const asset = findVersionAsset(s, q.get('asset_type') ?? 'prompt', q.get('asset_id') ?? 'mock-prompt-01') ?? versionAssets(s)[0];
  const from = asset.versions.find((v: AnyRec) => v.id === q.get('from_version') || v.version === q.get('from_version')) ?? asset.versions[asset.versions.length - 1];
  const to = asset.versions.find((v: AnyRec) => v.id === q.get('to_version') || v.version === q.get('to_version')) ?? asset.versions[0];
  const fields = [{ path: 'note', change: 'modified', before: from.content?.note ?? '演示旧版本', after: to.content?.note ?? '演示新版本：补充边界说明', is_text: true, added_items: [], removed_items: [] }, { path: 'version', change: 'modified', before: from.version, after: to.version, is_text: false, added_items: [], removed_items: [] }];
  return ok({ from_version: from.version, to_version: to.version, fields, summary: { changed_fields: fields.length, text_fields: 1, identical: false }, demo: true });
});
route(R('/api/versioning/runs/([^/]+)/versions'), ['GET'], ({ s }, m) => {
  const run = findRun(s, m[1]);
  const versions = versionAssets(s).slice(0, 3).map((a: AnyRec) => ({ asset_type: a.asset_type, asset_id: a.asset_id, name: a.name, version: a.current_version, version_id: a.current_version_id }));
  return ok({ found: Boolean(run), versions, note: run ? '演示数据：运行关联版本为展示口径' : '演示数据中无此运行，仍返回演示版本清单', demo: true });
});

const MODEL_PROVIDERS = [
  { id: 'mock', name: '演示模型（Mock）', category: '演示', base_url: '', auth_env: '', needs_key: false, litellm_prefix: 'mock', protocol: 'mock', probe: '演示探测', models: [{ id: 'mock-demo', label: '演示模型（Mock）', tools: true, streaming: true, structured: true, note: '展示用，不调用真实模型' }], billing: '演示免费', docs_url: 'https://example.com/demo/model', borrow: '演示预设', extra_fields: [] },
  { id: 'deepseek', name: 'DeepSeek', category: '国内', base_url: 'https://api.deepseek.com', auth_env: 'DEEPSEEK_API_KEY', needs_key: true, litellm_prefix: 'deepseek', protocol: 'openai-compatible', probe: 'models', models: [{ id: 'deepseek-chat', label: 'DeepSeek Chat', tools: true, streaming: true, structured: true, note: '真实模式需配置密钥' }], billing: '按量计费', docs_url: 'https://api-docs.deepseek.com', borrow: '官方 API / LiteLLM', extra_fields: [] },
  { id: 'qwen', name: '通义千问', category: '国内', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', auth_env: 'DASHSCOPE_API_KEY', needs_key: true, litellm_prefix: 'dashscope', protocol: 'openai-compatible', probe: 'models', models: [{ id: 'qwen-plus', label: 'Qwen Plus', tools: true, streaming: true, structured: true, note: '真实模式需配置密钥' }], billing: '按量计费', docs_url: 'https://help.aliyun.com/zh/model-studio', borrow: '官方 API / LiteLLM', extra_fields: [] },
  { id: 'openai', name: 'OpenAI', category: '国际', base_url: 'https://api.openai.com/v1', auth_env: 'OPENAI_API_KEY', needs_key: true, litellm_prefix: 'openai', protocol: 'openai', probe: 'models', models: [{ id: 'gpt-4o-mini', label: 'GPT-4o mini', tools: true, streaming: true, structured: true, note: '真实模式需配置密钥' }], billing: '按量计费', docs_url: 'https://platform.openai.com/docs', borrow: '官方 API / LiteLLM', extra_fields: [] },
  { id: 'claude', name: 'Claude', category: '国际', base_url: 'https://api.anthropic.com', auth_env: 'ANTHROPIC_API_KEY', needs_key: true, litellm_prefix: 'anthropic', protocol: 'anthropic', probe: 'messages', models: [{ id: 'claude-sonnet', label: 'Claude Sonnet', tools: true, streaming: true, structured: true, note: '真实模式需配置密钥' }], billing: '按量计费', docs_url: 'https://docs.anthropic.com', borrow: '官方 API / LiteLLM', extra_fields: [] },
  { id: 'gemini', name: 'Gemini', category: '国际', base_url: 'https://generativelanguage.googleapis.com', auth_env: 'GEMINI_API_KEY', needs_key: true, litellm_prefix: 'gemini', protocol: 'gemini', probe: 'models', models: [{ id: 'gemini-flash', label: 'Gemini Flash', tools: true, streaming: true, structured: true, note: '真实模式需配置密钥' }], billing: '按量计费', docs_url: 'https://ai.google.dev/gemini-api/docs', borrow: '官方 API / LiteLLM', extra_fields: [] },
  { id: 'custom', name: '自定义 OpenAI-compatible', category: '自定义', base_url: '', auth_env: 'CUSTOM_LLM_API_KEY', needs_key: true, litellm_prefix: 'openai', protocol: 'openai-compatible', probe: 'models', models: [{ id: 'custom-model', label: '自定义模型', tools: true, streaming: true, structured: true, note: '真实模式填写 Base URL 与密钥' }], billing: '按服务商计费', docs_url: 'https://example.com/demo/custom-model', borrow: 'OpenAI-compatible 协议', extra_fields: [{ key: 'base_url', label: 'Base URL', required: true }] },
];
function providerStatus(p: AnyRec): AnyRec {
  const configured = p.id === 'mock';
  return { provider: p.id, configured, key_source: configured ? 'mock_demo' : 'unset', key_masked: configured ? 'mock••••demo' : '', base_url: p.base_url, model: p.models[0]?.id ?? '', needs_key: p.needs_key && !configured, auth_env: p.auth_env };
}
route(R('/api/admin/model-providers/presets'), ['GET'], () => ok({ items: MODEL_PROVIDERS.map((p) => ({ ...p, status: providerStatus(p) })), scenes: ['selection', 'support', 'analysis', 'hotspot', 'listing', 'review'], counts: { total: MODEL_PROVIDERS.length, providers: MODEL_PROVIDERS.length, models: MODEL_PROVIDERS.reduce((sum, p) => sum + (p.models?.length ?? 0), 0), configured: 1, needs_key: MODEL_PROVIDERS.filter((p) => p.needs_key).length }, encryption: { enabled: true, note: '演示数据：真实模式密钥加密保存' }, routes: extraState.modelRoutes, demo: true }));
route(R('/api/admin/model-providers/status'), ['GET'], () => ok({ effective_mode: 'llm', llm: llmStatusView(), scenes: Object.entries(extraState.modelRoutes).map(([scene, provider]) => ({ scene, provider, model: '演示模型（Mock）', status: 'mock_demo' })), note: '演示数据（Mock）：模型状态为展示口径', demo: true }));
route(R('/api/admin/model-providers/config'), ['POST'], ({ body }) => ok({ provider: bodyStr(body, 'provider', 'mock'), configured: true, key_source: 'mock_demo', key_masked: 'mock••••demo', base_url: bodyStr(body, 'base_url', ''), model: bodyStr(body, 'model', 'mock-demo'), needs_key: false, auth_env: '', demo: true, message: '演示模式：未保存真实密钥' }));
route(R('/api/admin/model-providers/config/([^/]+)'), ['DELETE'], (_ctx, m) => demoOk({ provider: decodeURIComponent(m[1]), deleted: true }));
route(R('/api/admin/model-providers/test'), ['POST'], ({ body }) => ok({ ok: true, category: 'mock_demo', category_label: '演示连通', message: '演示模式：未真实调用模型服务（Mock）', recovery: '', latency_ms: 120, model_checked: bodyStr(body, 'model', 'mock-demo'), detail: '演示测试结果', demo: true }));
route(R('/api/admin/model-providers/routes'), ['PUT', 'POST'], ({ body }) => { Object.assign(extraState.modelRoutes, body.routes ?? body); return ok({ routes: extraState.modelRoutes, demo: true, message: '演示模式：模型路由已本地模拟保存' }); });
route(R('/api/admin/model-providers/costs'), ['GET'], () => { const costs = llmCostsSummary(); return ok({ total: costs.total, by_provider: [{ provider: 'mock', ...usageAgg(costs.total.calls, costs.total.prompt_tokens, costs.total.completion_tokens, costs.total.cost_cny) }], by_model: Object.entries(costs.by_model).map(([model, v]: [string, AnyRec]) => ({ model, ...usageAgg(v.calls, v.prompt_tokens, v.completion_tokens, v.cost_cny) })), basis: '演示数据（Mock）：成本按演示条目汇总', demo: true }); });

// ---------------------------------------------------------------- 分发入口
export function mockHealth(): AnyRec {
  return healthView();
}
function parseBody(bodyText?: string | null): AnyRec {
  if (!bodyText) return {};
  try { const parsed = JSON.parse(bodyText) as unknown; return parsed && typeof parsed === 'object' ? parsed as AnyRec : {}; } catch { return {}; }
}
function persistMockStore(): void {
  try {
    const s = getStore();
    localStorage.setItem('cp_mock_store_v1', JSON.stringify({
      version: 1, tickets: s.tickets, orders: s.orders, pipelines: s.pipelines,
      priceProposals: s.priceProposals, runs: s.runs, proposals: s.proposals,
      notifications: s.notifications, materials: [...s.materials.entries()],
      chains: [...s.chains.entries()], analyses: [...s.analyses.entries()],
      loops: [...s.loops.entries()], seq: s.seq,
    }));
  } catch { /* localStorage 不可用时演示进度不持久化 */ }
}
export function mockDispatch(method: string, pathWithQuery: string, bodyText?: string | null): MockResponse {
  const upperMethod = method.toUpperCase();
  const [rawPath, rawQuery = ''] = pathWithQuery.split('?');
  const path = rawPath.startsWith('/api/') ? rawPath : `/api${rawPath.startsWith('/') ? rawPath : `/${rawPath}`}`;
  const ctx: Ctx = { s: getStore(), method: upperMethod, path, q: new URLSearchParams(rawQuery), body: parseBody(bodyText) };
  let methodMismatch = false;
  for (const item of routes) {
    const match = path.match(item.pattern);
    if (!match) continue;
    if (!item.methods.includes(upperMethod)) { methodMismatch = true; continue; }
    try { const result = item.handler(ctx, match); if (upperMethod !== 'GET' && result.status < 400) persistMockStore(); return result; } catch (error) { console.warn('[mock] handler failed', path, error); return { status: 200, json: { items: [], total: 0, demo: true, notice: '演示数据（Mock）：该演示接口已降级为空结果', error_recovered: true } }; }
  }
  if (path.includes('download') || path.includes('export') || path.endsWith('.csv')) return textOk(csvText(['演示字段', '演示值'], [['mode', 'mock_demo'], ['path', path]]), 'text/csv; charset=utf-8');
  if (methodMismatch) return { status: 405, json: { error: { code: 'method_not_allowed', message: '演示模式：该操作暂不支持' }, demo: true } };
  if (upperMethod === 'GET') return ok({ items: [], total: 0, page: 1, page_size: 20, total_pages: 0, results: [], demo: true, notice: '演示数据（Mock）' });
  return demoOk({ id: nextId('mock'), path, ...Object.fromEntries(Object.entries(ctx.body).filter(([k]) => ['id', 'name', 'title', 'status', 'kind'].includes(k))) });
}
