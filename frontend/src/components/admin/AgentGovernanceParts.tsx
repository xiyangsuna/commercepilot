// v19 运行治理（管理端同步更新线）：Thread/Turn 线程审计、会话授权
// 治理、两级模型、Crawl4AI 数据源、浏览器工具、MCP 对外暴露。
// 管理端只做治理：只读审计 + 配置变更（只影响新运行，在途运行固定
// 快照，保存前影响预检）；所有写操作后端落审计。接口未就绪/无数据
// 时诚实空状态，不造假。
import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, Save, ShieldCheck, TriangleAlert } from 'lucide-react';
import { friendlyError } from '../../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import {
  DataTable, DescriptionList, EmptyState, ErrorState, FormField,
  LoadingState, MetricCard, SectionCard, fmtTime, percent, toast,
} from '../shared';
import {
  agentAdminApi, confirmConfigImpact, opsRunUrl, RUN_STATUS_LABELS,
  type BrowserGovernance, type Crawl4aiGovernance,
  type FreefallGovernance, type FreefallTestResp, type GrantUsageResp,
  type GrantsGovernanceResp, type McpExposureGovernance,
  type ThreadGovernanceDetail, type ThreadGovernanceListResp,
  type TwoTierGovernance, type TwoTierTestResp,
} from '../../api';

export type GovernanceTab = 'threads' | 'grants' | 'two-tier' | 'crawl4ai'
  | 'browser' | 'freefall' | 'mcp' | 'resilience' | 'tool-health';

// 批 4 巨型文件拆分：AgentGovernance 的七个治理 Tab 子视图迁入本文件，
// AgentGovernance.tsx 只留壳组件（Tabs 编排）与 GovernanceTab 类型，行为不变。

// 批 6：自研 useLoader 已退场（全仓同名 loader 定义归零）；
// 本文件各 Tab 的拉取一律直用 useQuery（key 规范 ['admin', <资源>, ...参数]），
// 视图层沿用 { data, loading, error, reload } 形态承接原三态呈现，文案不变。

function SnapshotNote({ version, updatedBy, updatedAt }: {
  version?: number; updatedBy?: string | null; updatedAt?: string | null;
}) {
  return (
    <Alert>
      <ShieldCheck className="h-4 w-4" />
      <AlertTitle>配置变更只影响新运行</AlertTitle>
      <AlertDescription>
        在途运行固定其启动时的配置快照，不会被静默改变；新配置自保存后
        创建的运行起生效。
        {version != null && (
          <> 当前生效版本 v{version}
            {updatedBy ? ` · 由 ${updatedBy} 于 ${fmtTime(updatedAt ?? '')} 保存` : ' · 尚未经管理端保存（env/默认口径）'}。</>
        )}
      </AlertDescription>
    </Alert>
  );
}

function statusBadge(status: string) {
  const variant = status === 'completed' || status === 'active' || status === 'applied'
    ? 'success' : status === 'failed' || status === 'revoked' ? 'destructive'
      : status === 'cancelled' || status === 'expired' ? 'warning' : 'info';
  return <Badge variant={variant}>{RUN_STATUS_LABELS[status] ?? status}</Badge>;
}

// ------------------------------------------------------------ 线程审计
export function ThreadsTab() {
  const [page, setPage] = useState(1);
  const [q, setQ] = useState('');
  const [detail, setDetail] = useState<ThreadGovernanceDetail | null>(null);
  const queryClient = useQueryClient();
  const listQuery = useQuery({
    queryKey: ['admin', 'gov-threads', page, q],
    queryFn: () => agentAdminApi.govThreads({ page, pageSize: 20, q }),
  });
  const list = {
    data: (listQuery.data ?? null) as ThreadGovernanceListResp | null,
    loading: listQuery.isPending,
    error: listQuery.error ? friendlyError(listQuery.error, '线程审计加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-threads'] }),
  };

  // 线程详情：点击后启用的 query（key 带 thread_id）；失败走 toast 友好文案（原口径）。
  const [detailId, setDetailId] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'gov-thread-detail', detailId],
    queryFn: () => agentAdminApi.govThreadDetail(detailId),
    enabled: Boolean(detailId),
  });
  const detailLoading = Boolean(detailId) && detailQuery.isFetching;
  useEffect(() => { if (detailQuery.data) setDetail(detailQuery.data); }, [detailQuery.data]);
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '线程详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = async (threadId: string) => {
    if (threadId === detailId) { await detailQuery.refetch(); return; }
    setDetailId(threadId);
  };

  if (list.loading && !list.data) return <LoadingState label="正在加载线程审计…" variant="table" />;
  if (list.error) return <ErrorState text={list.error} onRetry={() => void list.reload()} />;
  const data = list.data;
  if (!data) return null;
  const dist = data.terminal_distribution;
  const terminalTotal = (dist.completed ?? 0) + (dist.cancelled ?? 0) + (dist.failed ?? 0);

  return (
    <div className="space-y-8">
      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="线程总数" value={data.total}
          hint="线程=任务，轮次=运行（turn_index）" />
        <MetricCard title="已完成运行" value={dist.completed ?? 0}
          hint={terminalTotal ? `终态占比 ${percent((dist.completed ?? 0) / terminalTotal)}` : '暂无终态运行'}
          tone="success" />
        <MetricCard title="已取消运行" value={dist.cancelled ?? 0}
          hint="取消原因在线程详情逐条呈现" tone={(dist.cancelled ?? 0) ? 'warning' : 'success'} />
        <MetricCard title="失败运行" value={dist.failed ?? 0}
          hint="与已完成/已取消构成终态分布" tone={(dist.failed ?? 0) ? 'danger' : 'success'} />
      </div>
      <SectionCard title="线程级审计" description={data.note}>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Input className="max-w-xs" placeholder="按标题或线程 ID 搜索" value={q}
            onChange={(e) => { setQ(e.target.value); setPage(1); }} />
          <Button variant="outline" size="sm" onClick={() => void list.reload()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新</Button>
          <span className="text-xs text-muted-foreground">
            第 {data.page} 页 · 共 {data.total} 个线程（分页查询，索引友好）</span>
          <Button variant="outline" size="sm" disabled={page <= 1}
            onClick={() => setPage(page - 1)}>上一页</Button>
          <Button variant="outline" size="sm"
            disabled={page * data.page_size >= data.total}
            onClick={() => setPage(page + 1)}>下一页</Button>
        </div>
        {!data.available ? (
          <EmptyState title="线程服务未初始化" description={data.note} />
        ) : (
          <DataTable
            data={data.items}
            getRowId={(t) => t.thread_id}
            enableSearch={false}
            emptyText="暂无线程记录"
            columns={[
              { id: 'thread', header: '线程', size: 240, cell: ({ row }) => (
                <span><span className="block font-medium">{row.original.title || '未命名任务'}</span>
                  <span className="font-mono text-xs text-muted-foreground">{row.original.thread_id}</span></span>) },
              { id: 'status', header: '状态', size: 90, cell: ({ row }) => statusBadge(row.original.status) },
              { accessorKey: 'turn_count', header: '轮次', size: 70 },
              { id: 'terminal', header: '终态分布', size: 210, cell: ({ row }) => (
                <span className="text-xs">完成 {row.original.terminal_distribution.completed}
                  {' · '}取消 {row.original.terminal_distribution.cancelled}
                  {' · '}失败 {row.original.terminal_distribution.failed}
                  {' · '}在途 {row.original.in_flight_runs}</span>) },
              { accessorKey: 'steer_count', header: 'steer', size: 70 },
              { accessorKey: 'active_grants', header: '授权', size: 70 },
              { id: 'updated', header: '最近活动', size: 150, cell: ({ row }) => fmtTime(row.original.updated_at ?? '') },
              { id: 'action', header: '操作', size: 110, enableSorting: false, cell: ({ row }) => (
                <Button size="sm" variant="outline"
                  onClick={() => void openDetail(row.original.thread_id)}>审计详情</Button>) },
            ]}
          />
        )}
      </SectionCard>
      {detailLoading && <LoadingState label="正在加载线程详情…" variant="table" />}
      {detail && (
        <SectionCard title={`线程审计详情：${detail.thread.title || detail.thread.thread_id}`}
          description={detail.note}>
          <div className="space-y-4">
            <DescriptionList columns={4} items={[
              { label: '线程 ID', value: <span className="font-mono text-xs">{detail.thread.thread_id}</span> },
              { label: '授权人（owner）', value: detail.thread.owner_id ?? '-' },
              { label: '终态分布', value: `完成 ${detail.terminal_distribution.completed} · 取消 ${detail.terminal_distribution.cancelled} · 失败 ${detail.terminal_distribution.failed} · 在途 ${detail.in_flight_runs}` },
              { label: '最近活动', value: fmtTime(detail.thread.updated_at ?? '') },
            ]} />
            <div>
              <h3 className="mb-2 text-sm font-semibold">轮次（Turns）</h3>
              <DataTable data={detail.turns} getRowId={(t) => t.run_id}
                enableSearch={false} emptyText="该线程暂无运行轮次"
                columns={[
                  { accessorKey: 'turn_index', header: '轮次' },
                  { id: 'run', header: '运行', cell: ({ row }) => (
                    <a className="font-mono text-xs text-primary underline"
                      href={opsRunUrl(row.original.run_id)} target="_blank" rel="noreferrer">
                      {row.original.run_id}</a>) },
                  { id: 'status', header: '状态', cell: ({ row }) => statusBadge(row.original.run_status) },
                  { accessorKey: 'result_quality', header: '结论质量' },
                  { id: 'stop', header: '停止/取消原因', cell: ({ row }) => row.original.stop_reason || '-' },
                  { accessorKey: 'credits_used', header: 'credits' },
                  { id: 'created', header: '创建时间', cell: ({ row }) => fmtTime(row.original.created_at ?? '') },
                ]} />
            </div>
            <div>
              <h3 className="mb-2 text-sm font-semibold">steer 记录</h3>
              {detail.steers.length === 0 ? (
                <EmptyState compact title="暂无 steer 记录"
                  description="该线程尚未收到运行中转向消息。" />
              ) : (
                <DataTable data={detail.steers} getRowId={(s) => s.steer_id}
                  enableSearch={false} emptyText="暂无 steer 记录"
                  columns={[
                    { id: 'msg', header: '转向消息', cell: ({ row }) => (
                      <span className="text-xs">{row.original.message}</span>) },
                    { id: 'status', header: '状态', cell: ({ row }) => statusBadge(row.original.status) },
                    { id: 'latency', header: '生效延迟', cell: ({ row }) => (
                      row.original.latency_ms == null ? '尚未应用' : `${row.original.latency_ms} ms`) },
                    { id: 'received', header: '接收时间', cell: ({ row }) => fmtTime(row.original.received_at ?? '') },
                    { id: 'applied', header: '应用时间', cell: ({ row }) => fmtTime(row.original.applied_at ?? '') },
                  ]} />
              )}
            </div>
            {detail.cancels.length > 0 && (
              <div>
                <h3 className="mb-2 text-sm font-semibold">取消原因</h3>
                <DataTable data={detail.cancels} getRowId={(c) => c.run_id}
                  enableSearch={false} emptyText="无取消记录"
                  columns={[
                    { accessorKey: 'turn_index', header: '轮次' },
                    { id: 'run', header: '运行', cell: ({ row }) => (
                      <span className="font-mono text-xs">{row.original.run_id}</span>) },
                    { accessorKey: 'cancel_reason', header: '取消原因' },
                    { id: 'req', header: '用户请求取消', cell: ({ row }) => row.original.cancel_requested ? '是' : '否' },
                  ]} />
              </div>
            )}
          </div>
        </SectionCard>
      )}
    </div>
  );
}

// ------------------------------------------------------------ 会话授权
export function GrantsTab() {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState('');
  const queryClient = useQueryClient();
  const grantsQuery = useQuery({
    queryKey: ['admin', 'gov-grants', page, status],
    queryFn: () => agentAdminApi.govGrants({ page, pageSize: 20, status }),
  });
  const grants = {
    data: (grantsQuery.data ?? null) as GrantsGovernanceResp | null,
    loading: grantsQuery.isPending,
    error: grantsQuery.error ? friendlyError(grantsQuery.error, '会话授权加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-grants'] }),
  };
  const usageQuery = useQuery({
    queryKey: ['admin', 'gov-grants-usage'],
    queryFn: () => agentAdminApi.govGrantsUsage(100),
  });
  const usage = {
    data: (usageQuery.data ?? null) as GrantUsageResp | null,
    loading: usageQuery.isPending,
    error: usageQuery.error ? friendlyError(usageQuery.error, '授权使用审计加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-grants-usage'] }),
  };

  const revoke = async (threadId: string, toolName: string) => {
    if (!window.confirm(`确认撤销线程 ${threadId} 对工具 ${toolName} 的会话授权？\n撤销后同线程 commit 工具恢复逐次审批，操作将落审计。`)) return;
    try {
      await agentAdminApi.govGrantRevoke(threadId, toolName);
      toast.success('会话授权已撤销并落审计');
      await grants.reload();
      await usage.reload();
    } catch (err) {
      toast.error(friendlyError(err, '撤销授权失败'));
    }
  };

  if (grants.loading && !grants.data) return <LoadingState label="正在加载会话授权…" variant="table" />;
  if (grants.error) return <ErrorState text={grants.error} onRetry={() => void grants.reload()} />;
  const data = grants.data;
  if (!data) return null;

  return (
    <div className="space-y-4">
      <SectionCard title="会话授权（全部线程）" description={data.note}>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          {(['', 'active', 'revoked', 'expired'] as const).map((s) => (
            <Button key={s || 'all'} size="sm"
              variant={status === s ? 'default' : 'outline'}
              onClick={() => { setStatus(s); setPage(1); }}>
              {s === '' ? '全部' : s === 'active' ? '生效中' : s === 'revoked' ? '已撤销' : '已过期'}
            </Button>
          ))}
          <Button variant="outline" size="sm" onClick={() => void grants.reload()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新</Button>
          <span className="text-xs text-muted-foreground">共 {data.total} 条授权</span>
        </div>
        {!data.available ? (
          <EmptyState title="会话授权未初始化" description={data.note} />
        ) : (
          <DataTable data={data.items} getRowId={(g) => g.grant_id}
            enableSearch={false} emptyText="暂无会话授权记录"
            columns={[
              { id: 'thread', header: '线程', cell: ({ row }) => (
                <span><span className="block font-medium">{row.original.thread_title || '未命名任务'}</span>
                  <span className="font-mono text-xs text-muted-foreground">{row.original.thread_id}</span></span>) },
              { accessorKey: 'tool_name', header: '工具' },
              { accessorKey: 'owner_id', header: '授权人' },
              { id: 'status', header: '状态', cell: ({ row }) => statusBadge(row.original.status) },
              { id: 'created', header: '授权时间', cell: ({ row }) => fmtTime(row.original.created_at ?? '') },
              { accessorKey: 'use_count', header: '使用次数' },
              { id: 'last', header: '最近使用', cell: ({ row }) => fmtTime(row.original.last_used_at ?? '') },
              { id: 'action', header: '操作', enableSorting: false, cell: ({ row }) => (
                row.original.status === 'active' ? (
                  <Button size="sm" variant="outline"
                    onClick={() => void revoke(row.original.thread_id, row.original.tool_name)}>撤销</Button>
                ) : <span className="text-xs text-muted-foreground">-</span>) },
            ]} />
        )}
      </SectionCard>
      <SectionCard title="授权使用审计（session_grant 事件）"
        description={usage.data?.note ?? '授权创建/使用/撤销事件来自运行事件流。'}>
        {usage.loading && !usage.data ? <LoadingState label="正在加载授权事件…" variant="table" />
          : usage.error ? <ErrorState text={usage.error} onRetry={() => void usage.reload()} />
          : usage.data && usage.data.items.length === 0 ? (
            <EmptyState title="暂无授权事件"
              description="授权被用于自动放行 commit 工具时，这里会出现 session_grant.used 事件。" />
          ) : usage.data ? (
            <DataTable data={usage.data.items}
              getRowId={(e) => `${e.run_id}-${e.seq}-${e.event_type}`}
              enableSearch={false} emptyText="暂无授权事件"
              columns={[
                { id: 'type', header: '事件', cell: ({ row }) => (
                  <Badge variant={row.original.event_type.endsWith('used') ? 'info'
                    : row.original.event_type.endsWith('revoked') ? 'warning' : 'success'}>
                    {row.original.event_type}</Badge>) },
                { accessorKey: 'tool_name', header: '工具' },
                { id: 'thread', header: '线程', cell: ({ row }) => (
                  <span className="font-mono text-xs">{row.original.thread_id ?? '-'}</span>) },
                { id: 'run', header: '运行', cell: ({ row }) => (
                  <a className="font-mono text-xs text-primary underline"
                    href={opsRunUrl(row.original.run_id)} target="_blank" rel="noreferrer">
                    {row.original.run_id}</a>) },
                { accessorKey: 'actor', header: '操作人' },
                { id: 'time', header: '时间', cell: ({ row }) => fmtTime(row.original.occurred_at ?? '') },
              ]} />
          ) : null}
      </SectionCard>
    </div>
  );
}

// ------------------------------------------------------------ 两级模型
export function TwoTierTab() {
  const queryClient = useQueryClient();
  const govQuery = useQuery({
    queryKey: ['admin', 'gov-two-tier'],
    queryFn: () => agentAdminApi.govTwoTier(),
  });
  const gov = {
    data: (govQuery.data ?? null) as TwoTierGovernance | null,
    loading: govQuery.isPending,
    error: govQuery.error ? friendlyError(govQuery.error, '两级模型配置加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-two-tier'] }),
  };
  const [planner, setPlanner] = useState('');
  const [decider, setDecider] = useState('');
  const [saving, setSaving] = useState(false);
  const [tests, setTests] = useState<Record<string, TwoTierTestResp>>({});
  const [testing, setTesting] = useState('');

  useEffect(() => {
    if (gov.data) {
      setPlanner(gov.data.config.value.planner_model
        ?? gov.data.effective.planner_model ?? '');
      setDecider(gov.data.config.value.decider_model ?? '');
    }
  }, [gov.data]);

  if (gov.loading && !gov.data) return <LoadingState label="正在加载两级模型配置…" variant="table" />;
  if (gov.error) return <ErrorState text={gov.error} onRetry={() => void gov.reload()} />;
  const data = gov.data;
  if (!data) return null;

  const save = async () => {
    const ok = await confirmConfigImpact({
      kind: 'two_tier_model', target: 'planner/decider',
      summary: `规划模型=${planner || '（默认）'}，快速决策模型=${decider || '（回退规划模型）'}` });
    if (!ok) return;
    setSaving(true);
    try {
      await agentAdminApi.govTwoTierPut({
        planner_model: planner.trim(), decider_model: decider.trim() });
      toast.success('两级模型配置已保存（只影响新运行）');
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const test = async (role: 'planner' | 'decider') => {
    setTesting(role);
    try {
      const result = await agentAdminApi.govTwoTierTest(role);
      setTests((prev) => ({ ...prev, [role]: result }));
    } catch (err) {
      toast.error(friendlyError(err, '测试连接失败'));
    } finally {
      setTesting('');
    }
  };

  const testView = (role: 'planner' | 'decider') => {
    const t = tests[role];
    if (!t) return null;
    return (
      <p className={`text-xs ${t.ok ? 'text-success' : 'text-warning-foreground-deep'}`}>
        {t.ok ? '连接正常' : `未通过（${t.status}）`}：{t.detail}
        {t.latency_ms != null && ` · 延迟 ${t.latency_ms} ms`}
      </p>
    );
  };

  return (
    <div className="space-y-4">
      <SnapshotNote version={data.config.version}
        updatedBy={data.config.updated_by} updatedAt={data.config.updated_at} />
      <div className="grid gap-6 xl:grid-cols-2">
        <SectionCard title="规划模型（PLANNER）"
          description="负责计划与结论（大模型）；留空则使用 LLM 默认模型。">
          <div className="space-y-3">
            <FormField label="模型名称" hint={`当前生效：${data.effective.planner_model || '未配置'}（${data.effective.planner_source}）`}>
              <Input value={planner} onChange={(e) => setPlanner(e.target.value)}
                placeholder="如 deepseek-chat / qwen-max" />
            </FormField>
            <Button variant="outline" size="sm" disabled={testing === 'planner'}
              onClick={() => void test('planner')}>
              {testing === 'planner' ? '探活中…' : '测试连接'}</Button>
            {testView('planner')}
          </div>
        </SectionCard>
        <SectionCard title="快速决策模型（DECIDER）"
          description="负责工具选择/动作判断等小步快速决策；留空则回退规划模型（单模型回退，诚实标注）。">
          <div className="space-y-3">
            <FormField label="模型名称" hint={`当前生效：${data.effective.decider_model || '未配置'}（${data.effective.decider_source}）`}>
              <Input value={decider} onChange={(e) => setDecider(e.target.value)}
                placeholder="如 qwen-turbo / deepseek-chat（留空=回退）" />
            </FormField>
            <Button variant="outline" size="sm" disabled={testing === 'decider'}
              onClick={() => void test('decider')}>
              {testing === 'decider' ? '探活中…' : '测试连接'}</Button>
            {testView('decider')}
          </div>
        </SectionCard>
      </div>
      <SectionCard title="生效状态与运行引用"
        description={`${data.basis} 提供商：${data.provider.provider ?? '未配置'} / ${data.provider.model ?? '-'}（${data.provider.enabled ? '已启用' : '未启用'}）。`}>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Badge variant={data.effective.two_tier ? 'success' : 'warning'}>
            {data.effective.two_tier ? '两级模型已启用' : '单模型回退'}</Badge>
          <span className="text-xs text-muted-foreground">{data.effective.note}</span>
          <Button size="sm" disabled={saving} onClick={() => void save()}>
            <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存配置'}</Button>
        </div>
        <DataTable data={data.run_usage}
          getRowId={(g) => `${g.planner_model}|${g.decider_model}`}
          enableSearch={false} emptyText="暂无运行引用记录"
          columns={[
            { accessorKey: 'planner_model', header: '规划模型（运行快照）' },
            { accessorKey: 'decider_model', header: '决策模型（运行快照）' },
            { accessorKey: 'run_count', header: '运行引用数' },
            { accessorKey: 'in_flight_count', header: '在途运行' },
            { id: 'last', header: '最近运行', cell: ({ row }) => fmtTime(row.original.last_run_at ?? '') },
          ]} />
        <p className="mt-2 text-xs text-muted-foreground">
          共 {data.total_runs} 个运行，其中 {data.recorded_runs} 个记录了模型快照；
          未记录的运行不按当前配置倒推。
        </p>
      </SectionCard>
    </div>
  );
}

// ------------------------------------------------------------ Crawl4AI
function linesOf(text: string): string[] {
  return text.split(/[\n,，]/).map((s) => s.trim()).filter(Boolean);
}

export function Crawl4aiTab() {
  const queryClient = useQueryClient();
  const govQuery = useQuery({
    queryKey: ['admin', 'gov-crawl4ai'],
    queryFn: () => agentAdminApi.govCrawl4ai(),
  });
  const gov = {
    data: (govQuery.data ?? null) as Crawl4aiGovernance | null,
    loading: govQuery.isPending,
    error: govQuery.error ? friendlyError(govQuery.error, 'Crawl4AI 配置加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-crawl4ai'] }),
  };
  const [enabled, setEnabled] = useState(true);
  const [allowlist, setAllowlist] = useState('');
  const [templates, setTemplates] = useState('');
  const [interval, setInterval] = useState('2');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (gov.data) {
      setEnabled(gov.data.config.value.enabled);
      setAllowlist((gov.data.config.value.allowlist ?? []).join('\n'));
      setTemplates((gov.data.config.value.search_templates ?? []).join('\n'));
      setInterval(String(gov.data.config.value.min_interval_s ?? 2));
    }
  }, [gov.data]);

  if (gov.loading && !gov.data) return <LoadingState label="正在加载 Crawl4AI 配置…" variant="table" />;
  if (gov.error) return <ErrorState text={gov.error} onRetry={() => void gov.reload()} />;
  const data = gov.data;
  if (!data) return null;

  const save = async () => {
    const ok = await confirmConfigImpact({
      kind: 'crawl4ai_source', target: 'crawl4ai-web',
      summary: `启用=${enabled}，白名单 ${linesOf(allowlist).length} 个域名，间隔 ${interval}s` });
    if (!ok) return;
    setSaving(true);
    try {
      await agentAdminApi.govCrawl4aiPut({
        enabled, allowlist: linesOf(allowlist),
        search_templates: linesOf(templates),
        min_interval_s: Number(interval) });
      toast.success('Crawl4AI 抽取源配置已保存（只影响新运行）');
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <SnapshotNote version={data.config.version}
        updatedBy={data.config.updated_by} updatedAt={data.config.updated_at} />
      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="抽取源状态" value={data.registry?.status ?? (data.status.configured ? '已就绪' : '待配置')}
          hint={data.registry?.name ?? 'Crawl4AI 公开网页抽取'}
          tone={data.status.configured ? 'success' : 'warning'} />
        <MetricCard title="证据等级" value={data.truth_tier.label}
          hint={`truth_tier=${data.truth_tier.tier}，单独不支撑 go 结论`} tone="warning" />
        <MetricCard title="抽取证据" value={data.evidence_stats.evidence_rows}
          hint={`覆盖 ${data.evidence_stats.runs_with_evidence} 个运行`} />
        <MetricCard title="白名单域名" value={data.status.allowlist.length}
          hint={`请求间隔 ≥ ${data.status.min_interval_s}s（与 robots Crawl-delay 取大）`} />
      </div>
      {data.status.missing.length > 0 && (
        <Alert>
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>抽取源待补齐</AlertTitle>
          <AlertDescription>{data.status.missing.join('；')}</AlertDescription>
        </Alert>
      )}
      <SectionCard title="抽取源治理配置"
        description="只抓公开免登录页面；域名须在白名单内，尊重 robots.txt 与限流，不绕登录墙/验证码/反爬。配置落数据源配置体系（env 口径同步），变更只影响新运行。">
        <div className="space-y-4">
          <div className="flex items-center gap-3">
            <Switch checked={enabled} onCheckedChange={setEnabled} />
            <span className="text-sm">启用 Crawl4AI 抽取源</span>
            <Badge variant={data.status.package_available ? 'success' : 'warning'}>
              {data.status.package_available ? 'crawl4ai 包可用' : 'crawl4ai 包未安装'}</Badge>
          </div>
          <FormField label="域名白名单（每行一个）"
            hint="仅允许抓取白名单内公开页面；搜索模板域名同样受白名单约束。">
            <Textarea rows={4} value={allowlist}
              onChange={(e) => setAllowlist(e.target.value)}
              placeholder={'example.com\nshop.example.org'} />
          </FormField>
          <FormField label="关键词搜索页模板（每行一条，须含 {keyword}）"
            hint="模板域名必须在白名单内；未配置模板时仅支持按 URL 抽取。">
            <Textarea rows={3} value={templates}
              onChange={(e) => setTemplates(e.target.value)}
              placeholder="https://example.com/search?q={keyword}" />
          </FormField>
          <FormField label="同域名请求间隔（秒）" hint="0–60 秒，与 robots.txt 的 Crawl-delay 取大。">
            <Input type="number" min={0} max={60} step="0.5" className="max-w-xs"
              value={interval} onChange={(e) => setInterval(e.target.value)} />
          </FormField>
          <p className="text-xs text-muted-foreground">
            {data.truth_tier.confidence_note} UA 明示：{data.status.user_agent}
          </p>
          <Button disabled={saving} onClick={() => void save()}>
            <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存配置'}</Button>
        </div>
      </SectionCard>
    </div>
  );
}

// ------------------------------------------------------------ 浏览器工具
export function BrowserTab() {
  const queryClient = useQueryClient();
  const govQuery = useQuery({
    queryKey: ['admin', 'gov-browser'],
    queryFn: () => agentAdminApi.govBrowser(),
  });
  const gov = {
    data: (govQuery.data ?? null) as BrowserGovernance | null,
    loading: govQuery.isPending,
    error: govQuery.error ? friendlyError(govQuery.error, '浏览器工具配置加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-browser'] }),
  };
  const [enabled, setEnabled] = useState(true);
  const [allowlist, setAllowlist] = useState('');
  const [dryRun, setDryRun] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (gov.data) {
      setEnabled(gov.data.config.value.enabled);
      setAllowlist((gov.data.config.value.allowlist ?? []).join('\n'));
      setDryRun(gov.data.config.value.dry_run_default);
    }
  }, [gov.data]);

  if (gov.loading && !gov.data) return <LoadingState label="正在加载浏览器工具配置…" variant="table" />;
  if (gov.error) return <ErrorState text={gov.error} onRetry={() => void gov.reload()} />;
  const data = gov.data;
  if (!data) return null;

  const save = async () => {
    const ok = await confirmConfigImpact({
      kind: 'browser_tools', target: 'browser',
      summary: `启用=${enabled}，白名单 ${linesOf(allowlist).length} 个域名，新运行默认 dry-run=${dryRun}` });
    if (!ok) return;
    setSaving(true);
    try {
      await agentAdminApi.govBrowserPut({
        enabled, allowlist: linesOf(allowlist), dry_run_default: dryRun });
      toast.success('浏览器工具治理配置已保存（只影响新运行）');
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <SnapshotNote version={data.config.version}
        updatedBy={data.config.updated_by} updatedAt={data.config.updated_at} />
      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="浏览器工具" value={data.status.configured ? '已就绪' : '待配置'}
          hint={data.status.note} tone={data.status.configured ? 'success' : 'warning'} />
        <MetricCard title="生效白名单" value={data.effective_allowlist.length}
          hint={data.config.value.enabled ? '停用时生效白名单清空，工具返回 needs_config' : '已停用：生效白名单为空'} />
        <MetricCard title="新运行默认 dry-run" value={data.dry_run_default ? '开' : '关'}
          hint="run 级 dry_run 标志优先于此默认" tone={data.dry_run_default ? 'success' : 'warning'} />
        <MetricCard title="登录态" value={data.status.session_state_configured ? '已提供' : '未提供'}
          hint="登录态由用户以文件路径提供，不绕登录墙/验证码" />
      </div>
      {data.status.missing.length > 0 && (
        <Alert>
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>浏览器工具待补齐</AlertTitle>
          <AlertDescription>{data.status.missing.join('；')}</AlertDescription>
        </Alert>
      )}
      <SectionCard title="浏览器工具治理配置"
        description="仅操作商家授权域名白名单内的页面；停用后生效白名单清空（工具真实停用），配置白名单保留，重新启用即恢复。">
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-6">
            <label className="flex items-center gap-5 text-sm">
              <Switch checked={enabled} onCheckedChange={setEnabled} />启用浏览器工具</label>
            <label className="flex items-center gap-5 text-sm">
              <Switch checked={dryRun} onCheckedChange={setDryRun} />新运行默认 dry-run（先预览零副作用）</label>
          </div>
          <FormField label="允许域名白名单（每行一个）"
            hint="仅白名单域名可被浏览器工具操作；登录态文件路径仍由部署 env 提供。">
            <Textarea rows={4} value={allowlist}
              onChange={(e) => setAllowlist(e.target.value)}
              placeholder={'seller.example.com\nshop.example.org'} />
          </FormField>
          <Button disabled={saving} onClick={() => void save()}>
            <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存配置'}</Button>
        </div>
      </SectionCard>
      <SectionCard title="浏览器工具分级" description={data.tool_grading_note}>
        <DataTable data={data.tools} getRowId={(t) => t.name}
          enableSearch={false} emptyText="未注册浏览器工具"
          columns={[
            { accessorKey: 'name', header: '工具' },
            { id: 'desc', header: '说明', cell: ({ row }) => (
              <span className="text-xs">{row.original.description}</span>) },
            { id: 'grade', header: '分级', cell: ({ row }) => (
              <Badge variant={row.original.side_effect === 'commit' ? 'warning' : 'success'}>
                {row.original.side_effect_label}</Badge>) },
            { id: 'approval', header: '审批', cell: ({ row }) => row.original.approval_required ? '须批准/会话授权' : '自动放行' },
            { accessorKey: 'risk_label', header: '风险' },
            { accessorKey: 'run_ref_count', header: '运行引用' },
          ]} />
      </SectionCard>
    </div>
  );
}

// ------------------------------------------------------------ Freefall 连接器
const FREEFALL_STATUS_LABELS: Record<string, string> = {
  connected: '已连接', needs_config: '待配置', unreachable: '不可达',
  disabled: '已停用', configured_unverified: '已配置未探活',
};
const FREEFALL_MODE_LABELS: Record<string, string> = {
  'dry-run': 'dry-run（只记录不执行）', background: 'background（后台操作）',
  drive: 'drive（直接操控，需应用端同意）', guide: 'guide（只指引不动作）',
};

export function FreefallTab() {
  const queryClient = useQueryClient();
  const govQuery = useQuery({
    queryKey: ['admin', 'gov-freefall'],
    queryFn: () => agentAdminApi.govFreefall(),
  });
  const gov = {
    data: (govQuery.data ?? null) as FreefallGovernance | null,
    loading: govQuery.isPending,
    error: govQuery.error ? friendlyError(govQuery.error, 'Freefall 连接器配置加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-freefall'] }),
  };
  const [enabled, setEnabled] = useState(true);
  const [transport, setTransport] = useState<'stdio' | 'http'>('stdio');
  const [command, setCommand] = useState('freefall mcp');
  const [endpoint, setEndpoint] = useState('http://127.0.0.1:8766/mcp');
  const [defaultMode, setDefaultMode] = useState('dry-run');
  const [allowedModes, setAllowedModes] = useState<Set<string>>(new Set());
  const [allowDrive, setAllowDrive] = useState(false);
  const [appAllowlist, setAppAllowlist] = useState('');
  const [domainAllowlist, setDomainAllowlist] = useState('');
  const [plannerModel, setPlannerModel] = useState('');
  const [deciderModel, setDeciderModel] = useState('');
  const [riskFloor, setRiskFloor] = useState('medium');
  const [timeoutS, setTimeoutS] = useState('30');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<FreefallTestResp | null>(null);

  useEffect(() => {
    if (gov.data) {
      const v = gov.data.config.value;
      setEnabled(v.enabled);
      setTransport(v.transport === 'http' ? 'http' : 'stdio');
      setCommand(v.command ?? 'freefall mcp');
      setEndpoint(v.endpoint ?? 'http://127.0.0.1:8766/mcp');
      setDefaultMode(v.default_mode ?? 'dry-run');
      setAllowedModes(new Set(v.allowed_modes ?? []));
      setAllowDrive(v.allow_drive);
      setAppAllowlist((v.app_allowlist ?? []).join('\n'));
      setDomainAllowlist((v.domain_allowlist ?? []).join('\n'));
      setPlannerModel(v.planner_model ?? '');
      setDeciderModel(v.decider_model ?? '');
      setRiskFloor(v.risk_floor ?? 'medium');
      setTimeoutS(String(v.timeout_s ?? 30));
    }
  }, [gov.data]);

  if (gov.loading && !gov.data) return <LoadingState label="正在加载 Freefall 连接器配置…" variant="table" />;
  if (gov.error) return <ErrorState text={gov.error} onRetry={() => void gov.reload()} />;
  const data = gov.data;
  if (!data) return null;

  const toggleMode = (mode: string, checked: boolean) => {
    setAllowedModes((prev) => {
      const next = new Set(prev);
      if (checked) next.add(mode); else next.delete(mode);
      return next;
    });
  };

  const save = async () => {
    const ok = await confirmConfigImpact({
      kind: 'freefall_connector', target: 'freefall',
      summary: `启用=${enabled}，传输=${transport}，授权应用 ${linesOf(appAllowlist).length} 个，允许模式 ${[...allowedModes].join('/')}` });
    if (!ok) return;
    setSaving(true);
    try {
      await agentAdminApi.govFreefallPut({
        enabled, transport, command, endpoint,
        default_mode: defaultMode, allowed_modes: [...allowedModes],
        allow_drive: allowDrive,
        app_allowlist: linesOf(appAllowlist),
        domain_allowlist: linesOf(domainAllowlist),
        planner_model: plannerModel, decider_model: deciderModel,
        risk_floor: riskFloor, timeout_s: Number(timeoutS) || 30 });
      toast.success('Freefall 连接器配置已保存（只影响新运行）');
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const test = async () => {
    setTesting(true);
    try {
      const r = await agentAdminApi.govFreefallTest();
      setTestResult(r);
      if (r.ok) toast.success('Freefall MCP 连接正常');
      else toast.error(`连接未就绪：${r.detail}`);
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '测试连接失败'));
    } finally {
      setTesting(false);
    }
  };

  const st = data.status;
  return (
    <div className="space-y-4">
      <SnapshotNote version={data.config.version}
        updatedBy={data.config.updated_by} updatedAt={data.config.updated_at} />
      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="连接状态"
          value={FREEFALL_STATUS_LABELS[st.status] ?? st.status}
          hint={st.detail_zh}
          tone={st.status === 'connected' ? 'success' : 'warning'} />
        <MetricCard title="远端工具" value={st.remote_tools.length}
          hint={st.missing_remote_tools.length
            ? `缺失：${st.missing_remote_tools.join('、')}` : 'Freefall MCP 工具面齐全'} />
        <MetricCard title="授权应用" value={data.config.value.app_allowlist.length}
          hint="白名单为空时桌面写动作全部拒绝" />
        <MetricCard title="HTTP 令牌" value={st.token_set ? '已设置（env）' : '未设置'}
          hint={data.token_note} />
      </div>
      {st.status !== 'connected' && (
        <Alert>
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>Freefall 未就绪（{FREEFALL_STATUS_LABELS[st.status] ?? st.status}）</AlertTitle>
          <AlertDescription>
            <span className="whitespace-pre-line">{st.install_guide}</span>
          </AlertDescription>
        </Alert>
      )}
      <SectionCard title="Freefall 连接器配置"
        description={data.safety_note}>
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-6">
            <label className="flex items-center gap-5 text-sm">
              <Switch checked={enabled} onCheckedChange={setEnabled} />启用 Freefall 连接器</label>
            <label className="flex items-center gap-5 text-sm">
              <Switch checked={allowDrive} onCheckedChange={setAllowDrive} />
              允许 drive 模式（还需 Freefall 应用端同意）</label>
          </div>
          <div className="grid gap-6 md:grid-cols-2">
            <FormField label="传输方式" hint="stdio：后端同机启动 freefall mcp；HTTP：连接本机回环地址的 MCP 服务。">
              <select className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={transport}
                onChange={(e) => setTransport(e.target.value as 'stdio' | 'http')}>
                <option value="stdio">stdio（启动命令）</option>
                <option value="http">HTTP（本机地址 + 令牌）</option>
              </select>
            </FormField>
            {transport === 'stdio' ? (
              <FormField label="MCP 启动命令" hint="只启动 Freefall MCP server 本身，不经 shell、不运行安装脚本。">
                <Input value={command} onChange={(e) => setCommand(e.target.value)}
                  placeholder="freefall mcp" />
              </FormField>
            ) : (
              <FormField label="MCP 地址" hint="仅允许 127.0.0.1/localhost；令牌经后端环境变量 FREEFALL_MCP_TOKEN 提供。">
                <Input value={endpoint} onChange={(e) => setEndpoint(e.target.value)}
                  placeholder="http://127.0.0.1:8766/mcp" />
              </FormField>
            )}
            <FormField label="默认模式" hint="run_task 未指定模式时使用；须在允许模式内。">
              <select className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={defaultMode} onChange={(e) => setDefaultMode(e.target.value)}>
                {data.modes.map((m) => (
                  <option key={m} value={m}>{FREEFALL_MODE_LABELS[m] ?? m}</option>))}
              </select>
            </FormField>
            <FormField label="风险地板" hint="桌面写动作的风险下限（只升不降，审批强度据此）。">
              <select className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={riskFloor} onChange={(e) => setRiskFloor(e.target.value)}>
                <option value="low">低</option>
                <option value="medium">中</option>
                <option value="high">高</option>
              </select>
            </FormField>
            <FormField label="规划模型（planner）" hint="映射 Freefall provider（vendor:model），留空用 Freefall 自身配置。">
              <Input value={plannerModel} onChange={(e) => setPlannerModel(e.target.value)}
                placeholder="如 anthropic:claude-sonnet-4-5" />
            </FormField>
            <FormField label="快速决策模型（decider）" hint="映射 Freefall decider，留空用 Freefall 自身配置。">
              <Input value={deciderModel} onChange={(e) => setDeciderModel(e.target.value)}
                placeholder="如 openai:gpt-5-mini" />
            </FormField>
            <FormField label="超时（秒）" hint="单次 MCP 请求超时，2–120。">
              <Input value={timeoutS} onChange={(e) => setTimeoutS(e.target.value)}
                inputMode="numeric" />
            </FormField>
          </div>
          <div>
            <p className="mb-2 text-sm font-medium">允许模式</p>
            <div className="flex flex-wrap gap-6">
              {data.modes.map((m) => (
                <label key={m} className="flex items-center gap-2 text-sm">
                  <Checkbox checked={allowedModes.has(m)}
                    onCheckedChange={(c) => toggleMode(m, c === true)} />
                  {FREEFALL_MODE_LABELS[m] ?? m}
                </label>
              ))}
            </div>
          </div>
          <div className="grid gap-6 md:grid-cols-2">
            <FormField label="授权应用白名单（每行一个）"
              hint="仅这些应用可被桌面写动作操作；为空时写动作全部拒绝。">
              <Textarea rows={4} value={appAllowlist}
                onChange={(e) => setAppAllowlist(e.target.value)}
                placeholder={'Safari\n备忘录'} />
            </FormField>
            <FormField label="域名白名单（每行一个）"
              hint="浏览器类应用须声明目标域名且在白名单内。">
              <Textarea rows={4} value={domainAllowlist}
                onChange={(e) => setDomainAllowlist(e.target.value)}
                placeholder={'seller.example.com'} />
            </FormField>
          </div>
          <div className="flex flex-wrap gap-5">
            <Button disabled={saving} onClick={() => void save()}>
              <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存配置'}</Button>
            <Button variant="outline" disabled={testing} onClick={() => void test()}>
              <RefreshCw className="mr-1 h-3.5 w-3.5" />{testing ? '测试中…' : '测试连接'}</Button>
          </div>
          {testResult && (
            <Alert>
              <ShieldCheck className="h-4 w-4" />
              <AlertTitle>测试连接：{FREEFALL_STATUS_LABELS[testResult.status] ?? testResult.status}</AlertTitle>
              <AlertDescription>
                {testResult.detail}
                {testResult.remote_tools.length > 0
                  && <> 远端工具：{testResult.remote_tools.join('、')}。</>}
              </AlertDescription>
            </Alert>
          )}
        </div>
      </SectionCard>
      <SectionCard title="Freefall 工具分级"
        description="写动作须人工批准后经网关执行；动作前后截图证据必存；只读工具自动放行。">
        <DataTable data={data.tools} getRowId={(t) => t.name}
          enableSearch={false} emptyText="未注册 Freefall 工具"
          columns={[
            { accessorKey: 'name', header: '工具' },
            { id: 'desc', header: '说明', cell: ({ row }) => (
              <span className="text-xs">{row.original.description}</span>) },
            { id: 'grade', header: '分级', cell: ({ row }) => (
              <Badge variant={row.original.side_effect === 'commit' ? 'warning' : 'success'}>
                {row.original.side_effect_label}</Badge>) },
            { id: 'approval', header: '审批', cell: ({ row }) => row.original.approval_required ? '须批准' : '自动放行' },
            { accessorKey: 'risk_label', header: '风险' },
            { accessorKey: 'run_ref_count', header: '运行引用' },
          ]} />
      </SectionCard>
    </div>
  );
}

// ------------------------------------------------------------ MCP 暴露
const MCP_GROUPS: { key: string; label: string; hint: string }[] = [
  { key: 'read', label: '只读工具（read）', hint: '自动放行类，暴露风险最低。' },
  { key: 'draft', label: '草稿工具（draft）', hint: '只产草稿不落真实动作。' },
  { key: 'commit', label: '写工具（commit）', hint: '暴露后调用仍走审批门，暴露不等于放行。' },
  { key: 'unannotated', label: '未标注工具', hint: '副作用未显式标注，暴露前请先补齐治理标注。' },
];

export function McpExposureTab() {
  const queryClient = useQueryClient();
  const govQuery = useQuery({
    queryKey: ['admin', 'gov-mcp-exposure'],
    queryFn: () => agentAdminApi.govMcpExposure(),
  });
  const gov = {
    data: (govQuery.data ?? null) as McpExposureGovernance | null,
    loading: govQuery.isPending,
    error: govQuery.error ? friendlyError(govQuery.error, 'MCP 暴露配置加载失败') : '',
    reload: () => queryClient.invalidateQueries({ queryKey: ['admin', 'gov-mcp-exposure'] }),
  };
  const [enabled, setEnabled] = useState(false);
  const [exposed, setExposed] = useState<Set<string>>(new Set());
  const [ack, setAck] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (gov.data) {
      setEnabled(gov.data.config.value.enabled);
      setExposed(new Set(gov.data.config.value.exposed_tools ?? []));
      setAck(false);
    }
  }, [gov.data]);

  if (gov.loading && !gov.data) return <LoadingState label="正在加载 MCP 暴露配置…" variant="table" />;
  if (gov.error) return <ErrorState text={gov.error} onRetry={() => void gov.reload()} />;
  const data = gov.data;
  if (!data) return null;

  const commitSelected = (data.catalog.commit ?? [])
    .filter((t) => exposed.has(t.name)).map((t) => t.name);

  const toggle = (name: string, checked: boolean) => {
    setExposed((prev) => {
      const next = new Set(prev);
      if (checked) next.add(name); else next.delete(name);
      return next;
    });
  };

  const save = async () => {
    if (commitSelected.length > 0 && !ack) {
      toast.error('暴露写工具须先勾选确认：写工具调用仍走审批门');
      return;
    }
    const ok = await confirmConfigImpact({
      kind: 'mcp_exposure', target: 'mcp',
      summary: `对外暴露=${enabled}，暴露工具 ${exposed.size} 个（写工具 ${commitSelected.length} 个）` });
    if (!ok) return;
    setSaving(true);
    try {
      const result = await agentAdminApi.govMcpExposurePut({
        enabled, exposed_tools: [...exposed],
        acknowledge_approval_gate: ack });
      const diff = result.diff;
      toast.success(diff
        ? `MCP 暴露配置已保存（新增 ${diff.added.length}、移除 ${diff.removed.length}，已落审计）`
        : 'MCP 暴露配置已保存（已落审计）');
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <SnapshotNote version={data.config.version}
        updatedBy={data.config.updated_by} updatedAt={data.config.updated_at} />
      <Alert>
        <ShieldCheck className="h-4 w-4" />
        <AlertTitle>写工具暴露仍走审批门</AlertTitle>
        <AlertDescription>{data.approval_gate_note}</AlertDescription>
      </Alert>
      <SectionCard title="MCP 对外暴露配置"
        description="暴露清单为 MCP 对外服务可调用的工具白名单；按只读/草稿/写分级勾选，变更落审计（新增/移除 diff 入审计详情）。">
        <div className="space-y-4">
          <label className="flex items-center gap-3 text-sm">
            <Switch checked={enabled} onCheckedChange={setEnabled} />
            启用 MCP 对外暴露（关闭时对外服务不接受调用）</label>
          {MCP_GROUPS.map((group) => {
            const tools = data.catalog[group.key] ?? [];
            if (tools.length === 0) return null;
            return (
              <div key={group.key}>
                <h3 className="mb-1 text-sm font-semibold">{group.label}</h3>
                <p className="mb-2 text-xs text-muted-foreground">{group.hint}</p>
                <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
                  {tools.map((tool) => (
                    <label key={tool.name}
                      className="flex items-start gap-2 bx-card p-5 text-sm">
                      <Checkbox checked={exposed.has(tool.name)}
                        onCheckedChange={(v) => toggle(tool.name, v === true)} />
                      <span>
                        <span className="font-mono text-xs">{tool.name}</span>
                        <span className="mt-0.5 block text-xs text-muted-foreground">
                          {tool.description || '无说明'} · 风险 {tool.risk_label}
                          {tool.approval_required ? ' · 须审批' : ''}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </div>
            );
          })}
          {commitSelected.length > 0 && (
            <label className="flex items-start gap-2.5 rounded-2xl border border-warning-border bg-warning-subtle p-4 text-sm">
              <Checkbox checked={ack} onCheckedChange={(v) => setAck(v === true)} />
              <span>已确认：写工具（{commitSelected.join('、')}）对外暴露后，
                调用仍走审批门（人工批准或同线程会话授权），暴露不等于放行。</span>
            </label>
          )}
          <Button disabled={saving} onClick={() => void save()}>
            <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存暴露配置'}</Button>
        </div>
      </SectionCard>
    </div>
  );
}
