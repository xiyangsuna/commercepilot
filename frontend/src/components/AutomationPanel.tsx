import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Check, RefreshCw, X } from 'lucide-react';
import type { AutomationLog, EvolutionProposal } from '../types';
import { AUTOMATION_SWITCHES } from '../types';
import { api, healthInfo } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, StatusBadge, fmtTime, toast } from './shared';

export default function AutomationPanel() {
  const [logs, setLogs] = useState<AutomationLog[]>([]);
  const [proposals, setProposals] = useState<EvolutionProposal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [logResult, proposalResult] = await Promise.all([api.automationLogs(), api.automationProposals()]);
      setLogs(logResult);
      setProposals(proposalResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : '自动化数据加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const switches = healthInfo?.automation?.switches ?? {};
  const automationEnabled = healthInfo?.automation?.enabled;
  const filteredLogs = useMemo(() => logs.filter((log) => statusFilter === 'all' || log.status === statusFilter), [logs, statusFilter]);
  const failedLogs = logs.filter((log) => ['failed', 'error'].includes(log.status));
  const pendingProposals = proposals.filter((proposal) => proposal.status === 'pending');

  const decide = async (proposal: EvolutionProposal, decision: 'approve' | 'reject') => {
    setBusy(proposal.id);
    try {
      const updated = await api.decideProposal(proposal.id, decision);
      setProposals(updated);
      toast.success(decision === 'approve' ? `提案「${proposal.title}」已批准` : `提案「${proposal.title}」已拒绝`);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '提案处理失败');
    } finally {
      setBusy('');
    }
  };

  const logColumns: ColumnDef<AutomationLog, unknown>[] = [
    { accessorKey: 'task', header: '任务', cell: ({ row }) => <span className="font-medium">{row.original.task}</span> },
    { accessorKey: 'status', header: '状态', size: 100, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'started_at', header: '开始时间', size: 170, cell: ({ row }) => fmtTime(row.original.started_at) },
    { accessorKey: 'finished_at', header: '结束时间', size: 170, cell: ({ row }) => fmtTime(row.original.finished_at) },
    { accessorKey: 'detail', header: '详情', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{row.original.detail.slice(0, 220)}</span> },
  ];

  const proposalColumns: ColumnDef<EvolutionProposal, unknown>[] = [
    {
      accessorKey: 'title',
      header: '进化提案',
      size: 320,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.rationale.slice(0, 160)}</span>
        </span>
      ),
    },
    { accessorKey: 'eval_result', header: '自动评估', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{row.original.eval_result || '—'}</span> },
    { accessorKey: 'status', header: '状态', size: 100, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    {
      id: 'actions',
      header: '操作',
      size: 190,
      enableSorting: false,
      cell: ({ row }) => row.original.status === 'pending' ? (
        <div className="flex gap-2">
          <Button size="sm" disabled={busy === row.original.id} onClick={() => void decide(row.original, 'approve')}><Check /> 批准</Button>
          <Button size="sm" variant="destructive" disabled={busy === row.original.id} onClick={() => void decide(row.original, 'reject')}><X /> 拒绝</Button>
        </div>
      ) : <span className="text-sm text-muted-foreground">已处理</span>,
    },
  ];

  return (
    <PageShell
      title="自动化"
      description="定时热点扫描、评估、数据源巡检与失败挖掘的开关、日志与进化提案；自动合并必须经人工批准。"
      breadcrumb={['CommercePilot', '系统治理', '自动化']}
      workflow="查看开关与失败日志（0 步）→ 审批进化提案（1 步）→ 回到评估中心确认门禁"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新自动化</Button>}
    >
      {loading ? <LoadingState label="正在加载自动化状态…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="自动化总开关" value={automationEnabled == null ? '未上报' : automationEnabled ? '已启用' : '未启用'} hint="由后端环境变量控制" tone={automationEnabled ? 'success' : 'warning'} />
            <MetricCard title="自动化日志" value={logs.length} suffix="条" hint={`失败 ${failedLogs.length} 条`} tone={failedLogs.length ? 'danger' : 'success'} />
            <MetricCard title="待审批提案" value={pendingProposals.length} hint="进化提案需人工批准" tone={pendingProposals.length ? 'warning' : 'success'} />
            <MetricCard title="成功日志" value={logs.filter((log) => ['success', 'succeeded', 'ok'].includes(log.status)).length} hint="最近日志窗口内" tone="success" />
          </div>

          <SectionCard title="自动化开关" description="开关由后端环境变量控制；页面只读展示，避免误改生产配置" className="mt-4">
            <div className="grid gap-3 md:grid-cols-2">
              {AUTOMATION_SWITCHES.map((item) => {
                const on = switches[item.key];
                return (
                  <div key={item.key} className="flex items-start justify-between gap-4 rounded-lg border p-4">
                    <div>
                      <p className="font-medium">{item.label}</p>
                      <p className="mt-1 text-sm leading-6 text-muted-foreground">{item.desc}</p>
                      <p className="mt-2 text-xs text-muted-foreground">环境变量：{item.env}</p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-2">
                      <Switch checked={!!on} disabled aria-label={item.label} />
                      <Badge variant={on == null ? 'muted' : on ? 'success' : 'warning'}>{on == null ? '后端未上报' : on ? '已开启' : '已关闭'}</Badge>
                    </div>
                  </div>
                );
              })}
            </div>
          </SectionCard>

          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="运行日志" description="按状态筛选失败任务并查看详情" className="xl:col-span-2">
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <Select value={statusFilter} onValueChange={setStatusFilter}>
                  <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部状态</SelectItem>
                    <SelectItem value="success">成功</SelectItem>
                    <SelectItem value="failed">失败</SelectItem>
                    <SelectItem value="running">运行中</SelectItem>
                    <SelectItem value="pending">待执行</SelectItem>
                  </SelectContent>
                </Select>
                <span className="text-sm text-muted-foreground">筛选后 {filteredLogs.length} 条</span>
              </div>
              {filteredLogs.length ? (
                <DataTable
                  columns={logColumns}
                  data={filteredLogs}
                  getRowId={(row, index) => `${row.task}-${row.started_at}-${index}`}
                  searchPlaceholder="搜索任务/详情…"
                  pageSize={10}
                  totalLabel="条日志"
                  renderExpanded={(log) => <pre className="markdown-report rounded-md bg-card p-3 text-xs">{log.detail}</pre>}
                />
              ) : <EmptyState text="当前筛选下没有自动化日志" />}
            </SectionCard>

            <SectionCard title="进化提案" description="失败挖掘生成的改进建议，批准后才进入后续合并流程">
              {proposals.length ? (
                <DataTable columns={proposalColumns} data={proposals} getRowId={(row) => row.id} searchPlaceholder="搜索提案…" pageSize={8} totalLabel="个提案" />
              ) : <EmptyState text="暂无进化提案" />}
            </SectionCard>
          </div>
        </>
      )}
    </PageShell>
  );
}
