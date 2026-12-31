import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { RefreshCw } from 'lucide-react';
import { api, healthInfo } from '../../api';
import type { AutomationLog, ConnectorStatus, EvalReport, EvolutionProposal, RunListItem, SourceItem } from '../../types';
import { normalizeSourceHealth } from '../../types';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, fmtTime } from '../shared';

// 客服政策库页（模块 C）：组件在 PolicyAdmin.tsx，此处最小接线导出；
// AdminApp 增加 policies 路由与导航项后即可达（见模块汇报合并指令）。
export { PolicyAdmin } from './PolicyAdmin';
// E4 失败归因视图（AttributionPanel.tsx，白底默认），挂 LLM 配置页观测面板下

function langfuseConfigured(): boolean | null {
  const value = healthInfo?.langfuse;
  if (value == null) return null;
  if (typeof value === 'boolean') return value;
  return value.configured ?? value.enabled ?? null;
}

const EMPTY_SOURCES: SourceItem[] = [];
const EMPTY_LOGS: AutomationLog[] = [];
const EMPTY_PROPOSALS: EvolutionProposal[] = [];
const EMPTY_RUNS: RunListItem[] = [];

export function AdminOverview({ onNavigate }: { onNavigate: (route: string) => void }) {
  // 批 6：拉取改 react-query。原 load 的 allSettled 容错口径整体进 queryFn：
  // 单项失败不阻塞其余项，仅四项核心拉取全失败时才呈现整页错误。
  const queryClient = useQueryClient();
  const overviewQuery = useQuery({
    queryKey: ['admin', 'overview'],
    queryFn: async () => {
      const [sourcesR, connectorsR, evalR, logsR, proposalsR, runsR] = await Promise.allSettled([
        api.sources(),
        api.connectorsStatus(),
        api.evalReport(),
        api.automationLogs(),
        api.automationProposals(),
        api.runs(),
      ]);
      const failures = [sourcesR, connectorsR, evalR, logsR].filter((result) => result.status === 'rejected');
      return {
        sources: sourcesR.status === 'fulfilled' ? sourcesR.value.items : EMPTY_SOURCES,
        connectors: connectorsR.status === 'fulfilled' ? connectorsR.value : null,
        evalReport: evalR.status === 'fulfilled' ? evalR.value : null,
        logs: logsR.status === 'fulfilled' ? logsR.value : EMPTY_LOGS,
        proposals: proposalsR.status === 'fulfilled' ? proposalsR.value : EMPTY_PROPOSALS,
        runs: runsR.status === 'fulfilled' ? runsR.value.items : EMPTY_RUNS,
        allFailed: failures.length === 4,
      };
    },
  });
  const sources = overviewQuery.data?.sources ?? EMPTY_SOURCES;
  const connectors: ConnectorStatus | null = overviewQuery.data?.connectors ?? null;
  const evalReport: EvalReport | null = overviewQuery.data?.evalReport ?? null;
  const logs = overviewQuery.data?.logs ?? EMPTY_LOGS;
  const proposals = overviewQuery.data?.proposals ?? EMPTY_PROPOSALS;
  const runs = overviewQuery.data?.runs ?? EMPTY_RUNS;
  const loading = overviewQuery.isPending;
  const error = overviewQuery.data?.allFailed ? '管理概览数据加载失败，请检查后端连接' : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['admin', 'overview'] }),
    [queryClient],
  );

  const connectedSources = sources.filter((source) => normalizeSourceHealth(source) === 'connected').length;
  const needsKeySources = sources.filter((source) => normalizeSourceHealth(source) === 'needs_key');
  const failedLogs = logs.filter((log) => ['failed', 'error'].includes(log.status));
  const pendingProposals = proposals.filter((proposal) => proposal.status === 'pending');
  const gateBlockedProposals = proposals.filter((proposal) => proposal.status === 'gate_blocked');
  const awaitingRuns = runs.filter((run) => run.status === 'awaiting_approval');
  const langfuse = langfuseConfigured();

  const issues = [
    ...needsKeySources.map((source) => ({ key: `source-${source.id}`, level: '高', title: `数据源待配置密钥：${source.name}`, detail: '真实商品结论依赖该数据源，配置密钥后可用', route: 'sources', label: '去配置' })),
    ...(evalReport && !evalReport.baseline_pass ? [{ key: 'eval', level: '高', title: '评估基线门禁未通过', detail: '未通过时不应放大自动动作', route: 'eval', label: '看门禁' }] : []),
    ...(failedLogs.length ? [{ key: 'logs', level: '中', title: `${failedLogs.length} 条自动化失败日志`, detail: '检查定时任务与数据源巡检', route: 'automation', label: '看自动化' }] : []),
    ...(pendingProposals.length ? [{ key: 'proposals', level: '中', title: `${pendingProposals.length} 个进化提案待审批`, detail: '批准后才进入后续合并流程', route: 'automation', label: '去审批' }] : []),
    ...(gateBlockedProposals.length ? [{ key: 'gate-blocked', level: '低', title: `${gateBlockedProposals.length} 个提案被门禁拦截`, detail: '未通过质量门禁，未进入审批队列；查看拦截规则分布', route: 'automation', label: '看门禁统计' }] : []),
    ...(awaitingRuns.length ? [{ key: 'runs', level: '中', title: `${awaitingRuns.length} 次运行待审批`, detail: '运行审批积压会影响运营闭环', route: 'runs', label: '看运行' }] : []),
    ...(connectors && connectors.configured_count === 0 ? [{ key: 'connectors', level: '中', title: '通知连接器尚未配置', detail: '钉钉/飞书 webhook 未配置，日报与审批卡无法推送', route: 'sources', label: '去配置' }] : []),
  ];

  const columns: ColumnDef<(typeof issues)[number], unknown>[] = [
    { accessorKey: 'level', header: '优先级', size: 88, cell: ({ row }) => <Badge variant={row.original.level === '高' ? 'danger' : 'warning'}>{row.original.level}</Badge> },
    { accessorKey: 'title', header: '治理事项', cell: ({ row }) => <span><span className="block font-medium">{row.original.title}</span><span className="mt-1 block text-xs text-muted-foreground">{row.original.detail}</span></span> },
    { id: 'action', header: '操作', size: 140, enableSorting: false, cell: ({ row }) => <Button size="sm" onClick={() => onNavigate(row.original.route)}>{row.original.label}</Button> },
  ];

  return (
    <PageShell kicker="OVERVIEW" subtitle="系统健康、数据源、连接器、评估门禁与自动化风险一屏总览；运营问题回到运营端处理，配置与治理问题在此处理。"
      title="管理概览"
      description="系统健康、数据源、连接器、评估门禁与自动化风险一屏总览；运营问题回到运营端处理，配置与治理问题在此处理。"
      breadcrumb={['CommercePilot', '管理后台', '管理概览']}
      workflow="查看治理风险（0 步）→ 进入配置页处理（1 步）→ 回到运营端验证真实数据"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载管理概览…" variant="kpi" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="数据源健康" value={`${connectedSources}/${sources.length}`} hint={needsKeySources.length ? `${needsKeySources.length} 个待配置密钥` : '无待配置密钥的数据源'} tone={needsKeySources.length ? 'warning' : 'success'} />
            <MetricCard title="连接器配置" value={connectors ? `${connectors.configured_count}/${connectors.total}` : '—'} hint={connectors ? `待审批 ${connectors.pending_approvals}` : '暂未加载'} tone={connectors?.configured_count ? 'success' : 'warning'} />
            <MetricCard title="评估门禁" value={evalReport ? (evalReport.baseline_pass ? '通过' : '未通过') : '—'} hint={evalReport ? `生成于 ${fmtTime(evalReport.generated_at)}` : '暂无评估报告'} tone={evalReport?.baseline_pass ? 'success' : 'danger'} />
            <MetricCard title="LLM / Langfuse" value={healthInfo?.executor ?? '—'} hint={`Langfuse ${langfuse == null ? '暂未上报' : langfuse ? '已配置' : '未配置'}`} tone={langfuse ? 'success' : 'warning'} />
          </div>
          <div className="mt-4 grid gap-6 xl:grid-cols-3">
            <SectionCard title="治理待办" description="按风险排序的配置与门禁事项" className="xl:col-span-2">
              {issues.length ? <DataTable columns={columns} data={issues} getRowId={(row) => row.key} enableSearch={false} pageSize={8} totalLabel="项治理待办" /> : <EmptyState compact title="暂无治理待办" description="当前没有需要处理的配置与门禁事项；出现风险时这里会按优先级列出。" />}
            </SectionCard>
            <SectionCard title="系统摘要" description="系统健康与配置摘要">
              <DescriptionList columns={1} items={[
                { label: '服务状态', value: healthInfo?.status ?? '—' },
                { label: '版本', value: healthInfo?.version ?? '—' },
                { label: '引擎模式', value: healthInfo?.engine_mode ?? '—' },
                { label: '执行器', value: healthInfo?.executor ?? '—' },
                { label: '知识库条目', value: healthInfo?.knowledge?.playbook_count ?? '—' },
                { label: '种子数据标记', value: healthInfo?.demo_data ? '仍含演示种子数据' : '否' },
                { label: '自动化总开关', value: healthInfo?.automation?.enabled == null ? '暂未上报' : healthInfo.automation.enabled ? '已启用' : '未启用' },
              ]} />
            </SectionCard>
          </div>
        </>
      )}
    </PageShell>
  );
}

export { MerchantCosts, UsersRoles, AuditLog, SystemHealth, LlmConfig, ChannelsAdmin } from './AdminPagesParts';
