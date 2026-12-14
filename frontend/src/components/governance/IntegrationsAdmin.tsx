import { useCallback, useEffect, useState } from 'react';
import { PlugZap, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard } from '../shared';
import { friendlyError, govApi } from './govApi';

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

/** 集成管理：平台聚合入口（适配器由 M/O 线提供，协调者对齐）。 */
export default function IntegrationsAdmin({ onNavigate }: { onNavigate: (route: string) => void }) {
  const [items, setItems] = useState<{ id: string; name: string; platform: string; kind: string; status: string; config_entry: string; sync_record: string }[]>([]);
  const [note, setNote] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await govApi.integrations();
      setItems(result.items);
      setNote(result.note);
    } catch (err) {
      setError(friendlyError(err, '集成状态加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const connected = items.filter((i) => ['connected', 'available'].includes(i.status)).length;

  const columns = [
    { accessorKey: 'name', header: '平台', cell: ({ row }: { row: { original: { name: string; platform: string; kind: string } } }) => <span><span className="block font-medium">{row.original.name}</span><span className="text-xs text-muted-foreground">{row.original.kind} · {row.original.platform}</span></span> },
    { accessorKey: 'status', header: '状态', size: 130, cell: ({ row }: { row: { original: { status: string } } }) => { const s = STATUS_LABELS[row.original.status] ?? { label: row.original.status || '未知', variant: 'muted' as const }; return <Badge variant={s.variant}>{s.label}</Badge>; } },
    { accessorKey: 'sync_record', header: '同步记录', size: 160 },
    { accessorKey: 'config_entry', header: '配置入口', size: 240 },
    {
      id: 'actions', header: '操作', size: 130,
      cell: () => <Button size="sm" variant="outline" onClick={() => onNavigate('sources')}>去配置</Button>,
    },
  ];

  return (
    <PageShell
      title="集成管理"
      description="平台统一入口：数据源、通知连接器与电商/协作平台适配器的状态、配置与同步记录。"
      breadcrumb={['CommercePilot', '管理后台', '开放与集成', '集成管理']}
      workflow="查看平台状态（0 步）→ 进入数据源与连接器配置"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载集成状态…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="mb-4 grid gap-4 sm:grid-cols-3">
            <MetricCard title="平台总数" value={items.length} hint="数据源 + 连接器 + 适配器" icon={<PlugZap className="h-4 w-4" />} />
            <MetricCard title="已连接/可用" value={connected} hint={`待接入 ${items.length - connected}`} tone={connected ? 'success' : 'warning'} />
            <MetricCard title="配置入口" value="数据源与连接器" hint="密钥与连接器在此统一配置" onClick={() => onNavigate('sources')} actionLabel="去配置" />
          </div>
          <SectionCard title="平台列表" description={note}>
            {items.length ? <DataTable columns={columns as never} data={items} getRowId={(row) => row.id} pageSize={12} totalLabel="个平台" /> : <EmptyState title="暂无平台" description="数据源与连接器注册后会统一出现在这里。" />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
