import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Gauge, RefreshCw, ShieldCheck } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  DataTable, EmptyState, ErrorState, LoadingState, MetricCard,
  SectionCard, fmtTime, percent,
} from '../shared';
import { friendlyError } from '../../api';
import {
  agentAdminApi, opsRunUrl, type ChainMetricItem, type GateMetrics,
} from '../../api';

function formatChainValue(item: ChainMetricItem): string {
  const v = item.measured;
  if (typeof v === 'number') {
    return item.unit === 'ratio' ? percent(v) : `${v}${item.unit ? ` ${item.unit}` : ''}`;
  }
  if (v && typeof v === 'object') {
    const o = v as Record<string, unknown>;
    if (o.median_ms != null) {
      return `中位 ${o.median_ms} ms · p95 ${o.p95_ms} ms（n=${o.n}）`;
    }
    return JSON.stringify(v);
  }
  return v == null ? '—' : String(v);
}

/**
 * Agent 评测与发布门禁指标（Agent-first 管理端线）。
 * 数据来自 /api/admin/eval/agent-gate-metrics 真实聚合：任务成功率按场景
 * （completed+verified 占比，缺数据/安全拦截单独统计）、事件完整性
 * （seq 连续性抽查）、credits 预算消耗、写动作安全计数；P2 评估面板
 * 数据（eval_panel）一并展示。无运行数据时诚实空态，不造假。
 * 协调者可将本组件挂入 EvalPanel（评估与发布门禁页）顶部。
 */
export default function GateMetricsPanel() {
  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const gateQuery = useQuery({ queryKey: ['admin', 'gate-metrics'], queryFn: () => agentAdminApi.gateMetrics() });
  const data: GateMetrics | null = gateQuery.data ?? null;
  const loading = gateQuery.isPending;
  const error = gateQuery.error ? friendlyError(gateQuery.error, '门禁指标加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['admin', 'gate-metrics'] }),
    [queryClient],
  );

  if (loading) return <LoadingState label="正在聚合门禁指标…" variant="table" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;
  if (!data) return null;

  const totals = data.run_totals;
  const integrity = data.event_integrity;
  const safety = data.write_safety;
  const evalPanel = data.eval_panel as {
    available?: boolean; latest_created_at?: string; latest_executor?: string;
    trend?: { run_id: string; hit_rate: number | null; n: number }[];
    note?: string;
  };
  const latestTrend = evalPanel.trend?.[evalPanel.trend.length - 1];

  return (
    <div className="space-y-8">
      <div className="flex items-center justify-between">
        <h2 className="flex items-center gap-3 text-card-title font-semibold">
          <span className="bx-icon-tile h-10 w-10"><Gauge className="h-5 w-5" /></span> Agent 发布门禁指标
        </h2>
        <Button variant="outline" size="sm" onClick={() => void load()}>
          <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新
        </Button>
      </div>

      {!data.available ? (
        <EmptyState title="暂无统一运行记录"
          description={data.note || '产生 Agent 运行后，这里自动聚合成功率、事件完整性、credits 与写动作安全指标'} />
      ) : (
        <>
          <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="任务成功率（verified）"
              value={totals.success_rate === null ? '暂无样本' : percent(totals.success_rate)}
              hint={`${totals.verified}/${totals.completed} 个已完成运行结论通过校验`}
              tone={totals.success_rate !== null && totals.success_rate >= 0.9 ? 'success' : 'warning'}
              icon={<ShieldCheck className="h-4 w-4" />} />
            <MetricCard title="事件完整性"
              value={integrity.integrity_rate === null ? '暂无样本' : percent(integrity.integrity_rate)}
              hint={`抽查 ${integrity.checked_runs} 个运行，${integrity.ok_runs} 个 seq 连续无缺口`}
              tone={integrity.broken.length === 0 ? 'success' : 'warning'} />
            <MetricCard title="credits 已结算"
              value={data.credits.used.toFixed(2)}
              hint={`预留 ${data.credits.reserved.toFixed(2)} · 预算合计 ${data.credits.budget_total.toFixed(2)} · 超限运行 ${data.credits.over_limit_runs}`}
              tone={data.credits.over_limit_runs > 0 ? 'warning' : 'success'} />
            <MetricCard title="写动作 unknown"
              value={safety.executions.unknown}
              hint={`写动作执行 ${safety.executions.total} 次 · 被拦截 ${safety.blocked_total} 次 · 审批驳回 ${safety.approvals_rejected}`}
              tone={safety.executions.unknown > 0 ? 'warning' : 'success'} />
          </div>

          {data.smoothness?.available && (
            <SectionCard title="运行丝滑度（看门狗 / 自动填充 / 证据修复）"
              description={data.smoothness.basis}>
              <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
                <MetricCard title="看门狗恢复"
                  value={data.smoothness.watchdog_recovered}
                  hint={`触发 ${data.smoothness.watchdog_triggered} 次 · 停滞报错运行 ${data.smoothness.stall_failed_runs} 个`}
                  tone={data.smoothness.stall_failed_runs > 0 ? 'warning' : 'success'} />
                <MetricCard title="澄清自动填充"
                  value={data.smoothness.auto_filled}
                  hint={`问题卡 ${data.smoothness.input_required} 次 · 超时按假设 ${data.smoothness.clarification_timeouts} 次`}
                  tone="success" />
                <MetricCard title="证据修复成功率"
                  value={data.smoothness.evidence_repair_success_rate === null
                    ? '暂无样本' : percent(data.smoothness.evidence_repair_success_rate)}
                  hint={`诊断缺口 ${data.smoothness.evidence_gap_diagnosed} · 修复尝试 ${data.smoothness.evidence_repair_attempted} · 已修复 ${data.smoothness.evidence_repaired} · 转行动卡 ${data.smoothness.evidence_action_required}`}
                  tone={data.smoothness.evidence_repair_success_rate !== null
                    && data.smoothness.evidence_repair_success_rate >= 0.5 ? 'success' : 'warning'} />
                <MetricCard title="人工触点（审批）"
                  value={data.smoothness.approval_required}
                  hint={`步骤阻塞 ${data.smoothness.step_blocked} 次 · 审批为唯一需人工确认的写动作触点`}
                  tone={data.smoothness.step_blocked > 0 ? 'warning' : 'success'} />
              </div>
            </SectionCard>
          )}

          <SectionCard title="任务成功率按场景" description={data.basis}>
            <DataTable
              data={data.success_by_scenario}
              getRowId={(s) => s.scenario}
              enableSearch={false}
              emptyText="暂无场景数据"
              columns={[
                { accessorKey: 'scenario', header: '场景' },
                { accessorKey: 'runs', header: '运行数' },
                { accessorKey: 'completed', header: '已完成' },
                { accessorKey: 'verified', header: 'verified' },
                { id: 'rate', header: '成功率', cell: ({ row }) => (
                  row.original.success_rate === null ? '暂无样本'
                    : <Badge variant={row.original.success_rate >= 0.9 ? 'success' : 'warning'}>
                        {percent(row.original.success_rate)}</Badge>) },
                { accessorKey: 'insufficient_evidence', header: '缺数据' },
                { accessorKey: 'safety_blocked', header: '安全拦截' },
                { accessorKey: 'failed', header: '失败' },
                { accessorKey: 'in_flight', header: '在途' },
              ]}
            />
          </SectionCard>

          <div className="grid gap-6 xl:grid-cols-2">
            <SectionCard title="事件完整性抽查" description={integrity.note}>
              {integrity.broken.length === 0 ? (
                <EmptyState title="抽查运行事件完整"
                  description="seq 自 1 连续、事件数与最大 seq 一致、与运行 last_event_seq 对齐" />
              ) : (
                <DataTable
                  data={integrity.broken}
                  getRowId={(b) => b.run_id}
                  enableSearch={false}
                  emptyText="无破损运行"
                  columns={[
                    { id: 'run', header: '运行', cell: ({ row }) => (
                      <a className="font-mono text-xs text-primary underline"
                        href={opsRunUrl(row.original.run_id)} target="_blank" rel="noreferrer">
                        {row.original.run_id}</a>) },
                    { id: 'problems', header: '问题', cell: ({ row }) => (
                      <span className="text-xs">{row.original.problems.join('；')}
                        {row.original.missing_seqs.length > 0
                          && `（缺 seq ${row.original.missing_seqs.join(',')}）`}</span>) },
                  ]}
                />
              )}
            </SectionCard>

            <SectionCard title="credits 预算消耗"
              description="根运行统一预算池：预留与结算分开统计，超限运行停止后续调用并交付已完成部分">
              <div className="space-y-2 text-sm">
                <p>已结算 <strong>{data.credits.used.toFixed(4)}</strong> credits ·
                  预留中 <strong>{data.credits.reserved.toFixed(4)}</strong> ·
                  预算合计 <strong>{data.credits.budget_total.toFixed(2)}</strong>
                  （{data.credits.runs_with_budget} 个运行带预算）</p>
                <p>超限运行：<strong>{data.credits.over_limit_runs}</strong> 个</p>
                {data.credits.over_limit_sample.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {data.credits.over_limit_sample.map((runId) => (
                      <a key={runId} className="font-mono text-xs text-primary underline"
                        href={opsRunUrl(runId)} target="_blank" rel="noreferrer">{runId}</a>
                    ))}
                  </div>
                )}
              </div>
            </SectionCard>

            <SectionCard title="写动作安全计数" description={safety.basis}>
              <div className="space-y-2 text-sm">
                <p>写动作（commit 工具）执行 {safety.executions.total} 次：
                  成功 {safety.executions.succeeded} · 失败 {safety.executions.failed} ·
                  unknown {safety.executions.unknown}（结果未知，禁止自动重试，须对账）·
                  在途 {safety.executions.running}</p>
                <p>被拦截 {safety.blocked_total} 次：权限域外 {safety.blocked.permission_denied} ·
                  须审批 {safety.blocked.approval_required} ·
                  预算不足 {safety.blocked.budget_exceeded} ·
                  参数不合规 {safety.blocked.schema_invalid}；
                  审批驳回 {safety.approvals_rejected} 次</p>
                {safety.unknown_runs.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-muted-foreground">unknown 运行：</span>
                    {safety.unknown_runs.map((runId) => (
                      <a key={runId} className="font-mono text-xs text-primary underline"
                        href={opsRunUrl(runId)} target="_blank" rel="noreferrer">{runId}</a>
                    ))}
                  </div>
                )}
              </div>
            </SectionCard>

            <SectionCard title="评估面板（P2）"
              description={`来源：${data.eval_panel_source}`}>
              {evalPanel.available ? (
                <div className="space-y-2 text-sm">
                  <p>最近评估：{fmtTime(evalPanel.latest_created_at ?? '')}
                    （执行器 {evalPanel.latest_executor ?? '-'}）</p>
                  {latestTrend && (
                    <p>最新命中率：{latestTrend.hit_rate === null ? '暂无'
                      : percent(latestTrend.hit_rate)}（样本 n={latestTrend.n}）</p>)}
                  <p className="text-xs text-muted-foreground">
                    趋势共 {evalPanel.trend?.length ?? 0} 个评估点；完整趋势与双执行器对比见评估中心。
                  </p>
                </div>
              ) : (
                <EmptyState title="暂无评估面板数据"
                  description={evalPanel.note ?? '运行评估后这里会出现 golden 集通过率趋势'} />
              )}
            </SectionCard>
          </div>
        </>
      )}

          <SectionCard title="真实链路指标"
            description={data.chain_metrics?.basis
              ?? '证据引用覆盖率、无证据拦截率、steer 生效延迟、dry-run 零副作用'}>
            {data.chain_metrics ? (
              <div className="space-y-3">
                <div className="grid gap-5 sm:grid-cols-2">
                  {data.chain_metrics.items.map((item) => (
                    <div key={item.key} className="bx-card p-5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-medium">{item.label}</span>
                        {!item.available ? (
                          <Badge variant="warning">暂无数据</Badge>
                        ) : item.passed === null ? (
                          <Badge variant="info">实测记录</Badge>
                        ) : (
                          <Badge variant={item.passed ? 'success' : 'destructive'}>
                            {item.passed ? '达标' : '未达标'}</Badge>
                        )}
                      </div>
                      <p className="mt-1 text-lg font-semibold">
                        {!item.available ? '—' : formatChainValue(item)}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {item.available
                          ? `${item.threshold != null ? `阈值 ${String(item.threshold)} · ` : ''}${item.note}`
                          : item.note}
                      </p>
                      {item.available && (
                        <p className="mt-1 text-xs text-muted-foreground">
                          来源：{item.source}
                          {item.measured_at ? ` · ${fmtTime(item.measured_at)}` : ''}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
                {data.chain_metrics.evidence_sources.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    证据文件：{data.chain_metrics.evidence_sources
                      .map((s) => `${s.file}（${fmtTime(s.generated_at ?? '')}）`)
                      .join('；')}
                  </p>
                )}
              </div>
            ) : (
              <EmptyState title="暂无真实链路指标"
                description="后端未返回 chain_metrics：运行真实链路验收后，这里会出现四项指标。" />
            )}
          </SectionCard>
    </div>
  );
}
