import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { PlugZap, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, fmtTime } from '../shared';
import { friendlyError, govApi } from '../../api';
import { agentAdminApi, type ConnectorRefItem } from '../../api';

const STATUS_LABELS: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'muted' }> = {
  connected: { label: '已连接', variant: 'success' },
  available: { label: '可用', variant: 'success' },
  needs_key: { label: '待配置密钥', variant: 'warning' },
  needs_config: { label: '待配置', variant: 'warning' },
  needs_license: { label: '需执照认证', variant: 'warning' },
  needs_login: { label: '需登录授权', variant: 'warning' },
  not_configured: { label: '未配置', variant: 'muted' },
  failed: { label: '不可用', variant: 'danger' },
};

const EMPTY_ITEMS: { id: string; name: string; platform: string; kind: string; status: string; config_entry: string; sync_record: string }[] = [];
const EMPTY_REFS: ConnectorRefItem[] = [];

/** 集成管理：平台聚合入口（适配器由 M/O 线提供，协调者对齐）。 */
export default function IntegrationsAdmin({ onNavigate }: { onNavigate: (route: string) => void }) {
  // 批 6：拉取改 react-query（主列表 + 连接器运行引用两条 query）。
  const queryClient = useQueryClient();
  const integrationsQuery = useQuery({ queryKey: ['governance', 'integrations'], queryFn: () => govApi.integrations() });
  const items = integrationsQuery.data?.items ?? EMPTY_ITEMS;
  const note = integrationsQuery.data?.note ?? '';
  const loading = integrationsQuery.isPending;
  const error = integrationsQuery.error ? friendlyError(integrationsQuery.error, '集成状态加载失败') : '';
  // Agent 治理同步：连接器运行引用（tool_executions + 事件标记聚合）
  // 原口径：引用拉取失败不阻塞主列表，refs 给空、note 给友好兜底文案——queryFn 内承接。
  const refsQuery = useQuery({
    queryKey: ['admin', 'connector-run-refs'],
    queryFn: async () => {
      try { return await agentAdminApi.connectorRunRefs(); } catch { return null; }
    },
  });
  const refs: ConnectorRefItem[] = refsQuery.data?.items ?? EMPTY_REFS;
  const refsNote = refsQuery.data?.note ?? (refsQuery.isPending ? '' : '连接器运行引用暂不可用');

  const load = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ['governance', 'integrations'] });
    await queryClient.invalidateQueries({ queryKey: ['admin', 'connector-run-refs'] });
  }, [queryClient]);

  const refFor = (item: { id: string; platform: string }) =>
    refs.find((r) => r.connector_id === item.id
      || r.connector_id === item.platform
      || r.aliases.includes(item.id) || r.aliases.includes(item.platform));

  const connected = items.filter((i) => ['connected', 'available'].includes(i.status)).length;

  const columns = [
    { accessorKey: 'name', header: '平台', cell: ({ row }: { row: { original: { name: string; platform: string; kind: string } } }) => <span><span className="block font-medium">{row.original.name}</span><span className="text-xs text-muted-foreground">{row.original.kind} · {row.original.platform}</span></span> },
    { accessorKey: 'status', header: '状态', size: 130, cell: ({ row }: { row: { original: { status: string } } }) => { const s = STATUS_LABELS[row.original.status] ?? { label: row.original.status || '未知', variant: 'muted' as const }; return <Badge variant={s.variant}>{s.label}</Badge>; } },
    { accessorKey: 'sync_record', header: '同步记录', size: 160 },
    { id: 'run_refs', header: '运行引用', size: 170, cell: ({ row }: { row: { original: { id: string; platform: string } } }) => {
      const ref = refFor(row.original);
      if (!ref || (ref.tool_execution_count === 0 && ref.event_ref_count === 0)) return '暂无引用';
      return `${ref.tool_execution_count} 次执行 · ${ref.run_count} 个运行`;
    } },
    { id: 'last_ref', header: '最近引用', size: 170, cell: ({ row }: { row: { original: { id: string; platform: string } } }) => {
      const ref = refFor(row.original);
      return ref?.last_ref_at ? fmtTime(ref.last_ref_at) : '—';
    } },
    { accessorKey: 'config_entry', header: '配置入口', size: 240 },
    {
      id: 'actions', header: '操作', size: 130,
      cell: () => <Button size="sm" variant="outline" onClick={() => onNavigate('sources')}>去配置</Button>,
    },
  ];

  return (
    <PageShell kicker="INTEGRATIONS" subtitle="平台统一入口：数据源、通知连接器与电商/协作平台适配器的状态、配置与同步记录。"
      title="集成管理"
      description="平台统一入口：数据源、通知连接器与电商/协作平台适配器的状态、配置与同步记录。"
      breadcrumb={['CommercePilot', '管理后台', '开放与集成', '集成管理']}
      workflow="查看平台状态（0 步）→ 进入数据源与连接器配置"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载集成状态…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="mb-4 grid gap-6 sm:grid-cols-3">
            <MetricCard title="平台总数" value={items.length} hint="数据源 + 连接器 + 适配器" icon={<PlugZap className="h-4 w-4" />} />
            <MetricCard title="已连接/可用" value={connected} hint={`待接入 ${items.length - connected}`} tone={connected ? 'success' : 'warning'} />
            <MetricCard title="配置入口" value="数据源与连接器" hint="密钥与连接器在此统一配置" onClick={() => onNavigate('sources')} actionLabel="去配置" />
          </div>
          <SectionCard title="平台列表" description={note}>
            {items.length ? <DataTable columns={columns as never} data={items} getRowId={(row) => row.id} pageSize={12} totalLabel="个平台" /> : <EmptyState title="暂无平台" description="数据源与连接器注册后会统一出现在这里。" />}
          </SectionCard>
          <SectionCard title="连接器运行引用" description={refsNote}>
            {refs.some((r) => r.tool_execution_count > 0 || r.event_ref_count > 0) ? (
              <DataTable
                data={refs.filter((r) => r.tool_execution_count > 0 || r.event_ref_count > 0)}
                getRowId={(row) => row.connector_id}
                pageSize={12}
                totalLabel="个被引用连接器"
                columns={[
                  { accessorKey: 'name', header: '连接器', cell: ({ row }: { row: { original: ConnectorRefItem } }) => (
                    <span><span className="block font-medium">{row.original.name}</span>
                    <span className="text-xs text-muted-foreground">{row.original.connector_id} · {row.original.tools.length} 个工具</span></span>) },
                  { accessorKey: 'tool_execution_count', header: '工具执行次数', size: 130 },
                  { accessorKey: 'run_count', header: '引用运行数', size: 120 },
                  { accessorKey: 'event_ref_count', header: '事件标记引用', size: 130 },
                  { id: 'last', header: '最近引用时间', size: 170, cell: ({ row }: { row: { original: ConnectorRefItem } }) => fmtTime(row.original.last_ref_at ?? '') },
                ] as never}
              />
            ) : <EmptyState title="暂无连接器运行引用" description="Agent 运行经连接器工具执行后，这里会出现真实引用计数与最近时间。" />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
