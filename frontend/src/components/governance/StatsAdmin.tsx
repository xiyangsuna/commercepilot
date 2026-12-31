import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard } from '../shared';
import { downloadCsv, friendlyError, govApi } from '../../api';

type StatsResp = Awaited<ReturnType<typeof govApi.stats>>;

/** 数据统计：活跃用户、功能使用、Agent 运行与成本趋势（Recharts）。 */
export default function StatsAdmin() {
  const [days, setDays] = useState('14');
  // 批 6：拉取改 react-query（key 带窗口天数参数）。
  const queryClient = useQueryClient();
  const statsQuery = useQuery({ queryKey: ['governance', 'stats', Number(days)], queryFn: () => govApi.stats(Number(days)) });
  const data: StatsResp | null = statsQuery.data ?? null;
  const loading = statsQuery.isPending;
  const error = statsQuery.error ? friendlyError(statsQuery.error, '统计数据加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'stats'] }),
    [queryClient],
  );

  const featureColumns = [
    { accessorKey: 'action', header: '功能动作' },
    { accessorKey: 'count', header: '次数', size: 110 },
  ];

  return (
    <PageShell kicker="STATISTICS" subtitle="后台运营统计：活跃用户、功能使用、Agent 运行与成本趋势。"
      title="数据统计"
      description="后台运营统计：活跃用户、功能使用、Agent 运行与成本趋势。"
      breadcrumb={['CommercePilot', '管理后台', '数据与运营', '数据统计']}
      workflow="选择窗口（1 步）→ 查看趋势 → 导出报表"
      extra={(
        <>
          <Select value={days} onValueChange={setDays}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="7">近 7 天</SelectItem><SelectItem value="14">近 14 天</SelectItem><SelectItem value="30">近 30 天</SelectItem></SelectContent>
          </Select>
          <Button variant="outline" onClick={() => downloadCsv(`/api/governance/stats/report.csv?days=${days}`)}><Download /> 导出统计</Button>
        </>
      )}
    >
      {loading ? <LoadingState label="正在加载统计…" variant="chart" /> : error || !data ? <ErrorState text={error || '加载失败'} onRetry={() => void load()} /> : (
        <>
          <div className="mb-4 grid gap-6 sm:grid-cols-3">
            <MetricCard title="活跃用户" value={data.active_users ?? 0} hint={`窗口内登录去重 · 全部用户 ${data.total_users ?? '—'}`} />
            <MetricCard title="Agent 运行总数" value={data.total_runs ?? 0} hint="团队运行记录" />
            <MetricCard title="窗口成本" value={`¥${data.series.reduce((s, x) => s + (x.cost_cny ?? 0), 0).toFixed(2)}`} hint={`窗口调用 ${data.series.reduce((s, x) => s + (x.calls ?? 0), 0)} 次`} />
          </div>
          <SectionCard title="成本与运行趋势" description={data.basis ?? '按窗口内运行与成本记录聚合'}>
            <div className="h-80">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={data.series}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                  <YAxis yAxisId="left" tick={{ fontSize: 11 }} />
                  <YAxis yAxisId="right" orientation="right" tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Legend />
                  <Bar yAxisId="left" dataKey="calls" name="模型调用" fill="#A397ED" />
                  <Bar yAxisId="left" dataKey="runs" name="团队运行" fill="#a7f3d0" />
                  <Line yAxisId="right" type="monotone" dataKey="cost_cny" name="成本 ¥" stroke="#6C5AF1" strokeWidth={2} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </SectionCard>
          <SectionCard title="功能使用排行" description="按审计动作计数（窗口内）" className="mt-4">
            {data.feature_usage.length ? <DataTable columns={featureColumns as never} data={data.feature_usage} getRowId={(row) => row.action} pageSize={10} totalLabel="类功能动作" /> : <EmptyState compact title="暂无功能使用记录" description="系统使用后，动作计数会显示在这里。" />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
