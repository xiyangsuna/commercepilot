// refactor-rc 前端接口层：驻场横幅/驾驶舱经营指标/告警流/提案忽略。
// 不改 api.ts；复用其 API_BASE 与已有 api 方法。所有错误经
// friendlyError 呈现，原始异常只进控制台。
import { API_BASE, api, friendlyError } from './api';

export { friendlyError };

// ---------------------------------------------------------------- 类型

export interface ResidentOutput {
  kind: string;
  title: string;
  at: string | null;
  summary: string;
  ref: { kind: string; id: string; route: string };
}

export interface PendingAction {
  kind: string;
  id: string;
  actionable: boolean;
  gate?: string;
  api?: string | null;
  route?: string;
}

export interface ResidentPending {
  type: string;
  id: string;
  title: string;
  created_at?: string | null;
  source_agent?: string;
  action?: PendingAction;
}

export interface RunningTask {
  agent: string;
  task: string;
  current_tool: string;
  started_at?: string | null;
  elapsed_seconds?: number | null;
  ref?: { kind: string; id: string; route: string };
}

export interface ResidentData {
  domain: string;
  domainLabel: string;
  agentId: string;
  agentLabel: string;
  agentRole: string;
  state: string;
  doingText: string;
  visible: boolean;
  pendingCount: number;
  pending: ResidentPending[];
  outputs: ResidentOutput[];
  running: RunningTask[];
  primaryAction: { key: string; label: string; api: string; method: string; route: string } | null;
  subActions: Array<{ agent: string; label: string; route: string; detail: string }>;
}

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

// ---------------------------------------------------------------- 工具

type Raw = Record<string, unknown>;
const asRaw = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {});
const asStr = (v: unknown, d = ''): string => (typeof v === 'string' ? v : typeof v === 'number' || typeof v === 'boolean' ? String(v) : d);
const asNum = (v: unknown, d = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : d);
const asArr = (v: unknown): Raw[] => (Array.isArray(v) ? (v as Raw[]) : []);

async function rcFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      ...init,
    });
  } catch (error) {
    console.warn('[api-rc] network error:', path, error);
    throw new Error('网络连接不稳定，请稍后重试');
  }
  if (!resp.ok) {
    console.warn('[api-rc] request failed:', path, resp.status);
    throw new Error(resp.status === 409 ? '该事项已被处理，请刷新后重试' : '操作未成功，请稍后重试');
  }
  return (await resp.json()) as T;
}

/** 内部黑话 → 商家语言（运营端清场）。 */
const BLACKTALK: Array<[RegExp, string]> = [
  [/[A-Z][A-Z0-9_]*(_KEY|_SECRET|_TOKEN|_SK)\b/g, '密钥'],
  [/SHOPME_API_KEY|SORFTIME_ACCOUNT_SK|SORFTIME_KEY/g, '商品数据源密钥'],
  [/issue_type/g, '问题类型'],
  [/POL-[A-Za-z0-9_-]+/g, '客服政策'],
  [/listing_material/g, '上架物料'],
  [/listing_strategy/g, '上架策略'],
  [/launch_plan/g, '开店计划'],
  [/selection_report/g, '选品报告'],
  [/needs_key/g, '待补密钥'],
  [/needs_config/g, '待配置'],
  [/种子工单/g, '示例工单（演示数据）'],
  [/种子数据/g, '演示数据'],
  [/种子/g, '示例'],
];

export function merchantize(text: unknown): string {
  let out = typeof text === 'string' ? text : typeof text === 'number' || typeof text === 'boolean' ? String(text) : '';
  for (const [pattern, replacement] of BLACKTALK) out = out.replace(pattern, replacement);
  return out;
}

export function fmtElapsed(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '未知';
  if (seconds < 60) return `${seconds} 秒`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
  return `${Math.floor(seconds / 3600)} 小时 ${Math.floor((seconds % 3600) / 60)} 分`;
}

// ---------------------------------------------------------------- 驻场

function normalizeResident(rawIn: unknown): ResidentData {
  const raw = asRaw(rawIn);
  const agents = asArr(raw.agents);
  const agent = asRaw(agents[0]);
  const outputs = asArr(raw.outputs).map((o) => {
    const ref = asRaw(o.ref);
    return {
      kind: asStr(o.kind, 'output'),
      title: merchantize(asStr(o.title)),
      at: typeof o.at === 'string' ? o.at : typeof o.created_at === 'string' ? o.created_at : null,
      summary: merchantize(asStr(o.summary)),
      ref: { kind: asStr(ref.kind, asStr(o.kind)), id: asStr(ref.id, asStr(o.ref_id)), route: asStr(ref.route, 'team') },
    };
  });
  const pending = asArr(raw.pending).map((p) => {
    const action = asRaw(p.action);
    return {
      type: asStr(p.type),
      id: asStr(p.id),
      title: merchantize(asStr(p.title)),
      created_at: typeof p.created_at === 'string' ? p.created_at : null,
      source_agent: asStr(p.source_agent) || undefined,
      action: Object.keys(action).length
        ? {
            kind: asStr(action.kind, 'navigate'),
            id: asStr(action.id, asStr(p.id)),
            actionable: action.actionable === true,
            gate: asStr(action.gate) || undefined,
            api: typeof action.api === 'string' ? action.api : null,
            route: asStr(action.route) || undefined,
          }
        : undefined,
    };
  });
  const running = asArr(raw.running).map((r) => {
    const ref = asRaw(r.ref);
    return {
      agent: asStr(r.agent, 'Agent'),
      task: merchantize(asStr(r.task)),
      current_tool: merchantize(asStr(r.current_tool, '执行中')),
      started_at: typeof r.started_at === 'string' ? r.started_at : null,
      elapsed_seconds: typeof r.elapsed_seconds === 'number' ? r.elapsed_seconds : null,
      ref: { kind: asStr(ref.kind), id: asStr(ref.id), route: asStr(ref.route, 'team') },
    };
  });
  const pa = asRaw(raw.primary_action);
  const pendingCount = asNum(raw.pending_count, pending.length);
  return {
    domain: asStr(raw.domain),
    domainLabel: asStr(raw.domain_label),
    agentId: asStr(agent.id),
    agentLabel: asStr(agent.label, asStr(agent.id, '驻场 Agent')),
    agentRole: asStr(agent.role),
    state: asStr(agent.state, 'idle'),
    doingText: merchantize(asStr(raw.doing_text)),
    visible: raw.visible === true || pendingCount > 0 || running.length > 0,
    pendingCount,
    pending,
    outputs,
    running,
    primaryAction: Object.keys(pa).length
      ? { key: asStr(pa.key), label: asStr(pa.label, '巡检'), api: asStr(pa.api), method: asStr(pa.method, 'POST'), route: asStr(pa.route, 'today') }
      : null,
    subActions: asArr(raw.sub_actions).map((s) => ({
      agent: asStr(s.agent), label: asStr(s.label), route: asStr(s.route, 'team'), detail: merchantize(asStr(s.detail)),
    })),
  };
}

export async function fetchResident(domain: string): Promise<ResidentData> {
  return normalizeResident(await rcFetch(`/api/team/resident/${encodeURIComponent(domain)}`));
}

/** pending 一键批准/驳回：按 action.kind 分发到已有接口。 */
export async function decidePending(item: ResidentPending, approve: boolean): Promise<void> {
  const action = item.action;
  if (!action || !action.actionable) throw new Error('该事项需到对应页面处理');
  switch (action.kind) {
    case 'ticket_approve':
      await api.approveTicket(action.id, '运营负责人', approve);
      return;
    case 'pipeline_gate':
      await api.approvePipeline(action.id, action.gate ?? '', approve, approve ? '' : '驻场横幅驳回');
      return;
    case 'team_run_resume':
      await api.resumeRun(action.id, approve ? 'approve' : 'reject');
      return;
    case 'proposal_decide':
      await rcFetch(`/api/automation/proposals/${encodeURIComponent(action.id)}/decide`, {
        method: 'POST',
        body: JSON.stringify({ decision: approve ? 'approved' : 'rejected' }),
      });
      return;
    case 'supervisor_todo_decide':
      await rcFetch(`/api/team/supervisor/todos/${encodeURIComponent(action.id)}/${approve ? 'approve' : 'reject'}`, {
        method: 'POST',
        body: JSON.stringify({ approver: '运营负责人', note: '' }),
      });
      return;
    default:
      throw new Error('该事项需到对应页面处理');
  }
}

/** 驻场主动作：Supervisor 巡检生成今日编排（已有端点）。 */
export async function runPrimaryAction(action: ResidentData['primaryAction']): Promise<{ created: number }> {
  const path = action?.api || '/api/team/supervisor/today';
  const data = await rcFetch<Raw>(path, { method: 'POST', body: JSON.stringify({}) });
  const created = asArr(data.created).length || asNum(data.created_count, 0);
  return { created };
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
