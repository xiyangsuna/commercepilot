import { useCallback, useEffect, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Eye, FlaskConical, ListChecks, RefreshCw, Search } from 'lucide-react';
import type { RunListItem, TeamRun } from '../types';
import { api, friendlyError } from '../api';
import AgentGraph from './AgentGraph';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, StatusBadge, fmtTime, money, toast } from './shared';

// deep-placement：运营端「我的运行」只读视图。回看自己发起的 Agent Team
// 运行与历史选品结论回填状态；审批等治理动作不在本页（审批在今日行动，
// 全量治理视图在管理后台运行记录）。

interface HistoryCase {
  case_id: string;
  verdict: string | null;
  created_at: string | null;
  outcome_status: string;
  conclusion_excerpt: string;
  outcome: { actual_gross_profit: number | null; listed: boolean | null } | null;
}

interface HistoryResult {
  status: string;
  matched_count: number;
  pending_count: number;
  hit_count: number;
  miss_count: number;
  hit_rate: number | null;
  badge: { label: string; tone: string; detail: string };
  cases: HistoryCase[];
}

const OUTCOME_BADGES: Record<string, { label: string; variant: 'success' | 'danger' | 'warning' | 'info' | 'muted' }> = {
  hit: { label: '命中', variant: 'success' },
  miss: { label: '未命中', variant: 'danger' },
  pending_outcome: { label: '待回填', variant: 'warning' },
  filled_no_profit: { label: '已回填未记毛利', variant: 'warning' },
  filled_non_go: { label: '已回填（非 go）', variant: 'info' },
};

export default function MyRuns({
  onAnalysis,
  onGoToday,
}: {
  onAnalysis?: (question: string) => void;
  onGoToday?: () => void;
}) {
  const [items, setItems] = useState<RunListItem[]>([]);
  const [detail, setDetail] = useState<TeamRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [keyword, setKeyword] = useState('');
  const [history, setHistory] = useState<HistoryResult | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.runs();
      setItems(result.items);
    } catch (err) {
      setError(friendlyError(err, '运行记录加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const openDetail = async (id: string) => {
    setBusy(id);
    try {
      setDetail(await api.runDetail(id));
    } catch (err) {
      toast.error(friendlyError(err, '运行详情加载失败'));
    } finally {
      setBusy('');
    }
  };

  const queryHistory = async () => {
    const kw = keyword.trim();
    if (kw.length < 2) {
      setHistoryError('关键词至少 2 个字');
      return;
    }
    setHistoryLoading(true);
    setHistoryError('');
    try {
      const result = await api.selectionDeepHistory(kw);
      setHistory(result as unknown as HistoryResult);
    } catch (err) {
      setHistoryError(friendlyError(err, '历史结论查询失败'));
      setHistory(null);
    } finally {
      setHistoryLoading(false);
    }
  };

  const awaiting = items.filter((item) => item.status === 'awaiting_approval').length;
  const completed = items.filter((item) => item.status === 'completed').length;

  const columns: ColumnDef<RunListItem, unknown>[] = [
    {
      accessorKey: 'goal',
      header: '运行目标',
      size: 360,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.goal}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.run_id}</span>
        </span>
      ),
    },
    { accessorKey: 'status', header: '状态', size: 110, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'engine_mode', header: '引擎', size: 120 },
    { accessorKey: 'created_at', header: '创建时间', size: 170, cell: ({ row }) => fmtTime(row.original.created_at) },
    {
      id: 'actions',
      header: '操作',
      size: 220,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" disabled={busy === row.original.run_id} onClick={(event) => { event.stopPropagation(); void openDetail(row.original.run_id); }}><Eye /> 回放</Button>
          {onAnalysis && <Button variant="outline" size="sm" onClick={(event) => { event.stopPropagation(); onAnalysis(row.original.goal); }}><FlaskConical /> 再次分析</Button>}
        </div>
      ),
    },
  ];

  return (
    <PageShell
      title="我的运行"
      description="回看你发起的 Agent Team 分析/选品运行与结果详情（只读）；审批在今日行动处理，全量治理视图在管理后台。"
      breadcrumb={['Agent 团队中心', '我的运行']}
      workflow="筛选运行（1 步）→ 回放步骤与结论 → 需要审批时去今日行动"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新记录</Button>}
    >
      {loading ? <LoadingState label="正在加载运行记录…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <MetricCard title="运行总数" value={items.length} hint="后端持久化记录" />
            <MetricCard title="已完成" value={completed} hint="可回放步骤与结论" tone="success" />
            <MetricCard title="待审批" value={awaiting} hint="审批在今日行动处理" tone={awaiting ? 'warning' : 'success'} onClick={onGoToday} actionLabel={onGoToday ? '去今日行动审批' : undefined} />
          </div>

          {awaiting > 0 && (
            <Alert variant="warning" className="mt-4">
              <ListChecks className="h-4 w-4" />
              <AlertTitle>{awaiting} 次运行等待审批</AlertTitle>
              <AlertDescription>
                本页为只读回放，不提供批准/拒绝；请到「今日行动」处理待审批运行。
                {onGoToday && <Button size="sm" className="ml-2" onClick={onGoToday}>去今日行动</Button>}
              </AlertDescription>
            </Alert>
          )}

          <SectionCard title="运行列表" description="支持搜索、排序、分页与详情回放（只读）" className="mt-4">
            {items.length ? (
              <DataTable columns={columns} data={items} getRowId={(row) => row.run_id} searchPlaceholder="搜索运行目标/ID…" pageSize={10} totalLabel="次运行" onRowClick={(row) => void openDetail(row.run_id)} />
            ) : (
              <EmptyState
                title="暂无运行记录"
                description="还没有 Agent 运行可回看；先到今日行动发起一次 Agent Team 运行，完成后这里可回放步骤与结论。"
                action={onGoToday ? { label: '去今日行动发起运行', onClick: onGoToday } : undefined}
              />
            )}
          </SectionCard>

          <SectionCard title="历史选品结论" description="按关键词查询历史选品/分析结论的实际回填状态（命中口径与经营复盘一致：go 且回填实际毛利为正）" className="mt-4">
            <div className="flex flex-wrap gap-2">
              <Input className="w-[260px]" value={keyword} placeholder="关键词，如 宠物喂食器" onChange={(event) => setKeyword(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') void queryHistory(); }} />
              <Button disabled={historyLoading} onClick={() => void queryHistory()}><Search /> {historyLoading ? '查询中…' : '查询历史结论'}</Button>
            </div>
            {historyError && <p className="mt-3 text-sm text-destructive">{historyError}</p>}
            {history && (
              <div className="mt-4 space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={history.badge.tone === 'success' ? 'success' : history.badge.tone === 'warning' ? 'warning' : history.badge.tone === 'info' ? 'info' : 'muted'}>{history.badge.label}</Badge>
                  <span className="text-sm text-muted-foreground">匹配 {history.matched_count} 条 · 命中 {history.hit_count} · 未命中 {history.miss_count} · 待回填 {history.pending_count}</span>
                </div>
                <p className="text-xs text-muted-foreground">{history.badge.detail}</p>
                {history.cases.length ? history.cases.slice(0, 8).map((item) => {
                  const badge = OUTCOME_BADGES[item.outcome_status] ?? OUTCOME_BADGES.pending_outcome;
                  return (
                    <div key={item.case_id} className="flex flex-wrap items-center gap-2 border-b pb-2 last:border-0">
                      {item.verdict && <StatusBadge status={item.verdict} />}
                      <Badge variant={badge.variant}>{badge.label}</Badge>
                      <span className="text-sm">{item.conclusion_excerpt || '（无结论文本）'}</span>
                      {item.outcome?.actual_gross_profit != null && (
                        <span className="text-xs text-muted-foreground">实际毛利 {money(item.outcome.actual_gross_profit)}</span>
                      )}
                      <span className="text-xs text-muted-foreground">{item.created_at?.slice(0, 10) ?? ''}</span>
                    </div>
                  );
                }) : <EmptyState compact title="该关键词无历史结论" description="尚无历史选品/分析结论沉淀；完成一次选品或深度分析后，这里会显示结论与回填状态。" />}
                {history.pending_count > 0 && (
                  <p className="text-sm">有 {history.pending_count} 条历史结论待回填，去经营复盘补实际毛利后命中率会自动更新。</p>
                )}
              </div>
            )}
          </SectionCard>
        </>
      )}

      <Sheet open={!!detail} onOpenChange={(open) => { if (!open) setDetail(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle>运行回放（只读）</SheetTitle>
            <SheetDescription>按真实步骤查看 Agent 节点、证据与结论；审批动作在今日行动处理。</SheetDescription>
          </SheetHeader>
          {detail && (
            <div className="mt-5 space-y-4">
              <DescriptionList items={[
                { label: '目标', value: detail.goal, span: true },
                { label: '状态', value: <StatusBadge status={detail.status} /> },
                { label: '运行 ID', value: detail.run_id },
                { label: '引擎', value: detail.engine_mode || '—' },
                { label: '执行器', value: detail.executor || '—' },
                { label: 'Trace ID', value: detail.trace_id || '—' },
                { label: '创建时间', value: fmtTime(detail.created_at) },
              ]} />
              <AgentGraph steps={detail.steps} activeIndex={detail.steps.length} running={false} />
              {detail.conclusions && (
                <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm leading-6 text-emerald-900">
                  <p className="font-semibold">团队结论</p>
                  <p className="mt-1">{detail.conclusions}</p>
                </div>
              )}
              <ol className="space-y-3">
                {detail.steps.map((step, index) => (
                  <li key={`${step.agent}-${index}`} className="rounded-lg border p-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{step.agent}</span>
                      <span>{step.action}</span>
                      <Badge variant="muted">{step.duration_ms}ms</Badge>
                      {step.guardrail_tripped && <Badge variant="danger">护栏触发</Badge>}
                    </div>
                    {step.evidence && <p className="mt-2 leading-6 text-muted-foreground">证据：{step.evidence}</p>}
                    {step.conclusion && <p className="mt-1 leading-6 text-muted-foreground">结论：{step.conclusion}</p>}
                    {step.handoff_path && step.handoff_path.length > 0 && <p className="mt-1 text-xs text-muted-foreground">交接：{step.handoff_path.join(' → ')}</p>}
                  </li>
                ))}
              </ol>
              {detail.approvals.length > 0 && (
                <div>
                  <p className="text-sm font-medium">审批记录</p>
                  <div className="mt-2 space-y-2">
                    {detail.approvals.map((approval, index) => (
                      <div key={`${approval.ref_id}-${index}`} className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
                        <span>{approval.type} · {approval.ref_id}</span>
                        <StatusBadge status={approval.status} />
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {detail.status === 'awaiting_approval' && (
                <Alert variant="warning">
                  <ListChecks className="h-4 w-4" />
                  <AlertTitle>该运行等待审批</AlertTitle>
                  <AlertDescription>
                    本页只读回放，不提供批准/拒绝；请到「今日行动」处理。
                    {onGoToday && <Button size="sm" className="ml-2" onClick={() => { setDetail(null); onGoToday(); }}>去今日行动审批</Button>}
                  </AlertDescription>
                </Alert>
              )}
            </div>
          )}
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
