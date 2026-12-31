// 工具健康面板（管理端「运行治理 → 工具健康」，与执行韧性同级）：
// 韧性管「失败后怎么绕」，工具健康管「工具本身活不活」。
// 数据：GET /api/admin/tool-health（每工具状态/最近冒烟/成功率带分母/连续失败/
// 平均延迟/最近错误/替代工具）；操作：POST /api/admin/tool-health/smoke/run
// （单工具/全量立即冒烟，写工具默认不真执行）。无样本诚实空状态，不伪装 0%。
import { useCallback, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { HeartPulse, Play, RefreshCw } from 'lucide-react';
import { ApiError, friendlyError } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  DataTable, EmptyState, ErrorState, LoadingState, MetricCard, SectionCard,
  fmtTime, percent, toast,
} from '../shared';
import {
  agentAdminApi,
  type ToolHealthResp, type ToolSmokeReport,
} from '../../api';

const HEALTH_META: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted' }> = {
  healthy: { label: '健康', variant: 'success' },
  needs_config: { label: '未配置', variant: 'warning' },
  degraded: { label: '降级', variant: 'warning' },
  failing: { label: '失败', variant: 'danger' },
  unknown: { label: '无样本', variant: 'muted' },
};

const STATUS_LABELS: Record<string, string> = {
  pass: '通过', needs_config: '未配置', gate_ok: '审批门正常',
  network_degraded: '网络降级', degraded: '降级', fail: '失败', skipped_write: '写工具跳过',
};

const SIDE_EFFECT_LABELS: Record<string, string> = {
  read: '只读', draft: '草稿', commit: '写入',
};

function relativeTime(iso: string | null): string {
  if (!iso) return '—';
  const ms = Date.now() - new Date(iso).getTime();
  if (!Number.isFinite(ms)) return fmtTime(iso);
  const sec = Math.floor(ms / 1000);
  if (sec < 60) return `${sec} 秒前`;
  if (sec < 3600) return `${Math.floor(sec / 60)} 分钟前`;
  if (sec < 86400) return `${Math.floor(sec / 3600)} 小时前`;
  return `${Math.floor(sec / 86400)} 天前`;
}

function healthBadge(health: string) {
  const meta = HEALTH_META[health] ?? { label: health, variant: 'muted' as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function ToolHealthPanel() {
  const [q, setQ] = useState('');
  const [healthFilter, setHealthFilter] = useState('all');
  const [running, setRunning] = useState('');
  const [lastReport, setLastReport] = useState<ToolSmokeReport | null>(null);
  const [expanded, setExpanded] = useState<string>('');

  // 批 6：拉取改 react-query。原口径：接口 404 → 「尚未上线」诚实空态（非错误态），
  // 在 queryFn 内承接为 notReady 标记；其余失败走友好错误态。
  const queryClient = useQueryClient();
  const healthQuery = useQuery({
    queryKey: ['admin', 'tool-health', 50],
    queryFn: async (): Promise<{ resp: ToolHealthResp | null; notReady: boolean }> => {
      try {
        return { resp: await agentAdminApi.toolHealth(50), notReady: false };
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return { resp: null, notReady: true };
        throw err;
      }
    },
  });
  const data: ToolHealthResp | null = healthQuery.data?.resp ?? null;
  const notReady = healthQuery.data?.notReady ?? false;
  const loading = healthQuery.isPending;
  const error = healthQuery.error ? friendlyError(healthQuery.error, '工具健康加载失败') : '';

  const reload = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['admin', 'tool-health'] }),
    [queryClient],
  );

  const runSmoke = async (tools?: string[]) => {
    const key = tools?.length ? tools[0] : 'all';
    setRunning(key);
    try {
      const report = await agentAdminApi.toolHealthSmokeRun(tools);
      setLastReport(report);
      const failCount = report.failures?.length ?? 0;
      if (failCount > 0) {
        toast.warning(`冒烟完成：健康 ${report.healthy}/${report.total}，失败 ${failCount} 个（见下方最近错误）`);
      } else {
        toast.success(`冒烟完成：健康 ${report.healthy}/${report.total}，无失败工具`);
      }
      await reload();
    } catch (err) {
      toast.error(friendlyError(err, '冒烟触发失败'));
    } finally {
      setRunning('');
    }
  };

  const tools = useMemo(() => {
    const all = data?.tools ?? [];
    return all.filter((t) => {
      if (healthFilter !== 'all' && t.health !== healthFilter) return false;
      if (q && !`${t.name} ${t.description} ${t.capability}`.toLowerCase().includes(q.toLowerCase())) return false;
      return true;
    });
  }, [data, q, healthFilter]);

  if (loading && !data) return <LoadingState label="正在加载工具健康…" variant="table" />;
  if (notReady) {
    return (
      <EmptyState
        title="工具健康接口尚未上线"
        description="工具健康面板依赖 /api/admin/tool-health 接口；接口上线前此处保持诚实空状态，不展示任何模拟数字。"
      />
    );
  }
  if (error) return <ErrorState text={error} onRetry={() => void reload()} />;
  if (!data) return null;
  if (!data.available) {
    return (
      <EmptyState
        title="工具健康数据暂不可用"
        description={`健康聚合暂不可用（${data.reason || '后端未返回原因'}）。可稍后刷新重试，工具本身不受影响。`}
        action={{ label: '刷新', onClick: () => void reload() }}
      />
    );
  }

  const counts = data.health_counts ?? {};
  const total = data.total_tools ?? data.tools.length;
  const healthyCount = counts.healthy ?? 0;
  const needsConfigCount = counts.needs_config ?? 0;
  const failingCount = counts.failing ?? 0;
  const degradedCount = counts.degraded ?? 0;
  const unknownCount = counts.unknown ?? 0;
  const sampled = data.tools.filter((t) => t.samples > 0);
  const lastSmokeAt = sampled.length
    ? sampled.map((t) => t.last_checked_at ?? '').sort().pop() ?? null
    : null;
  const overallRate = sampled.length
    ? sampled.reduce((sum, t) => sum + (t.success_rate ?? 0) * t.samples, 0)
      / Math.max(1, sampled.reduce((sum, t) => sum + t.samples, 0))
    : null;
  const noSamplesAtAll = sampled.length === 0;
  const reportByTool = new Map((lastReport?.results ?? []).map((r) => [r.tool, r]));

  return (
    <div className="space-y-8">
      <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          title="工具总数"
          value={total}
          hint={`健康 ${healthyCount} · 未配置 ${needsConfigCount} · 降级 ${degradedCount} · 失败 ${failingCount}${unknownCount ? ` · 无样本 ${unknownCount}` : ''}`}
          caliber="注册表全部可执行工具（冒烟覆盖守卫同口径）"
        />
        <MetricCard
          title="健康率（窗口内）"
          value={overallRate == null ? '暂无冒烟样本' : percent(overallRate)}
          hint={sampled.length ? `已冒烟 ${sampled.length}/${total} 个工具 · 最近一轮 ${lastSmokeAt ? relativeTime(lastSmokeAt) : '—'}` : '点「全量冒烟」生成首轮结果'}
          tone={overallRate == null ? 'default' : overallRate >= 0.9 ? 'success' : overallRate >= 0.7 ? 'warning' : 'danger'}
          caliber="健康状态样本数 ÷ 窗口样本总数（每工具最近 50 条）"
        />
        <MetricCard
          title="失败工具"
          value={failingCount}
          hint={failingCount ? '连续失败 ≥3 的工具在下表红色强调，需优先修复' : '当前无冒烟失败工具'}
          tone={failingCount ? 'danger' : 'success'}
        />
        <MetricCard
          title="未配置工具"
          value={needsConfigCount}
          hint="缺 key/白名单/登录态的用户侧解锁项，均有替代路线覆盖"
          tone={needsConfigCount ? 'warning' : 'success'}
        />
      </div>

      <SectionCard
        title="工具健康（活体冒烟）"
        description="每工具经统一网关真实调用一次并断言结构；未配置诚实分级为「未配置」而非失败。成功率一律带分母，无样本显示「暂无冒烟样本」。"
      >
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Input className="max-w-xs" placeholder="按工具名 / 能力搜索" value={q} onChange={(e) => setQ(e.target.value)} />
          <select
            className="h-9 rounded-md border border-input bg-background px-3 text-sm"
            value={healthFilter}
            onChange={(e) => setHealthFilter(e.target.value)}
            aria-label="健康状态筛选"
          >
            <option value="all">全部状态</option>
            <option value="healthy">健康</option>
            <option value="needs_config">未配置</option>
            <option value="degraded">降级</option>
            <option value="failing">失败</option>
            <option value="unknown">无样本</option>
          </select>
          <Button size="sm" disabled={running === 'all'} onClick={() => void runSmoke()}>
            <Play className="mr-1 h-3.5 w-3.5" />{running === 'all' ? '冒烟中…' : '全量冒烟'}
          </Button>
          <Button variant="outline" size="sm" onClick={() => void reload()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新
          </Button>
          <span className="text-xs text-muted-foreground">
            生成于 {fmtTime(data.generated_at)} · 窗口每工具 {data.window ?? 50} 条
          </span>
        </div>

        {lastReport && (
          <p className="mb-3 rounded-md bg-info-subtle px-4 py-3 text-sm text-accent-foreground" role="status">
            最近一轮冒烟（{fmtTime(lastReport.finished_at)}）：健康 {lastReport.healthy}/{lastReport.total}
            {lastReport.healthy_rate != null ? ` · 健康率 ${percent(lastReport.healthy_rate)}` : ''}
            {Object.entries(lastReport.summary).map(([k, v]) => ` · ${STATUS_LABELS[k] ?? k} ${v}`).join('')}
            。展开任一工具行可看本轮结果详情。
          </p>
        )}

        {noSamplesAtAll ? (
          <EmptyState
            title="暂无冒烟样本"
            description="全部工具尚无冒烟记录。点「全量冒烟」生成首轮结果（写工具默认不真执行，只验证审批门）。"
            action={{ label: '全量冒烟', onClick: () => void runSmoke() }}
          />
        ) : (
          <DataTable
            data={tools}
            getRowId={(t) => t.name}
            enableSearch={false}
            emptyText="没有符合筛选条件的工具"
            columns={[
              {
                id: 'tool', header: '工具', size: 260,
                cell: ({ row }) => (
                  <span>
                    <span className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-xs font-medium">{row.original.name}</span>
                      <Badge variant="secondary" className="text-[11px]">{SIDE_EFFECT_LABELS[row.original.side_effect] ?? row.original.side_effect}</Badge>
                      {row.original.approval_required && <Badge variant="warning" className="text-[11px]">需批准</Badge>}
                    </span>
                    <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">
                      {row.original.capability || row.original.category}
                      {row.original.description ? ` · ${row.original.description.slice(0, 60)}` : ''}
                    </span>
                  </span>
                ),
              },
              { id: 'health', header: '状态', size: 110, cell: ({ row }) => healthBadge(row.original.health) },
              {
                id: 'last', header: '最近冒烟', size: 130,
                cell: ({ row }) => row.original.last_checked_at ? (
                  <span title={fmtTime(row.original.last_checked_at)}>{relativeTime(row.original.last_checked_at)}</span>
                ) : <span className="text-muted-foreground">暂无冒烟样本</span>,
              },
              {
                id: 'rate', header: '成功率', size: 130,
                cell: ({ row }) => row.original.samples > 0 && row.original.success_rate != null ? (
                  <span>{percent(row.original.success_rate)}<span className="ml-1 text-xs text-muted-foreground">({Math.round(row.original.success_rate * row.original.samples)}/{row.original.samples})</span></span>
                ) : <span className="text-muted-foreground">暂无冒烟样本</span>,
              },
              {
                id: 'consec', header: '连续失败', size: 90,
                cell: ({ row }) => row.original.consecutive_failures >= 3
                  ? <span className="font-semibold text-danger-foreground-deep">{row.original.consecutive_failures}</span>
                  : row.original.consecutive_failures,
              },
              {
                id: 'latency', header: '平均延迟', size: 100,
                cell: ({ row }) => row.original.avg_latency_ms != null ? `${Math.round(row.original.avg_latency_ms)}ms` : '—',
              },
              {
                id: 'error', header: '最近错误', size: 240,
                cell: ({ row }) => row.original.last_error ? (
                  <span className="text-xs leading-5 text-muted-foreground">
                    {row.original.last_status ? `${STATUS_LABELS[row.original.last_status] ?? row.original.last_status} · ` : ''}
                    {row.original.last_error.slice(0, 80)}
                  </span>
                ) : <span className="text-muted-foreground">—</span>,
              },
              {
                id: 'fallback', header: '替代工具', size: 180,
                cell: ({ row }) => row.original.fallback_tools.length
                  ? <span className="font-mono text-xs">{row.original.fallback_tools.join('、')}</span>
                  : <span className="text-muted-foreground">—</span>,
              },
              {
                id: 'action', header: '操作', size: 170, enableSorting: false,
                cell: ({ row }) => (
                  <span className="flex flex-wrap gap-1.5">
                    <Button size="sm" variant="outline" disabled={running === row.original.name}
                      onClick={() => void runSmoke([row.original.name])}>
                      <Play className="mr-1 h-3.5 w-3.5" />{running === row.original.name ? '冒烟中…' : '立即冒烟'}
                    </Button>
                    <Button size="sm" variant="ghost"
                      onClick={() => setExpanded(expanded === row.original.name ? '' : row.original.name)}>
                      {expanded === row.original.name ? '收起' : '详情'}
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}

        {expanded && (() => {
          const tool = data.tools.find((t) => t.name === expanded);
          if (!tool) return null;
          const report = reportByTool.get(tool.name);
          return (
            <div className="mt-3 rounded-2xl border bg-muted/30 px-4 py-3 text-sm">
              <p className="flex flex-wrap items-center gap-2 font-medium">
                <HeartPulse className="h-4 w-4" aria-hidden />{tool.name}
                {healthBadge(tool.health)}
                <span className="text-xs font-normal text-muted-foreground">
                  类别 {tool.category} · 能力 {tool.capability || '—'} · 来源 {tool.source_kind || '—'}
                </span>
              </p>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                最近状态：{tool.last_status ? (STATUS_LABELS[tool.last_status] ?? tool.last_status) : '暂无冒烟样本'}
                {tool.last_checked_at ? ` · ${fmtTime(tool.last_checked_at)}` : ''}
                {tool.samples > 0 ? ` · 窗口样本 ${tool.samples} 条` : ''}
                {tool.fallback_tools.length ? ` · 失败时由替代工具覆盖：${tool.fallback_tools.join('、')}` : ''}
              </p>
              {tool.last_error && <p className="mt-1 text-xs leading-5">最近错误：{tool.last_error}</p>}
              {report ? (
                <p className="mt-1 text-xs leading-5">
                  本轮冒烟：{STATUS_LABELS[report.status] ?? report.status}
                  {report.latency_ms ? ` · 延迟 ${Math.round(report.latency_ms)}ms` : ''}
                  {report.detail ? ` · ${report.detail}` : ''}
                  {report.error_summary ? ` · ${report.error_summary}` : ''}
                </p>
              ) : (
                <p className="mt-1 text-xs text-muted-foreground">本轮手动冒烟结果将显示在这里；历史明细以窗口聚合（成功率/连续失败/平均延迟）为准。</p>
              )}
            </div>
          );
        })()}
      </SectionCard>
    </div>
  );
}

export default ToolHealthPanel;
