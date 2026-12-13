import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { ArrowRight, CheckCircle2, ClipboardList, RefreshCw, TriangleAlert } from 'lucide-react';
import { api } from '../api';
import type { AutomationLog, EvalReport, Hotspot, LlmCosts, RunListItem, Summary, Ticket } from '../types';
import { actionableHotspots, hotspotAction } from '../utils/hotspots';
import TrendChart from './TrendChart';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, StatusBadge, fmtTime, percent } from './shared';
import type { RouteKey } from '../App';

interface ReviewAction {
  key: string;
  level: '高' | '中' | '低';
  title: string;
  detail: string;
  route: RouteKey | 'admin';
  actionLabel: string;
}

const SENSITIVE_LINE_TERMS = ['公祭日', '南京大屠杀', '政治', '军事', '战争', '台湾', '香港', '新疆', '西藏', '宗教'];

function LlmCostsCard() {
  const [costs, setCosts] = useState<LlmCosts | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setCosts(await api.llmCosts(200));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'LLM 成本台账加载失败');
      setCosts(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const bucketColumns: ColumnDef<{ name: string; prompt_tokens: number; completion_tokens: number; cost_cny: number; calls: number }, unknown>[] = [
    { accessorKey: 'name', header: '名称', cell: ({ row }) => <span className="font-medium">{row.original.name}</span> },
    { accessorKey: 'calls', header: '调用', size: 76 },
    { accessorKey: 'prompt_tokens', header: '输入 Token', size: 110, cell: ({ row }) => row.original.prompt_tokens.toLocaleString() },
    { accessorKey: 'completion_tokens', header: '输出 Token', size: 110, cell: ({ row }) => row.original.completion_tokens.toLocaleString() },
    { accessorKey: 'cost_cny', header: '费用（¥）', size: 96, cell: ({ row }) => row.original.cost_cny.toFixed(4) },
  ];
  const toRows = (record: Record<string, { prompt_tokens: number; completion_tokens: number; cost_cny: number; calls: number }>) =>
    Object.entries(record).map(([name, bucket]) => ({ name, ...bucket })).sort((a, b) => b.cost_cny - a.cost_cny);

  return (
    <SectionCard
      title="LLM 成本台账"
      description="按运行/Agent/模型汇总 LLM 调用成本（/api/llm/costs）；规则模式下不产生 LLM 成本"
      className="mt-4"
      extra={<Button variant="outline" size="sm" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载成本台账…" /> : error ? (
        <Alert variant="warning">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>成本台账不可用</AlertTitle>
          <AlertDescription>{error.includes('403') ? '成本台账接口仅管理员可见，请用 admin 账号在管理后台查看，或联系管理员。' : error}</AlertDescription>
        </Alert>
      ) : !costs || costs.total.calls === 0 ? (
        <EmptyState text="暂无 LLM 调用记录。当前为规则模式（未配置 LLM）时不产生 LLM 成本；配置 LLM 并运行分析/物料生成后，这里会按运行汇总 Token 与费用。" />
      ) : (
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="总费用" value={`¥${costs.total.cost_cny.toFixed(4)}`} hint={`约 $${costs.total.cost_usd.toFixed(4)}`} />
            <MetricCard title="调用次数" value={costs.total.calls} hint="最近 200 条记录内" />
            <MetricCard title="输入 Token" value={costs.total.prompt_tokens.toLocaleString()} />
            <MetricCard title="输出 Token" value={costs.total.completion_tokens.toLocaleString()} />
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <div>
              <p className="mb-2 text-sm font-medium">按 Agent</p>
              <DataTable columns={bucketColumns} data={toRows(costs.by_agent)} getRowId={(row) => row.name} enableSearch={false} pageSize={8} totalLabel="个 Agent" />
            </div>
            <div>
              <p className="mb-2 text-sm font-medium">按模型</p>
              <DataTable columns={bucketColumns} data={toRows(costs.by_model)} getRowId={(row) => row.name} enableSearch={false} pageSize={8} totalLabel="个模型" />
            </div>
          </div>
          <div>
            <p className="mb-2 text-sm font-medium">最近运行明细</p>
            <DataTable
              enableSearch={false}
              pageSize={10}
              totalLabel="条调用记录"
              data={costs.entries}
              getRowId={(row, index) => `${row.run_id}-${index}`}
              columns={[
                { accessorKey: 'created_at', header: '时间', size: 160, cell: ({ row }) => fmtTime(row.original.created_at) },
                { accessorKey: 'run_id', header: '运行', cell: ({ row }) => <span className="break-all text-xs">{row.original.run_id}</span> },
                { accessorKey: 'agent', header: 'Agent', size: 110 },
                { accessorKey: 'model', header: '模型', size: 150 },
                { id: 'tokens', header: 'Token（入/出）', size: 140, cell: ({ row }) => `${row.original.prompt_tokens.toLocaleString()} / ${row.original.completion_tokens.toLocaleString()}` },
                { accessorKey: 'cost_cny', header: '费用（¥）', size: 96, cell: ({ row }) => row.original.cost_cny.toFixed(4) },
                { accessorKey: 'degraded', header: '降级', size: 76, cell: ({ row }) => row.original.degraded ? <Badge variant="warning">是</Badge> : <Badge variant="muted">否</Badge> },
              ]}
            />
          </div>
        </div>
      )}
    </SectionCard>
  );
}

function filterReport(markdown: string): string {
  return markdown
    .split('\n')
    .filter((line) => !SENSITIVE_LINE_TERMS.some((term) => line.includes(term)))
    .join('\n');
}

export default function BusinessReview({
  market,
  onNavigate,
  onSelection,
  onAnalysis,
}: {
  market: string;
  onNavigate: (route: RouteKey | 'admin') => void;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  onAnalysis: (question: string) => void;
}) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState<Summary | null>(null);
  const [daily, setDaily] = useState<{ date: string; markdown: string } | null>(null);
  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [logs, setLogs] = useState<AutomationLog[]>([]);
  const [evalReport, setEvalReport] = useState<EvalReport | null>(null);
  const [hotspots, setHotspots] = useState<Hotspot[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    const [summaryR, dailyR, runsR, ticketsR, logsR, evalR, hotspotsR] = await Promise.allSettled([
      api.summary(market),
      api.dailyReport(),
      api.runs(),
      api.tickets(),
      api.automationLogs(),
      api.evalReport(),
      api.hotspots(market, 1, 100),
    ]);
    if (summaryR.status === 'fulfilled') setSummary(summaryR.value);
    if (dailyR.status === 'fulfilled') setDaily(dailyR.value);
    if (runsR.status === 'fulfilled') setRuns(runsR.value.items);
    if (ticketsR.status === 'fulfilled') setTickets(ticketsR.value.items);
    if (logsR.status === 'fulfilled') setLogs(logsR.value);
    if (evalR.status === 'fulfilled') setEvalReport(evalR.value);
    if (hotspotsR.status === 'fulfilled') setHotspots(hotspotsR.value.items);
    const coreFailures = [summaryR, runsR, ticketsR, hotspotsR].filter((result) => result.status === 'rejected');
    if (coreFailures.length === 4) {
      const first = coreFailures[0] as PromiseRejectedResult;
      setError(first.reason instanceof Error ? first.reason.message : '经营复盘加载失败');
    }
    setLoading(false);
  }, [market]);

  useEffect(() => { void load(); }, [load]);

  const actionable = useMemo(() => actionableHotspots(hotspots), [hotspots]);
  const realPendingTickets = tickets.filter((ticket) => !ticket.is_demo && ticket.status === 'pending_approval');
  const seedPendingTickets = tickets.filter((ticket) => ticket.is_demo && ticket.status === 'pending_approval');
  const awaitingRuns = runs.filter((run) => run.status === 'awaiting_approval');
  const completedRuns = runs.filter((run) => run.status === 'completed');
  const failedLogs = logs.filter((log) => ['failed', 'error'].includes(log.status));
  const topHotspot = actionable[0];

  const conclusions = useMemo(() => {
    const items: { tone: 'success' | 'warning' | 'danger' | 'info'; title: string; detail: string }[] = [];
    if (realPendingTickets.length) {
      items.push({ tone: 'warning', title: `${realPendingTickets.length} 条真实客服工单待批准`, detail: '客服响应直接影响转化与退款风险，应优先在客服页批量处理。' });
    } else {
      items.push({ tone: 'success', title: '真实客服队列已清空', detail: seedPendingTickets.length ? `仍有 ${seedPendingTickets.length} 条种子工单待核实，不计入真实客户待办。` : '当前没有真实待批工单。' });
    }
    if (topHotspot) {
      const action = hotspotAction(topHotspot);
      items.push({ tone: action.action === 'selection' ? 'success' : 'info', title: `今日最高优先级热点：${topHotspot.topic}`, detail: `${action.reason} 建议动作：${action.label}。` });
    } else {
      items.push({ tone: 'info', title: '暂无可行动热点', detail: '热点池过滤后没有达到行动阈值的条目，可等待下一轮数据源刷新。' });
    }
    if (awaitingRuns.length) {
      items.push({ tone: 'warning', title: `${awaitingRuns.length} 次 Agent 运行等待审批`, detail: '未审批运行会阻塞后续选品、客服或上架动作，应在今日行动中处理。' });
    } else {
      items.push({ tone: 'success', title: 'Agent 运行无审批积压', detail: `近期已完成运行 ${completedRuns.length} 次。` });
    }
    if (evalReport) {
      items.push({
        tone: evalReport.baseline_pass ? 'success' : 'danger',
        title: evalReport.baseline_pass ? '评估基线门禁通过' : '评估基线门禁未通过',
        detail: `热点命中率 ${percent(evalReport.suites.hotspot.hit_rate)}，选品命中率 ${percent(evalReport.suites.selection.hit_rate)}，客服命中率 ${percent(evalReport.suites.support.hit_rate)}，分析命中率 ${percent(evalReport.suites.analysis.hit_rate)}。`,
      });
    }
    if (failedLogs.length) {
      items.push({ tone: 'danger', title: `${failedLogs.length} 条自动化失败日志`, detail: '失败任务可能影响日报、评估或数据源巡检，请在自动化页查看原因。' });
    }
    return items;
  }, [awaitingRuns.length, completedRuns.length, evalReport, failedLogs.length, realPendingTickets.length, seedPendingTickets.length, topHotspot]);

  const reviewActions = useMemo<ReviewAction[]>(() => {
    const items: ReviewAction[] = [];
    if (realPendingTickets.length) items.push({ key: 'tickets', level: '高', title: '处理真实客服工单', detail: `${realPendingTickets.length} 条待批准发送`, route: 'support', actionLabel: '去客服' });
    if (awaitingRuns.length) items.push({ key: 'runs', level: '高', title: '审批 Agent 运行', detail: `${awaitingRuns.length} 次运行等待确认`, route: 'today', actionLabel: '去审批' });
    if (topHotspot) items.push({ key: 'hotspot', level: hotspotAction(topHotspot).action === 'selection' ? '高' : '中', title: `跟进热点：${topHotspot.topic}`, detail: hotspotAction(topHotspot).reason, route: 'hotspots', actionLabel: '看日报' });
    if (failedLogs.length) items.push({ key: 'automation', level: '中', title: '排查自动化失败', detail: `${failedLogs.length} 条失败日志`, route: 'admin', actionLabel: '去管理后台' });
    if (evalReport && !evalReport.baseline_pass) items.push({ key: 'eval', level: '高', title: '处理评估门禁失败', detail: '基线未通过时不应放大自动动作', route: 'admin', actionLabel: '去管理后台' });
    items.push({ key: 'selection', level: '中', title: '复核选品结论', detail: '用真实报价或商品源数据确认 GO/WATCH 候选', route: 'selection', actionLabel: '去选品' });
    const rank = { 高: 0, 中: 1, 低: 2 } as const;
    return items.sort((a, b) => rank[a.level] - rank[b.level]);
  }, [awaitingRuns.length, evalReport, failedLogs.length, realPendingTickets.length, topHotspot]);

  const actionColumns: ColumnDef<ReviewAction, unknown>[] = [
    { accessorKey: 'level', header: '优先级', size: 88, cell: ({ row }) => <Badge variant={row.original.level === '高' ? 'danger' : row.original.level === '中' ? 'warning' : 'muted'}>{row.original.level}</Badge> },
    { accessorKey: 'title', header: '跟进行动', cell: ({ row }) => <span><span className="block font-medium">{row.original.title}</span><span className="mt-1 block text-xs text-muted-foreground">{row.original.detail}</span></span> },
    { id: 'action', header: '操作', size: 150, enableSorting: false, cell: ({ row }) => <Button size="sm" onClick={() => onNavigate(row.original.route)}>{row.original.actionLabel} <ArrowRight /></Button> },
  ];

  const runColumns: ColumnDef<RunListItem, unknown>[] = [
    { accessorKey: 'goal', header: '运行目标', cell: ({ row }) => <span><span className="block font-medium">{row.original.goal}</span><span className="text-xs text-muted-foreground">{row.original.run_id}</span></span> },
    { accessorKey: 'status', header: '状态', size: 110, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'engine_mode', header: '引擎', size: 120 },
    { accessorKey: 'created_at', header: '创建时间', size: 170, cell: ({ row }) => fmtTime(row.original.created_at) },
    { id: 'action', header: '操作', size: 150, enableSorting: false, cell: ({ row }) => <Button variant="outline" size="sm" onClick={() => onAnalysis(row.original.goal)}>再次分析</Button> },
  ];

  const logColumns: ColumnDef<AutomationLog, unknown>[] = [
    { accessorKey: 'task', header: '任务' },
    { accessorKey: 'status', header: '状态', size: 100, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'started_at', header: '开始时间', size: 170, cell: ({ row }) => fmtTime(row.original.started_at) },
    { accessorKey: 'detail', header: '详情', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{row.original.detail.slice(0, 180)}</span> },
  ];

  return (
    <PageShell
      title="经营复盘"
      description="把今日经营信号收敛成结论与下一步行动：客服、热点、Agent 运行、自动化与评估门禁一屏复盘。"
      breadcrumb={['CommercePilot', '今日运营', '经营复盘']}
      workflow="打开看复盘结论（0 步）→ 点跟进行动跳转处理（1 步）→ 回到今日行动确认清零"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新复盘</Button>}
    >
      {loading ? <LoadingState label="正在生成经营复盘…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="真实待批工单" value={realPendingTickets.length} hint={seedPendingTickets.length ? `种子工单 ${seedPendingTickets.length} 条待核实` : '客服队列状态'} tone={realPendingTickets.length ? 'warning' : 'success'} />
            <MetricCard title="可行动热点" value={actionable.length} suffix="条" hint={topHotspot ? `最高优先级：${topHotspot.topic}` : '暂无达到阈值的热点'} tone="primary" />
            <MetricCard title="已完成运行" value={completedRuns.length} hint={`待审批 ${awaitingRuns.length} 次`} tone={awaitingRuns.length ? 'warning' : 'success'} />
            <MetricCard title="评估门禁" value={evalReport ? (evalReport.baseline_pass ? '通过' : '未通过') : '—'} hint={evalReport ? `生成于 ${fmtTime(evalReport.generated_at)}` : '评估报告未返回'} tone={evalReport?.baseline_pass ? 'success' : 'danger'} />
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="复盘结论" description="由真实接口数据归纳，不把种子结论包装成经营结论" className="xl:col-span-2">
              <div className="space-y-3">
                {conclusions.map((item) => (
                  <Alert key={item.title} variant={item.tone === 'success' ? 'success' : item.tone === 'warning' ? 'warning' : item.tone === 'danger' ? 'destructive' : 'info'}>
                    {item.tone === 'success' ? <CheckCircle2 className="h-4 w-4" /> : <TriangleAlert className="h-4 w-4" />}
                    <AlertTitle>{item.title}</AlertTitle>
                    <AlertDescription>{item.detail}</AlertDescription>
                  </Alert>
                ))}
              </div>
              {topHotspot && (
                <div className="mt-4 flex flex-wrap gap-2">
                  <Button onClick={() => onSelection(topHotspot.topic, market)}>用最高优先级热点选品</Button>
                  <Button variant="outline" onClick={() => onAnalysis(`${topHotspot.topic} 是否值得进入选品？`)}>深度分析该热点</Button>
                </div>
              )}
            </SectionCard>
            <SectionCard title="经营指标" description="来自后端汇总接口">
              <DescriptionList columns={1} items={[
                { label: '热点池', value: summary?.kpis.hotspot_count ?? hotspots.length },
                { label: '品牌池', value: summary?.kpis.brand_count ?? '—' },
                { label: '平均热点速度', value: summary?.kpis.avg_velocity?.toFixed(2) ?? '—' },
                { label: '后端待办工单', value: summary?.kpis.pending_tickets ?? realPendingTickets.length },
                { label: '后端 GO 候选计数', value: summary?.kpis.go_candidates ?? '—' },
                { label: '引擎模式', value: summary?.engine_mode ?? '—' },
              ]} />
              <p className="mt-3 text-xs leading-5 text-muted-foreground">GO 候选计数来自后端汇总，可能包含种子候选；正式下单结论请以选品页的数据来源标注为准。</p>
            </SectionCard>
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="跟进行动" description="复盘后必须落地的下一步" className="xl:col-span-2">
              <DataTable columns={actionColumns} data={reviewActions} getRowId={(row) => row.key} enableSearch={false} pageSize={8} totalLabel="项行动" />
            </SectionCard>
            <SectionCard title="趋势观察" description="跨境与国内热点趋势（后端序列）">
              {summary?.trend_series?.length ? <TrendChart data={summary.trend_series} /> : <EmptyState text="暂无趋势序列" />}
            </SectionCard>
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-2">
            <SectionCard title="近期 Agent 运行" description="复盘运行完成度与审批积压" extra={<Button variant="link" size="sm" onClick={() => onNavigate('admin')}>全部运行记录</Button>}>
              {runs.length ? <DataTable columns={runColumns} data={runs} getRowId={(row) => row.run_id} searchPlaceholder="搜索运行目标…" pageSize={6} totalLabel="次运行" /> : <EmptyState text="暂无运行记录" />}
            </SectionCard>
            <SectionCard title="自动化日志" description="失败任务需要优先排查" extra={<Button variant="link" size="sm" onClick={() => onNavigate('admin')}>管理后台查看</Button>}>
              {logs.length ? <DataTable columns={logColumns} data={logs} getRowId={(row, index) => `${row.task}-${row.started_at}-${index}`} searchPlaceholder="搜索任务/详情…" pageSize={6} totalLabel="条日志" /> : <EmptyState text="暂无自动化日志" />}
            </SectionCard>
          </div>

          <LlmCostsCard />
          <SectionCard title="后端日报原文" description="已过滤敏感话题行；结构化结论以上方复盘为准" className="mt-4">
            {daily ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{daily.date}</Badge>
                  <span className="text-sm text-muted-foreground">日报可能包含后端种子品牌/选品段落，请结合页面数据来源标注判断。</span>
                </div>
                <pre className="markdown-report max-h-[520px] overflow-auto rounded-lg border bg-muted/40 p-4 text-sm">{filterReport(daily.markdown)}</pre>
              </>
            ) : <EmptyState text="后端日报未返回" action={<Button variant="outline" onClick={() => void load()}><ClipboardList /> 重新加载</Button>} />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
