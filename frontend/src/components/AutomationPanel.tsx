import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { RefreshCw } from 'lucide-react';
import type { AutomationLog, EvolutionProposal } from '../types';
import { AUTOMATION_SWITCHES } from '../types';
import { api, healthInfo, friendlyError } from '../api';
import { automationFetch } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, StatusBadge, fmtTime } from './shared';

interface GateStats {
  by_status: Record<string, number>;
  gate_block_rule_distribution: Record<string, number>;
  auto_eval_floors: Record<string, number>;
}

interface DriftAlert {
  metric: string; label: string; prev: number | null; now: number; delta: number | null;
  threshold: number; critical_threshold: number; severity: string; reasons: string[];
}

interface DriftReport {
  thresholds: Record<string, { label: string; direction: string; warn: number; critical: number }>;
  latest_alerts: DriftAlert[];
  alert_summary: { total: number; critical: number; warn: number };
  has_nightly_history: boolean;
}

const GATE_RULE_LABELS: Record<string, string> = {
  evidence_volume: '证据量不足', traceable_examples: '缺少可追溯样本', fix_specificity: '修复建议不具体',
  auto_eval_floor: '自动评估未达底线', known_pattern: '未知失败模式', no_duplicate_pending: '与待审提案重复',
  rejected_cooldown: '驳回冷却期', type_completeness: '类型完备性不足',
};

const EVAL_FLOOR_LABELS: Record<string, string> = {
  recall_at_5: '检索 Recall@5', citation_precision: '检索引用精确率', top1_hit_rate: '检索 Top1 命中率',
};


const EMPTY_LOGS: AutomationLog[] = [];
const EMPTY_PROPOSALS: EvolutionProposal[] = [];

async function fetchAutomationMain(): Promise<{ logs: AutomationLog[]; proposals: EvolutionProposal[] }> {
  const [logs, proposals] = await Promise.all([api.automationLogs(), api.automationProposals()]);
  return { logs, proposals };
}

interface GateDriftData {
  gateStats: GateStats | null;
  gateError: string;
  drift: DriftReport | null;
  driftError: string;
}

/** 门禁与漂移各自降级：单侧失败只出该侧友好错误，不阻塞另一侧（原 allSettled 口径）。 */
async function fetchGateDrift(): Promise<GateDriftData> {
  const [gateResult, driftResult] = await Promise.allSettled([
    automationFetch<GateStats>('/api/automation/proposals/gate-stats'),
    automationFetch<DriftReport>('/api/automation/drift'),
  ]);
  return {
    gateStats: gateResult.status === 'fulfilled' ? gateResult.value : null,
    gateError: gateResult.status === 'rejected' ? friendlyError(gateResult.reason, '门禁统计加载失败') : '',
    drift: driftResult.status === 'fulfilled' ? driftResult.value : null,
    driftError: driftResult.status === 'rejected' ? friendlyError(driftResult.reason, '漂移告警加载失败') : '',
  };
}

export default function AutomationPanel() {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState('all');

  const mainQuery = useQuery({ queryKey: ['automation', 'panel'], queryFn: fetchAutomationMain });
  const gateDriftQuery = useQuery({ queryKey: ['automation', 'gate-drift'], queryFn: fetchGateDrift });
  const logs = mainQuery.data?.logs ?? EMPTY_LOGS;
  const proposals = mainQuery.data?.proposals ?? EMPTY_PROPOSALS;
  const loading = mainQuery.isPending;
  const error = mainQuery.isError ? friendlyError(mainQuery.error, '自动化数据加载失败') : '';
  const gateStats = gateDriftQuery.data?.gateStats ?? null;
  const gateError = gateDriftQuery.data?.gateError ?? '';
  const drift = gateDriftQuery.data?.drift ?? null;
  const driftError = gateDriftQuery.data?.driftError ?? '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['automation', 'panel'] });
  const loadGateDrift = () => queryClient.invalidateQueries({ queryKey: ['automation', 'gate-drift'] });

  const switches = healthInfo?.automation?.switches ?? {};
  const automationEnabled = healthInfo?.automation?.enabled;
  const filteredLogs = useMemo(() => logs.filter((log) => statusFilter === 'all' || log.status === statusFilter), [logs, statusFilter]);
  const failedLogs = logs.filter((log) => ['failed', 'error'].includes(log.status));
  const pendingProposals = proposals.filter((proposal) => proposal.status === 'pending');

  // deep-placement：提案审批已迁移运营端「今日行动」，本页提案区只读展示状态。

  const logColumns: ColumnDef<AutomationLog, unknown>[] = [
    { accessorKey: 'task', header: '任务', cell: ({ row }) => <span className="font-medium">{row.original.task}</span> },
    { accessorKey: 'status', header: '状态', size: 100, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'started_at', header: '开始时间', size: 170, cell: ({ row }) => fmtTime(row.original.started_at) },
    { accessorKey: 'finished_at', header: '结束时间', size: 170, cell: ({ row }) => fmtTime(row.original.finished_at) },
    { accessorKey: 'detail', header: '详情', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{row.original.detail.slice(0, 220)}</span> },
  ];

  const proposalColumns: ColumnDef<EvolutionProposal, unknown>[] = [
    {
      accessorKey: 'title',
      header: '进化提案',
      size: 320,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.rationale.slice(0, 160)}</span>
        </span>
      ),
    },
    { accessorKey: 'eval_result', header: '自动评估', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{row.original.eval_result || '—'}</span> },
    { accessorKey: 'status', header: '状态', size: 100, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    {
      id: 'actions',
      header: '审批位置',
      size: 170,
      enableSorting: false,
      cell: ({ row }) => row.original.status === 'pending'
        ? <span className="text-sm text-muted-foreground">运营端今日行动</span>
        : row.original.status === 'gate_blocked'
          ? <span className="text-sm text-muted-foreground">门禁拦截，未进入审批</span>
          : <span className="text-sm text-muted-foreground">已处理</span>,
    },
  ];

  return (
    <PageShell
      title="自动化"
      kicker="AUTOMATION"
      subtitle="定时热点扫描、评估、数据源巡检与失败挖掘的开关与调度日志；进化提案审批已迁移运营端「今日行动」，本页只读查看提案状态。"
      description="定时热点扫描、评估、数据源巡检与失败挖掘的开关与调度日志；进化提案审批已迁移运营端「今日行动」，本页只读查看提案状态。"
      breadcrumb={['CommercePilot', '系统治理', '自动化']}
      workflow="查看开关与失败日志（0 步）→ 提案状态只读核对 → 审批在运营端今日行动完成"
      extra={<Button variant="outline" disabled={loading} onClick={() => { void load(); void loadGateDrift(); }}><RefreshCw /> 刷新自动化</Button>}
    >
      {loading ? <LoadingState label="正在加载自动化状态…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="自动化总开关" value={automationEnabled == null ? '暂未上报' : automationEnabled ? '已启用' : '未启用'} hint="由系统环境变量控制" tone={automationEnabled ? 'success' : 'warning'} />
            <MetricCard title="自动化日志" value={logs.length} suffix="条" hint={`失败 ${failedLogs.length} 条`} tone={failedLogs.length ? 'danger' : 'success'} />
            <MetricCard title="待审批提案" value={pendingProposals.length} hint="审批在运营端今日行动" tone={pendingProposals.length ? 'warning' : 'success'} />
            <MetricCard title="成功日志" value={logs.filter((log) => ['success', 'succeeded', 'ok'].includes(log.status)).length} hint="最近日志窗口内" tone="success" />
          </div>

          <SectionCard title="自动化开关" description="开关由系统环境变量控制；页面只读展示，避免误改生产配置" className="mt-8">
            <div className="grid gap-3 md:grid-cols-2">
              {AUTOMATION_SWITCHES.map((item) => {
                const on = switches[item.key];
                return (
                  <div key={item.key} className="bx-card flex items-start justify-between gap-4 p-6">
                    <div>
                      <p className="font-medium">{item.label}</p>
                      <p className="mt-1 text-sm leading-6 text-muted-foreground">{item.desc}</p>
                      <p className="mt-2 text-xs text-muted-foreground">配置项：{item.env}</p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-2">
                      <Switch checked={!!on} disabled aria-label={item.label} />
                      <Badge variant={on == null ? 'muted' : on ? 'success' : 'warning'}>{on == null ? '暂未上报' : on ? '已开启' : '已关闭'}</Badge>
                    </div>
                  </div>
                );
              })}
            </div>
          </SectionCard>

          <div className="mt-8 grid gap-5 xl:grid-cols-3">
            <SectionCard title="运行日志" description="按状态筛选失败任务并查看详情" className="xl:col-span-2">
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <Select value={statusFilter} onValueChange={setStatusFilter}>
                  <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部状态</SelectItem>
                    <SelectItem value="success">成功</SelectItem>
                    <SelectItem value="failed">失败</SelectItem>
                    <SelectItem value="running">运行中</SelectItem>
                    <SelectItem value="pending">待执行</SelectItem>
                  </SelectContent>
                </Select>
                <span className="text-sm text-muted-foreground">筛选后 {filteredLogs.length} 条</span>
              </div>
              {filteredLogs.length ? (
                <DataTable
                  columns={logColumns}
                  data={filteredLogs}
                  getRowId={(row, index) => `${row.task}-${row.started_at}-${index}`}
                  searchPlaceholder="搜索任务/详情…"
                  pageSize={10}
                  totalLabel="条日志"
                  renderExpanded={(log) => <pre className="markdown-report rounded-md bg-card p-3 text-xs">{log.detail}</pre>}
                />
              ) : logs.length ? <EmptyState compact title="没有符合筛选条件的自动化日志" description="试试切换到全部状态查看。" action={{ label: '清除筛选', onClick: () => setStatusFilter('all') }} /> : <EmptyState compact title="暂无自动化日志" description="自动化任务运行后，这里会记录调度与失败日志。" />}
            </SectionCard>

            <SectionCard title="进化提案（只读）" description="失败挖掘生成的改进建议；审批已迁移运营端「今日行动」，本页只读查看状态">
              <div className="mb-3 rounded-lg border border-info-border bg-info-subtle p-3 text-sm leading-6 text-accent-foreground">
                提案批准/驳回在运营端「今日行动 → 自动化提案审批」完成；本页保留任务开关与调度日志治理。
              </div>
              {proposals.length ? (
                <DataTable columns={proposalColumns} data={proposals} getRowId={(row) => row.id} searchPlaceholder="搜索提案…" pageSize={8} totalLabel="个提案" />
              ) : <EmptyState compact title="暂无进化提案" description="失败挖掘产生改进建议后，这里会只读展示提案状态；审批在运营端今日行动完成。" />}
            </SectionCard>
          </div>

          <div className="mt-8 grid gap-5 xl:grid-cols-2">
            <SectionCard title="提案门禁统计" description="提案须通过质量门禁才进入审批；被拦截的提案不会出现在运营端待办中">
              {gateError ? <ErrorState text={gateError} onRetry={() => void loadGateDrift()} /> : !gateStats ? (
                <LoadingState label="正在加载门禁统计…" variant="list" />
              ) : (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {(['pending', 'approved', 'rejected', 'gate_blocked'] as const).map((status) => (
                      <div key={status} className="rounded-xl border p-4 text-center">
                        <p className="text-xl font-semibold tabular-nums">{gateStats.by_status[status] ?? 0}</p>
                        <p className="mt-1"><StatusBadge status={status} /></p>
                      </div>
                    ))}
                  </div>
                  {Object.keys(gateStats.gate_block_rule_distribution).length ? (
                    <div>
                      <p className="mb-2 text-sm font-medium">拦截规则分布</p>
                      <ul className="space-y-1.5">
                        {Object.entries(gateStats.gate_block_rule_distribution).sort((a, b) => b[1] - a[1]).map(([rule, count]) => (
                          <li key={rule} className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
                            <span>{GATE_RULE_LABELS[rule] ?? '其他门禁规则'}</span>
                            <Badge variant="danger">{count} 次</Badge>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : (
                    <EmptyState compact title="暂无门禁拦截记录" description="提案全部通过质量门禁，或尚无提案产生拦截。" />
                  )}
                  <p className="text-xs leading-5 text-muted-foreground">
                    自动评估底线：{Object.entries(gateStats.auto_eval_floors).map(([key, value]) => `${EVAL_FLOOR_LABELS[key] ?? key} ≥ ${value}`).join(' · ') || '—'}。低于底线的提案会被门禁拦截。
                  </p>
                </div>
              )}
            </SectionCard>

            <SectionCard title="指标漂移告警" description="夜间评估逐指标与上一轮对比；下降超过阈值时告警，连续两轮警告升级为严重">
              {driftError ? <ErrorState text={driftError} onRetry={() => void loadGateDrift()} /> : !drift ? (
                <LoadingState label="正在加载漂移告警…" variant="list" />
              ) : (
                <div className="space-y-4">
                  {!drift.has_nightly_history ? (
                    <EmptyState compact title="暂无夜间评估历史" description="漂移检测基于夜间评估指标与上一轮对比；首次夜间评估完成后，这里会展示告警结果。" />
                  ) : drift.latest_alerts.length ? (
                    <>
                      <div className="flex flex-wrap gap-2 text-sm">
                        <Badge variant="danger">严重 {drift.alert_summary.critical}</Badge>
                        <Badge variant="warning">警告 {drift.alert_summary.warn}</Badge>
                        <span className="text-muted-foreground">共 {drift.alert_summary.total} 项指标触发漂移</span>
                      </div>
                      <ul className="space-y-2">
                        {drift.latest_alerts.map((alert) => (
                          <li key={alert.metric} className="rounded-md border p-3 text-sm">
                            <span className="flex flex-wrap items-center gap-2">
                              <Badge variant={alert.severity === 'critical' ? 'danger' : 'warning'}>{alert.severity === 'critical' ? '严重' : '警告'}</Badge>
                              <span className="font-medium">{alert.label}</span>
                              <span className="tabular-nums text-muted-foreground">{alert.prev == null ? '—' : alert.prev.toFixed(3)} → {alert.now.toFixed(3)}{alert.delta != null ? `（变化 ${alert.delta > 0 ? '+' : ''}${alert.delta.toFixed(3)}）` : ''}</span>
                            </span>
                            {alert.reasons.length > 0 && <span className="mt-1 block text-xs leading-5 text-muted-foreground">{alert.reasons.join('；')}</span>}
                          </li>
                        ))}
                      </ul>
                    </>
                  ) : (
                    <EmptyState compact title="最近一轮未触发漂移告警" description="全部监测指标均在阈值内；下一轮夜间评估后自动复检。" />
                  )}
                  <div>
                    <p className="mb-2 text-sm font-medium">监测阈值</p>
                    <ul className="space-y-1.5">
                      {Object.entries(drift.thresholds).map(([key, rule]) => (
                        <li key={key} className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-sm">
                          <span>{rule.label}</span>
                          <span className="tabular-nums text-muted-foreground">下降 ≥ {rule.warn} 警告 · ≥ {rule.critical} 严重</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}
            </SectionCard>
          </div>
        </>
      )}
    </PageShell>
  );
}
