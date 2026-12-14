// Pages 展示版演示数据集（deep2-pages）：像真实运营数据且自洽。
// 自洽口径：订单引用商品与客户、工单引用订单、库存已占用由待发货订单推导、
// 复盘/周报/类目数字全部由订单聚合函数现算、待批准计数由工单/提议/流水线/运行记录现算。
// 全部为演示数据（Mock），不含真实密钥与内部 ID；界面由 AppShell 全局标识明示。

export type AnyRec = Record<string, any>;

const now = new Date();
function at(daysAgo: number, hour = 10, minute = 0): string {
  const d = new Date(now);
  d.setDate(d.getDate() - daysAgo);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString();
}
function dateStr(daysAgo: number): string {
  const d = new Date(now);
  d.setDate(d.getDate() - daysAgo);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
export const MOCK_TODAY = dateStr(0);
export const MOCK_NOW_ISO = now.toISOString();
export { at as mockAt, dateStr as mockDateStr };

export const PLATFORM_LABELS: Record<string, string> = {
  taobao: '淘宝', pinduoduo: '拼多多', douyin: '抖音', jd: '京东', tmall: '天猫', other: '其他',
};
export const ORDER_STATUS_LABELS: Record<string, string> = {
  pending_pay: '待付款', pending_ship: '待发货', shipped: '已发货', completed: '已完成',
  refunding: '退款中', refunded: '已退款', cancelled: '已取消',
};

// ---------------------------------------------------------------- 商品与 SKU
export interface MockProduct {
  id: string; name: string; category: string; platform: string;
  price: number; cost: number; status: string; lifecycle: string;
  sales30d: number; createdDaysAgo: number;
  skus: { id: string; sku_code: string; spec: string; price: number; cost: number; stock: number; threshold: number }[];
}

export const PRODUCTS: MockProduct[] = [
  { id: 'mp-1001', name: '宠物智能喂食器 Pro', category: '宠物用品', platform: 'taobao', price: 299, cost: 148, status: 'on_sale', lifecycle: 'growth', sales30d: 412, createdDaysAgo: 46,
    skus: [{ id: 'sku-1001a', sku_code: 'PF-PRO-WHT', spec: '白色 · 4L', price: 299, cost: 148, stock: 86, threshold: 20 }, { id: 'sku-1001b', sku_code: 'PF-PRO-GRY', spec: '灰色 · 4L', price: 299, cost: 148, stock: 41, threshold: 15 }] },
  { id: 'mp-1002', name: '宠物自动饮水机 2L', category: '宠物用品', platform: 'taobao', price: 159, cost: 72, status: 'on_sale', lifecycle: 'mature', sales30d: 356, createdDaysAgo: 88,
    skus: [{ id: 'sku-1002a', sku_code: 'WD-2L-WHT', spec: '白色 · 2L', price: 159, cost: 72, stock: 132, threshold: 25 }] },
  { id: 'mp-1003', name: '全自动猫砂盆', category: '宠物用品', platform: 'douyin', price: 499, cost: 268, status: 'on_sale', lifecycle: 'growth', sales30d: 98, createdDaysAgo: 30,
    skus: [{ id: 'sku-1003a', sku_code: 'LB-AUTO-01', spec: '标准版', price: 499, cost: 268, stock: 23, threshold: 10 }] },
  { id: 'mp-1004', name: '狗狗防爆冲牵引绳', category: '宠物用品', platform: 'pinduoduo', price: 49, cost: 18, status: 'on_sale', lifecycle: 'mature', sales30d: 623, createdDaysAgo: 120,
    skus: [{ id: 'sku-1004a', sku_code: 'LS-150-BLK', spec: '黑色 · 1.5m', price: 49, cost: 18, stock: 540, threshold: 60 }] },
  { id: 'mp-1005', name: '猫抓板瓦楞纸', category: '宠物用品', platform: 'pinduoduo', price: 39, cost: 12, status: 'on_sale', lifecycle: 'decline', sales30d: 287, createdDaysAgo: 150,
    skus: [{ id: 'sku-1005a', sku_code: 'SB-CAT-01', spec: '大号', price: 39, cost: 12, stock: 18, threshold: 40 }] },
  { id: 'mp-1006', name: '宠物湿巾 80 抽', category: '宠物用品', platform: 'taobao', price: 29.9, cost: 9, status: 'on_sale', lifecycle: 'mature', sales30d: 845, createdDaysAgo: 200,
    skus: [{ id: 'sku-1006a', sku_code: 'WP-80-01', spec: '80 抽 · 单包', price: 29.9, cost: 9, stock: 960, threshold: 120 }] },
  { id: 'mp-1007', name: '宠物烘干箱', category: '宠物用品', platform: 'jd', price: 699, cost: 385, status: 'on_sale', lifecycle: 'growth', sales30d: 41, createdDaysAgo: 22,
    skus: [{ id: 'sku-1007a', sku_code: 'DR-BOX-01', spec: '65L 标准版', price: 699, cost: 385, stock: 12, threshold: 15 }] },
  { id: 'mp-1008', name: '冻干猫粮 500g', category: '宠物食品', platform: 'taobao', price: 89, cost: 45, status: 'on_sale', lifecycle: 'growth', sales30d: 502, createdDaysAgo: 60,
    skus: [{ id: 'sku-1008a', sku_code: 'FD-CAT-500', spec: '鸡肉味 · 500g', price: 89, cost: 45, stock: 210, threshold: 50 }] },
  { id: 'mp-1009', name: '车载座椅缝隙收纳盒', category: '汽车用品', platform: 'douyin', price: 59, cost: 22, status: 'draft', lifecycle: 'new', sales30d: 0, createdDaysAgo: 3,
    skus: [{ id: 'sku-1009a', sku_code: 'CAR-GAP-01', spec: '黑色', price: 59, cost: 22, stock: 76, threshold: 20 }] },
];

export function productById(id: string): MockProduct | undefined {
  return PRODUCTS.find((p) => p.id === id);
}
export function productStock(p: MockProduct): number {
  return p.skus.reduce((s, k) => s + k.stock, 0);
}

// ---------------------------------------------------------------- 客户与订单
export interface MockCustomer { key: string; nick: string; province: string; city: string }
export const CUSTOMERS: MockCustomer[] = [
  { key: 'cust-01', nick: '演示买家·小橙', province: '浙江省', city: '杭州市' },
  { key: 'cust-02', nick: '演示买家·阿哲', province: '江苏省', city: '南京市' },
  { key: 'cust-03', nick: '演示买家·米粒', province: '广东省', city: '深圳市' },
  { key: 'cust-04', nick: '演示买家·大刘', province: '四川省', city: '成都市' },
  { key: 'cust-05', nick: '演示买家·朵朵', province: '上海市', city: '上海市' },
  { key: 'cust-06', nick: '演示买家·老陈', province: '湖北省', city: '武汉市' },
  { key: 'cust-07', nick: '演示买家·小满', province: '山东省', city: '青岛市' },
  { key: 'cust-08', nick: '演示买家·阿May', province: '福建省', city: '厦门市' },
  { key: 'cust-09', nick: '演示买家·团团', province: '河南省', city: '郑州市' },
  { key: 'cust-10', nick: '演示买家·北北', province: '北京市', city: '北京市' },
  { key: 'cust-11', nick: '演示买家·小鱼', province: '浙江省', city: '宁波市' },
  { key: 'cust-12', nick: '演示买家·阿凯', province: '湖南省', city: '长沙市' },
];

export interface MockOrder {
  id: number; order_no: string; product_id: string; sku_code: string;
  customer_key: string; quantity: number; unit_price: number;
  freight: number; discount: number; status: string; daysAgo: number; hour: number;
  reason_code: string; carrier?: string; tracking_no?: string; shippedDaysAgo?: number;
  notes: { id: number; author: string; text: string; created_at: string }[];
  archived: boolean;
}

function order(id: number, productId: string, sku: string, cust: string, qty: number, status: string, daysAgo: number, hour: number, extra: Partial<MockOrder> = {}): MockOrder {
  const p = productById(productId)!;
  return {
    id, order_no: `MOCK${String(2026121400 + id)}`, product_id: productId, sku_code: sku,
    customer_key: cust, quantity: qty, unit_price: p.price, freight: 0, discount: 0,
    status, daysAgo, hour, reason_code: '', notes: [], archived: false, ...extra,
  };
}

export const ORDERS: MockOrder[] = [
  order(1, 'mp-1001', 'PF-PRO-WHT', 'cust-01', 1, 'completed', 6, 9, { carrier: '中通快递', tracking_no: 'MOCKZT1001', shippedDaysAgo: 5 }),
  order(2, 'mp-1006', 'WP-80-01', 'cust-02', 3, 'completed', 6, 14, { discount: 6, carrier: '圆通速递', tracking_no: 'MOCKYT1002', shippedDaysAgo: 5 }),
  order(3, 'mp-1002', 'WD-2L-WHT', 'cust-03', 1, 'completed', 5, 10, { carrier: '顺丰速运', tracking_no: 'MOCKSF1003', shippedDaysAgo: 4 }),
  order(4, 'mp-1004', 'LS-150-BLK', 'cust-04', 2, 'completed', 5, 16, { carrier: '中通快递', tracking_no: 'MOCKZT1004', shippedDaysAgo: 4 }),
  order(5, 'mp-1008', 'FD-CAT-500', 'cust-01', 2, 'completed', 4, 11, { discount: 10, carrier: '申通快递', tracking_no: 'MOCKST1005', shippedDaysAgo: 3 }),
  order(6, 'mp-1003', 'LB-AUTO-01', 'cust-05', 1, 'refunded', 4, 15, { reason_code: 'quality', carrier: '京东物流', tracking_no: 'MOCKJD1006', shippedDaysAgo: 3 }),
  order(7, 'mp-1001', 'PF-PRO-GRY', 'cust-06', 1, 'completed', 3, 9, { carrier: '中通快递', tracking_no: 'MOCKZT1007', shippedDaysAgo: 2 }),
  order(8, 'mp-1005', 'SB-CAT-01', 'cust-07', 2, 'completed', 3, 13, { carrier: '极兔速递', tracking_no: 'MOCKJT1008', shippedDaysAgo: 2 }),
  order(9, 'mp-1007', 'DR-BOX-01', 'cust-08', 1, 'refunding', 3, 17, { reason_code: 'size_mismatch', carrier: '顺丰速运', tracking_no: 'MOCKSF1009', shippedDaysAgo: 2 }),
  order(10, 'mp-1006', 'WP-80-01', 'cust-09', 5, 'completed', 2, 10, { discount: 15, carrier: '圆通速递', tracking_no: 'MOCKYT1010', shippedDaysAgo: 1 }),
  order(11, 'mp-1002', 'WD-2L-WHT', 'cust-10', 1, 'shipped', 2, 12, { carrier: '顺丰速运', tracking_no: 'MOCKSF1011', shippedDaysAgo: 1 }),
  order(12, 'mp-1008', 'FD-CAT-500', 'cust-03', 1, 'shipped', 2, 15, { carrier: '申通快递', tracking_no: 'MOCKST1012', shippedDaysAgo: 1 }),
  order(13, 'mp-1001', 'PF-PRO-WHT', 'cust-11', 1, 'shipped', 1, 9, { carrier: '中通快递', tracking_no: 'MOCKZT1013', shippedDaysAgo: 0 }),
  order(14, 'mp-1004', 'LS-150-BLK', 'cust-12', 1, 'shipped', 1, 11, { carrier: '极兔速递', tracking_no: 'MOCKJT1014', shippedDaysAgo: 0 }),
  order(15, 'mp-1003', 'LB-AUTO-01', 'cust-02', 1, 'refunding', 1, 14, { reason_code: 'noise', carrier: '京东物流', tracking_no: 'MOCKJD1015', shippedDaysAgo: 0 }),
  order(16, 'mp-1008', 'FD-CAT-500', 'cust-05', 3, 'pending_ship', 0, 8),
  order(17, 'mp-1001', 'PF-PRO-WHT', 'cust-07', 1, 'pending_ship', 0, 9),
  order(18, 'mp-1006', 'WP-80-01', 'cust-01', 2, 'pending_ship', 0, 10),
  order(19, 'mp-1002', 'WD-2L-WHT', 'cust-04', 1, 'pending_pay', 0, 10),
  order(20, 'mp-1005', 'SB-CAT-01', 'cust-08', 1, 'completed', 6, 18, { carrier: '极兔速递', tracking_no: 'MOCKJT1020', shippedDaysAgo: 5 }),
  order(21, 'mp-1007', 'DR-BOX-01', 'cust-10', 1, 'completed', 5, 12, { carrier: '顺丰速运', tracking_no: 'MOCKSF1021', shippedDaysAgo: 4 }),
  order(22, 'mp-1004', 'LS-150-BLK', 'cust-09', 1, 'cancelled', 2, 18, { reason_code: 'changed_mind' }),
  order(23, 'mp-1006', 'WP-80-01', 'cust-11', 4, 'completed', 1, 16, { discount: 8, carrier: '圆通速递', tracking_no: 'MOCKYT1023', shippedDaysAgo: 0 }),
  order(24, 'mp-1008', 'FD-CAT-500', 'cust-12', 2, 'refunded', 6, 12, { reason_code: 'taste', carrier: '申通快递', tracking_no: 'MOCKST1024', shippedDaysAgo: 5 }),
];

export function orderGoods(o: MockOrder): number { return o.unit_price * o.quantity; }
export function orderAmount(o: MockOrder): number { return orderGoods(o) + o.freight - o.discount; }
export function orderSettlement(o: MockOrder): number | null {
  if (!['completed', 'shipped'].includes(o.status)) return null;
  return Math.round(orderAmount(o) * 0.95 * 100) / 100;
}
export function customerByKey(key: string): MockCustomer {
  return CUSTOMERS.find((c) => c.key === key) ?? CUSTOMERS[0];
}
export function orderById(id: number): MockOrder | undefined { return ORDERS.find((o) => o.id === id); }

export const REASON_DICTIONARY = [
  { code: 'quality', label: '质量问题' },
  { code: 'size_mismatch', label: '尺寸不合适' },
  { code: 'noise', label: '噪音大' },
  { code: 'taste', label: '宠物不爱吃' },
  { code: 'changed_mind', label: '不想要了' },
  { code: 'logistics_damage', label: '物流破损' },
];
export function reasonLabel(code: string): string {
  return REASON_DICTIONARY.find((r) => r.code === code)?.label ?? code;
}

// ---------------------------------------------------------------- 客服工单
export interface MockTicket {
  id: string; customer_key: string; order_id: number | null;
  text: string; category: string; priority: string; status: string;
  policy_ids: string[]; draft: string; daysAgo: number; hour: number; minute: number;
  first_response_minutes: number | null; approved_by: string | null;
  final_reply: string | null; predicted_category?: string; escalation_level?: number;
}

export const TICKETS: MockTicket[] = [
  { id: 'MOCK-TKT-01', customer_key: 'cust-11', order_id: 13, text: '喂食器收到了，但是出粮口卡住了，怎么办？', category: 'quality', priority: 'high', status: 'pending_approval', policy_ids: ['POL-QUALITY-01'], draft: '您好，很抱歉给您添麻烦了。先请您断电后清理出粮口的残粮，再通电试一次；如果仍然卡粮，我们可以为您免费换新或安排退货退款，您看哪种更方便？（演示回复草稿）', daysAgo: 0, hour: 9, minute: 42, first_response_minutes: 4, approved_by: null, final_reply: null, predicted_category: 'quality', escalation_level: 1 },
  { id: 'MOCK-TKT-02', customer_key: 'cust-02', order_id: 15, text: '猫砂盆运行时声音有点大，晚上吵得睡不着，能退吗？', category: 'return', priority: 'normal', status: 'pending_approval', policy_ids: ['POL-RETURN-01'], draft: '您好，签收后 7 天内可以申请无理由退货。请在订单页提交退货申请，寄回后我们会及时处理退款；也可以先试试夜间模式，运行噪音会小一些。（演示回复草稿）', daysAgo: 0, hour: 8, minute: 15, first_response_minutes: 6, approved_by: null, final_reply: null, predicted_category: 'return', escalation_level: 1 },
  { id: 'MOCK-TKT-03', customer_key: 'cust-07', order_id: 17, text: '我下单的喂食器什么时候发货？急用', category: 'order_status', priority: 'normal', status: 'pending_approval', policy_ids: ['POL-SHIP-01'], draft: '您好，您的订单已进入打包队列，预计今天内发出，发货后会短信通知您单号，物流轨迹可在订单页实时查看。（演示回复草稿）', daysAgo: 0, hour: 9, minute: 5, first_response_minutes: 3, approved_by: null, final_reply: null, predicted_category: 'order_status' },
  { id: 'MOCK-TKT-04', customer_key: 'cust-04', order_id: 19, text: '饮水机滤芯多久换一次？有单独卖的吗', category: 'pre_sale', priority: 'low', status: 'pending_approval', policy_ids: ['POL-PRODUCT-01'], draft: '您好，建议每 2-4 周更换一次滤芯，店铺里有同款滤芯单独售卖，购买时选「滤芯」规格即可；新客首单还有小额优惠。（演示回复草稿）', daysAgo: 0, hour: 10, minute: 20, first_response_minutes: 5, approved_by: null, final_reply: null, predicted_category: 'pre_sale' },
  { id: 'MOCK-TKT-05', customer_key: 'cust-05', order_id: 16, text: '地址填错了，还没发货能改吗？', category: 'address_change', priority: 'high', status: 'sent', policy_ids: ['POL-ADDR-01'], draft: '您好，已为您修改收货地址，订单未发货时改地址不影响发货时效，请放心。（演示回复草稿）', daysAgo: 0, hour: 7, minute: 30, first_response_minutes: 2, approved_by: '演示运营', final_reply: '您好，已为您修改收货地址，订单未发货时改地址不影响发货时效，请放心。', predicted_category: 'address_change' },
  { id: 'MOCK-TKT-06', customer_key: 'cust-08', order_id: 9, text: '烘干箱尺寸比我家猫大很多，想退货', category: 'return', priority: 'normal', status: 'sent', policy_ids: ['POL-RETURN-01'], draft: '您好，可以申请退货。请在订单页提交退货申请并寄回商品，仓库签收后 1-2 个工作日退款原路返回。（演示回复草稿）', daysAgo: 1, hour: 15, minute: 10, first_response_minutes: 8, approved_by: '演示运营', final_reply: '您好，可以申请退货。请在订单页提交退货申请并寄回商品，仓库签收后 1-2 个工作日退款原路返回。', predicted_category: 'return' },
  { id: 'MOCK-TKT-07', customer_key: 'cust-03', order_id: 3, text: '饮水机用了三天水泵声音变大了', category: 'quality', priority: 'normal', status: 'resolved', policy_ids: ['POL-QUALITY-01'], draft: '您好，水泵异响多为滤芯堵塞导致，请先清洗滤芯与水泵仓；若仍有异响，我们免费寄送替换水泵。（演示回复草稿）', daysAgo: 2, hour: 11, minute: 0, first_response_minutes: 7, approved_by: '演示运营', final_reply: '您好，水泵异响多为滤芯堵塞导致，请先清洗滤芯与水泵仓；若仍有异响，我们免费寄送替换水泵。', predicted_category: 'quality' },
  { id: 'MOCK-TKT-08', customer_key: 'cust-09', order_id: 10, text: '湿巾能不能多买多优惠？', category: 'pre_sale', priority: 'low', status: 'rejected', policy_ids: ['POL-PRODUCT-01'], draft: '您好，湿巾 3 包以上有组合优惠，详情页可直接选购。（演示回复草稿）', daysAgo: 1, hour: 9, minute: 0, first_response_minutes: 9, approved_by: null, final_reply: null, predicted_category: 'pre_sale' },
];

export const POLICIES = [
  { id: 'POL-SHIP-01', category: 'order_status', title: '物流时效 48h', text: '下单后 48 小时内发货，物流轨迹实时更新', version: 2, status: 'active' },
  { id: 'POL-RETURN-01', category: 'return', title: '七天无理由退货', text: '签收后 7 天内可申请无理由退货，退款原路返回', version: 3, status: 'active' },
  { id: 'POL-QUALITY-01', category: 'quality', title: '质量问题先行赔付', text: '质量问题可换新或退货退款，运费由商家承担', version: 2, status: 'active' },
  { id: 'POL-ADDR-01', category: 'address_change', title: '发货前可改地址', text: '订单未发货时可修改收货地址', version: 1, status: 'active' },
  { id: 'POL-PRODUCT-01', category: 'pre_sale', title: '售前咨询口径', text: '参数与适配问题按详情页口径回复，不承诺未标注功效', version: 1, status: 'active' },
  { id: 'POL-COMP-01', category: 'complaint', title: '投诉 24h 回访', text: '投诉 24 小时内专人回访处理', version: 1, status: 'active' },
  { id: 'POL-INVOICE-01', category: 'invoice', title: '可开具发票', text: '支持电子普通发票，3 个工作日内开具', version: 1, status: 'active' },
];

// ---------------------------------------------------------------- 热点与品牌
function evidence(topic: string, n: number) {
  return [1, 2].slice(0, n).map((i) => ({
    source: i === 1 ? '演示源·电商观察' : '演示源·社媒热榜',
    title: `${topic} 相关报道${i}`,
    url: `https://example.com/demo/hotspot/${topic.length}/${i}`,
    excerpt: `演示摘录：${topic} 热度上升，多平台提及量增长（演示数据）。`,
    ts: at(1, 8), is_demo: true,
  }));
}

export const HOTSPOTS: AnyRec[] = [
  { id: 'mock-hs-1', topic: '宠物智能喂食器走红', market: 'domestic', category: '宠物用品', heat: 92, velocity: 2.3, baseline_missing: false, corroboration_score: 0.82, source_count: 3, brands: ['爪爪优选（演示品牌）', '宠乐派 PawJoy'], evidence: evidence('宠物智能喂食器走红', 2), is_demo: true },
  { id: 'mock-hs-2', topic: '自动猫砂盆成养猫刚需', market: 'domestic', category: '宠物用品', heat: 85, velocity: 1.9, baseline_missing: false, corroboration_score: 0.76, source_count: 3, brands: ['爪爪优选（演示品牌）'], evidence: evidence('自动猫砂盆成养猫刚需', 2), is_demo: true },
  { id: 'mock-hs-3', topic: '宠物饮水机滤芯订阅制', market: 'domestic', category: '宠物用品', heat: 78, velocity: 1.6, baseline_missing: false, corroboration_score: 0.7, source_count: 2, brands: ['汪喵工坊'], evidence: evidence('宠物饮水机滤芯订阅制', 2), is_demo: true },
  { id: 'mock-hs-4', topic: '冻干猫粮囤货季', market: 'domestic', category: '宠物食品', heat: 81, velocity: 1.7, baseline_missing: false, corroboration_score: 0.74, source_count: 3, brands: ['爪爪优选（演示品牌）'], evidence: evidence('冻干猫粮囤货季', 2), is_demo: true },
  { id: 'mock-hs-5', topic: '跨境 TikTok 宠物用品爆单', market: 'cross_border', category: '宠物用品', heat: 88, velocity: 2.1, baseline_missing: false, corroboration_score: 0.68, source_count: 2, brands: ['PawJoy Global'], evidence: evidence('跨境 TikTok 宠物用品爆单', 2), is_demo: true },
  { id: 'mock-hs-6', topic: '车载收纳小物热卖', market: 'domestic', category: '汽车用品', heat: 73, velocity: 1.4, baseline_missing: false, corroboration_score: 0.62, source_count: 2, brands: ['车品小站（演示品牌）'], evidence: evidence('车载收纳小物热卖', 2), is_demo: true },
  { id: 'mock-hs-7', topic: '宠物烘干箱测评出圈', market: 'domestic', category: '宠物用品', heat: 69, velocity: 1.2, baseline_missing: true, corroboration_score: 0.55, source_count: 2, brands: ['爪爪优选（演示品牌）'], evidence: evidence('宠物烘干箱测评出圈', 2), is_demo: true },
  { id: 'mock-hs-8', topic: '平价猫抓板销量回升', market: 'domestic', category: '宠物用品', heat: 64, velocity: 0.9, baseline_missing: false, corroboration_score: 0.5, source_count: 2, brands: ['喵星人'], evidence: evidence('平价猫抓板销量回升', 2), is_demo: true },
];

export const BRANDS: AnyRec[] = [
  { name: '爪爪优选（演示品牌）', category: '宠物用品', market: 'domestic', volume: 9200, sov: 0.21, sentiment: { positive: 0.66, neutral: 0.22, negative: 0.12 }, hotspot_count: 4, price_band: '¥99-299', is_demo: true },
  { name: '宠乐派 PawJoy', category: '宠物用品', market: 'domestic', volume: 6100, sov: 0.14, sentiment: { positive: 0.58, neutral: 0.28, negative: 0.14 }, hotspot_count: 2, price_band: '¥69-199', is_demo: true },
  { name: '汪喵工坊', category: '宠物用品', market: 'domestic', volume: 4300, sov: 0.1, sentiment: { positive: 0.52, neutral: 0.31, negative: 0.17 }, hotspot_count: 1, price_band: '¥49-149', is_demo: true },
  { name: 'PawJoy Global', category: '宠物用品', market: 'cross_border', volume: 3800, sov: 0.09, sentiment: { positive: 0.55, neutral: 0.3, negative: 0.15 }, hotspot_count: 1, price_band: '$19-59', is_demo: true },
  { name: '车品小站（演示品牌）', category: '汽车用品', market: 'domestic', volume: 2900, sov: 0.07, sentiment: { positive: 0.5, neutral: 0.33, negative: 0.17 }, hotspot_count: 1, price_band: '¥39-99', is_demo: true },
];

// ---------------------------------------------------------------- 评价
export interface MockReview {
  id: number; product_id: string; order_id: number; rating: number; content: string;
  sentiment: string; attribution: string; status: string; daysAgo: number;
}
export const REVIEWS: MockReview[] = [
  { id: 1, product_id: 'mp-1001', order_id: 1, rating: 5, content: '出差一周靠它喂猫，App 远程加粮很稳（演示评价）', sentiment: 'positive', attribution: 'function', status: 'replied', daysAgo: 5 },
  { id: 2, product_id: 'mp-1001', order_id: 7, rating: 4, content: '容量够大，就是清洗粮仓有点费劲（演示评价）', sentiment: 'positive', attribution: 'usability', status: 'unhandled', daysAgo: 2 },
  { id: 3, product_id: 'mp-1003', order_id: 6, rating: 2, content: '铲屎时有异响，退了（演示评价）', sentiment: 'negative', attribution: 'noise', status: 'improved', daysAgo: 3 },
  { id: 4, product_id: 'mp-1002', order_id: 3, rating: 5, content: '猫明显爱喝水了，静音不错（演示评价）', sentiment: 'positive', attribution: 'function', status: 'replied', daysAgo: 4 },
  { id: 5, product_id: 'mp-1006', order_id: 10, rating: 5, content: '湿巾厚实不连抽，回购款（演示评价）', sentiment: 'positive', attribution: 'quality', status: 'unhandled', daysAgo: 1 },
  { id: 6, product_id: 'mp-1008', order_id: 5, rating: 4, content: '冻干颗粒完整，猫吃得香（演示评价）', sentiment: 'positive', attribution: 'quality', status: 'replied', daysAgo: 3 },
  { id: 7, product_id: 'mp-1007', order_id: 21, rating: 3, content: '烘干效果可以，体积偏大（演示评价）', sentiment: 'neutral', attribution: 'size', status: 'unhandled', daysAgo: 4 },
  { id: 8, product_id: 'mp-1004', order_id: 4, rating: 5, content: '防爆冲确实有用，手感好（演示评价）', sentiment: 'positive', attribution: 'function', status: 'replied', daysAgo: 4 },
  { id: 9, product_id: 'mp-1005', order_id: 20, rating: 3, content: '猫抓得起劲，就是掉屑（演示评价）', sentiment: 'neutral', attribution: 'quality', status: 'unhandled', daysAgo: 5 },
];

// ---------------------------------------------------------------- Agent 运行与流水线
export interface MockRun {
  run_id: string; goal: string; status: string; daysAgo: number; hour: number;
  steps: { agent: string; action: string; duration_ms: number; evidence: string; conclusion: string }[];
  conclusions: string; approvals: { type: string; status: string; ref_id: string }[];
}
export const RUNS: MockRun[] = [
  { run_id: 'mock-run-01', goal: '评估宠物智能喂食器是否值得加码备货', status: 'completed', daysAgo: 1, hour: 9,
    steps: [
      { agent: 'Scout', action: '采集价格带与热点证据', duration_ms: 4200, evidence: '演示证据：价格带 ¥199-399，样本 128 条', conclusion: '中位价带竞争适中' },
      { agent: 'Selector', action: '五维评分与利润测算', duration_ms: 3100, evidence: '演示证据：毛利率约 42%', conclusion: '结论 Go，建议备货 300 台' },
      { agent: 'Critic', action: '质疑退货率假设', duration_ms: 1800, evidence: '演示证据：类目退货率 6%-9%', conclusion: '按 8% 退货率复算仍为 Go' },
    ],
    conclusions: '宠物智能喂食器结论 Go：毛利空间充足、热点增速靠前，建议备货 300 台并监控退货率（演示结论）。',
    approvals: [{ type: 'selection_go', status: 'approved', ref_id: 'mock-run-01' }] },
  { run_id: 'mock-run-02', goal: '复核全自动猫砂盆退货原因与定价', status: 'awaiting_approval', daysAgo: 0, hour: 8,
    steps: [
      { agent: 'Scout', action: '汇总近 7 天退货工单', duration_ms: 2600, evidence: '演示证据：退货 2 单，主因噪音与异响', conclusion: '噪音是主要退货原因' },
      { agent: 'Selector', action: '提出降价与详情页补充建议', duration_ms: 2400, evidence: '演示证据：降价 ¥30 后毛利率约 38%', conclusion: '建议降价并补充夜间模式说明，待批准' },
    ],
    conclusions: '猫砂盆建议：售价下调 ¥30 并在详情页补充噪音说明，待商家批准后执行（演示结论）。',
    approvals: [{ type: 'price_change', status: 'pending', ref_id: 'mock-run-02' }] },
  { run_id: 'mock-run-03', goal: '生成今日热点日报并给出可执行动作', status: 'completed', daysAgo: 0, hour: 7,
    steps: [
      { agent: 'Trend', action: '扫描热点并排序', duration_ms: 2900, evidence: '演示证据：8 条热点，喂食器居首', conclusion: '喂食器与猫砂盆为今日重点' },
      { agent: 'Reporter', action: '生成日报与动作清单', duration_ms: 1500, evidence: '演示证据：动作 3 条', conclusion: '日报已生成' },
    ],
    conclusions: '今日重点：喂食器加码投放、猫砂盆处理噪音退货、湿巾组合装促销（演示结论）。',
    approvals: [] },
  { run_id: 'mock-run-04', goal: '客服工单批量分流与草稿生成', status: 'awaiting_approval', daysAgo: 0, hour: 9,
    steps: [
      { agent: 'Support', action: '分流 4 条待处理工单', duration_ms: 1900, evidence: '演示证据：质量 1、退货 1、物流 1、售前 1', conclusion: '草稿已生成，待批准发送' },
    ],
    conclusions: '4 条工单草稿待批准，批准后由商家确认发送（演示结论）。',
    approvals: [{ type: 'support_drafts', status: 'pending', ref_id: 'mock-run-04' }] },
  { run_id: 'mock-run-05', goal: '周复盘：类目毛利与结论命中率', status: 'completed', daysAgo: 2, hour: 16,
    steps: [
      { agent: 'Reporter', action: '聚合订单与结论回填', duration_ms: 3300, evidence: '演示证据：近 7 天订单 24 单', conclusion: '宠物用品类目毛利居首' },
      { agent: 'Critic', action: '校验命中率样本量', duration_ms: 1200, evidence: '演示证据：已回填结论 3 条', conclusion: '样本偏小，命中率仅供参考' },
    ],
    conclusions: '周复盘已生成：宠物用品为强类目，猫砂盆需关注退货率（演示结论）。',
    approvals: [] },
];

export interface MockPipeline {
  id: string; category: string; market: string; budget: number; status: string;
  current_stage: string; daysAgo: number;
  stages: { key: string; status: string; artifact?: { title: string; summary: string; markdown: string } }[];
  gates: { key: string; label: string; status: string; reason?: string }[];
}
export const PIPELINES: MockPipeline[] = [
  { id: 'mock-pipe-01', category: '宠物智能喂食器', market: 'both', budget: 10000, status: 'awaiting_approval', current_stage: 'listing', daysAgo: 1,
    stages: [
      { key: 'selection', status: 'done', artifact: { title: '选品分析报告', summary: '结论 Go，毛利率约 42%（演示）', markdown: '# 选品分析（演示）\n宠物智能喂食器结论 Go。' } },
      { key: 'sourcing', status: 'done', artifact: { title: '货源确认', summary: '演示供应商 2 家，拿货价 ¥148', markdown: '# 货源确认（演示）\n拿货价 ¥148，起订 100 台。' } },
      { key: 'profit', status: 'done', artifact: { title: '利润复核', summary: '单台利润约 ¥86，回本约 117 台（演示）', markdown: '# 利润复核（演示）\n单台利润约 ¥86。' } },
      { key: 'listing', status: 'awaiting_approval', artifact: { title: 'Listing 策略', summary: '标题与卖点已生成，待定稿审批（演示）', markdown: '# Listing 策略（演示）\n标题：宠物智能喂食器 Pro 大容量远程投喂。' } },
      { key: 'launch', status: 'pending' },
      { key: 'calendar', status: 'pending' },
    ],
    gates: [
      { key: 'selection_go', label: '选品 Go 审批', status: 'approved' },
      { key: 'listing_final', label: 'Listing 定稿审批', status: 'pending' },
      { key: 'launch_plan', label: '开店计划审批', status: 'pending' },
    ] },
  { id: 'mock-pipe-02', category: '宠物自动饮水机', market: 'domestic', budget: 8000, status: 'completed', current_stage: 'calendar', daysAgo: 5,
    stages: [
      { key: 'selection', status: 'done', artifact: { title: '选品分析报告', summary: '结论 Go（演示）', markdown: '# 选品分析（演示）' } },
      { key: 'sourcing', status: 'done', artifact: { title: '货源确认', summary: '拿货价 ¥72（演示）', markdown: '# 货源确认（演示）' } },
      { key: 'profit', status: 'done', artifact: { title: '利润复核', summary: '单台利润约 ¥47（演示）', markdown: '# 利润复核（演示）' } },
      { key: 'listing', status: 'done', artifact: { title: 'Listing 策略', summary: '已定稿（演示）', markdown: '# Listing 策略（演示）' } },
      { key: 'launch', status: 'done', artifact: { title: '开店可行性', summary: '可上架（演示）', markdown: '# 开店可行性（演示）' } },
      { key: 'calendar', status: 'done', artifact: { title: '30 天日历', summary: '上架后 30 天运营节奏（演示）', markdown: '# 30 天日历（演示）\n第 1 周上架测款，第 2-4 周放量。' } },
    ],
    gates: [
      { key: 'selection_go', label: '选品 Go 审批', status: 'approved' },
      { key: 'listing_final', label: 'Listing 定稿审批', status: 'approved' },
      { key: 'launch_plan', label: '开店计划审批', status: 'approved' },
    ] },
];

export const PRICE_PROPOSALS = [
  { id: 'mock-pp-01', product_id: 'mp-1003', product_name: '全自动猫砂盆', channel_label: '抖音', current_price: 499, suggested_price: 469, basis: '退货率偏高且竞品中位价 ¥459，降价 ¥30 提升转化（演示依据）', status: 'pending', daysAgo: 0 },
  { id: 'mock-pp-02', product_id: 'mp-1005', product_name: '猫抓板瓦楞纸', channel_label: '拼多多', current_price: 39, suggested_price: 35, basis: '销量回升但库存偏低，小幅降价清仓换新（演示依据）', status: 'pending', daysAgo: 1 },
  { id: 'mock-pp-03', product_id: 'mp-1007', product_name: '宠物烘干箱', channel_label: '京东', current_price: 699, suggested_price: 659, basis: '测评热度上升，降价 ¥40 抢占搜索位（演示依据）', status: 'pending', daysAgo: 0 },
];

// ---------------------------------------------------------------- 假设/结论回填
export const HYPOTHESES = [
  { id: 1, product: '宠物智能喂食器 Pro', source_type: 'selection', source_id: 'mock-run-01', conclusion: '上架 30 天毛利率不低于 35%', expected_margin_rate: 0.35, expected_units: 300, status: 'verified_true', actual_margin_rate: 0.41, actual_units: 412, daysAgo: 20, deadlineDaysAgo: -10 },
  { id: 2, product: '宠物自动饮水机 2L', source_type: 'selection', source_id: 'mock-pipe-02', conclusion: '上架 30 天销量不低于 250 台', expected_margin_rate: 0.3, expected_units: 250, status: 'verified_true', actual_margin_rate: 0.34, actual_units: 356, daysAgo: 25, deadlineDaysAgo: -5 },
  { id: 3, product: '全自动猫砂盆', source_type: 'analysis', source_id: 'mock-ana-02', conclusion: '退货率控制在 8% 以内', expected_margin_rate: 0.32, expected_units: 120, status: 'pending', actual_margin_rate: null, actual_units: null, daysAgo: 4, deadlineDaysAgo: -26 },
  { id: 4, product: '宠物烘干箱', source_type: 'selection', source_id: 'mock-run-03', conclusion: '测评热度带动销量翻倍', expected_margin_rate: 0.28, expected_units: 80, status: 'verified_false', actual_margin_rate: 0.24, actual_units: 41, daysAgo: 18, deadlineDaysAgo: -12 },
];

// ---------------------------------------------------------------- 告警/活动/营销
export const ALERTS = [
  { id: 1, rule_code: 'low_stock', rule_label: '库存低水位', level: 'high', domain: 'inventory', title: '猫抓板瓦楞纸库存低于阈值', detail: '在手 18 件，阈值 40 件，按近 30 日销量约 2 天售罄（演示告警）', entity_ref: 'sku-1005a', status: 'open', daysAgo: 0 },
  { id: 2, rule_code: 'low_stock', rule_label: '库存低水位', level: 'medium', domain: 'inventory', title: '宠物烘干箱库存低于阈值', detail: '在手 12 台，阈值 15 台（演示告警）', entity_ref: 'sku-1007a', status: 'open', daysAgo: 0 },
  { id: 3, rule_code: 'refund_spike', rule_label: '订单退款率突升', level: 'high', domain: 'orders', title: '全自动猫砂盆近 7 天退货 2 单', detail: '退货主因为噪音与异响，建议补充详情页说明（演示告警）', entity_ref: 'mp-1003', status: 'open', daysAgo: 1 },
  { id: 4, rule_code: 'hotspot_velocity', rule_label: '热点速度异常', level: 'low', domain: 'market', title: '宠物智能喂食器热点增速靠前', detail: '增速 2.3，可考虑加码投放（演示告警）', entity_ref: 'mock-hs-1', status: 'acked', daysAgo: 1 },
];

export const CAMPAIGNS = [
  { id: 'mock-camp-01', name: '年终大促·宠物专场', platform: 'taobao', startDaysAgo: 3, endDaysAgo: -4, campaign_type: 'major_sale', target_gmv_cny: 30000, target_orders: 220, status: 'ongoing', note: '演示活动：满 299 减 30' },
  { id: 'mock-camp-02', name: '湿巾组合装日常促销', platform: 'taobao', startDaysAgo: 10, endDaysAgo: -20, campaign_type: 'regular', target_gmv_cny: 8000, target_orders: 300, status: 'ongoing', note: '演示活动：3 包组合价' },
  { id: 'mock-camp-03', name: '车载收纳新品首发', platform: 'douyin', startDaysAgo: -2, endDaysAgo: -16, campaign_type: 'new_launch', target_gmv_cny: 12000, target_orders: 200, status: 'preparing', note: '演示活动：待商品上架后开启' },
  { id: 'mock-camp-04', name: '双十一宠物清仓', platform: 'pinduoduo', startDaysAgo: 30, endDaysAgo: 20, campaign_type: 'clearance', target_gmv_cny: 15000, target_orders: 400, status: 'ended', note: '演示活动：已结束' },
];

// ---------------------------------------------------------------- 聚合（现算，保证自洽）
export function paidOrders(orders: MockOrder[] = ORDERS): MockOrder[] {
  return orders.filter((o) => !['pending_pay', 'cancelled'].includes(o.status));
}
export function ordersInWindow(days: number, orders: MockOrder[] = ORDERS): MockOrder[] {
  return orders.filter((o) => o.daysAgo < days);
}
export function sumAmount(list: MockOrder[]): number {
  return Math.round(list.reduce((s, o) => s + orderAmount(o), 0) * 100) / 100;
}
export function grossProfitOf(o: MockOrder): number {
  const p = productById(o.product_id);
  if (!p) return 0;
  const goods = orderGoods(o);
  const cost = p.cost * o.quantity;
  const fee = goods * 0.05;
  return Math.round((goods - cost - fee) * 100) / 100;
}
export function categoryAggregates(orders: MockOrder[] = ORDERS) {
  const byCat = new Map<string, { amount: number; gross: number; orders: number; refunds: number; units: number }>();
  for (const o of paidOrders(orders)) {
    const p = productById(o.product_id);
    if (!p) continue;
    const cur = byCat.get(p.category) ?? { amount: 0, gross: 0, orders: 0, refunds: 0, units: 0 };
    cur.amount += orderAmount(o);
    cur.gross += grossProfitOf(o);
    cur.orders += 1;
    cur.units += o.quantity;
    if (['refunding', 'refunded'].includes(o.status)) cur.refunds += 1;
    byCat.set(p.category, cur);
  }
  return [...byCat.entries()].map(([category, v]) => ({
    category,
    amount: Math.round(v.amount * 100) / 100,
    gross_profit: Math.round(v.gross * 100) / 100,
    gross_margin_rate: v.amount > 0 ? Math.round((v.gross / v.amount) * 1000) / 1000 : null,
    refund_rate: v.orders > 0 ? Math.round((v.refunds / v.orders) * 1000) / 1000 : 0,
    order_count: v.orders,
    units: v.units,
  }));
}
export function pendingTicketCount(tickets: MockTicket[] = TICKETS): number {
  return tickets.filter((t) => t.status === 'pending_approval').length;
}
export function trendSeries() {
  const base = [42, 45.7, 49.4, 47.1, 50.8, 54.5, 52.2, 56.9, 58.3, 55.6, 60.1, 62.4, 59.8, 63.5];
  return base.map((v, i) => ({
    date: dateStr(base.length - 1 - i),
    cross_border: v,
    domestic: Math.round((v + 13 + (i % 3)) * 10) / 10,
  }));
}
export function summaryKpis(tickets: MockTicket[] = TICKETS) {
  return {
    hotspot_count: HOTSPOTS.length,
    brand_count: BRANDS.length,
    avg_velocity: Math.round((HOTSPOTS.reduce((s, h) => s + h.velocity, 0) / HOTSPOTS.length) * 100) / 100,
    pending_tickets: pendingTicketCount(tickets),
    pending_send: tickets.filter((t) => t.status === 'pending_send').length,
    go_candidates: 2,
  };
}
export function committedBySku(orders: MockOrder[] = ORDERS): Map<string, number> {
  const map = new Map<string, number>();
  for (const o of orders.filter((x) => x.status === 'pending_ship')) {
    map.set(o.sku_code, (map.get(o.sku_code) ?? 0) + o.quantity);
  }
  return map;
}
export function lowStockSkus(orders: MockOrder[] = ORDERS) {
  const committed = committedBySku(orders);
  const out: { product: MockProduct; sku: MockProduct['skus'][number]; available: number }[] = [];
  for (const p of PRODUCTS) {
    for (const sku of p.skus) {
      const available = sku.stock - (committed.get(sku.sku_code) ?? 0);
      if (available < sku.threshold) out.push({ product: p, sku, available });
    }
  }
  return out;
}
