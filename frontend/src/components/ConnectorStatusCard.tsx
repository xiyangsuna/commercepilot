import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { RefreshCw } from 'lucide-react';
import type { ConnectorItem, ConnectorStatus, DomesticMcpItem } from '../types';
import { api, friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, SectionCard, StatusBadge } from './shared';

const CONNECTOR_LABELS: Record<string, string> = {
  dingtalk: '钉钉',
  feishu: '飞书',
  wecom: '企业微信',
  webhook: '通用 Webhook',
};

const STATUS_KEY = ['connectors', 'status'] as const;

export default function ConnectorStatusCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const queryClient = useQueryClient();
  const statusQuery = useQuery({
    queryKey: STATUS_KEY,
    queryFn: () => api.connectorsStatus(),
  });
  const status: ConnectorStatus | null = statusQuery.data ?? null;
  const loading = statusQuery.isPending;
  const error = statusQuery.isError ? friendlyError(statusQuery.error, '连接器状态加载失败') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['connectors'] });

  // 父级 refreshKey 变化时失效重拉（替代原 effect 依赖 refreshKey 的 load）。
  useEffect(() => {
    if (refreshKey > 0) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  const connectorColumns: ColumnDef<ConnectorItem, unknown>[] = [
    { accessorKey: 'platform', header: '连接器', cell: ({ row }) => <span className="font-medium">{CONNECTOR_LABELS[row.original.id] ?? row.original.platform}</span> },
    { accessorKey: 'status', header: '状态', size: 110, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'configured', header: '已配置', size: 90, cell: ({ row }) => row.original.configured ? <Badge variant="success">是</Badge> : <Badge variant="muted">否</Badge> },
    { accessorKey: 'missing_env', header: '缺失配置', cell: ({ row }) => row.original.missing_env.length ? row.original.missing_env.join('、') : '—' },
    { accessorKey: 'supports_approval_card', header: '审批卡', size: 90, cell: ({ row }) => row.original.supports_approval_card ? '支持' : '不支持' },
    { accessorKey: 'supports_callback', header: '回调', size: 90, cell: ({ row }) => row.original.supports_callback ? '支持' : '不支持' },
    { accessorKey: 'last_ok', header: '最近结果', size: 100, cell: ({ row }) => row.original.last_ok == null ? '—' : row.original.last_ok ? <Badge variant="success">成功</Badge> : <Badge variant="danger">失败</Badge> },
  ];

  const mcpColumns: ColumnDef<DomesticMcpItem, unknown>[] = [
    { accessorKey: 'name', header: 'MCP 服务', cell: ({ row }) => <span className="font-medium">{row.original.name}</span> },
    { accessorKey: 'status', header: '状态', size: 110, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'env', header: '环境变量', size: 160, cell: ({ row }) => row.original.env ?? '—' },
    { accessorKey: 'tools', header: '工具', cell: ({ row }) => row.original.tools.length ? row.original.tools.join('、') : '—' },
    { accessorKey: 'apply', header: '开通方式', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{row.original.apply || '—'}</span> },
    { accessorKey: 'verified', header: '验证', size: 120, cell: ({ row }) => row.original.verified || '—' },
  ];

  return (
    <SectionCard
      title="连接器状态"
      description="钉钉、飞书、企业微信、通用 Webhook 与国内 MCP 服务"
      extra={<Button variant="outline" size="sm" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载连接器状态…" variant="list" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : !status ? <EmptyState title="暂无连接器状态" description="当前没有可展示的连接器状态，刷新后重试。" action={{ label: '刷新', onClick: () => void load() }} /> : (
        <div className="space-y-6">
          <div className="grid gap-5 sm:grid-cols-3">
            <MetricCard title="已配置连接器" value={`${status.configured_count}/${status.total}`} hint="未配置项会明示缺失配置" tone={status.configured_count ? 'success' : 'warning'} />
            <MetricCard title="连接器待审批" value={status.pending_approvals} hint="审批卡回调待处理数量" tone={status.pending_approvals ? 'warning' : 'success'} />
            <MetricCard title="URL 审批" value={status.url_approval_enabled ? '已启用' : '未启用'} hint="签名 URL 审批通道" />
          </div>
          <DataTable columns={connectorColumns} data={status.connectors} getRowId={(row) => row.id} enableSearch={false} pageSize={10} totalLabel="个连接器" />
          <div>
            <p className="mb-2 text-sm font-medium">国内 MCP 服务</p>
            {status.domestic_mcp.length ? <DataTable columns={mcpColumns} data={status.domestic_mcp} getRowId={(row) => row.id} searchPlaceholder="搜索 MCP 服务…" pageSize={8} totalLabel="个服务" /> : <EmptyState compact title="暂无国内 MCP 服务" description="当前没有可展示的国内 MCP 服务，配置后会显示在这里。" />}
          </div>
          <p className="text-xs leading-5 text-muted-foreground">真实群机器人 webhook 与第三方密钥需由你在对应平台创建并填入系统配置；页面只展示配置状态，不保存或回显密钥。</p>
        </div>
      )}
    </SectionCard>
  );
}
