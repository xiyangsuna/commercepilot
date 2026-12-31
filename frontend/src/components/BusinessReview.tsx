import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import WorkshopShell from './workshop/WorkshopShell';
import type { ColumnDef } from '@tanstack/react-table';
import { ArrowRight, CheckCircle2, ClipboardList, RefreshCw, TriangleAlert } from 'lucide-react';
import { api, friendlyError } from '../api';
import { businessDeepFetch } from '../api';
import { openAdmin } from '../auth';
import type { AutomationLog, EvalReport, Hotspot, LlmCosts, RunListItem, Summary, Ticket } from '../types';
import { actionableHotspots, hotspotAction } from '../utils/hotspots';
import TrendChart from './TrendChart';
import HypothesesPanel from './HypothesesPanel';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import AgentHandoffBar from './AgentHandoffBar';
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
  const queryClient = useQueryClient();
  const costsQuery = useQuery({
    queryKey: ['business-review', 'llm-costs', 200],
    queryFn: () => api.llmCosts(200),
  });
  const costs: LlmCosts | null = costsQuery.data ?? null;
  const loading = costsQuery.isPending;
  const error = costsQuery.isError ? friendlyError(costsQuery.error, 'LLM 成本台账加载失败') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['business-review', 'llm-costs'] });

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
      description="按运行/Agent/模型汇总智能调用成本；规则模式下不产生调用成本"
      className="mt-8"
      extra={<Button variant="outline" size="sm" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载成本台账…" variant="table" /> : error ? (
        <Alert variant="warning">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>成本台账不可用</AlertTitle>
          <AlertDescription>{error.includes('403') ? '成本台账接口仅管理员可见，请用 admin 账号在管理后台查看，或联系管理员。' : error}</AlertDescription>
        </Alert>
      ) : !costs || costs.total.calls === 0 ? (
        <EmptyState compact title="暂无智能调用记录" description="规则模式下不产生调用成本；配置智能生成服务并运行分析或物料生成后，这里会按运行汇总用量与费用。" />
      ) : (
        <div className="space-y-4">
          <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="总费用" value={`¥${costs.total.cost_cny.toFixed(4)}`} hint={`约 $${costs.total.cost_usd.toFixed(4)}`} />
            <MetricCard title="调用次数" value={costs.total.calls} hint="最近 200 条记录内" />
            <MetricCard title="输入 Token" value={costs.total.prompt_tokens.toLocaleString()} />
            <MetricCard title="输出 Token" value={costs.total.completion_tokens.toLocaleString()} />
          </div>
          <div className="grid gap-5 xl:grid-cols-2">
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


// ---- 模块 D 深度接口（组件内 fetch 封装，不改 api.ts） ----

interface Attribution {
  computable: boolean; product?: string; predicted_profit?: number;
  actual_profit?: number; variance?: number; dominant_label?: string;
  factors?: Record<string, number>; factor_labels?: Record<string, string>;
  missing?: string[]; note?: string;
}
interface CategoryRow {
  category: string; gross_profit: number | null; gross_margin_rate: number | null;
  refund_rate: number; hit_rate: number | null; hit_sample_size: number;
  strength: string; amount: number;
}
interface ConclusionDraft { title: string; body: string; category?: string; evidence?: Record<string, unknown> }

const EMPTY_CATS: CategoryRow[] = [];
const EMPTY_DRAFTS: ConclusionDraft[] = [];

function DeepReviewCard() {
  const [product, setProduct] = useState('');
  const [att, setAtt] = useState<Attribution | null>(null);
  const [weekly, setWeekly] = useState('');
  const [pushNote, setPushNote] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  const catsQuery = useQuery({
    queryKey: ['business-review', 'deep', 'category-review'],
    queryFn: () => businessDeepFetch<{ categories: CategoryRow[]; strength_rule: string; unmapped_cases: number }>('/api/review/deep/category-review'),
  });
  const cats = catsQuery.data?.categories ?? EMPTY_CATS;
  const catNote = catsQuery.data ? `${catsQuery.data.strength_rule}；未映射案例 ${catsQuery.data.unmapped_cases}` : '';
  useEffect(() => {
    if (catsQuery.isError) setError(friendlyError(catsQuery.error, '类目复盘加载失败'));
  }, [catsQuery.isError, catsQuery.error]);

  // 草稿拉取失败静默（原口径）：失败时按无草稿呈现。
  const draftsQuery = useQuery({
    queryKey: ['business-review', 'deep', 'conclusion-drafts'],
    queryFn: () => businessDeepFetch<{ items: ConclusionDraft[] }>('/api/review/deep/conclusions/draft'),
    retry: 0,
  });
  const drafts = draftsQuery.data?.items ?? EMPTY_DRAFTS;

  const runAttribution = async () => {
    if (!product.trim()) return;
    setBusy('att'); setError('');
    try {
      setAtt(await businessDeepFetch<Attribution>(`/api/review/deep/attribution?product=${encodeURIComponent(product.trim())}`));
    } catch (e) { setError(friendlyError(e, '归因失败')); } finally { setBusy(''); }
  };
  // deep-placement：沉淀审批在管理后台知识库管理（approve 接口 admin-only），
  // 运营端只读预览草稿，不提供批准按钮。
  const loadWeekly = async () => {
    setBusy('weekly');
    try {
      const r = await businessDeepFetch<{ markdown: string }>('/api/review/deep/weekly');
      setWeekly(r.markdown);
    } catch (e) { setError(friendlyError(e, '周报生成失败')); } finally { setBusy(''); }
  };
  const pushWeekly = async () => {
    setBusy('push');
    try {
      const r = await businessDeepFetch<{ pushed: boolean; status: string; note?: string }>('/api/review/deep/weekly/push', { method: 'POST' });
      setPushNote(r.pushed ? '周报已推送到已配置连接器' : `未推送：${r.status}${r.note ? `（${r.note}）` : ''}`);
    } catch (e) { setError(friendlyError(e, '推送失败')); } finally { setBusy(''); }
  };

  const maxAbs = att?.factors ? Math.max(...Object.values(att.factors).map((v) => Math.abs(v)), 1) : 1;
  return (
    <SectionCard title="复盘深化：归因 · 类目 · 沉淀 · 周报" description="利润偏差四因素归因（价格/销量/退货/广告）、类目命中率、结论草稿预览（沉淀审批在管理后台）、周报生成" className="mt-8">
      {error && <Alert variant="warning" className="mb-3"><TriangleAlert className="h-4 w-4" /><AlertTitle>深度复盘提示</AlertTitle><AlertDescription>{error}</AlertDescription></Alert>}
      <div className="grid gap-5 xl:grid-cols-2">
        <div>
          <p className="mb-2 text-sm font-medium">利润偏差四因素归因</p>
          <div className="flex gap-2">
            <input className="h-9 flex-1 rounded-md border bg-background px-3 text-sm" placeholder="商品名（需先登记预测）" value={product} onChange={(e) => setProduct(e.target.value)} />
            <Button size="sm" disabled={busy === 'att'} onClick={() => void runAttribution()}>跑归因</Button>
          </div>
          {att && (att.computable && att.factors ? (
            <div className="mt-3 space-y-2">
              <p className="text-sm">预测 ¥{att.predicted_profit} → 实际 ¥{att.actual_profit}，偏差 ¥{att.variance}，主导因素：<strong>{att.dominant_label}</strong></p>
              {Object.entries(att.factors).map(([k, v]) => (
                <div key={k} className="flex items-center gap-2 text-xs">
                  <span className="w-24 shrink-0">{att.factor_labels?.[k] ?? k}</span>
                  <div className="h-4 flex-1 rounded bg-muted">
                    <div className={`h-4 rounded ${v >= 0 ? 'bg-success' : 'bg-destructive'}`} style={{ width: `${Math.round((Math.abs(v) / maxAbs) * 100)}%` }} />
                  </div>
                  <span className="w-20 text-right">¥{v}</span>
                </div>
              ))}
            </div>
          ) : <p className="mt-3 text-sm text-muted-foreground">不可算：{(att.missing ?? []).join('；') || att.note || '数据不足'}</p>)}
          <p className="mb-2 mt-5 text-sm font-medium">结论沉淀草稿（只读预览）</p>
          {drafts.length ? drafts.map((d) => (
            <div key={d.title} className="mb-2 rounded-xl border p-4 text-sm">
              <p className="font-medium">{d.title}</p>
              <p className="mt-1 leading-6 text-muted-foreground">{d.body}</p>
            </div>
          )) : <p className="text-sm text-muted-foreground">暂无结论草稿（需销售+预测数据生成）。</p>}
          <div className="mt-2 rounded-lg border border-info-border bg-info-subtle p-3 text-sm leading-6 text-accent-foreground">
            沉淀审批在管理后台「知识库管理」：批准后结论写入 playbook 供后续分析引用。
            <Button size="sm" variant="outline" className="ml-2" onClick={() => openAdmin('knowledge')}>去管理后台审批</Button>
          </div>
        </div>
        <div>
          <p className="mb-2 text-sm font-medium">类目维度复盘</p>
          {cats.length ? (
            <table className="w-full text-sm">
              <thead><tr className="border-b text-left text-xs text-muted-foreground"><th className="py-1">类目</th><th>强弱</th><th>毛利</th><th>毛利率</th><th>命中率</th><th>退款率</th></tr></thead>
              <tbody>{cats.map((c) => (
                <tr key={c.category} className="border-b">
                  <td className="py-1.5 font-medium">{c.category}</td>
                  <td><Badge variant={c.strength === '强类目' ? 'success' : c.strength === '弱类目' ? 'danger' : 'muted'}>{c.strength}</Badge></td>
                  <td>{c.gross_profit === null ? '不可算' : `¥${c.gross_profit}`}</td>
                  <td>{c.gross_margin_rate === null ? '—' : percent(c.gross_margin_rate)}</td>
                  <td>{c.hit_rate === null ? '无样本' : `${percent(c.hit_rate)}（${c.hit_sample_size}）`}</td>
                  <td>{percent(c.refund_rate)}</td>
                </tr>
              ))}</tbody>
            </table>
          ) : <p className="text-sm text-muted-foreground">暂无销售数据，先导入销售 CSV。</p>}
          {catNote && <p className="mt-2 text-xs text-muted-foreground">{catNote}</p>}
          <p className="mb-2 mt-5 text-sm font-medium">周复盘报告</p>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" disabled={busy === 'weekly'} onClick={() => void loadWeekly()}>生成周报</Button>
            <Button size="sm" variant="outline" disabled={busy === 'push'} onClick={() => void pushWeekly()}>推送连接器</Button>
          </div>
          {pushNote && <p className="mt-2 text-sm text-muted-foreground">{pushNote}</p>}
          {weekly && <pre className="markdown-report mt-2 max-h-[320px] overflow-auto rounded-lg border bg-muted/40 p-3 text-xs">{weekly}</pre>}
        </div>
      </div>
    </SectionCard>
  );
}

type FinanceSummary = {
  order_count: number; total_amount: number; settlement_amount: number;
  paid_count?: number; paid_amount?: number;
  by_status_label: Record<string, number>;
  by_platform: Array<{ platform: string; count: number; amount: number; paid_count?: number; paid_amount?: number }>;
};

function FinanceViewCard() {
  const queryClient = useQueryClient();
  const financeQuery = useQuery({
    queryKey: ['business-review', 'finance'],
    queryFn: () => api.ordersList({}),
  });
  const summary: FinanceSummary | null = (financeQuery.data?.summary as FinanceSummary | undefined) ?? null;
  const error = financeQuery.isError ? friendlyError(financeQuery.error, '财务视图加载失败') : '';

  const loadFinance = () => queryClient.invalidateQueries({ queryKey: ['business-review', 'finance'] });

  const refundCount = summary ? (summary.by_status_label['退款中'] ?? 0) + (summary.by_status_label['已退款'] ?? 0) : 0;
  // 销售收入与退款率统一已付口径（排除待付款/已取消），与周报一致
  const paidCount = summary ? (summary.paid_count ?? summary.order_count) : 0;
  const paidAmount = summary ? (summary.paid_amount ?? summary.total_amount) : 0;
  const refundRate = summary && paidCount > 0 ? refundCount / paidCount : null;

  return (
    <SectionCard title="财务视图" description="销售/结算/退款与渠道构成，来自订单台账（销售收入为已付口径，不含待付款与已取消）；毛利口径见利润偏差归因与选品测算" className="mt-8">
      {error ? <ErrorState text={error} onRetry={() => void loadFinance()} /> : !summary ? <LoadingState label="正在加载财务视图…" variant="kpi" /> : summary.order_count === 0 ? (
        <EmptyState compact title="暂无订单数据" description="导入平台订单后，这里汇总销售收入、结算金额、退款率与渠道构成。" />
      ) : (
        <>
          <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="销售收入" value={`¥${paidAmount.toFixed(2)}`} hint={`${paidCount} 笔已付订单`} />
            <MetricCard title="结算金额" value={`¥${summary.settlement_amount.toFixed(2)}`} hint="已结算口径" />
            <MetricCard title="退款率" value={refundRate == null ? '—' : percent(refundRate)} hint={`${refundCount} 笔退款相关`} tone={refundRate != null && refundRate > 0.15 ? 'warning' : 'success'} />
            <MetricCard title="待发货" value={String(summary.by_status_label['待发货'] ?? 0)} hint="需及时履约" tone={(summary.by_status_label['待发货'] ?? 0) > 0 ? 'warning' : 'success'} />
          </div>
          {summary.by_platform.length > 0 && (
            <div className="mt-4">
              <p className="mb-2 text-sm font-medium">渠道构成</p>
              <div className="flex flex-wrap gap-2">
                {summary.by_platform.map((p) => (
                  <Badge key={p.platform} variant="secondary">{p.platform}：{p.paid_count ?? p.count} 笔 · ¥{(p.paid_amount ?? p.amount).toFixed(2)}</Badge>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </SectionCard>
  );
}

const EMPTY_RUNS: RunListItem[] = [];
const EMPTY_TICKETS: Ticket[] = [];
const EMPTY_LOGS: AutomationLog[] = [];
const EMPTY_HOTSPOTS: Hotspot[] = [];

interface BusinessReviewData {
  summary: Summary | null;
  daily: { date: string; markdown: string } | null;
  runs: RunListItem[];
  tickets: Ticket[];
  logs: AutomationLog[];
  evalReport: EvalReport | null;
  hotspots: Hotspot[];
  error: string;
}

/** 主聚合拉取：七路 allSettled 并发，单路失败降级为空；四路核心全失败才出整页错误（原口径）。 */
async function fetchBusinessReview(market: string): Promise<BusinessReviewData> {
  const [summaryR, dailyR, runsR, ticketsR, logsR, evalR, hotspotsR] = await Promise.allSettled([
    api.summary(market),
    api.dailyReport(),
    api.runs(),
    api.tickets(),
    api.automationLogs(),
    api.evalReport(),
    api.hotspots(market, 1, 100),
  ]);
  const coreFailures = [summaryR, runsR, ticketsR, hotspotsR].filter((result) => result.status === 'rejected');
  return {
    summary: summaryR.status === 'fulfilled' ? summaryR.value : null,
    daily: dailyR.status === 'fulfilled' ? dailyR.value : null,
    runs: runsR.status === 'fulfilled' ? runsR.value.items : EMPTY_RUNS,
    tickets: ticketsR.status === 'fulfilled' ? ticketsR.value.items : EMPTY_TICKETS,
    logs: logsR.status === 'fulfilled' ? logsR.value : EMPTY_LOGS,
    evalReport: evalR.status === 'fulfilled' ? evalR.value : null,
    hotspots: hotspotsR.status === 'fulfilled' ? hotspotsR.value.items : EMPTY_HOTSPOTS,
    error: coreFailures.length === 4
      ? friendlyError((coreFailures[0] as PromiseRejectedResult).reason, '经营复盘加载失败')
      : '',
  };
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
  const queryClient = useQueryClient();
  const [loadSeconds, setLoadSeconds] = useState(0);

  const reviewQuery = useQuery({
    queryKey: ['business-review', 'overview', market],
    queryFn: () => fetchBusinessReview(market),
  });
  const loading = reviewQuery.isPending;
  const error = reviewQuery.data?.error ?? '';
  const summary: Summary | null = reviewQuery.data?.summary ?? null;
  const daily = reviewQuery.data?.daily ?? null;
  const runs = reviewQuery.data?.runs ?? EMPTY_RUNS;
  const tickets = reviewQuery.data?.tickets ?? EMPTY_TICKETS;
  const logs = reviewQuery.data?.logs ?? EMPTY_LOGS;
  const evalReport: EvalReport | null = reviewQuery.data?.evalReport ?? null;
  const hotspots = reviewQuery.data?.hotspots ?? EMPTY_HOTSPOTS;

  // loadSeconds 只是加载耗时显示（展示型计时，非数据轮询），保持原样不迁。
  useEffect(() => {
    if (!loading) { setLoadSeconds(0); return; }
    const timer = window.setInterval(() => setLoadSeconds((v) => v + 1), 1000);
    return () => window.clearInterval(timer);
  }, [loading]);

  const load = () => queryClient.invalidateQueries({ queryKey: ['business-review', 'overview'] });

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
      items.push({ tone: 'success', title: '真实客服队列已清空', detail: seedPendingTickets.length ? `仍有 ${seedPendingTickets.length} 条示例工单（演示数据）待核实，不计入真实客户待办。` : '当前没有真实待批工单。' });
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
    <WorkshopShell chain="review">
    <PageShell
      title="经营复盘"
      kicker="BUSINESS REVIEW"
      subtitle="把今日经营信号收敛成结论与下一步行动：客服、热点、Agent 运行、自动化与评估门禁一屏复盘。"
      description="把今日经营信号收敛成结论与下一步行动：客服、热点、Agent 运行、自动化与评估门禁一屏复盘。"
      breadcrumb={['数据分析', '经营复盘']}
      workflow="打开看复盘结论（0 步）→ 点跟进行动跳转处理（1 步）→ 回到今日行动确认清零"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新复盘</Button>}
    >
      {loading ? <LoadingState label={loadSeconds < 3 ? '正在生成经营复盘：汇总订单与成本…' : loadSeconds < 7 ? '正在生成经营复盘：核对结论命中与评估门禁…' : `正在生成经营复盘：整理周报与跟进行动…（已等待 ${loadSeconds}s）`} /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <AgentHandoffBar
            domain="review"
            domainLabel="经营复盘"
            route="review"
            resourceIds={[]}
            selection={{
              market,
              pending_tickets: realPendingTickets.length,
              awaiting_runs: awaitingRuns.length,
              completed_runs: completedRuns.length,
              failed_logs: failedLogs.length,
              actionable_hotspots: actionable.length,
              top_hotspot: topHotspot?.topic ?? null,
              daily_date: daily?.date ?? null,
              eval_baseline_pass: evalReport?.baseline_pass ?? null,
            }}
            contextSummary={`待批工单 ${realPendingTickets.length} · 待审批运行 ${awaitingRuns.length} · 可行动热点 ${actionable.length}`}
            presets={[
              { label: '本周复盘', instruction: '复盘最近 7 天经营情况：指出异常与机会，给出下周可执行动作清单，每条标注依据。', artifacts: ['review_report'], title: '本周经营复盘' },
              { label: '生成下周动作清单', instruction: '基于最近 7 天经营数据生成下周动作清单（选品/价格/客服/库存），按预期收益排序。', artifacts: ['review_report', 'disposition_plan'], title: '下周动作清单' },
              { label: '异常归因', instruction: '归因本周期经营异常（工单积压、失败运行、自动化失败），给出根因与修复顺序。', artifacts: ['anomaly_report', 'review_report'], title: '异常归因' },
            ]}
          />
          <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="真实待批工单" value={realPendingTickets.length} hint={seedPendingTickets.length ? `示例工单（演示数据） ${seedPendingTickets.length} 条待核实` : '客服队列状态'} tone={realPendingTickets.length ? 'warning' : 'success'} />
            <MetricCard title="可行动热点" value={actionable.length} suffix="条" hint={topHotspot ? `最高优先级：${topHotspot.topic}` : '暂无达到阈值的热点'} tone="primary" />
            <MetricCard title="已完成运行" value={completedRuns.length} hint={`待审批 ${awaitingRuns.length} 次`} tone={awaitingRuns.length ? 'warning' : 'success'} />
            <MetricCard title="评估门禁" value={evalReport ? (evalReport.baseline_pass ? '通过' : '未通过') : '—'} hint={evalReport ? `生成于 ${fmtTime(evalReport.generated_at)}` : '暂无评估报告'} tone={evalReport?.baseline_pass ? 'success' : 'danger'} />
          </div>

          <div className="mt-8 grid gap-5 xl:grid-cols-3">
            <SectionCard title="复盘结论" description="由真实接口数据归纳，不把演示结论包装成经营结论" className="xl:col-span-2">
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
              <p className="mt-3 text-xs leading-5 text-muted-foreground">GO 候选计数来自后端汇总，可能包含演示候选；正式下单结论请以选品页的数据来源标注为准。</p>
            </SectionCard>
          </div>

          <div className="mt-8 grid gap-5 xl:grid-cols-3">
            <SectionCard title="跟进行动" description="复盘后必须落地的下一步" className="xl:col-span-2">
              <DataTable columns={actionColumns} data={reviewActions} getRowId={(row) => row.key} enableSearch={false} pageSize={8} totalLabel="项行动" />
            </SectionCard>
            <SectionCard title="趋势观察" description="跨境与国内热点趋势（后端序列）">
              {summary?.trend_series?.length ? <TrendChart data={summary.trend_series} /> : (
                <EmptyState compact title="暂无趋势序列" description="当前未汇总到趋势数据；刷新复盘或等待数据源更新后再看。" action={{ label: '刷新复盘', onClick: () => void load() }} />
              )}
            </SectionCard>
          </div>

          <div className="mt-8 grid gap-5 xl:grid-cols-2">
            <SectionCard title="近期 Agent 运行" description="复盘运行完成度与审批积压" extra={<Button variant="link" size="sm" onClick={() => onNavigate('admin')}>全部运行记录</Button>}>
              {runs.length ? <DataTable columns={runColumns} data={runs} getRowId={(row) => row.run_id} searchPlaceholder="搜索运行目标…" pageSize={6} totalLabel="次运行" /> : (
                <EmptyState compact title="暂无运行记录" description="还没有 Agent 运行可复盘；先到今日行动发起一次 Agent Team 运行，完成后这里汇总完成度。" action={{ label: '去今日行动发起运行', onClick: () => onNavigate('today') }} />
              )}
            </SectionCard>
            <SectionCard title="自动化日志" description="失败任务需要优先排查" extra={<Button variant="link" size="sm" onClick={() => onNavigate('admin')}>管理后台查看</Button>}>
              {logs.length ? <DataTable columns={logColumns} data={logs} getRowId={(row, index) => `${row.task}-${row.started_at}-${index}`} searchPlaceholder="搜索任务/详情…" pageSize={6} totalLabel="条日志" /> : (
                <EmptyState compact title="暂无自动化日志" description="自动化任务尚未产生日志；可在管理后台查看调度状态与开关。" action={{ label: '去管理后台查看', onClick: () => onNavigate('admin') }} />
              )}
            </SectionCard>
          </div>

          <LlmCostsCard />
          <DeepReviewCard />
          <FinanceViewCard />
          <HypothesesPanel />
          <SectionCard title="经营日报原文" description="已过滤敏感话题行；结构化结论以上方复盘为准" className="mt-8">
            {daily ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{daily.date}</Badge>
                  <span className="text-sm text-muted-foreground">日报可能包含后端演示品牌/选品段落，请结合页面数据来源标注判断。</span>
                </div>
                <pre className="markdown-report max-h-[520px] overflow-auto rounded-lg border bg-muted/40 p-4 text-sm">{filterReport(daily.markdown)}</pre>
              </>
            ) : <EmptyState title="暂无日报" description="今日经营日报尚未生成，重新加载或等待日报生成后查看。" action={<Button variant="outline" onClick={() => void load()}><ClipboardList /> 重新加载</Button>} />}
          </SectionCard>
        </>
      )}
    </PageShell>
    </WorkshopShell>
  );
}
