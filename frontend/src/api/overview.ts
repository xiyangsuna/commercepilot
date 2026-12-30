// 驾驶舱指标/告警 API（原 api-rc 驾驶舱段）。
import { API_BASE, api, statusFriendlyMessage } from '../api';
import { rcFetch, asRaw, asArr, asStr, asNum, merchantize, type Raw } from './resident';

export interface AlertItem {
  id: number;
  level: string;
  level_label?: string;
  domain_label?: string;
  rule_label?: string;
  title: string;
  detail?: string;
  status: string;
  created_at?: string;
}

export interface OrdersMetrics {
  hasOrders: boolean;
  todayAmount: number;
  todayCount: number;
  todayAov: number | null;
  yesterdayAmount: number;
  yesterdayCount: number;
  pendingShip: number;
  refunding: number;
  asOf: string;
}


// ---------------------------------------------------------------- 驾驶舱

function dayRange(offsetDays: number): { from: string; to: string } {
  const d = new Date();
  d.setDate(d.getDate() - offsetDays);
  const iso = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  return { from: iso(d), to: iso(d) };
}

/** 经营指标条数据：今日/昨日订单汇总（订单导入/接口数据）。 */
export async function fetchOrdersMetrics(): Promise<OrdersMetrics> {
  const today = dayRange(0);
  const yesterday = dayRange(1);
  const [all, todayData, yesterdayData] = await Promise.all([
    api.ordersList({}),
    api.ordersList({ date_from: today.from, date_to: today.to }),
    api.ordersList({ date_from: yesterday.from, date_to: yesterday.to }),
  ]);
  const sum = (data: Record<string, unknown>) => asRaw(data.summary);
  const allSummary = sum(all as Record<string, unknown>);
  const todaySummary = sum(todayData as Record<string, unknown>);
  const yesterdaySummary = sum(yesterdayData as Record<string, unknown>);
  const byStatus = asRaw(allSummary.by_status_label);
  // 销售额用已付口径（排除待付款/已取消），与订单汇总 paid_* 一致
  const todayCount = asNum(todaySummary.paid_count ?? todaySummary.order_count);
  const todayAmount = asNum(todaySummary.paid_amount ?? todaySummary.total_amount);
  return {
    hasOrders: asNum(allSummary.order_count) > 0,
    todayAmount,
    todayCount,
    todayAov: todayCount > 0 ? todayAmount / todayCount : null,
    yesterdayAmount: asNum(yesterdaySummary.paid_amount ?? yesterdaySummary.total_amount),
    yesterdayCount: asNum(yesterdaySummary.paid_count ?? yesterdaySummary.order_count),
    pendingShip: asNum(byStatus['待发货']),
    refunding: asNum(byStatus['退款中']),
    asOf: new Date().toLocaleString('zh-CN', { hour12: false }),
  };
}

export async function fetchOpenAlerts(): Promise<AlertItem[]> {
  const data = await rcFetch<Raw>('/api/alerts?status=open&limit=20');
  return asArr(data.items).map((a) => ({
    id: asNum(a.id),
    level: asStr(a.level),
    level_label: asStr(a.level_label) || undefined,
    domain_label: asStr(a.domain_label) || undefined,
    rule_label: merchantize(asStr(a.rule_label)) || undefined,
    title: merchantize(asStr(a.title)),
    detail: merchantize(asStr(a.detail)),
    status: asStr(a.status),
    created_at: typeof a.created_at === 'string' ? a.created_at : undefined,
  }));
}

export async function ackAlert(id: number, action: 'ack' | 'close'): Promise<void> {
  await rcFetch(`/api/alerts/${id}/ack`, { method: 'PUT', body: JSON.stringify({ action }) });
}

export async function scanAlerts(): Promise<void> {
  await rcFetch('/api/alerts/scan', { method: 'POST', body: JSON.stringify({}) });
}

/** 提案忽略（带反馈原因，后端记录并置 rejected）。 */
export async function ignoreProposal(id: string, reason: string): Promise<void> {
  await rcFetch(`/api/team/proposals/${encodeURIComponent(id)}/ignore`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

/** 清理示例工单：逐条驳回待批准的演示工单（已有工单接口）。 */
export async function cleanupDemoTickets(ids: string[]): Promise<number> {
  let done = 0;
  for (const id of ids) {
    await api.approveTicket(id, '运营负责人', false);
    done += 1;
  }
  return done;
}

/** 深度接口封装（原 Overview 组件内 deepFetch）。 */
export async function overviewDeepFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!res.ok) {
    console.warn('[overview-deep] request failed:', path, res.status);
    throw new Error(statusFriendlyMessage(res.status));
  }
  return (await res.json()) as T;
}
