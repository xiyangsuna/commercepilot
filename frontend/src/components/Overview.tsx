import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { BellRing, Check, Eye, Flame, ListChecks, PackagePlus, Play, RefreshCw, Search, ShoppingCart, Truck, X } from 'lucide-react';
import { API_BASE, ApiError, CACHE_UPDATED_EVENT, api, friendlyError, statusFriendlyMessage } from '../api';
import { ackAlert, cleanupDemoTickets, fetchOpenAlerts, fetchOrdersMetrics, ignoreProposal, merchantize, scanAlerts, type AlertItem, type OrdersMetrics } from '../api-rc';
import { normalizeSourceHealth, type ConnectorStatus, type EvolutionProposal, type Hotspot, type RunListItem, type SourceItem, type Summary, type TeamRun, type Ticket } from '../types';
import { actionableHotspots, hotspotAction, hotspotRelevance } from '../utils/hotspots';
import AgentGraph from './AgentGraph';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { CardSkeleton, ChartSkeleton, KpiGridSkeleton, TableSkeleton } from '@/components/ui/skeleton';

// 图表懒加载：recharts 分包不进首屏关键路径，KPI/待办先渲染，图表流式加载。
const OverviewCharts = lazy(() => import('./OverviewCharts'));
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, ProvenanceBadge, SectionCard, StatusBadge, fmtTime, toast } from './shared';
import { useLiveEvent } from '../live/hooks';
import type { RouteKey } from '../App';

type ActionKind = 'run' | 'ticket' | 'seed_tickets' | 'proposal' | 'hotspot' | 'data' | 'connector' | 'order_ship' | 'order_refund';

interface ActionItem {
  key: string;
  kind: ActionKind;
  priority: '高' | '中' | '低';
  title: string;
  detail: string;
  /** 来源 Agent 标注（商家可见：这条待办由谁产生）。 */
  sourceAgent: string;
  time?: string;
  hotspot?: Hotspot;
  proposal?: EvolutionProposal;
  ticket?: Ticket;
  run?: RunListItem;
}

const IGNORE_REASONS = ['不适合我的店铺', '时机不对', '证据不足', '已用其他方式处理', '其他'];

type QueueFilter = 'all' | 'run' | 'ticket' | 'hotspot' | 'proposal';

const QUEUE_FILTER_LABELS: Record<QueueFilter, string> = {
  all: '全部待办',
  run: '待审批运行',
  ticket: '客服工单',
  hotspot: '热点行动',
  proposal: '自动化提案',
};

/** Overview 首屏骨架：KPI 四卡 + 行动队列表格 + 侧栏卡，与真实布局同形。 */
function OverviewSkeleton() {
  return (
    <div role="status" aria-label="正在汇总今日行动" aria-busy="true" className="space-y-4">
      <KpiGridSkeleton />
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="rounded-lg border bg-card p-4 xl:col-span-2">
          <TableSkeleton rows={5} columns={4} />
        </div>
        <CardSkeleton lines={5} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <CardSkeleton lines={4} />
        <CardSkeleton lines={4} />
      </div>
      <p className="text-center text-sm text-muted-foreground">正在汇总今日行动…</p>
    </div>
  );
}

function RunDetail({ run, busy, onDecide }: { run: TeamRun; busy: boolean; onDecide: (id: string, decision: 'approve' | 'reject') => void }) {
  return (
    <div className="space-y-4">
      <DescriptionList
        columns={2}
        items={[
          { label: '目标', value: run.goal, span: true },
          { label: '状态', value: <StatusBadge status={run.status} /> },
          { label: '运行 ID', value: run.run_id },
          { label: '引擎', value: run.engine_mode || '—' },
          { label: '执行器', value: run.executor || '—' },
          { label: '创建时间', value: fmtTime(run.created_at) },
        ]}
      />
      <AgentGraph steps={run.steps} activeIndex={run.steps.length} running={false} />
      {run.conclusions && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm leading-6 text-emerald-900">
          <p className="font-semibold">团队结论</p>
          <p className="mt-1">{run.conclusions}</p>
        </div>
      )}
      <ol className="space-y-3">
        {run.steps.map((step, index) => (
          <li key={`${step.agent}-${index}`} className="flex gap-3 text-sm">
            <span className="mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-500" />
            <span><strong>{step.agent}</strong> · {step.action} · <span className="text-muted-foreground">{step.duration_ms}ms</span></span>
          </li>
        ))}
      </ol>
      {run.status === 'awaiting_approval' && (
        <div className="flex flex-wrap gap-2">
          <Button disabled={busy} onClick={() => onDecide(run.run_id, 'approve')}><Check /> 批准继续</Button>
          <Button variant="destructive" disabled={busy} onClick={() => onDecide(run.run_id, 'reject')}><X /> 拒绝</Button>
        </div>
      )}
    </div>
  );
}


// ---- 模块 D 深度接口（组件内 fetch 封装，不改 api.ts） ----
async function deepFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const { API_BASE } = await import('../api');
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

async function seedHotspotToSelection(topic: string, market: string, onSelection: (keyword: string, market?: string) => void) {
  try {
    await deepFetch('/api/hotspots/deep/seed', { method: 'POST', body: JSON.stringify({ topic, keyword: topic, market, source: 'overview' }) });
  } catch { /* 记录失败不阻塞跳转 */ }
  onSelection(topic, market);
}

export default function Overview({
  market,
  onNavigate,
  onSelection,
  onAnalysis,
  onRunsChanged,
  onOpenAdmin,
}: {
  market: string;
  onNavigate: (route: RouteKey) => void;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  onAnalysis: (question: string) => void;
  onRunsChanged: () => void;
  onOpenAdmin: () => void;
}) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [goal, setGoal] = useState('评估宠物智能喂食器的选品机会并给出客服话术要点');
  const [goalError, setGoalError] = useState('');
  const [summary, setSummary] = useState<Summary | null>(null);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [hotspots, setHotspots] = useState<Hotspot[]>([]);
  const [proposals, setProposals] = useState<EvolutionProposal[]>([]);
  const [connectors, setConnectors] = useState<ConnectorStatus | null>(null);
  const [sources, setSources] = useState<SourceItem[]>([]);
  const [busyKey, setBusyKey] = useState('');
  const [teamOpen, setTeamOpen] = useState(false);
  const [teamRun, setTeamRun] = useState<TeamRun | null>(null);
  const [teamIndex, setTeamIndex] = useState(0);
  const [teamRunning, setTeamRunning] = useState(false);
  const [detailRun, setDetailRun] = useState<TeamRun | null>(null);
  const [ordersMetrics, setOrdersMetrics] = useState<OrdersMetrics | null>(null);
  const [ordersMetricsError, setOrdersMetricsError] = useState('');
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [alertsLoaded, setAlertsLoaded] = useState(false);
  const [ignoreReasons, setIgnoreReasons] = useState<Record<string, string>>({});
  const [drillCategory, setDrillCategory] = useState<string | null>(null);
  const [queueFilter, setQueueFilter] = useState<QueueFilter>('all');
  const timerRef = useRef<number | null>(null);
  const queueRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async (silent = false) => {
    // 静默刷新（缓存后台更新后）不闪 loading，数据原地替换。
    if (!silent) setLoading(true);
    setError('');
    // 状态聚合接口在服务端按角色隐藏管理段（operator 的 connectors/sources 为 null）。
    // 首屏聚合：核心四件套一次请求渲染 KPI；状态类数据随后一次请求空闲加载。
    try {
      const boot = await api.overviewBootstrap(market);
      setSummary(boot.summary);
      setTickets(boot.tickets.items);
      setRuns(boot.runs.items);
      setHotspots(boot.hotspots.items);
    } catch (error) {
      setError(friendlyError(error, '今日行动数据加载失败'));
    }
    setLoading(false);
    // 经营指标条与告警流独立加载，失败不阻塞待办首屏。
    void (async () => {
      try {
        setOrdersMetrics(await fetchOrdersMetrics());
        setOrdersMetricsError('');
      } catch (err) {
        setOrdersMetricsError(friendlyError(err, '经营指标加载失败'));
      }
      try {
        setAlerts(await fetchOpenAlerts());
      } catch {
        setAlerts([]);
      } finally {
        setAlertsLoaded(true);
      }
    })();
    window.setTimeout(() => {
      void (async () => {
        try {
          const status = await api.overviewStatus();
          setProposals(status.proposals);
          if (status.connectors) setConnectors(status.connectors);
          if (status.sources) setSources(status.sources.items);
        } catch {
          // 状态卡片加载失败不阻塞首屏，保持未上报态。
        }
      })();
    }, 1200);
  }, [market]);

  /** 直达过滤队列：URL 带筛选参数后跳转对应业务域。 */
  const goQueue = useCallback((route: RouteKey, params?: Record<string, string>) => {
    if (params && Object.keys(params).length) {
      const qs = new URLSearchParams(params).toString();
      window.history.replaceState(null, '', `${window.location.pathname}?${qs}`);
    }
    onNavigate(route);
  }, [onNavigate]);

  useEffect(() => { void load(); }, [load]);

  // deep2-dynamic：实时事件驱动静默重载（待批准/Agent/任务/告警/热点变化时页面不刷新自动更新，KPI 数字滚动过渡）。
  useLiveEvent('approvals.count_changed', () => { void load(true); });
  useEffect(() => {
    const onPending = () => { void load(true); };
    window.addEventListener('cp:pending-changed', onPending);
    return () => window.removeEventListener('cp:pending-changed', onPending);
  }, [load]);
  useLiveEvent('agent.progress', () => { void load(true); });
  useLiveEvent('tasks.changed', () => { void load(true); });
  useLiveEvent('alerts.changed', () => { void load(true); });
  useLiveEvent('hotspots.changed', () => { void load(true); });

  // 缓存后台刷新完成后静默重载（首屏先渲染缓存，刷新到货原地替换）。
  useEffect(() => {
    const onCache = (event: Event) => {
      const path = (event as CustomEvent<string>).detail ?? '';
      if (path.startsWith('/api/overview/bootstrap')) void load(true);
    };
    window.addEventListener(CACHE_UPDATED_EVENT, onCache);
    return () => window.removeEventListener(CACHE_UPDATED_EVENT, onCache);
  }, [load]);

  useEffect(() => () => {
    if (timerRef.current) window.clearInterval(timerRef.current);
  }, []);

  const actionable = useMemo(() => actionableHotspots(hotspots), [hotspots]);
  const pendingRealTickets = useMemo(() => tickets.filter((ticket) => ticket.status === 'pending_approval' && !ticket.is_demo), [tickets]);
  const pendingSeedTickets = useMemo(() => tickets.filter((ticket) => ticket.status === 'pending_approval' && ticket.is_demo), [tickets]);
  const awaitingRuns = useMemo(() => runs.filter((run) => run.status === 'awaiting_approval'), [runs]);
  const pendingProposals = useMemo(() => proposals.filter((proposal) => proposal.status === 'pending'), [proposals]);
  const decidedProposals = useMemo(() => proposals.filter((proposal) => ['approved', 'rejected'].includes(proposal.status)).slice(0, 5), [proposals]);
  const gateBlockedProposals = useMemo(() => proposals.filter((proposal) => proposal.status === 'gate_blocked').slice(0, 5), [proposals]);
  const sourceIssues = useMemo(() => sources.filter((source) => {
    const status = normalizeSourceHealth(source);
    return ['needs_key', 'failed', 'not_configured'].includes(status) && /shopme|sorftime|commerce|电商|商品|zoodata/i.test(`${source.id} ${source.name} ${source.platform}`);
  }), [sources]);
  const connectorIssues = useMemo(() => (connectors?.connectors ?? []).filter((connector) => connector.status === 'needs_config' && ['dingtalk', 'feishu'].includes(connector.id)), [connectors]);

  const actions = useMemo<ActionItem[]>(() => {
    const items: ActionItem[] = [];
    awaitingRuns.forEach((run) => items.push({
      key: `run-${run.run_id}`,
      kind: 'run',
      priority: '高',
      title: `审批 Agent Team 运行：${run.goal}`,
      detail: '状态：待审批，批准后继续执行后续步骤。',
      sourceAgent: 'Supervisor 编排',
      time: run.created_at,
      run,
    }));
    pendingRealTickets.forEach((ticket) => items.push({
      key: `ticket-${ticket.id}`,
      kind: 'ticket',
      priority: ticket.priority === 'high' || ticket.priority === 'urgent' ? '高' : '中',
      title: `处理客服工单：${ticket.customer ?? ticket.id}`,
      detail: ticket.draft ? `草稿待批准发送：${ticket.draft.slice(0, 80)}` : ticket.text.slice(0, 90),
      sourceAgent: 'Support 客服',
      time: ticket.created_at,
      ticket,
    }));
    if (pendingSeedTickets.length) items.push({
      key: 'seed-tickets',
      kind: 'seed_tickets',
      priority: '低',
      title: `核实 ${pendingSeedTickets.length} 条示例工单（演示数据）`,
      detail: '这些是演示用示例工单，不计入真实客户待办；可一键清理，或保留作流程验证。',
      sourceAgent: 'Support 客服',
    });
    if (ordersMetrics && ordersMetrics.pendingShip > 0) items.push({
      key: 'order-ship',
      kind: 'order_ship',
      priority: '高',
      title: `订单待发货：${ordersMetrics.pendingShip} 单`,
      detail: '点击直达订单页待发货视图，批量发货处理。',
      sourceAgent: 'Order 订单',
    });
    if (ordersMetrics && ordersMetrics.refunding > 0) items.push({
      key: 'order-refund',
      kind: 'order_refund',
      priority: '高',
      title: `订单退款中：${ordersMetrics.refunding} 单`,
      detail: '点击直达订单页退款中视图，核对退款进度。',
      sourceAgent: 'Order 订单',
    });
    pendingProposals.forEach((proposal) => items.push({
      key: `proposal-${proposal.id}`,
      kind: 'proposal',
      priority: '中',
      title: `审批改进建议：${merchantize(proposal.title)}`,
      detail: merchantize(proposal.rationale),
      sourceAgent: 'Supervisor 编排',
      proposal,
    }));
    actionable.slice(0, 5).forEach((hotspot) => {
      const action = hotspotAction(hotspot);
      items.push({
        key: `hotspot-${hotspot.id}`,
        kind: 'hotspot',
        priority: action.action === 'selection' ? '高' : '中',
        title: `热点行动：${hotspot.topic}`,
        detail: `${action.reason} 热度 ${Math.round(hotspot.heat)}，速度 ${hotspot.velocity.toFixed(2)}，相关性 ${hotspotRelevance(hotspot)}。`,
        sourceAgent: 'Trend 趋势',
        hotspot,
      });
    });
    sourceIssues.forEach((source) => items.push({
      key: `source-${source.id}`,
      kind: 'data',
      priority: '高',
      title: `接通商品数据源：${merchantize(source.name)}`,
      detail: merchantize(source.detail) || '真实选品结论依赖该数据源配置。',
      sourceAgent: '系统',
    }));
    connectorIssues.forEach((connector) => items.push({
      key: `connector-${connector.id}`,
      kind: 'connector',
      priority: '中',
      title: `配置通知连接器：${connector.platform}`,
      detail: `缺少 ${merchantize(connector.missing_env.join('、')) || '群机器人配置'}，配置后热点日报与审批卡可推送到群。`,
      sourceAgent: '系统',
    }));
    const rank = { 高: 0, 中: 1, 低: 2 } as const;
    return items.sort((a, b) => rank[a.priority] - rank[b.priority]);
  }, [actionable, awaitingRuns, connectorIssues, ordersMetrics, pendingProposals, pendingRealTickets, pendingSeedTickets.length, sourceIssues]);

  const playTeam = useCallback((run: TeamRun) => {
    if (timerRef.current) window.clearInterval(timerRef.current);
    setTeamRun(run);
    setTeamOpen(true);
    setTeamIndex(0);
    setTeamRunning(true);
    timerRef.current = window.setInterval(() => {
      setTeamIndex((index) => {
        if (index >= run.steps.length) {
          if (timerRef.current) window.clearInterval(timerRef.current);
          setTeamRunning(false);
          return index;
        }
        return index + 1;
      });
    }, 650);
  }, []);

  const startTeam = async () => {
    if (goal.trim().length < 6) {
      setGoalError('目标至少 6 个字，便于 Agent 拆解任务');
      return;
    }
    setGoalError('');
    setBusyKey('team');
    try {
      const run = await api.runTeam(goal.trim(), market);
      playTeam(run);
      await load();
      onRunsChanged();
    } catch (err) {
      toast.error(friendlyError(err, 'Agent Team 运行失败'));
    } finally {
      setBusyKey('');
    }
  };

  const decideRun = async (id: string, decision: 'approve' | 'reject') => {
    setBusyKey(`run-${id}`);
    try {
      await api.resumeRun(id, decision);
      toast.success(decision === 'approve' ? '已批准运行' : '已拒绝运行');
      setDetailRun(null);
      setTeamOpen(false);
      await load();
      onRunsChanged();
    } catch (err) {
      toast.error(friendlyError(err, '审批失败'));
    } finally {
      setBusyKey('');
    }
  };

  const decideTicket = async (id: string, ok: boolean) => {
    setBusyKey(`ticket-${id}`);
    try {
      await api.approveTicket(id, '运营负责人', ok);
      toast.success(ok ? '工单已批准' : '工单已拒绝');
      await load();
      onRunsChanged();
    } catch (err) {
      toast.error(friendlyError(err, '工单处理失败'));
    } finally {
      setBusyKey('');
    }
  };

  // 提案审批（deep-placement：审批在运营端今日行动）。后端契约 decision 须为
  // approved/rejected；api.decideProposal 现发送 approve/reject 与契约不一致，
  // 协调者修复 api.ts 前此处用组件内正确映射调用（补丁清单已注明）。
  const decideProposal = async (id: string, decision: 'approve' | 'reject') => {
    setBusyKey(`proposal-${id}`);
    try {
      const response = await fetch(`${API_BASE}/api/automation/proposals/${encodeURIComponent(id)}/decide`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision: decision === 'approve' ? 'approved' : 'rejected' }),
      });
      if (!response.ok) {
        if (response.status === 409) throw new ApiError('提案已被处理，请刷新后重试', 409);
        throw new ApiError('提案处理失败，请稍后重试', response.status);
      }
      setProposals(await api.automationProposals());
      toast.success(decision === 'approve' ? '提案已批准' : '提案已拒绝');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '提案处理失败'));
    } finally {
      setBusyKey('');
    }
  };

  const ignoreProposalWithReason = async (id: string) => {
    const reason = ignoreReasons[id] ?? IGNORE_REASONS[0];
    setBusyKey(`ignore-${id}`);
    try {
      await ignoreProposal(id, reason);
      toast.success(`已忽略该建议（原因：${reason}），后续挖掘会参考你的反馈`);
      setProposals(await api.automationProposals());
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '忽略失败，请稍后重试'));
    } finally {
      setBusyKey('');
    }
  };

  const cleanupDemo = async () => {
    setBusyKey('cleanup-demo');
    try {
      const done = await cleanupDemoTickets(pendingSeedTickets.map((t) => t.id));
      toast.success(`已清理 ${done} 条示例工单`);
      await load();
      onRunsChanged();
    } catch (err) {
      toast.error(friendlyError(err, '清理示例工单失败，请稍后重试'));
    } finally {
      setBusyKey('');
    }
  };

  const handleAlert = async (id: number, action: 'ack' | 'close') => {
    setBusyKey(`alert-${id}`);
    try {
      await ackAlert(id, action);
      setAlerts((prev) => prev.filter((a) => a.id !== id));
      toast.success(action === 'ack' ? '告警已标已读' : '告警已处理');
    } catch (err) {
      toast.error(friendlyError(err, '告警处理失败，请稍后重试'));
    } finally {
      setBusyKey('');
    }
  };

  const runAlertScan = async () => {
    setBusyKey('alert-scan');
    try {
      await scanAlerts();
      setAlerts(await fetchOpenAlerts());
      toast.success('告警扫描完成');
    } catch (err) {
      toast.error(friendlyError(err, '告警扫描失败，请稍后重试'));
    } finally {
      setBusyKey('');
    }
  };

  const openRunDetail = async (id: string) => {
    setBusyKey(`detail-${id}`);
    try {
      setDetailRun(await api.runDetail(id));
    } catch (err) {
      toast.error(friendlyError(err, '运行详情加载失败'));
    } finally {
      setBusyKey('');
    }
  };

  const actionButtons = (item: ActionItem) => {
    if (item.kind === 'run' && item.run) {
      return (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" disabled={busyKey === `detail-${item.run.run_id}`} onClick={() => void openRunDetail(item.run!.run_id)}><Eye /> 查看</Button>
          <Button size="sm" disabled={busyKey === `run-${item.run.run_id}`} onClick={() => void decideRun(item.run!.run_id, 'approve')}><Check /> 批准</Button>
          <Button variant="destructive" size="sm" disabled={busyKey === `run-${item.run.run_id}`} onClick={() => void decideRun(item.run!.run_id, 'reject')}><X /> 拒绝</Button>
        </div>
      );
    }
    if (item.kind === 'ticket' && item.ticket) {
      return (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => onNavigate('support')}><Eye /> 打开客服</Button>
          <Button size="sm" disabled={busyKey === `ticket-${item.ticket.id}`} onClick={() => void decideTicket(item.ticket!.id, true)}><Check /> 批准发送</Button>
          <Button variant="destructive" size="sm" disabled={busyKey === `ticket-${item.ticket.id}`} onClick={() => void decideTicket(item.ticket!.id, false)}><X /> 拒绝</Button>
        </div>
      );
    }
    if (item.kind === 'proposal' && item.proposal) {
      return (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={busyKey === `proposal-${item.proposal.id}`} onClick={() => void decideProposal(item.proposal!.id, 'approve')}><Check /> 批准</Button>
          <Button variant="destructive" size="sm" disabled={busyKey === `proposal-${item.proposal.id}`} onClick={() => void decideProposal(item.proposal!.id, 'reject')}><X /> 拒绝</Button>
        </div>
      );
    }
    if (item.kind === 'hotspot' && item.hotspot) {
      const action = hotspotAction(item.hotspot);
      return (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => void seedHotspotToSelection(item.hotspot!.topic, market, onSelection)}><Search /> 带入选品</Button>
          <Button variant="outline" size="sm" onClick={() => onAnalysis(`${item.hotspot!.topic} 是否值得进入选品？`)}>深度分析</Button>
          <Badge variant={action.action === 'selection' ? 'success' : action.action === 'analysis' ? 'info' : 'muted'}>{action.label}</Badge>
        </div>
      );
    }
    if (item.kind === 'seed_tickets') {
      return (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" disabled={busyKey === 'cleanup-demo'} onClick={() => void cleanupDemo()}>清理示例工单</Button>
          <Button variant="ghost" size="sm" onClick={() => goQueue('support', { queue: 'demo' })}>去客服页核实</Button>
        </div>
      );
    }
    if (item.kind === 'order_ship') return <Button size="sm" onClick={() => goQueue('orders', { status: 'pending_ship' })}><Truck /> 去发货</Button>;
    if (item.kind === 'order_refund') return <Button size="sm" onClick={() => goQueue('orders', { status: 'refunding' })}>处理退款</Button>;
    return <Button size="sm" onClick={onOpenAdmin}>去管理后台配置</Button>;
  };

  const columns: ColumnDef<ActionItem, unknown>[] = [
    {
      accessorKey: 'priority',
      header: '优先级',
      size: 72,
      sortingFn: (a, b) => ({ 高: 0, 中: 1, 低: 2 }[a.original.priority] - { 高: 0, 中: 1, 低: 2 }[b.original.priority]),
      cell: ({ row }) => <Badge variant={row.original.priority === '高' ? 'danger' : row.original.priority === '中' ? 'warning' : 'muted'}>{row.original.priority}</Badge>,
    },
    {
      accessorKey: 'title',
      header: '需要行动的事项',
      size: 260,
      cell: ({ row }) => (
        <span>
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{row.original.title}</span>
            <Badge variant="muted">来源：{row.original.sourceAgent}</Badge>
          </span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.detail}</span>
        </span>
      ),
    },
    { accessorKey: 'time', header: '时间', size: 132, cell: ({ row }) => fmtTime(row.original.time) },
    { id: 'actions', header: '操作', size: 252, enableSorting: false, cell: ({ row }) => actionButtons(row.original) },
  ];

  const connectedSources = sources.filter((source) => normalizeSourceHealth(source) === 'connected').length;
  const sourceHealth = sources.length ? Math.round((connectedSources / sources.length) * 100) : 0;

  // 类目下钻：按热点池类目聚合（条数 + 平均热度），点击柱下钻到该类目明细。
  const categoryStats = useMemo(() => {
    const byCategory = new Map<string, { category: string; count: number; heatSum: number }>();
    for (const hotspot of hotspots) {
      const category = hotspot.category || '未分类';
      const entry = byCategory.get(category) ?? { category, count: 0, heatSum: 0 };
      entry.count += 1;
      entry.heatSum += hotspot.heat;
      byCategory.set(category, entry);
    }
    return [...byCategory.values()]
      .map((entry) => ({ ...entry, avgHeat: Math.round(entry.heatSum / Math.max(1, entry.count)) }))
      .sort((a, b) => b.count - a.count || b.avgHeat - a.avgHeat)
      .slice(0, 10);
  }, [hotspots]);

  const drillHotspots = useMemo(
    () => (drillCategory ? hotspots.filter((hotspot) => (hotspot.category || '未分类') === drillCategory).sort((a, b) => b.heat - a.heat) : []),
    [drillCategory, hotspots],
  );

  const visibleActions = useMemo(
    () => (queueFilter === 'all' ? actions : actions.filter((item) => item.kind === queueFilter || (queueFilter === 'ticket' && item.kind === 'seed_tickets'))),
    [actions, queueFilter],
  );

  const scrollToQueue = useCallback((filter: QueueFilter) => {
    setQueueFilter(filter);
    window.setTimeout(() => queueRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 30);
  }, []);

  return (
    <PageShell
      title="今日行动"
      description="打开即处理今天真正影响经营的事项：待审批、真实客服工单、可行动热点与数据接通问题。装饰性图表已降级到经营复盘。"
      breadcrumb={['今日运营', '今日待办']}
      workflow="查看待办（0 步）→ 点击事项动作（1 步）→ 批准或跳转处理（2 步）"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新待办</Button>}
    >
      {loading ? <OverviewSkeleton /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          {/* 经营指标条：生意数字（订单导入/接口数据），无数据诚实空状态 */}
          {ordersMetricsError ? (
            <SectionCard title="今日经营" description="销售额/订单数/客单价来自订单数据">
              <ErrorState text={ordersMetricsError} onRetry={() => void load()} />
            </SectionCard>
          ) : !ordersMetrics ? (
            <SectionCard title="今日经营" description="正在汇总订单数据…"><LoadingState /></SectionCard>
          ) : !ordersMetrics.hasOrders ? (
            <SectionCard title="今日经营" description="销售额/订单数/客单价来自订单导入或平台接口数据">
              <EmptyState
                compact
                title="暂无订单数据"
                description="导入订单后这里会显示今日销售额、订单数、客单价与较昨日对比。"
                action={{ label: '去导入订单', onClick: () => goQueue('orders', { action: 'import' }) }}
              />
            </SectionCard>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <MetricCard
                title="今日销售额"
                value={`¥${ordersMetrics.todayAmount.toFixed(2)}`}
                hint={ordersMetrics.yesterdayAmount > 0 ? `较昨日 ${ordersMetrics.todayAmount >= ordersMetrics.yesterdayAmount ? '↑' : '↓'} ${Math.abs(((ordersMetrics.todayAmount - ordersMetrics.yesterdayAmount) / ordersMetrics.yesterdayAmount) * 100).toFixed(1)}%（昨日 ¥${ordersMetrics.yesterdayAmount.toFixed(2)}）` : '昨日无订单，暂无对比'}
                tone="primary"
                caliber="今日下单订单金额合计"
                source="订单导入/接口数据"
                asOf={ordersMetrics.asOf}
                onClick={() => goQueue('orders', { date: 'today' })}
                actionLabel="查看今日订单"
              />
              <MetricCard
                title="今日订单数"
                value={ordersMetrics.todayCount}
                suffix="单"
                hint={ordersMetrics.yesterdayCount > 0 ? `昨日 ${ordersMetrics.yesterdayCount} 单` : '昨日无订单'}
                caliber="今日下单订单数"
                source="订单导入/接口数据"
                asOf={ordersMetrics.asOf}
                onClick={() => goQueue('orders', { date: 'today' })}
                actionLabel="查看今日订单"
              />
              <MetricCard
                title="今日客单价"
                value={ordersMetrics.todayAov != null ? `¥${ordersMetrics.todayAov.toFixed(2)}` : '—'}
                noData={ordersMetrics.todayAov == null}
                hint="销售额 ÷ 订单数"
                caliber="今日销售额/今日订单数"
                source="订单导入/接口数据"
                asOf={ordersMetrics.asOf}
                emptyAction={{ label: '去导入订单', onClick: () => goQueue('orders', { action: 'import' }) }}
              />
              <MetricCard
                title="转化率"
                value="—"
                noData
                hint="暂无流量数据：需接入平台流量来源后按「下单人数/访客数」计算，不编造转化率"
                caliber="下单人数/访客数"
                source="待接入流量数据"
                emptyAction={{ label: '去看经营复盘', onClick: () => onNavigate('review') }}
              />
            </div>
          )}

          <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="今日待办" value={tickets.filter((t) => t.status === 'pending_approval').length + awaitingRuns.length + pendingProposals.length + (connectors?.pending_approvals ?? 0)} hint={`行动队列共 ${actions.length} 项（含订单/热点/提案）`} tone="primary" icon={<ListChecks />} caliber="待批准工单+待审批运行+待审批提案+连接器待审批，与导航角标同口径" source="工单/运行接口汇总" onClick={() => scrollToQueue('all')} actionLabel="查看行动队列" />
            <MetricCard title="真实待批工单" value={pendingRealTickets.length} hint={pendingSeedTickets.length ? `另有 ${pendingSeedTickets.length} 条示例工单（演示数据）待核实` : '示例工单不计入真实待办'} tone={pendingRealTickets.length ? 'warning' : 'success'} caliber="状态为待批准的真实客户工单" source="客服工单接口" onClick={() => goQueue('support', { queue: 'pending_approval' })} actionLabel="去客服处理" />
            <MetricCard title="待发货订单" value={ordersMetrics?.pendingShip ?? '—'} noData={ordersMetrics != null && !ordersMetrics.hasOrders} hint={ordersMetrics?.refunding ? `另有 ${ordersMetrics.refunding} 单退款中` : '需及时履约，避免超时'} tone={(ordersMetrics?.pendingShip ?? 0) > 0 ? 'warning' : 'success'} icon={<Truck />} caliber="状态为待发货的订单数" source="订单导入/接口数据" asOf={ordersMetrics?.asOf} onClick={() => goQueue('orders', { status: 'pending_ship' })} actionLabel="去发货" emptyAction={{ label: '去导入订单', onClick: () => goQueue('orders', { action: 'import' }) }} />
            <MetricCard title="可行动热点" value={actionable.length} suffix="条" hint={`数据源健康 ${sources.length ? `${sourceHealth}%（${connectedSources}/${sources.length}）` : '未上报'}`} tone="success" icon={<Flame />} caliber="过滤敏感/重复后达到行动阈值的热点" source="热点接口汇总" onClick={() => onNavigate('hotspots')} actionLabel="打开热点日报" />
          </div>

          {/* 快捷入口：真实动作直达 */}
          <SectionCard title="快捷入口" description="常用经营动作直达对应工作页" className="mt-4">
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => goQueue('orders', { action: 'import' })}><ShoppingCart /> 导入订单</Button>
              <Button variant="outline" onClick={() => goQueue('products', { action: 'create' })}><PackagePlus /> 新建商品</Button>
              <Button variant="outline" onClick={() => onNavigate('selection')}><Search /> 跑选品</Button>
              <Button variant="outline" onClick={() => goQueue('support', { queue: 'pending_approval' })}>客服处理</Button>
              <Button variant="outline" onClick={() => onNavigate('listing')}>上架物料</Button>
              <Button variant="outline" onClick={() => onNavigate('hotspots')}><Flame /> 热点日报</Button>
            </div>
          </SectionCard>

          {/* Alerts 未处理流 */}
          <SectionCard
            title="经营告警"
            description="未处理告警（低库存/退款激增/价格异动/热点异动/数据源故障），处理后从本流移除"
            className="mt-4"
            extra={(
              <span className="flex items-center gap-2">
                <Badge variant={alerts.length ? 'danger' : 'success'}>未处理 {alerts.length}</Badge>
                <Button variant="outline" size="sm" disabled={busyKey === 'alert-scan'} onClick={() => void runAlertScan()}>执行扫描</Button>
              </span>
            )}
          >
            {!alertsLoaded ? <LoadingState /> : alerts.length ? (
              <ul className="space-y-2">
                {alerts.slice(0, 5).map((alert) => (
                  <li key={alert.id} className="flex flex-wrap items-center gap-2 rounded-lg border p-3 text-sm">
                    <BellRing className="h-4 w-4 shrink-0 text-red-500" />
                    <Badge variant={alert.level === 'high' ? 'danger' : alert.level === 'medium' ? 'warning' : 'muted'}>{alert.level_label ?? alert.level}</Badge>
                    <span className="min-w-0 flex-1">
                      <span className="block font-medium">{alert.title}</span>
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        {[alert.domain_label, alert.rule_label, alert.created_at ? fmtTime(alert.created_at) : ''].filter(Boolean).join(' · ')}
                        {alert.detail ? ` — ${alert.detail}` : ''}
                      </span>
                    </span>
                    <span className="flex shrink-0 gap-1.5">
                      <Button variant="outline" size="sm" disabled={busyKey === `alert-${alert.id}`} onClick={() => void handleAlert(alert.id, 'ack')}>标已读</Button>
                      <Button size="sm" disabled={busyKey === `alert-${alert.id}`} onClick={() => void handleAlert(alert.id, 'close')}>已处理</Button>
                    </span>
                  </li>
                ))}
                {alerts.length > 5 && <li className="text-xs text-muted-foreground">另有 {alerts.length - 5} 条未处理告警，可在市场洞察告警页查看全部。</li>}
              </ul>
            ) : (
              <EmptyState compact title="暂无未处理告警" description="五规则扫描（库存/退款/价格/热点/数据源）未发现异常，或告警已被处理。" />
            )}
          </SectionCard>

          <SectionCard
            title="改进建议审批"
            description="系统从历史失败案例中总结的改进建议，批准后才会生效；不合适的可忽略并告诉我们原因"
            className="mt-4"
            extra={<Badge variant={pendingProposals.length ? 'warning' : 'success'}>待审批 {pendingProposals.length}</Badge>}
          >
            {pendingProposals.length ? (
              <ul className="space-y-3">
                {pendingProposals.map((proposal) => (
                  <li key={proposal.id} className="rounded-lg border p-3">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <p className="font-medium">{merchantize(proposal.title)}</p>
                        <div className="mt-1.5 flex flex-wrap gap-1.5">
                          <Badge variant="info">来源：失败案例自动总结</Badge>
                          <Badge variant={proposal.eval_result ? 'success' : 'muted'}>评估：{proposal.eval_result ? merchantize(proposal.eval_result) : '尚未评估'}</Badge>
                          <Badge variant="warning">状态：待你决策</Badge>
                        </div>
                        <p className="mt-2 text-sm leading-6 text-muted-foreground">建议原因：{merchantize(proposal.rationale) || '系统根据近期失败案例生成，批准后进入后续生效流程。'}</p>
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-2">
                        <div className="flex gap-2">
                          <Button size="sm" disabled={busyKey === `proposal-${proposal.id}`} onClick={() => void decideProposal(proposal.id, 'approve')}><Check /> 批准生效</Button>
                          <Button variant="outline" size="sm" disabled={busyKey === `ignore-${proposal.id}`} onClick={() => void ignoreProposalWithReason(proposal.id)}>忽略</Button>
                        </div>
                        <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                          忽略原因
                          <select
                            className="rounded-md border bg-background px-2 py-1 text-xs"
                            value={ignoreReasons[proposal.id] ?? IGNORE_REASONS[0]}
                            onChange={(event) => setIgnoreReasons((prev) => ({ ...prev, [proposal.id]: event.target.value }))}
                          >
                            {IGNORE_REASONS.map((reason) => <option key={reason} value={reason}>{reason}</option>)}
                          </select>
                        </label>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                compact
                title="暂无待审批建议"
                description="系统从失败案例总结出新建议后会出现在这里，可批准生效或忽略并反馈原因；自动化开关与调度日志在管理后台。"
              />
            )}
            {gateBlockedProposals.length > 0 && (
              <div className="mt-4">
                <p className="mb-2 text-sm font-medium">门禁拦截（未进入审批）</p>
                <p className="mb-2 text-xs leading-5 text-muted-foreground">以下提案未通过质量门禁，已被系统拦截，不需要人工审批；拦截原因见管理后台「自动化」页门禁统计。</p>
                <ul className="space-y-2">
                  {gateBlockedProposals.map((proposal) => (
                    <li key={proposal.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-sm">
                      <span className="min-w-0 truncate">{merchantize(proposal.title)}</span>
                      <StatusBadge status={proposal.status} />
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {decidedProposals.length > 0 && (
              <div className="mt-4">
                <p className="mb-2 text-sm font-medium">最近已处理</p>
                <ul className="space-y-2">
                  {decidedProposals.map((proposal) => (
                    <li key={proposal.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-sm">
                      <span className="min-w-0 truncate">{merchantize(proposal.title)}</span>
                      <StatusBadge status={proposal.status} />
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </SectionCard>

          <div className="mt-4">
            <Suspense fallback={(
              <SectionCard title="热点类目分布" description="按热点池类目聚合条数；点击类目柱下钻到该类目热点明细">
                <ChartSkeleton height={230} />
                <p className="mt-2 text-center text-xs text-muted-foreground">图表加载中，KPI 与待办已可先处理…</p>
              </SectionCard>
            )}>
              <OverviewCharts
                categoryStats={categoryStats}
                drillCategory={drillCategory}
                drillHotspots={drillHotspots}
                onDrill={setDrillCategory}
                onSelection={(topic) => onSelection(topic, market)}
                onAnalysis={onAnalysis}
                onNavigateHotspots={() => onNavigate('hotspots')}
                onRefresh={() => void load()}
              />
            </Suspense>
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <div ref={queueRef} className="min-w-0 scroll-mt-20 xl:col-span-2">
            <SectionCard title="行动队列" description="每行都有明确下一步；批准类事项可直接处理，选品类事项一键带入工作流" className="h-full">
              <div className="mb-3 flex flex-wrap items-center gap-1.5" role="group" aria-label="行动队列筛选">
                {(Object.keys(QUEUE_FILTER_LABELS) as QueueFilter[]).map((filter) => (
                  <Button key={filter} variant={queueFilter === filter ? 'default' : 'outline'} size="sm" onClick={() => setQueueFilter(filter)}>
                    {QUEUE_FILTER_LABELS[filter]}
                  </Button>
                ))}
                {queueFilter !== 'all' && <span className="text-xs text-muted-foreground">KPI 下钻筛选：{visibleActions.length} 项</span>}
              </div>
              {visibleActions.length ? (
                <DataTable columns={columns} data={visibleActions} getRowId={(row) => row.key} searchPlaceholder="搜索待办…" pageSize={8} totalLabel="项待办" />
              ) : actions.length ? (
                <EmptyState
                  compact
                  title={`「${QUEUE_FILTER_LABELS[queueFilter]}」下暂无事项`}
                  description="当前下钻筛选没有匹配待办，可切回全部待办查看完整队列。"
                  action={{ label: '查看全部待办', onClick: () => setQueueFilter('all') }}
                />
              ) : (
                <EmptyState
                  title="今日没有待处理事项"
                  description="待办队列已清空。可以从选品决策开始新的经营动作，或打开热点日报找可行动热点。"
                  action={{ label: '开始选品决策', onClick: () => onNavigate('selection') }}
                  secondaryAction={{ label: '打开热点日报', onClick: () => onNavigate('hotspots') }}
                />
              )}
            </SectionCard>
            </div>
            <SectionCard title="发起运营分析" description="让 Agent Team 对一个经营目标做一次完整协作运行">
              <div className="space-y-4">
                <FormField label="经营目标" error={goalError} hint={`${goal.length}/160`}>
                  <Textarea value={goal} maxLength={160} rows={4} onChange={(event) => setGoal(event.target.value)} placeholder="例如：评估汽车座椅缝隙收纳盒是否值得上架" />
                </FormField>
                <Button className="w-full" disabled={busyKey === 'team'} onClick={() => void startTeam()}><Play /> 运行 Agent Team</Button>
                <p className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm leading-6 text-blue-800">运行过程可在抽屉中查看节点点亮；涉及发送或上架的高风险动作仍需人工批准。</p>
              </div>
            </SectionCard>
          </div>

          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <SectionCard title="今日热点 Top 5" description="已过滤敏感话题与重复条目，按商业相关性排序" extra={<Button variant="link" size="sm" onClick={() => onNavigate('hotspots')}>打开热点日报</Button>}>
              {actionable.length ? (
                <ul className="divide-y">
                  {actionable.slice(0, 5).map((hotspot) => (
                    <li key={hotspot.id} className="flex items-start justify-between gap-3 py-3">
                      <div className="min-w-0">
                        <p className="truncate font-medium">{hotspot.topic} <ProvenanceBadge item={hotspot} /></p>
                        <p className="mt-1 text-xs text-muted-foreground">热度 {Math.round(hotspot.heat)} · 速度 {hotspot.velocity.toFixed(2)} · 相关性 {hotspotRelevance(hotspot)} · {hotspot.evidence[0]?.source ?? '公开源'}</p>
                      </div>
                      <div className="flex shrink-0 gap-1">
                        <Button variant="link" size="sm" onClick={() => onSelection(hotspot.topic, market)}>去选品</Button>
                        <Button variant="link" size="sm" onClick={() => onAnalysis(`${hotspot.topic} 是否值得进入选品？`)}>分析</Button>
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState
                  compact
                  title="暂无可行动热点"
                  description="已过滤敏感话题与重复条目后无可行动项；可打开热点日报查看完整热点池与数据源状态。"
                  action={{ label: '打开热点日报', onClick: () => onNavigate('hotspots') }}
                  secondaryAction={{ label: '刷新待办', onClick: () => void load() }}
                />
              )}
            </SectionCard>
            <SectionCard title="经营信号" description="只保留能触发下一步动作的指标" extra={<Button variant="link" size="sm" onClick={() => onNavigate('review')}>经营复盘</Button>}>
              <DescriptionList
                items={[
                  { label: '热点池', value: summary?.kpis.hotspot_count ?? hotspots.length },
                  { label: '品牌池', value: summary?.kpis.brand_count ?? '—' },
                  { label: '平均热点速度', value: summary?.kpis.avg_velocity?.toFixed(2) ?? '—' },
                  { label: '后端待办工单', value: summary?.kpis.pending_tickets ?? pendingRealTickets.length },
                  { label: '连接器待审批', value: connectors?.pending_approvals ?? 0 },
                  { label: '自动化待审批', value: pendingProposals.length },
                ]}
              />
              <p className="mt-3 text-[11px] leading-4 text-muted-foreground/80">口径：当前热点池/工单/连接器实时汇总 · 来源：各业务接口 · 截至 {ordersMetrics?.asOf ?? '本次刷新'}</p>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button onClick={() => onNavigate('selection')}>开始选品决策</Button>
                <Button variant="outline" onClick={() => goQueue('support', { queue: 'pending_approval' })}>处理客服工单</Button>
                <Button variant="outline" onClick={() => onNavigate('listing')}>准备上架物料</Button>
              </div>
            </SectionCard>
          </div>
        </>
      )}

      <Sheet open={teamOpen} onOpenChange={setTeamOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle>Agent Team 运行</SheetTitle>
            <SheetDescription>节点按真实步骤顺序点亮；待审批时可在本抽屉批准继续。</SheetDescription>
          </SheetHeader>
          <div className="mt-5">
            {teamRun ? (
              <div className="space-y-4">
                <DescriptionList columns={2} items={[
                  { label: '目标', value: teamRun.goal, span: true },
                  { label: '状态', value: <StatusBadge status={teamRun.status} /> },
                  { label: '运行 ID', value: teamRun.run_id },
                  { label: '市场', value: market },
                  { label: '创建时间', value: fmtTime(teamRun.created_at) },
                ]} />
                <AgentGraph steps={teamRun.steps} activeIndex={teamIndex} running={teamRunning} />
                {teamRun.conclusions && !teamRunning && (
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm leading-6 text-emerald-900">
                    <p className="font-semibold">团队结论</p>
                    <p className="mt-1">{teamRun.conclusions}</p>
                  </div>
                )}
                <ol className="space-y-3">
                  {teamRun.steps.map((step, index) => (
                    <li key={`${step.agent}-${index}`} className="flex gap-3 text-sm">
                      <span className={index < teamIndex ? 'mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-500' : index === teamIndex && teamRunning ? 'mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-primary' : 'mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-slate-300'} />
                      <span><strong>{step.agent}</strong> · {step.action} · <span className="text-muted-foreground">{step.duration_ms}ms</span></span>
                    </li>
                  ))}
                </ol>
                {teamRun.status === 'awaiting_approval' && !teamRunning && (
                  <div className="flex flex-wrap gap-2">
                    <Button disabled={busyKey === `run-${teamRun.run_id}`} onClick={() => void decideRun(teamRun.run_id, 'approve')}><Check /> 批准继续</Button>
                    <Button variant="destructive" disabled={busyKey === `run-${teamRun.run_id}`} onClick={() => void decideRun(teamRun.run_id, 'reject')}><X /> 拒绝</Button>
                  </div>
                )}
              </div>
            ) : <LoadingState />}
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={!!detailRun} onOpenChange={(open) => { if (!open) setDetailRun(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle>运行详情</SheetTitle>
            <SheetDescription>查看 Agent Team 的步骤、结论与审批状态。</SheetDescription>
          </SheetHeader>
          <div className="mt-5">
            {detailRun && <RunDetail run={detailRun} busy={busyKey === `run-${detailRun.run_id}`} onDecide={(id, decision) => void decideRun(id, decision)} />}
          </div>
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
