import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Save } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, toast } from '../shared';
import { downloadCsv, friendlyError, govApi, withConfirm, type QuotaItem, type UsageAgg } from '../../api';

type UsageResp = Awaited<ReturnType<typeof govApi.usage>>;

const EMPTY_QUOTAS: QuotaItem[] = [];

function aggColumns(key: string, label: string) {
  return [
    { accessorKey: key, header: label },
    { accessorKey: 'calls', header: '调用', size: 90 },
    { accessorKey: 'tokens', header: 'Token', size: 110 },
    { accessorKey: 'cost_cny', header: '成本 ¥', size: 110, cell: ({ row }: { row: { original: UsageAgg } }) => row.original.cost_cny.toFixed(2) },
  ];
}

/** 订阅与用量：计量归集、配额与超限策略、报表导出。 */
export default function UsageAdmin() {
  const [period, setPeriod] = useState('month');
  const [scopeType, setScopeType] = useState('user');
  const [scopeId, setScopeId] = useState('');
  const [monthlyCalls, setMonthlyCalls] = useState('');
  const [monthlyTokens, setMonthlyTokens] = useState('');
  const [monthlyCost, setMonthlyCost] = useState('');
  const [overAction, setOverAction] = useState('warn');

  // 批 6：拉取改 react-query（key 带周期参数；用量与配额合并一条 queryFn，与原 load 的 Promise.all 同口径）。
  const queryClient = useQueryClient();
  const usageQuery = useQuery({
    queryKey: ['governance', 'usage', period],
    queryFn: async () => {
      const [u, q] = await Promise.all([govApi.usage(period), govApi.quotas()]);
      return { usage: u, quotasResp: q };
    },
  });
  const usage: UsageResp | null = usageQuery.data?.usage ?? null;
  const quotas: QuotaItem[] = usageQuery.data?.quotasResp.items ?? EMPTY_QUOTAS;
  const quotaNote = usageQuery.data?.quotasResp.note ?? '';
  const loading = usageQuery.isPending;
  const error = usageQuery.error ? friendlyError(usageQuery.error, '用量数据加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'usage'] }),
    [queryClient],
  );

  const saveQuota = async () => {
    try {
      const done = await withConfirm('修改用量配额', (confirm) => govApi.putQuota({
        scope_type: scopeType, scope_id: scopeId.trim(),
        monthly_calls: monthlyCalls ? Number(monthlyCalls) : null,
        monthly_tokens: monthlyTokens ? Number(monthlyTokens) : null,
        monthly_cost_cny: monthlyCost ? Number(monthlyCost) : null,
        over_action: overAction, confirm,
      }));
      if (done) {
        toast.success('配额已保存');
        await load();
      }
    } catch (err) {
      toast.error(friendlyError(err, '配额保存失败'));
    }
  };

  const deleteQuota = async (q: QuotaItem) => {
    if (!window.confirm(`删除配额 ${q.scope_type}:${q.scope_id}？`)) return;
    try {
      await govApi.deleteQuota(q.scope_type, q.scope_id);
      toast.success('配额已删除');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '删除失败'));
    }
  };

  const quotaColumns = [
    { id: 'scope', header: '配额对象', cell: ({ row }: { row: { original: QuotaItem } }) => <span><span className="block font-medium">{row.original.scope_type === 'org' ? '全店' : row.original.scope_type === 'dept' ? `部门 ${row.original.scope_id}` : row.original.scope_id}</span><span className="text-xs text-muted-foreground">超限策略：{row.original.over_action_label}</span></span> },
    { id: 'limit', header: '上限', size: 200, cell: ({ row }: { row: { original: QuotaItem } }) => <span className="text-xs">调用 {row.original.monthly_calls ?? '不限'} · Token {row.original.monthly_tokens ?? '不限'} · ¥{row.original.monthly_cost_cny ?? '不限'}</span> },
    { id: 'used', header: '本月已用', size: 180, cell: ({ row }: { row: { original: QuotaItem } }) => <span className="text-xs">调用 {row.original.used.calls} · Token {row.original.used.tokens} · ¥{row.original.used.cost_cny.toFixed(2)}</span> },
    {
      id: 'status', header: '状态', size: 160,
      cell: ({ row }: { row: { original: QuotaItem } }) => row.original.exceeded
        ? <Badge variant="danger">已超限{row.original.bridge_disabled ? ' · 桥接停用' : row.original.throttled ? ' · 限流中' : ''}</Badge>
        : row.original.near_limit ? <Badge variant="warning">接近上限</Badge> : <Badge variant="success">正常</Badge>,
    },
    { id: 'actions', header: '操作', size: 90, cell: ({ row }: { row: { original: QuotaItem } }) => <Button size="sm" variant="outline" onClick={() => void deleteQuota(row.original)}>删除</Button> },
  ];

  return (
    <PageShell kicker="USAGE & BILLING" subtitle="模型调用计量（次数/Token/成本）按用户与组织归集，配额与超限策略，报表导出。"
      title="订阅与用量"
      description="模型调用计量（次数/Token/成本）按用户与组织归集，配额与超限策略，报表导出。"
      breadcrumb={['CommercePilot', '管理后台', '数据与运营', '订阅与用量']}
      workflow="查看用量（0 步）→ 设置配额（二次确认）→ 导出报表"
      extra={(
        <>
          <Select value={period} onValueChange={setPeriod}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="month">本月</SelectItem><SelectItem value="today">今日</SelectItem></SelectContent>
          </Select>
          <Button variant="outline" onClick={() => downloadCsv(`/api/governance/usage/report.csv?period=${period}`)}><Download /> 导出用量报表</Button>
        </>
      )}
    >
      {loading ? <LoadingState label="正在加载用量…" variant="kpi" /> : error || !usage ? <ErrorState text={error || '加载失败'} onRetry={() => void load()} /> : (
        <>
          <div className="mb-4 grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title={`${period === 'month' ? '本月' : '今日'}调用`} value={usage.total.calls} hint={`Token ${usage.total.tokens}`} />
            <MetricCard title="成本" value={`¥${usage.total.cost_cny.toFixed(2)}`} hint={`USD ${usage.total.cost_usd.toFixed(2)}`} />
            <MetricCard title="归集覆盖率" value={`${(usage.attributed_ratio * 100).toFixed(1)}%`} hint="无归属调用归「系统/未归集」" />
            <MetricCard title="超限配额" value={quotas.filter((q) => q.exceeded).length} hint={`共 ${quotas.length} 项配额`} tone={quotas.some((q) => q.exceeded) ? 'danger' : 'success'} />
          </div>
          <div className="grid gap-6 xl:grid-cols-2">
            <SectionCard title="按用户归集" description={usage.basis}>
              {usage.by_user.length ? <DataTable columns={aggColumns('username', '用户') as never} data={usage.by_user} getRowId={(row) => row.username} pageSize={8} totalLabel="个用户" /> : <EmptyState compact title="暂无用量" description="模型调用发生后，用量会归集到这里；规则引擎模式成本为 0。" />}
            </SectionCard>
            <SectionCard title="按部门归集（组织）" description="用户经组织归属映射到部门">
              {usage.by_dept.length ? <DataTable columns={aggColumns('dept', '部门') as never} data={usage.by_dept} getRowId={(row) => row.dept} pageSize={8} totalLabel="个部门" /> : <EmptyState compact title="暂无用量" description="同上。" />}
            </SectionCard>
            <SectionCard title="按 Agent 归集">
              {usage.by_agent.length ? <DataTable columns={aggColumns('agent', 'Agent') as never} data={usage.by_agent} getRowId={(row) => row.agent} pageSize={8} totalLabel="个 Agent" /> : <EmptyState compact title="暂无用量" description="同上。" />}
            </SectionCard>
            <SectionCard title="按模型归集">
              {usage.by_model.length ? <DataTable columns={aggColumns('model', '模型') as never} data={usage.by_model} getRowId={(row) => row.model} pageSize={8} totalLabel="个模型" /> : <EmptyState compact title="暂无用量" description="同上。" />}
            </SectionCard>
          </div>
          <div className="mt-4 grid gap-6 xl:grid-cols-3">
            <SectionCard title="配额设置" description={quotaNote} className="xl:col-span-2">
              {quotas.length ? <DataTable columns={quotaColumns as never} data={quotas} getRowId={(row) => `${row.scope_type}:${row.scope_id}`} pageSize={8} totalLabel="项配额" /> : <EmptyState compact title="暂无配额" description="在右侧设置全店/部门/用户配额，超限后按策略提醒、限流或停用桥接。" />}
            </SectionCard>
            <SectionCard title="新增/修改配额" description="留空表示该维度不限">
              <div className="space-y-3">
                <FormField label="范围">
                  <Select value={scopeType} onValueChange={setScopeType}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent><SelectItem value="org">全店</SelectItem><SelectItem value="dept">部门（填部门 ID）</SelectItem><SelectItem value="user">用户（填用户名）</SelectItem></SelectContent>
                  </Select>
                </FormField>
                {scopeType !== 'org' && <FormField label="对象"><Input value={scopeId} placeholder={scopeType === 'user' ? '用户名' : '部门 ID'} onChange={(e) => setScopeId(e.target.value)} /></FormField>}
                <FormField label="月调用上限"><Input type="number" min={0} value={monthlyCalls} onChange={(e) => setMonthlyCalls(e.target.value)} /></FormField>
                <FormField label="月 Token 上限"><Input type="number" min={0} value={monthlyTokens} onChange={(e) => setMonthlyTokens(e.target.value)} /></FormField>
                <FormField label="月成本上限（元）"><Input type="number" min={0} step="0.01" value={monthlyCost} onChange={(e) => setMonthlyCost(e.target.value)} /></FormField>
                <FormField label="超限策略">
                  <Select value={overAction} onValueChange={setOverAction}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent><SelectItem value="warn">提醒</SelectItem><SelectItem value="throttle">限流</SelectItem><SelectItem value="disable_bridge">停用桥接</SelectItem></SelectContent>
                  </Select>
                </FormField>
                <Button onClick={() => void saveQuota()}><Save /> 保存配额（二次确认）</Button>
              </div>
            </SectionCard>
          </div>
        </>
      )}
    </PageShell>
  );
}
