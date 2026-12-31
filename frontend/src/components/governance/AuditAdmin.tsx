import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, PageShell, SectionCard, fmtTime } from '../shared';
import { downloadCsv, friendlyError, govApi, type AuditItem } from '../../api';
import {
  agentAdminApi, opsRunUrl, RUN_STATUS_LABELS,
  type AuditByRunItem, type AuditByRunResp,
} from '../../api';

const EMPTY_ITEMS: AuditItem[] = [];

const ACTION_LABELS: Record<string, string> = {
  login_success: '登录成功', login_failed: '登录失败', login_rate_limited: '登录限流',
  logout: '登出', 'access.denied': '越权访问被拒',
};

/** 日志审计（增强）：检索、导出、敏感操作高亮。 */
export default function AuditAdmin() {
  const [action, setAction] = useState('');
  const [actor, setActor] = useState('');
  const [since, setSince] = useState('');
  const [until, setUntil] = useState('');
  const [sensitiveOnly, setSensitiveOnly] = useState(false);
  // Agent 治理同步：按 run_id 追溯（治理动作 + 运行事件合并时间线）
  const [runId, setRunId] = useState('');
  const [submittedRunId, setSubmittedRunId] = useState('');

  const params = useCallback((): Record<string, string> => {
    const p: Record<string, string> = { limit: '200' };
    if (action.trim()) p.action = action.trim();
    if (actor.trim()) p.actor = actor.trim();
    if (since) p.since = `${since}T00:00:00+00:00`;
    if (until) p.until = `${until}T23:59:59+00:00`;
    if (sensitiveOnly) p.sensitive_only = 'true';
    return p;
  }, [action, actor, since, until, sensitiveOnly]);

  // 批 6：拉取改 react-query（审计检索 key 带筛选参数；按运行追溯为提交后启用的 query）。
  const queryClient = useQueryClient();
  const searchParams = params();
  const auditQuery = useQuery({
    queryKey: ['governance', 'audit', searchParams],
    queryFn: () => govApi.auditSearch(searchParams),
  });
  const items: AuditItem[] = auditQuery.data?.items ?? EMPTY_ITEMS;
  const sensitiveCount = auditQuery.data
    ? (auditQuery.data.sensitive_count ?? auditQuery.data.items.filter((a) => a.sensitive).length)
    : 0;
  const loading = auditQuery.isPending;
  const error = auditQuery.error ? friendlyError(auditQuery.error, '审计日志加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'audit'] }),
    [queryClient],
  );

  const byRunQuery = useQuery({
    queryKey: ['admin', 'audit-by-run', submittedRunId],
    queryFn: () => agentAdminApi.auditByRun(submittedRunId),
    enabled: Boolean(submittedRunId),
  });
  const byRun: AuditByRunResp | null = byRunQuery.data ?? null;
  const byRunLoading = Boolean(submittedRunId) && byRunQuery.isPending;
  const byRunError = byRunQuery.error ? friendlyError(byRunQuery.error, '按运行追溯失败') : '';

  const searchByRun = async () => {
    const id = runId.trim();
    if (!id) return;
    if (id === submittedRunId) { await byRunQuery.refetch(); return; }
    setSubmittedRunId(id);
  };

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
    <PageShell kicker="AUDIT LOG" subtitle="审计检索与导出；敏感操作（用户变更、备份恢复、治理策略等）高亮标记。"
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

      <SectionCard title="按运行追溯（run_id）"
        description="输入 run_id 精确查询：治理动作审计与运行事件合并为一条时间线（时间、操作者、动作、事件类型）">
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <FormField label="run_id" className="w-[320px]">
            <Input value={runId} placeholder="如 run_0123456789abcdef"
              onChange={(e) => setRunId(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') void searchByRun(); }} />
          </FormField>
          <Button variant="outline" disabled={byRunLoading || !runId.trim()}
            onClick={() => void searchByRun()}>
            {byRunLoading ? '查询中…' : '查询'}
          </Button>
          {byRun?.run && (
            <span className="pb-2 text-sm text-muted-foreground">
              运行状态：{RUN_STATUS_LABELS[byRun.run.run_status] ?? byRun.run.run_status}
              {' · '}治理审计 {byRun.counts.audit} 条 · 运行事件 {byRun.counts.events} 条
              {' · '}<a className="text-primary underline" href={opsRunUrl(byRun.run_id)}
                target="_blank" rel="noreferrer">在运营端打开运行现场（只读）</a>
            </span>
          )}
        </div>
        {byRunLoading ? <LoadingState label="正在合并审计与事件时间线…" variant="table" />
          : byRunError ? <ErrorState text={byRunError} onRetry={() => void searchByRun()} />
          : byRun ? (byRun.items.length ? (
            <DataTable
              data={byRun.items}
              getRowId={(row, i) => `${row.source}-${row.event_id ?? i}-${i}`}
              pageSize={15}
              totalLabel="条时间线记录"
              columns={[
                { id: 'time', header: '时间', size: 170, cell: ({ row }: { row: { original: AuditByRunItem } }) => fmtTime(row.original.time ?? '') },
                { id: 'source', header: '来源', size: 110, cell: ({ row }: { row: { original: AuditByRunItem } }) => (
                  row.original.source === 'audit'
                    ? <Badge variant="warning">治理审计</Badge>
                    : <Badge variant="success">运行事件</Badge>) },
                { id: 'actor', header: '操作者', size: 160, cell: ({ row }: { row: { original: AuditByRunItem } }) => (
                  <span><span className="block font-medium">{row.original.actor || 'system'}</span>
                  <span className="text-xs text-muted-foreground">{row.original.role}</span></span>) },
                { id: 'action', header: '动作 / 事件类型', size: 220, cell: ({ row }: { row: { original: AuditByRunItem } }) => (
                  <span><span className="block font-medium">
                    {ACTION_LABELS[row.original.action] ?? row.original.action}</span>
                    <span className="text-xs text-muted-foreground">
                      {row.original.action}
                      {row.original.seq !== undefined && ` · seq ${row.original.seq}`}
                      {row.original.step_id && ` · ${row.original.step_id}`}
                    </span>
                    {row.original.sensitive && <Badge variant="danger" className="ml-2">敏感操作</Badge>}
                  </span>) },
                { id: 'detail', header: '详情', cell: ({ row }: { row: { original: AuditByRunItem } }) => (
                  <span className="text-xs text-muted-foreground">
                    {row.original.source === 'audit'
                      ? `${row.original.target_type ?? ''}${row.original.target_id ? ` · ${row.original.target_id}` : ''}`
                      : JSON.stringify(row.original.detail).slice(0, 120)}
                  </span>) },
              ] as never}
              renderExpanded={(row) => (
                <pre className="max-h-48 overflow-auto whitespace-pre-wrap wrap-break-word rounded-md bg-muted p-3 text-xs leading-5">
                  {JSON.stringify(row.detail, null, 2)}
                </pre>
              )}
            />
          ) : <EmptyState title="该运行暂无审计与事件记录" description={byRun.note} />)
          : <EmptyState title="输入 run_id 开始追溯" description="可从模型/技能/Agent 配置页的运行引用列表复制 run_id。" />}
      </SectionCard>
    </PageShell>
  );
}
