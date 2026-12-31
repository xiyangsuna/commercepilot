import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, toast } from '../shared';
import { friendlyError, govApi, withConfirm, type EmployeeItem } from '../../api';

const EMPTY_ITEMS: EmployeeItem[] = [];

/** 数字员工：Agent 团队以员工档案形态管理（与运营端团队中心同源）。 */
export default function EmployeesAdmin() {
  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const employeesQuery = useQuery({ queryKey: ['governance', 'employees'], queryFn: () => govApi.employees() });
  const items: EmployeeItem[] = employeesQuery.data?.items ?? EMPTY_ITEMS;
  const perf = employeesQuery.data?.team_performance ?? null;
  const basis = employeesQuery.data?.basis ?? '';
  const loading = employeesQuery.isPending;
  const error = employeesQuery.error ? friendlyError(employeesQuery.error, '数字员工加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'employees'] }),
    [queryClient],
  );

  const toggle = async (e: EmployeeItem) => {
    try {
      if (e.enabled) {
        const done = await withConfirm(`停用数字员工 ${e.id}`, (confirm) => govApi.toggleEmployee(e.id, false, confirm));
        if (done) toast.success(`数字员工 ${e.id} 已停用`);
      } else {
        await govApi.toggleEmployee(e.id, true, false);
        toast.success(`数字员工 ${e.id} 已启用`);
      }
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '启停失败'));
    }
  };

  const columns = [
    {
      id: 'profile', header: '员工档案',
      cell: ({ row }: { row: { original: EmployeeItem } }) => (
        <span>
          <span className="block font-medium">{row.original.id} · {row.original.role}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.responsibilities}</span>
          <span className="mt-1 flex flex-wrap gap-1">{row.original.capabilities.map((c) => <Badge key={c} variant="muted">{c}</Badge>)}</span>
        </span>
      ),
    },
    { accessorKey: 'model', header: '模型', size: 170, cell: ({ row }: { row: { original: EmployeeItem } }) => <span>{row.original.model}<span className="block text-xs text-muted-foreground">{row.original.model_mode}</span></span> },
    { accessorKey: 'tool_count', header: '工具权限', size: 110, cell: ({ row }: { row: { original: EmployeeItem } }) => `${row.original.tool_count} 个工具` },
    { accessorKey: 'skills', header: '技能', size: 150, cell: ({ row }: { row: { original: EmployeeItem } }) => row.original.skills.length ? row.original.skills.join('、') : '—' },
    { accessorKey: 'work_status', header: '工作状态', size: 100, cell: ({ row }: { row: { original: EmployeeItem } }) => row.original.enabled ? <Badge variant="success">在岗</Badge> : <Badge variant="danger">已停用</Badge> },
    {
      id: 'perf', header: '绩效', size: 190,
      cell: ({ row }: { row: { original: EmployeeItem } }) => (
        <span className="text-xs leading-5">
          轨迹事件 {row.original.performance.trace_events} · 调用 {row.original.performance.llm_calls}<br />
          Token {row.original.performance.tokens} · 成本 ¥{row.original.performance.cost_cny.toFixed(2)}
        </span>
      ),
    },
    { id: 'actions', header: '操作', size: 100, cell: ({ row }: { row: { original: EmployeeItem } }) => <Button size="sm" variant="outline" onClick={() => void toggle(row.original)}>{row.original.enabled ? '停用' : '启用'}</Button> },
  ];

  return (
    <PageShell kicker="DIGITAL EMPLOYEES" subtitle="Agent 团队以数字员工形态管理：职责、技能、模型、工具权限、工作状态与绩效；与运营端团队中心同源数据。"
      title="数字员工"
      description="Agent 团队以数字员工形态管理：职责、技能、模型、工具权限、工作状态与绩效；与运营端团队中心同源数据。"
      breadcrumb={['CommercePilot', '管理后台', 'AI 管理', '数字员工']}
      workflow="查看档案与绩效（0 步）→ 启停员工（停用需二次确认）"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载数字员工…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="mb-4 grid gap-6 sm:grid-cols-3">
            <MetricCard title="员工总数" value={items.length} hint={`在岗 ${items.filter((i) => i.enabled).length} 名`} />
            <MetricCard title="团队完成任务" value={perf?.completed_runs ?? 0} hint={`总运行 ${perf?.total_runs ?? 0} 次`} />
            <MetricCard title="团队通过率" value={perf?.pass_rate == null ? '—' : `${(perf.pass_rate * 100).toFixed(1)}%`} hint="已完成 / 总运行" />
          </div>
          <SectionCard title="员工档案" description={basis}>
            {items.length ? <DataTable columns={columns as never} data={items} getRowId={(row) => row.id} pageSize={12} totalLabel="名数字员工" /> : <EmptyState title="暂无数字员工" description="Agent 名册为空时这里会明示。" />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
