import { useCallback, useEffect, useState } from 'react';
import { Download, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, PageShell, SectionCard, fmtTime } from '../shared';
import { downloadCsv, friendlyError, govApi, type AuditItem } from './govApi';

const ACTION_LABELS: Record<string, string> = {
  login_success: '登录成功', login_failed: '登录失败', login_rate_limited: '登录限流',
  logout: '登出', 'access.denied': '越权访问被拒',
};

/** 日志审计（增强）：检索、导出、敏感操作高亮。 */
export default function AuditAdmin() {
  const [items, setItems] = useState<AuditItem[]>([]);
  const [sensitiveCount, setSensitiveCount] = useState(0);
  const [action, setAction] = useState('');
  const [actor, setActor] = useState('');
  const [since, setSince] = useState('');
  const [until, setUntil] = useState('');
  const [sensitiveOnly, setSensitiveOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const params = useCallback((): Record<string, string> => {
    const p: Record<string, string> = { limit: '200' };
    if (action.trim()) p.action = action.trim();
    if (actor.trim()) p.actor = actor.trim();
    if (since) p.since = `${since}T00:00:00+00:00`;
    if (until) p.until = `${until}T23:59:59+00:00`;
    if (sensitiveOnly) p.sensitive_only = 'true';
    return p;
  }, [action, actor, since, until, sensitiveOnly]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await govApi.auditSearch(params());
      setItems(result.items);
      setSensitiveCount(result.sensitive_count ?? result.items.filter((a) => a.sensitive).length);
    } catch (err) {
      setError(friendlyError(err, '审计日志加载失败'));
    } finally {
      setLoading(false);
    }
  }, [params]);

  useEffect(() => { void load(); }, [load]);

  const exportCsv = () => {
    const p = params();
    delete p.limit;
    downloadCsv(`/api/governance/audit/export.csv?${new URLSearchParams(p).toString()}`);
  };

  const columns = [
    { accessorKey: 'created_at', header: '时间', size: 170, cell: ({ row }: { row: { original: AuditItem } }) => fmtTime(row.original.created_at) },
    { accessorKey: 'actor', header: '操作者', size: 150, cell: ({ row }: { row: { original: AuditItem } }) => <span><span className="block font-medium">{row.original.actor}</span><span className="text-xs text-muted-foreground">{row.original.role}</span></span> },
    {
      accessorKey: 'action', header: '动作', size: 210,
      cell: ({ row }: { row: { original: AuditItem } }) => (
        <span>
          <span className="block font-medium">{ACTION_LABELS[row.original.action] ?? row.original.action}</span>
          <span className="text-xs text-muted-foreground">{row.original.action}</span>
          {row.original.sensitive && <Badge variant="danger" className="ml-2">敏感操作</Badge>}
        </span>
      ),
    },
    { id: 'target', header: '对象', cell: ({ row }: { row: { original: AuditItem } }) => `${row.original.target_type}${row.original.target_id ? ` · ${row.original.target_id}` : ''}` },
    { accessorKey: 'ip', header: 'IP', size: 130, meta: { className: 'hidden md:table-cell' } },
    { accessorKey: 'request_id', header: '请求 ID', size: 150, meta: { className: 'hidden lg:table-cell' }, cell: ({ row }: { row: { original: AuditItem } }) => <span className="text-xs">{row.original.request_id || '—'}</span> },
  ];

  return (
    <PageShell
      title="日志审计"
      description="审计检索与导出；敏感操作（用户变更、备份恢复、治理策略等）高亮标记。"
      breadcrumb={['CommercePilot', '管理后台', '数据与运营', '日志审计']}
      workflow="筛选检索（1 步）→ 定位敏感事件 → 导出留档"
      extra={(
        <>
          <Button variant="outline" onClick={exportCsv}><Download /> 导出 CSV</Button>
          <Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>
        </>
      )}
    >
      <SectionCard title={`审计事件（敏感 ${sensitiveCount} 条）`} description="支持按动作/操作者/时间检索，敏感行高亮">
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <FormField label="动作" className="w-[190px]"><Input value={action} placeholder="如 login_failed / governance" onChange={(e) => setAction(e.target.value)} /></FormField>
          <FormField label="操作者" className="w-[160px]"><Input value={actor} placeholder="用户名" onChange={(e) => setActor(e.target.value)} /></FormField>
          <FormField label="起始日期" className="w-[160px]"><Input type="date" value={since} onChange={(e) => setSince(e.target.value)} /></FormField>
          <FormField label="结束日期" className="w-[160px]"><Input type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></FormField>
          <div className="flex items-center gap-2 pb-2">
            <Switch checked={sensitiveOnly} onCheckedChange={setSensitiveOnly} />
            <span className="text-sm">仅敏感操作</span>
          </div>
          <Button variant="outline" onClick={() => void load()}>查询</Button>
        </div>
        {loading ? <LoadingState label="正在加载审计日志…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
          <DataTable columns={columns as never} data={items} getRowId={(row) => String(row.id)} pageSize={12} totalLabel="条审计事件" rowClassName={(row) => row.sensitive ? 'bg-destructive/5' : undefined} />
        ) : <EmptyState title="没有符合条件的审计事件" description="试试放宽筛选条件。" />}
      </SectionCard>
    </PageShell>
  );
}
