import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Check, Eye, Flame, ListChecks, Play, RefreshCw, Search, ShieldCheck, X } from 'lucide-react';
import { api } from '../api';
import { loadSession } from '../auth';
import { normalizeSourceHealth, type ConnectorStatus, type EvolutionProposal, type Hotspot, type RunListItem, type SourceItem, type Summary, type TeamRun, type Ticket } from '../types';
import { actionableHotspots, hotspotAction, hotspotRelevance } from '../utils/hotspots';
import AgentGraph from './AgentGraph';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, ProvenanceBadge, SectionCard, StatusBadge, fmtTime, toast } from './shared';
import type { RouteKey } from '../App';

type ActionKind = 'run' | 'ticket' | 'seed_tickets' | 'proposal' | 'hotspot' | 'data' | 'connector';

interface ActionItem {
  key: string;
  kind: ActionKind;
  priority: '高' | '中' | '低';
  title: string;
  detail: string;
  time?: string;
  hotspot?: Hotspot;
  proposal?: EvolutionProposal;
  ticket?: Ticket;
  run?: RunListItem;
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
  const timerRef = useRef<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    // 数据源/连接器状态接口仅 admin 可用，operator 不发请求（避免 403 噪声，相关卡片显示未上报）。
    const isAdmin = loadSession()?.user.role === 'admin';
    // 首屏分级：核心数据（汇总/工单/运行/热点）先行渲染 KPI；状态类数据
    // （自动化提案/连接器/数据源）随后空闲加载，慢连接下不阻塞首屏。
    const [summaryR, ticketsR, runsR, hotspotsR] = await Promise.allSettled([
      api.summary(market),
      api.tickets(),
      api.runs(),
      api.hotspots(market, 1, 100),
    ]);
    if (summaryR.status === 'fulfilled') setSummary(summaryR.value);
    if (ticketsR.status === 'fulfilled') setTickets(ticketsR.value.items);
    if (runsR.status === 'fulfilled') setRuns(runsR.value.items);
    if (hotspotsR.status === 'fulfilled') setHotspots(hotspotsR.value.items);
    const failures = [summaryR, ticketsR, runsR, hotspotsR].filter((result) => result.status === 'rejected');
    if (failures.length === 4) {
      const first = failures[0] as PromiseRejectedResult;
      setError(first.reason instanceof Error ? first.reason.message : '今日行动数据加载失败');
    }
    setLoading(false);
    window.setTimeout(() => {
      void (async () => {
        const [proposalsR, connectorsR, sourcesR] = await Promise.allSettled([
          api.automationProposals(),
          isAdmin ? api.connectorsStatus() : Promise.reject(new Error('operator 无连接器管理权限')),
          isAdmin ? api.sources() : Promise.reject(new Error('operator 无数据源管理权限')),
        ]);
        if (proposalsR.status === 'fulfilled') setProposals(proposalsR.value);
        if (connectorsR.status === 'fulfilled') setConnectors(connectorsR.value);
        if (sourcesR.status === 'fulfilled') setSources(sourcesR.value.items);
      })();
    }, 1200);
  }, [market]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => () => {
    if (timerRef.current) window.clearInterval(timerRef.current);
  }, []);

  const actionable = useMemo(() => actionableHotspots(hotspots), [hotspots]);
  const pendingRealTickets = useMemo(() => tickets.filter((ticket) => ticket.status === 'pending_approval' && !ticket.is_demo), [tickets]);
  const pendingSeedTickets = useMemo(() => tickets.filter((ticket) => ticket.status === 'pending_approval' && ticket.is_demo), [tickets]);
  const awaitingRuns = useMemo(() => runs.filter((run) => run.status === 'awaiting_approval'), [runs]);
  const pendingProposals = useMemo(() => proposals.filter((proposal) => proposal.status === 'pending'), [proposals]);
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
      time: run.created_at,
      run,
    }));
    pendingRealTickets.forEach((ticket) => items.push({
      key: `ticket-${ticket.id}`,
      kind: 'ticket',
      priority: ticket.priority === 'high' || ticket.priority === 'urgent' ? '高' : '中',
      title: `处理客服工单：${ticket.customer ?? ticket.id}`,
      detail: ticket.draft ? `草稿待批准发送：${ticket.draft.slice(0, 80)}` : ticket.text.slice(0, 90),
      time: ticket.created_at,
      ticket,
    }));
    if (pendingSeedTickets.length) items.push({
      key: 'seed-tickets',
      kind: 'seed_tickets',
      priority: '低',
      title: `核实 ${pendingSeedTickets.length} 条种子工单`,
      detail: '这些工单来自后端种子数据，不计入真实客户待办；请在客服页确认是否清理或保留作流程验证。',
    });
    pendingProposals.forEach((proposal) => items.push({
      key: `proposal-${proposal.id}`,
      kind: 'proposal',
      priority: '中',
      title: `审批自动化提案：${proposal.title}`,
      detail: proposal.rationale,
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
        hotspot,
      });
    });
    sourceIssues.forEach((source) => items.push({
      key: `source-${source.id}`,
      kind: 'data',
      priority: '高',
      title: `接通商品数据源：${source.name}`,
      detail: source.detail || '真实选品结论依赖该数据源配置。',
    }));
    connectorIssues.forEach((connector) => items.push({
      key: `connector-${connector.id}`,
      kind: 'connector',
      priority: '中',
      title: `配置通知连接器：${connector.platform}`,
      detail: `缺少 ${connector.missing_env.join('、') || 'webhook 配置'}，配置后热点日报与审批卡可推送到群。`,
    }));
    const rank = { 高: 0, 中: 1, 低: 2 } as const;
    return items.sort((a, b) => rank[a.priority] - rank[b.priority]);
  }, [actionable, awaitingRuns, connectorIssues, pendingProposals, pendingRealTickets, pendingSeedTickets.length, sourceIssues]);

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
      toast.error(err instanceof Error ? err.message : 'Agent Team 运行失败');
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
      toast.error(err instanceof Error ? err.message : '审批失败');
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
      toast.error(err instanceof Error ? err.message : '工单处理失败');
    } finally {
      setBusyKey('');
    }
  };

  const decideProposal = async (id: string, decision: 'approve' | 'reject') => {
    setBusyKey(`proposal-${id}`);
    try {
      const updated = await api.decideProposal(id, decision);
      setProposals(updated);
      toast.success(decision === 'approve' ? '提案已批准' : '提案已拒绝');
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '提案处理失败');
    } finally {
      setBusyKey('');
    }
  };

  const openRunDetail = async (id: string) => {
    setBusyKey(`detail-${id}`);
    try {
      setDetailRun(await api.runDetail(id));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '运行详情加载失败');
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
          <Button size="sm" onClick={() => onSelection(item.hotspot!.topic, market)}><Search /> 去选品</Button>
          <Button variant="outline" size="sm" onClick={() => onAnalysis(`${item.hotspot!.topic} 是否值得进入选品？`)}>深度分析</Button>
          <Badge variant={action.action === 'selection' ? 'success' : action.action === 'analysis' ? 'info' : 'muted'}>{action.label}</Badge>
        </div>
      );
    }
    if (item.kind === 'seed_tickets') return <Button variant="outline" size="sm" onClick={() => onNavigate('support')}>去核实</Button>;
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
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.detail}</span>
        </span>
      ),
    },
    { accessorKey: 'time', header: '时间', size: 132, cell: ({ row }) => fmtTime(row.original.time) },
    { id: 'actions', header: '操作', size: 252, enableSorting: false, cell: ({ row }) => actionButtons(row.original) },
  ];

  const connectedSources = sources.filter((source) => normalizeSourceHealth(source) === 'connected').length;
  const sourceHealth = sources.length ? Math.round((connectedSources / sources.length) * 100) : 0;

  return (
    <PageShell
      title="今日行动"
      description="打开即处理今天真正影响经营的事项：待审批、真实客服工单、可行动热点与数据接通问题。装饰性图表已降级到经营复盘。"
      breadcrumb={['CommercePilot', '今日运营', '今日行动']}
      workflow="查看待办（0 步）→ 点击事项动作（1 步）→ 批准或跳转处理（2 步）"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新待办</Button>}
    >
      {loading ? <LoadingState label="正在汇总今日行动…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="今日待办" value={actions.length} hint="已按优先级排序" tone="primary" icon={<ListChecks />} />
            <MetricCard title="真实待批工单" value={pendingRealTickets.length} hint={pendingSeedTickets.length ? `另有 ${pendingSeedTickets.length} 条种子工单待核实` : '种子工单不计入真实待办'} tone={pendingRealTickets.length ? 'warning' : 'success'} />
            <MetricCard title="待审批运行" value={awaitingRuns.length} hint="Agent Team 与自动化提案" icon={<ShieldCheck />} />
            <MetricCard title="可行动热点" value={actionable.length} suffix="条" hint={`数据源健康 ${sourceHealth}%（${connectedSources}/${sources.length}）`} tone="success" icon={<Flame />} />
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="行动队列" description="每行都有明确下一步；批准类事项可直接处理，选品类事项一键带入工作流" className="xl:col-span-2">
              {actions.length ? (
                <DataTable columns={columns} data={actions} getRowId={(row) => row.key} searchPlaceholder="搜索待办…" pageSize={8} totalLabel="项待办" />
              ) : <EmptyState text="今日没有待处理事项，可以从热点日报或选品决策开始新的经营动作" />}
            </SectionCard>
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
              ) : <EmptyState text="暂无可行动热点" />}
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
              <div className="mt-4 flex flex-wrap gap-2">
                <Button onClick={() => onNavigate('selection')}>开始选品决策</Button>
                <Button variant="outline" onClick={() => onNavigate('support')}>处理客服工单</Button>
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
