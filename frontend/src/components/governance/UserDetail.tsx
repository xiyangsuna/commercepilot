import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { api } from '../../api';
import type { BackendUser } from '../../types';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, fmtTime } from '../shared';
import { friendlyError, govApi, type GovUserDetail } from '../../api';

const EMPTY_USERS: BackendUser[] = [];

const LOGIN_LABELS: Record<string, string> = {
  login_success: '登录成功', login_failed: '登录失败',
  login_rate_limited: '登录限流', logout: '登出',
};

/** 用户详情：登录历史、用量、会话（治理控制台）。 */
export default function UserDetail() {
  const [selected, setSelected] = useState<number | null>(null);

  // 批 6：拉取改 react-query（用户列表 + 详情，详情 key 带用户 id）。
  const queryClient = useQueryClient();
  const usersQuery = useQuery({ queryKey: ['governance', 'users'], queryFn: () => api.users() });
  const users: BackendUser[] = usersQuery.data?.items ?? EMPTY_USERS;
  const loading = usersQuery.isPending;

  // 原口径：列表到达且未选人时默认选中第一个用户。
  useEffect(() => {
    if (usersQuery.data?.items.length && selected == null) setSelected(usersQuery.data.items[0].id);
  }, [usersQuery.data, selected]);

  const detailQuery = useQuery({
    queryKey: ['governance', 'user-detail', selected],
    queryFn: () => govApi.userDetail(selected as number),
    enabled: selected != null,
  });
  const detail: GovUserDetail | null = detailQuery.data ?? null;
  const error = usersQuery.error
    ? friendlyError(usersQuery.error, '用户列表加载失败')
    : detailQuery.error ? friendlyError(detailQuery.error, '用户详情加载失败') : '';

  const loadUsers = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ['governance', 'users'] });
    await queryClient.invalidateQueries({ queryKey: ['governance', 'user-detail'] });
  }, [queryClient]);

  const userColumns = [
    { accessorKey: 'username', header: '账号', cell: ({ row }: { row: { original: BackendUser } }) => <span className="font-medium">{row.original.username}</span> },
    { accessorKey: 'role', header: '角色', size: 110, cell: ({ row }: { row: { original: BackendUser } }) => <Badge variant={row.original.role === 'owner' ? 'danger' : row.original.role === 'admin' ? 'warning' : 'info'}>{row.original.role}</Badge> },
    { accessorKey: 'is_active', header: '状态', size: 90, cell: ({ row }: { row: { original: BackendUser } }) => row.original.is_active ? <Badge variant="success">启用</Badge> : <Badge variant="danger">停用</Badge> },
    { id: 'action', header: '操作', size: 100, cell: ({ row }: { row: { original: BackendUser } }) => <Button size="sm" variant={selected === row.original.id ? 'default' : 'outline'} onClick={() => setSelected(row.original.id)}>查看详情</Button> },
  ];

  const loginColumns = [
    { accessorKey: 'created_at', header: '时间', size: 170, cell: ({ row }: { row: { original: { created_at: string } } }) => fmtTime(row.original.created_at) },
    { accessorKey: 'action', header: '事件', size: 120, cell: ({ row }: { row: { original: { action: string } } }) => LOGIN_LABELS[row.original.action] ?? row.original.action },
    { accessorKey: 'ip', header: 'IP', size: 130 },
    { accessorKey: 'reason', header: '原因', cell: ({ row }: { row: { original: { reason: string } } }) => row.original.reason || '—' },
  ];

  const sessionColumns = [
    { accessorKey: 'session_id', header: '会话', size: 140, cell: ({ row }: { row: { original: { session_id: string } } }) => <span className="text-xs">{row.original.session_id}</span> },
    { accessorKey: 'ip', header: 'IP', size: 130 },
    { accessorKey: 'created_at', header: '登录时间', size: 170, cell: ({ row }: { row: { original: { created_at: string } } }) => fmtTime(row.original.created_at) },
    { accessorKey: 'last_seen_at', header: '最近活跃', size: 170, cell: ({ row }: { row: { original: { last_seen_at: string } } }) => fmtTime(row.original.last_seen_at) },
    { accessorKey: 'flagged', header: '标记', size: 90, cell: ({ row }: { row: { original: { flagged: boolean } } }) => row.original.flagged ? <Badge variant="danger">异常</Badge> : <Badge variant="muted">正常</Badge> },
  ];

  return (
    <PageShell kicker="USER DETAIL" subtitle="单个用户的登录历史、模型用量与活跃会话；账号增删改在「用户管理」，部门归属在「组织管理」。"
      title="用户详情"
      description="单个用户的登录历史、模型用量与活跃会话；账号增删改在「用户管理」，部门归属在「组织管理」。"
      breadcrumb={['CommercePilot', '管理后台', '用户与体验', '用户详情']}
      workflow="选择用户（1 步）→ 查看登录/用量/会话"
      extra={<Button variant="outline" disabled={loading} onClick={() => void loadUsers()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载用户…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void loadUsers()} /> : (
        <div className="grid gap-6 xl:grid-cols-3">
          <SectionCard title="用户列表" description="点击查看详情">
            {users.length ? <DataTable columns={userColumns as never} data={users} getRowId={(row) => String(row.id)} pageSize={10} totalLabel="个用户" /> : <EmptyState title="暂无用户" description="先在「用户管理」创建账号。" />}
          </SectionCard>
          <div className="space-y-4 xl:col-span-2">
            {!detail ? <LoadingState label="正在加载详情…" /> : (
              <>
                <SectionCard title={`用户 ${detail.user.username}`} description="账号与组织归属">
                  <DescriptionList columns={2} items={[
                    { label: '角色', value: detail.user.role },
                    { label: '状态', value: detail.user.is_active ? '启用' : '停用' },
                    { label: '部门', value: detail.membership?.dept_name ?? '未分配' },
                    { label: '自定义角色', value: detail.membership?.custom_role || '无' },
                    { label: '数据可见范围', value: detail.membership?.data_scope_label ?? '本部门可见' },
                    { label: '创建时间', value: fmtTime(detail.user.created_at) },
                    { label: '治理权限点', value: detail.permission_points.length ? `${detail.permission_points.length} 个` : '无（运营账号）' },
                  ]} />
                </SectionCard>
                <div className="grid gap-6 sm:grid-cols-3">
                  <MetricCard title="本月调用" value={detail.usage_month.calls} hint={`Token ${detail.usage_month.tokens}`} />
                  <MetricCard title="本月成本" value={`¥${detail.usage_month.cost_cny.toFixed(2)}`} hint="llm_usage 台账归集" />
                  <MetricCard title="今日调用" value={detail.usage_today.calls} hint={`Token ${detail.usage_today.tokens}`} />
                </div>
                <SectionCard title="登录历史" description="来自审计日志 login 事件">
                  {detail.login_history.items.length ? <DataTable columns={loginColumns as never} data={detail.login_history.items} getRowId={(row, i) => `${row.created_at}-${i}`} pageSize={8} totalLabel="条登录记录" /> : <EmptyState compact title="暂无登录记录" description="该用户登录后，记录会显示在这里。" />}
                </SectionCard>
                <SectionCard title="活跃会话" description="踢出与异常标记在「用户终端」">
                  {detail.sessions.length ? <DataTable columns={sessionColumns as never} data={detail.sessions} getRowId={(row) => row.session_id} pageSize={8} totalLabel="个会话" /> : <EmptyState compact title="暂无活跃会话" description="该用户当前未登录或会话已过期。" />}
                </SectionCard>
              </>
            )}
          </div>
        </div>
      )}
    </PageShell>
  );
}
