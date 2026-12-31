import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, toast } from '../shared';
import { friendlyError, govApi, withConfirm, type AssetItem } from '../../api';

const KIND_FILTERS = ['全部', 'Prompt 模板', 'Skill', '知识库条目', '评测集', '微调模型'];
const EMPTY_ITEMS: AssetItem[] = [];
const EMPTY_KINDS: Record<string, number> = {};

/** AI 资产管理：Prompt/Skill/知识库/评测集/微调版本统一清单与上下线。 */
export default function AssetsAdmin() {
  const [filter, setFilter] = useState('全部');
  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const assetsQuery = useQuery({ queryKey: ['governance', 'assets'], queryFn: () => govApi.assets() });
  const items: AssetItem[] = assetsQuery.data?.items ?? EMPTY_ITEMS;
  const kinds: Record<string, number> = assetsQuery.data?.kinds ?? EMPTY_KINDS;
  const onlineCount = assetsQuery.data?.online_count ?? 0;
  const basis = assetsQuery.data?.basis ?? '';
  const loading = assetsQuery.isPending;
  const error = assetsQuery.error ? friendlyError(assetsQuery.error, 'AI 资产加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'assets'] }),
    [queryClient],
  );

  const toggle = async (a: AssetItem) => {
    try {
      if (a.status === 'online') {
        const done = await withConfirm(`下线资产「${a.name}」`, (confirm) => govApi.assetStatus(a.key, 'offline', confirm));
        if (done) toast.success('资产已下线');
      } else {
        await govApi.assetStatus(a.key, 'online', false);
        toast.success('资产已上线');
      }
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '上下线失败'));
    }
  };

  const shown = filter === '全部' ? items : items.filter((i) => i.kind_label === filter);

  const columns = [
    { accessorKey: 'kind_label', header: '类型', size: 120, cell: ({ row }: { row: { original: AssetItem } }) => <Badge variant="info">{row.original.kind_label}</Badge> },
    { accessorKey: 'name', header: '资产', cell: ({ row }: { row: { original: AssetItem } }) => <span><span className="block font-medium">{row.original.name}</span><span className="text-xs text-muted-foreground">{row.original.key}</span></span> },
    { accessorKey: 'version', header: '版本', size: 90 },
    { accessorKey: 'refs', header: '引用关系', cell: ({ row }: { row: { original: AssetItem } }) => <span className="flex flex-wrap gap-1">{row.original.refs.map((r) => <Badge key={r} variant="muted">{r}</Badge>)}</span> },
    { accessorKey: 'status', header: '状态', size: 90, cell: ({ row }: { row: { original: AssetItem } }) => row.original.status === 'online' ? <Badge variant="success">已上线</Badge> : <Badge variant="danger">已下线</Badge> },
    { id: 'actions', header: '操作', size: 100, cell: ({ row }: { row: { original: AssetItem } }) => <Button size="sm" variant="outline" onClick={() => void toggle(row.original)}>{row.original.status === 'online' ? '下线' : '上线'}</Button> },
  ];

  return (
    <PageShell kicker="AI ASSETS" subtitle="Prompt 模板、Skill、知识库、评测集与微调模型版本统一清单：版本、状态、引用关系与上下线。"
      title="AI 资产管理"
      description="Prompt 模板、Skill、知识库、评测集与微调模型版本统一清单：版本、状态、引用关系与上下线。"
      breadcrumb={['CommercePilot', '管理后台', 'AI 管理', 'AI 资产']}
      workflow="按类型筛选（1 步）→ 上下线（下线需二次确认）"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载 AI 资产…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="mb-4 grid gap-6 sm:grid-cols-3">
            <MetricCard title="资产总数" value={items.length} hint={Object.entries(kinds).map(([k, v]) => `${k} ${v}`).join(' · ')} />
            <MetricCard title="已上线" value={onlineCount} hint={`已下线 ${items.length - onlineCount}`} tone="success" />
            <MetricCard title="资产来源" value="5 类" hint="Prompt/Skill/知识库/评测集/微调" />
          </div>
          <SectionCard title="资产清单" description={basis}>
            <div className="mb-3 flex flex-wrap gap-2">
              {KIND_FILTERS.map((k) => <Button key={k} size="sm" variant={filter === k ? 'default' : 'outline'} onClick={() => setFilter(k)}>{k}</Button>)}
            </div>
            {shown.length ? <DataTable columns={columns as never} data={shown} getRowId={(row) => row.key} pageSize={12} totalLabel="项资产" /> : <EmptyState title="该类型暂无资产" description="资产产生后会统一登记在这里。" />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
