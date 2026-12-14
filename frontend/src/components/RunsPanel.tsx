import { useCallback, useEffect, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Check, Eye, FlaskConical, RefreshCw, X } from 'lucide-react';
import type { RunListItem, TeamRun } from '../types';
import { api, friendlyError } from '../api';
import AgentGraph from './AgentGraph';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, StatusBadge, fmtTime, toast } from './shared';

const SENSITIVE_LINE_TERMS = ['公祭日', '南京大屠杀', '政治', '军事', '战争', '台湾', '香港', '新疆', '西藏', '宗教'];

function filterReport(markdown: string): string {
  return markdown.split('\n').filter((line) => !SENSITIVE_LINE_TERMS.some((term) => line.includes(term))).join('\n');
}

export default function RunsPanel({ refreshKey, onAnalysis }: { refreshKey: number; onAnalysis: (question: string) => void }) {
  const [items, setItems] = useState<RunListItem[]>([]);
  const [detail, setDetail] = useState<TeamRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [report, setReport] = useState<{ date: string; markdown: string } | null>(null);
  const [reportLoading, setReportLoading] = useState(false);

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

  useEffect(() => { void load(); }, [load, refreshKey]);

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

  const decide = async (id: string, decision: 'approve' | 'reject') => {
    setBusy(`decide-${id}`);
    try {
      await api.resumeRun(id, decision);
      toast.success(decision === 'approve' ? '已批准运行' : '已拒绝运行');
      setDetail(null);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '审批失败'));
    } finally {
      setBusy('');
    }
  };

  const loadReport = async () => {
    setReportLoading(true);
    try {
      setReport(await api.dailyReport());
    } catch (err) {
      toast.error(friendlyError(err, '简报加载失败'));
    } finally {
      setReportLoading(false);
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
      size: 300,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" disabled={busy === row.original.run_id} onClick={(event) => { event.stopPropagation(); void openDetail(row.original.run_id); }}><Eye /> 回放</Button>
          <Button variant="outline" size="sm" onClick={(event) => { event.stopPropagation(); onAnalysis(row.original.goal); }}><FlaskConical /> 再次分析</Button>
          {row.original.status === 'awaiting_approval' && (
            <>
              <Button size="sm" disabled={busy === `decide-${row.original.run_id}`} onClick={(event) => { event.stopPropagation(); void decide(row.original.run_id, 'approve'); }}><Check /> 批准</Button>
              <Button size="sm" variant="destructive" disabled={busy === `decide-${row.original.run_id}`} onClick={(event) => { event.stopPropagation(); void decide(row.original.run_id, 'reject'); }}><X /> 拒绝</Button>
            </>
          )}
        </div>
      ),
    },
  ];

  return (
    <PageShell
      title="运行记录"
      description="回放 Agent Team 的每一次协作运行，处理待审批运行，并拉取后端每日简报。"
      breadcrumb={['CommercePilot', '系统治理', '运行记录']}
      workflow="筛选运行（1 步）→ 回放步骤与结论 → 批准或再次分析"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新记录</Button>}
    >
      {loading ? <LoadingState label="正在加载运行记录…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <MetricCard title="运行总数" value={items.length} hint="后端持久化记录" />
            <MetricCard title="已完成" value={completed} hint="可回放步骤与结论" tone="success" />
            <MetricCard title="待审批" value={awaiting} hint="需要人工确认后继续" tone={awaiting ? 'warning' : 'success'} />
          </div>

          <SectionCard title="运行列表" description="支持搜索、排序、分页与详情回放" className="mt-4">
            {items.length ? (
              <DataTable columns={columns} data={items} getRowId={(row) => row.run_id} searchPlaceholder="搜索运行目标/ID…" pageSize={10} totalLabel="次运行" onRowClick={(row) => void openDetail(row.run_id)} />
            ) : <EmptyState title="暂无运行记录" description="先在运营端今日行动页发起一次 Agent Team 运行，完成后这里可回看步骤与结论。" />}
          </SectionCard>

          <SectionCard title="每日简报" description="日报原文已过滤敏感话题行；经营结论请以经营复盘页为准" className="mt-4" extra={<Button variant="outline" size="sm" disabled={reportLoading} onClick={() => void loadReport()}><RefreshCw /> 拉取简报</Button>}>
            {report ? (
              <>
                <Badge variant="secondary" className="mb-3">{report.date}</Badge>
                <pre className="markdown-report max-h-[520px] overflow-auto rounded-lg border bg-muted/40 p-4 text-sm">{filterReport(report.markdown)}</pre>
              </>
            ) : <EmptyState title="尚未拉取简报" description="点击右上角「拉取简报」加载今日经营简报。" action={{ label: '拉取简报', onClick: () => void loadReport() }} />}
          </SectionCard>
        </>
      )}

      <Sheet open={!!detail} onOpenChange={(open) => { if (!open) setDetail(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-3xl">
          <SheetHeader>
            <SheetTitle>运行回放</SheetTitle>
            <SheetDescription>按真实步骤查看 Agent 节点、证据与结论。</SheetDescription>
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
                <div className="flex flex-wrap gap-2">
                  <Button disabled={busy === `decide-${detail.run_id}`} onClick={() => void decide(detail.run_id, 'approve')}><Check /> 批准继续</Button>
                  <Button variant="destructive" disabled={busy === `decide-${detail.run_id}`} onClick={() => void decide(detail.run_id, 'reject')}><X /> 拒绝</Button>
                </div>
              )}
            </div>
          )}
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
