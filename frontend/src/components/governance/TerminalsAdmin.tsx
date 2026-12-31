import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, PageShell, SectionCard, fmtTime, toast } from '../shared';
import { friendlyError, govApi, withConfirm, type TerminalItem } from '../../api';

const EMPTY_ITEMS: TerminalItem[] = [];

/** 用户终端管理：会话列表、远程踢出、异常标记。 */
export default function TerminalsAdmin() {
  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const terminalsQuery = useQuery({ queryKey: ['governance', 'terminals'], queryFn: () => govApi.terminals() });
  const items: TerminalItem[] = terminalsQuery.data?.items ?? EMPTY_ITEMS;
  const note = terminalsQuery.data?.note ?? '';
  const loading = terminalsQuery.isPending;
  const error = terminalsQuery.error ? friendlyError(terminalsQuery.error, '终端列表加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'terminals'] }),
    [queryClient],
  );

  const kick = async (t: TerminalItem) => {
    try {
      const done = await withConfirm(`远程踢出 ${t.username} 的会话`, (confirm) => govApi.kick(t.session_id, confirm));
      if (done) {
        toast.success(`已踢出 ${t.username} 的会话，该设备需重新登录`);
        await load();
      }
    } catch (err) {
      toast.error(friendlyError(err, '踢出失败'));
    }
  };

  const flag = async (t: TerminalItem) => {
    try {
      await govApi.flag(t.session_id, !t.flagged, t.flagged ? '' : '管理员标记异常');
      toast.success(t.flagged ? '已取消异常标记' : '已标记为异常终端');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '标记失败'));
    }
  };

  const columns = [
    { accessorKey: 'username', header: '用户', cell: ({ row }: { row: { original: TerminalItem } }) => <span><span className="block font-medium">{row.original.username}</span><span className="text-xs text-muted-foreground">{row.original.role} · {row.original.device}</span></span> },
    { accessorKey: 'ip', header: 'IP', size: 150, cell: ({ row }: { row: { original: TerminalItem } }) => <span>{row.original.ip}<span className="block text-xs text-muted-foreground">{row.original.ip_source}</span></span> },
    { accessorKey: 'created_at', header: '登录时间', size: 170, cell: ({ row }: { row: { original: TerminalItem } }) => fmtTime(row.original.created_at) },
    { accessorKey: 'last_seen_at', header: '最近活跃', size: 170, cell: ({ row }: { row: { original: TerminalItem } }) => fmtTime(row.original.last_seen_at) },
    { accessorKey: 'expires_at', header: '过期时间', size: 170, cell: ({ row }: { row: { original: TerminalItem } }) => fmtTime(row.original.expires_at) },
    { accessorKey: 'flagged', header: '状态', size: 100, cell: ({ row }: { row: { original: TerminalItem } }) => row.original.flagged ? <Badge variant="danger">异常</Badge> : <Badge variant="success">正常</Badge> },
    {
      id: 'actions', header: '操作', size: 200,
      cell: ({ row }: { row: { original: TerminalItem } }) => (
        <span className="flex gap-2">
          <Button size="sm" variant="outline" onClick={() => void flag(row.original)}>{row.original.flagged ? '取消标记' : '标记异常'}</Button>
          <Button size="sm" variant="outline" onClick={() => void kick(row.original)}>踢出</Button>
        </span>
      ),
    },
  ];

  return (
    <PageShell kicker="TERMINALS" subtitle="全部活跃登录会话：设备、IP、时间；支持远程踢出与异常标记。"
      title="用户终端管理"
      description="全部活跃登录会话：设备、IP、时间；支持远程踢出与异常标记。"
      breadcrumb={['CommercePilot', '管理后台', '组织与安全', '用户终端']}
      workflow="定位异常会话（1 步）→ 标记或踢出（二次确认）"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      <SectionCard title="活跃终端" description={note}>
        {loading ? <LoadingState label="正在加载终端…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
          <DataTable columns={columns as never} data={items} getRowId={(row) => row.session_id} pageSize={12} totalLabel="个活跃会话" rowClassName={(row) => row.flagged ? 'bg-destructive/5' : undefined} />
        ) : <EmptyState title="暂无活跃会话" description="用户登录后，终端会出现在这里。" />}
      </SectionCard>
    </PageShell>
  );
}
