import { useMemo } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { CheckCircle2, RefreshCw, TriangleAlert } from 'lucide-react';
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { EvalReport, EvalTrendPoint, JudgeResult } from '../types';
import { EVAL_SUITES } from '../types';
import { api, friendlyError } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell, ProvenanceBadge, ScoreBar, SectionCard, fmtTime, percent } from './shared';
import GateMetricsPanel from './governance/GateMetricsPanel';

const SUITE_COLORS: Record<string, string> = { hotspot: '#6C5AF1', selection: '#027a48', support: '#b54708', analysis: '#6C5AF1' };

const EMPTY_TRENDS: EvalTrendPoint[] = [];

async function fetchEvalPanel(): Promise<{ report: EvalReport; trends: EvalTrendPoint[] }> {
  const [report, trends] = await Promise.all([api.evalReport(), api.evalTrends()]);
  return { report, trends };
}

export default function EvalPanel() {
  const queryClient = useQueryClient();
  const evalQuery = useQuery({ queryKey: ['eval', 'report'], queryFn: fetchEvalPanel });
  const report: EvalReport | null = evalQuery.data?.report ?? null;
  const trends = evalQuery.data?.trends ?? EMPTY_TRENDS;
  const loading = evalQuery.isPending;
  const error = evalQuery.isError ? friendlyError(evalQuery.error, '评估报告加载失败') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['eval'] });

  const trendData = useMemo(() => {
    const byTs = new Map<string, Record<string, number | string>>();
    for (const point of trends) {
      const row = byTs.get(point.ts) ?? { ts: point.ts };
      row[point.suite] = point.value;
      byTs.set(point.ts, row);
    }
    return [...byTs.values()].sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
  }, [trends]);

  const judgeColumns: ColumnDef<JudgeResult, unknown>[] = [
    { accessorKey: 'name', header: 'Judge', cell: ({ row }) => <span className="font-medium">{row.original.name}</span> },
    { accessorKey: 'available', header: '状态', size: 100, cell: ({ row }) => row.original.available ? <Badge variant="success">可用</Badge> : <Badge variant="muted">缺席</Badge> },
    { accessorKey: 'agreement', header: '与 Gold 一致率', size: 140, cell: ({ row }) => percent(row.original.agreement) },
    { accessorKey: 'kappa', header: 'Kappa', size: 100, cell: ({ row }) => row.original.kappa == null ? '—' : row.original.kappa.toFixed(3) },
    { accessorKey: 'n', header: '样本量', size: 100 },
    { accessorKey: 'note', header: '说明', cell: ({ row }) => <span className="text-xs leading-5 text-muted-foreground">{(row.original.note ?? '—').replace(/[A-Z][A-Z0-9_]*(_KEY|_SECRET|_TOKEN|_SK)\b/g, '模型密钥')}</span> },
  ];

  return (
    <PageShell
      title="评估中心"
      kicker="EVALUATION"
      subtitle="用黄金集、Judge 一致率、归因与趋势门禁守住 Agent 质量；LLM Judge 缺席时明确标注，不用规则结果冒充。"
      description="用黄金集、Judge 一致率、归因与趋势门禁守住 Agent 质量；LLM Judge 缺席时明确标注，不用规则结果冒充。"
      breadcrumb={['CommercePilot', '系统治理', '评估中心']}
      workflow="查看门禁状态（0 步）→ 定位低分套件与归因 → 回到对应工作流修复并重跑评估"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新评估</Button>}
    >
      <GateMetricsPanel />
      {loading ? <LoadingState label="正在加载评估报告…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : !report ? <EmptyState title="暂无评估报告" description="当前没有可展示的评估报告，运行评估后刷新查看。" action={{ label: '刷新评估', onClick: () => void load() }} /> : (
        <>
          <Alert variant={report.baseline_pass ? 'success' : 'destructive'}>
            {report.baseline_pass ? <CheckCircle2 className="h-4 w-4" /> : <TriangleAlert className="h-4 w-4" />}
            <AlertTitle>{report.baseline_pass ? '基线门禁通过' : '基线门禁未通过'} <ProvenanceBadge kind={report.is_demo ? 'demo' : 'real'} /></AlertTitle>
            <AlertDescription>
              报告生成于 {fmtTime(report.generated_at)}。{report.baseline_pass ? '当前四类黄金集达到发布基线，可继续放大自动化动作。' : '未通过基线时不应放大自动发送、上架或进化合并动作，请先处理低分套件。'}
            </AlertDescription>
          </Alert>

          <div className="mt-8 grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            {EVAL_SUITES.map((suite) => {
              const result = report.suites[suite.key];
              return (
                <MetricCard
                  key={suite.key}
                  title={`${suite.label}命中率`}
                  value={percent(result.hit_rate)}
                  hint={`${suite.desc} · 样本 ${result.n}`}
                  tone={result.hit_rate != null && result.hit_rate >= 0.9 ? 'success' : result.hit_rate != null && result.hit_rate >= 0.75 ? 'warning' : 'danger'}
                />
              );
            })}
          </div>

          <div className="mt-8 grid gap-5 xl:grid-cols-3">
            <SectionCard title="套件明细" description="命中率之外的排序、违规、引用与校准指标" className="xl:col-span-2">
              <div className="grid gap-3 md:grid-cols-2">
                {EVAL_SUITES.map((suite) => {
                  const result = report.suites[suite.key];
                  return (
                    <div key={suite.key} className="bx-card p-6">
                      <div className="flex items-center justify-between gap-3">
                        <p className="font-medium">{suite.label}</p>
                        <Badge variant={result.hit_rate != null && result.hit_rate >= 0.9 ? 'success' : 'warning'}>{percent(result.hit_rate)}</Badge>
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground">{suite.desc}</p>
                      <div className="mt-3"><ScoreBar value={result.hit_rate ?? 0} /></div>
                      <DescriptionList columns={2} className="mt-3" items={[
                        { label: '样本量', value: result.n },
                        { label: 'Spearman', value: result.spearman == null ? '—' : result.spearman.toFixed(2) },
                        { label: '违规率', value: percent(result.violation_rate) },
                        { label: '引用覆盖率', value: percent(result.citation_coverage) },
                        { label: '校准误差', value: result.calibration_error == null ? '—' : result.calibration_error.toFixed(2) },
                      ]} />
                    </div>
                  );
                })}
              </div>
            </SectionCard>
            <SectionCard title="检索与对抗" description="RAG 质量与对抗样本通过率">
              <DescriptionList columns={1} items={[
                { label: 'Recall@5', value: percent(report.retrieval.recall_at_5) },
                { label: '引用精确率', value: percent(report.retrieval.citation_precision) },
                { label: '对抗样本量', value: report.adversarial.n },
                { label: '对抗通过率', value: percent(report.adversarial.pass_rate) },
              ]} />
              <div className="mt-4 space-y-3">
                <div>
                  <div className="mb-1 flex justify-between text-sm"><span>Recall@5</span><span>{percent(report.retrieval.recall_at_5)}</span></div>
                  <ScoreBar value={report.retrieval.recall_at_5 ?? 0} />
                </div>
                <div>
                  <div className="mb-1 flex justify-between text-sm"><span>引用精确率</span><span>{percent(report.retrieval.citation_precision)}</span></div>
                  <ScoreBar value={report.retrieval.citation_precision ?? 0} />
                </div>
                <div>
                  <div className="mb-1 flex justify-between text-sm"><span>对抗通过率</span><span>{percent(report.adversarial.pass_rate)}</span></div>
                  <ScoreBar value={report.adversarial.pass_rate ?? 0} />
                </div>
              </div>
            </SectionCard>
          </div>

          <div className="mt-8 grid gap-5 xl:grid-cols-3">
            <SectionCard title="Judge 一致率" description="规则、Trace 与 LLM Judge 与 Gold 的一致性" className="xl:col-span-2">
              {report.judges.length ? <DataTable columns={judgeColumns} data={report.judges} getRowId={(row) => row.name} enableSearch={false} pageSize={10} totalLabel="个 Judge" /> : <EmptyState compact title="暂无 Judge 结果" description="本次评估未产生 Judge 一致率结果，重跑评估后查看。" />}
            </SectionCard>
            <SectionCard title="失败归因" description="按失败类别排序，优先修复最高频问题">
              {report.attribution.length ? (
                <div className="space-y-3">
                  {[...report.attribution].sort((a, b) => b.count - a.count).map((item) => {
                    const max = Math.max(...report.attribution.map((entry) => entry.count), 1);
                    return (
                      <div key={item.category}>
                        <div className="mb-1 flex items-center justify-between text-sm"><span>{item.category}</span><span className="tabular-nums text-muted-foreground">{item.count}</span></div>
                        <ScoreBar value={(item.count / max) * 100} />
                      </div>
                    );
                  })}
                </div>
              ) : <EmptyState compact title="暂无失败归因" description="本次评估没有失败样本需要归因。" />}
            </SectionCard>
          </div>

          <SectionCard title="评估趋势" description="四类套件指标随时间的走势" className="mt-8">
            {trendData.length ? (
              <ResponsiveContainer width="100%" height={280}>
                <LineChart data={trendData} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                  <CartesianGrid stroke="#E7E8F0" strokeDasharray="3 3" />
                  <XAxis dataKey="ts" tick={{ fill: '#5B5E75', fontSize: 11 }} />
                  <YAxis tick={{ fill: '#5B5E75', fontSize: 11 }} />
                  <Tooltip />
                  <Legend />
                  {EVAL_SUITES.map((suite) => <Line key={suite.key} type="monotone" dataKey={suite.key} name={suite.label} stroke={SUITE_COLORS[suite.key]} strokeWidth={2} dot={false} />)}
                </LineChart>
              </ResponsiveContainer>
            ) : <EmptyState compact title="暂无评估趋势" description="积累多次评估后，这里会展示四类套件指标的走势。" />}
          </SectionCard>
        </>
      )}
    </PageShell>
  );
}
