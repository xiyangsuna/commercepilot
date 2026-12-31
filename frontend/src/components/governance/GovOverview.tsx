import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Coins, PhoneCall, ShieldAlert, Users } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, SectionCard, toast } from '../shared';
import { friendlyError, govApi, type GovOverview as GovOverviewData } from '../../api';

/** 管理概览治理指标卡（补关键指标：用户数/今日调用/用量/待治理事项）。 */
export function GovMetricsStrip({ onNavigate }: { onNavigate: (route: string) => void }) {
  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const overviewQuery = useQuery({ queryKey: ['governance', 'overview'], queryFn: () => govApi.overview() });
  const data: GovOverviewData | null = overviewQuery.data ?? null;
  const loading = overviewQuery.isPending;
  const error = overviewQuery.error ? friendlyError(overviewQuery.error, '治理指标加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'overview'] }),
    [queryClient],
  );

  if (loading) return <LoadingState label="正在加载治理指标…" variant="kpi" />;
  if (error || !data) return <ErrorState text={error || '治理指标加载失败'} onRetry={() => void load()} />;

  const m = data.metrics;
  const columns = [
    { accessorKey: 'level', header: '优先级', size: 88, cell: ({ row }: { row: { original: { level: string } } }) => <Badge variant={row.original.level === '高' ? 'danger' : 'warning'}>{row.original.level}</Badge> },
    { accessorKey: 'title', header: '待治理事项', cell: ({ row }: { row: { original: { title: string } } }) => <span className="font-medium">{row.original.title}</span> },
    { id: 'action', header: '操作', size: 120, cell: ({ row }: { row: { original: { route: string } } }) => <Button size="sm" onClick={() => onNavigate(row.original.route)}>去处理</Button> },
  ];

  return (
    <div className="mb-8 space-y-8">
      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="用户数" value={`${m.active_user_count}/${m.user_count}`} hint="启用 / 全部账号" icon={<Users className="h-4 w-4" />} onClick={() => onNavigate('users')} actionLabel="看用户" />
        <MetricCard title="今日模型调用" value={m.today_calls} hint={`今日 Token ${m.today_tokens}`} icon={<PhoneCall className="h-4 w-4" />} onClick={() => onNavigate('gov-usage')} actionLabel="看用量" />
        <MetricCard title="今日用量成本" value={`¥${m.today_cost_cny.toFixed(2)}`} hint={`本月 ¥${m.month_cost_cny.toFixed(2)} · 调用 ${m.month_calls}`} icon={<Coins className="h-4 w-4" />} onClick={() => onNavigate('gov-usage')} actionLabel="看配额" />
        <MetricCard title="待治理事项" value={m.pending_governance} hint={`异常告警 ${m.anomaly_alerts} · 活跃会话 ${m.active_sessions}`} tone={m.pending_governance ? 'warning' : 'success'} icon={<ShieldAlert className="h-4 w-4" />} />
      </div>
      <SectionCard title="治理待办（控制台）" description={data.basis}>
        {data.pending_items.length ? (
          <DataTable columns={columns as never} data={data.pending_items} getRowId={(row) => `${row.kind}-${row.title}`} enableSearch={false} pageSize={6} totalLabel="项待治理事项" />
        ) : (
          <EmptyState compact title="暂无待治理事项" description="配额、异常登录、终端标记、数据源与提案均无待处理项；出现风险时这里会列出。" />
        )}
        {m.anomaly_alerts > 0 && (
          <p className="mt-3 flex items-center gap-2 text-sm text-destructive"><AlertTriangle className="h-4 w-4" /> 当前有 {m.anomaly_alerts} 条异常登录告警，请到「安全管控」查看。</p>
        )}
      </SectionCard>
    </div>
  );
}

export function toastGovError(err: unknown, fallback: string) {
  toast.error(friendlyError(err, fallback));
}
