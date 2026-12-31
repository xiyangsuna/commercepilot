import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { api } from '../../api';
import type { AttributionAggregate, AttributionCandidate, AttributionDetail, AttributionItem } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, DescriptionList, EmptyState, SectionCard, fmtTime, percent } from '../shared';

// E4 失败归因视图：分布 / 列表 / 单条详情（信号+证据引用+回放时间线）/
// 回流 golden 候选。默认白色背景（用户定版：深色仅可选主题，不得为默认），
// 组件显式 bg-white，不依赖全局主题；友好呈现，零裸 JSON。

const CATEGORY_TONE: Record<string, string> = {
  intent: 'bg-violet-100 text-violet-800',
  decomposition: 'bg-indigo-100 text-indigo-800',
  tool: 'bg-rose-100 text-rose-800',
  evidence: 'bg-amber-100 text-amber-800',
  conclusion: 'bg-sky-100 text-sky-800',
  unknown: 'bg-slate-100 text-slate-700',
};

const SIGNAL_LABELS: Record<string, string> = {
  run_status: '运行状态',
  result_quality: '结论质量',
  stop_reason: '终止原因',
  event_count: '事件数',
  tool_calls: '工具调用',
  tool_errors: '工具失败',
  tool_error_rate: '工具错误率',
  evidence_count: '证据条数',
  cited_count: '结论引用证据',
  missing_count: '声明缺口',
  gap_diagnosed: '缺口诊断事件',
  critic_rejected: 'Critic 打回',
  invalid_refs: '无效引用',
  approvals_rejected: '审批驳回',
  approvals_expired: '审批过期',
  budget_tripped: '预算熔断',
  credits: '消耗 credits',
  hallucination_rate: '幻觉率近似',
};

function signalText(_key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'boolean') return value ? '是' : '否';
  return String(value);
}

const EMPTY_CANDIDATES: AttributionCandidate[] = [];

export function AttributionPanel() {
  const [category, setCategory] = useState('');
  const [genBusy, setGenBusy] = useState(false);
  const [notice, setNotice] = useState('');

  // 批 6：拉取改 react-query（聚合 key 带分类参数；原口径：接口失败保留上次数据、
  // 页面不抛原始异常——query 失败时 data 保持上次缓存值，呈现不变）。
  const queryClient = useQueryClient();
  const attrQuery = useQuery({
    queryKey: ['admin', 'attribution', category],
    queryFn: async () => {
      const [a, c] = await Promise.all([
        api.attributionAggregate(50, category),
        api.attributionCandidates(20),
      ]);
      return { agg: a, candidates: c.items, candidateTotal: c.total };
    },
  });
  const agg: AttributionAggregate | null = attrQuery.data?.agg ?? null;
  const candidates: AttributionCandidate[] = attrQuery.data?.candidates ?? EMPTY_CANDIDATES;
  const candidateTotal = attrQuery.data?.candidateTotal ?? 0;
  const loading = attrQuery.isFetching;

  const load = useCallback(
    (_cat: string) => queryClient.invalidateQueries({ queryKey: ['admin', 'attribution'] }),
    [queryClient],
  );

  // 归因详情：点击后启用的 query（key 带 run_id）；失败在 queryFn 内承接为 failed 标记 → 友好提示。
  const [detailRunId, setDetailRunId] = useState('');
  const detailQuery = useQuery({
    queryKey: ['admin', 'attribution-detail', detailRunId],
    queryFn: async (): Promise<{ detail: AttributionDetail | null; failed: boolean }> => {
      try {
        return { detail: await api.attributionDetail(detailRunId), failed: false };
      } catch {
        return { detail: null, failed: true };
      }
    },
    enabled: Boolean(detailRunId),
  });
  const [detail, setDetail] = useState<AttributionDetail | null>(null);
  const detailLoading = Boolean(detailRunId) && detailQuery.isFetching;
  useEffect(() => {
    if (!detailQuery.data) return;
    if (detailQuery.data.failed) setNotice('归因详情加载失败，请稍后重试。');
    else setDetail(detailQuery.data.detail);
  }, [detailQuery.data]);

  const openDetail = async (runId: string) => {
    if (runId === detailRunId) { await detailQuery.refetch(); return; }
    setDetailRunId(runId);
  };

  const generate = async (runIds?: string[]) => {
    setGenBusy(true);
    setNotice('');
    try {
      const r = await api.generateAttributionCandidates(runIds, 20);
      setNotice(`回流候选：新增 ${r.added_count} 条，已存在 ${r.existed_count} 条。${r.note}`);
      await load(category);
    } catch {
      setNotice('生成回流候选失败，请稍后重试。');
    } finally {
      setGenBusy(false);
    }
  };

  const columns: ColumnDef<AttributionItem, unknown>[] = [
    {
      accessorKey: 'run_id_short', header: '运行', size: 130,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.run_id_short}</span>
          <span className="block max-w-[220px] truncate text-xs text-muted-foreground" title={row.original.goal}>
            {row.original.goal || '—'}
          </span>
        </span>
      ),
    },
    {
      accessorKey: 'category_label', header: '根因环节', size: 110,
      cell: ({ row }) => (
        <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${CATEGORY_TONE[row.original.category] ?? CATEGORY_TONE.unknown}`}>
          {row.original.category_label}
        </span>
      ),
    },
    {
      accessorKey: 'tag_labels', header: '标签', size: 150,
      cell: ({ row }) => row.original.tag_labels.length
        ? <span className="flex flex-wrap gap-1">{row.original.tag_labels.map((t) => <Badge key={t} variant="warning">{t}</Badge>)}</span>
        : '—',
    },
    {
      accessorKey: 'result_quality', header: '状态/质量', size: 130,
      cell: ({ row }) => `${row.original.run_status} / ${row.original.result_quality || '—'}`,
    },
    {
      accessorKey: 'confidence', header: '置信度', size: 80,
      cell: ({ row }) => percent(row.original.confidence),
    },
    {
      accessorKey: 'basis', header: '根因说明',
      cell: ({ row }) => <span className="text-sm leading-5">{row.original.basis}</span>,
    },
    {
      id: 'actions', header: '操作', size: 170, enableSorting: false,
      cell: ({ row }) => (
        <span className="flex gap-1.5">
          <Button size="sm" variant="outline" disabled={detailLoading}
            onClick={() => void openDetail(row.original.run_id)}>
            详情/回放
          </Button>
          <Button size="sm" variant="outline" disabled={genBusy || row.original.candidate_generated}
            onClick={() => void generate([row.original.run_id])}>
            {row.original.candidate_generated ? '已回流' : '生成候选'}
          </Button>
        </span>
      ),
    },
  ];

  return (
    <SectionCard
      title="失败归因（E4）"
      description="失败/低分运行自动定位根因环节（意图/拆解/工具/证据/结论），归因样本一键回流 golden 候选待人工审核"
      className="bg-white"
      extra={(
        <>
          <Button size="sm" variant="outline" disabled={genBusy}
            onClick={() => void generate(undefined)}>
            {genBusy ? '生成中…' : '批量生成回流候选'}
          </Button>
          <Button size="sm" variant="outline" disabled={loading}
            onClick={() => void load(category)}>
            {loading ? '刷新中…' : '刷新归因'}
          </Button>
        </>
      )}
    >
      <div className="bg-white">
        {notice && (
          <p className="mb-3 rounded-lg border bg-white px-3 py-2 text-sm">{notice}</p>
        )}
        {agg ? (
          <>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {agg.distribution.map((d) => (
                <button
                  key={d.category}
                  type="button"
                  onClick={() => {
                    const next = category === d.category ? '' : d.category;
                    setCategory(next);
                    void load(next);
                  }}
                  className={`rounded-lg border bg-white px-3 py-2.5 text-left transition hover:border-primary/50 ${category === d.category ? 'border-primary ring-1 ring-primary/40' : ''}`}
                  title={d.desc}
                >
                  <span className="flex items-center justify-between">
                    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${CATEGORY_TONE[d.category] ?? CATEGORY_TONE.unknown}`}>
                      {d.label}环节
                    </span>
                    <span className="text-lg font-semibold">{d.count}</span>
                  </span>
                  <span className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-slate-100">
                    <span
                      className="block h-full rounded-full bg-primary"
                      style={{ width: `${Math.round((d.rate ?? 0) * 100)}%` }}
                    />
                  </span>
                  <span className="mt-1 block text-xs text-muted-foreground">
                    占已归因 {percent(d.rate)} · {d.desc}
                  </span>
                </button>
              ))}
            </div>
            <DescriptionList columns={2} className="mt-4" items={[
              { label: '已归因失败/低分运行', value: `${agg.total_attributed} 个（终态 codex 运行共 ${agg.terminal_codex_runs} 个）` },
              { label: '归因方式', value: agg.model.label },
              { label: '覆盖口径', value: agg.coverage_note },
              {
                label: '标签计数',
                value: agg.tag_counts.length
                  ? agg.tag_counts.map((t) => `${t.label} ${t.count}`).join(' · ')
                  : '暂无标签',
              },
            ]} />
            {agg.items.length > 0 ? (
              <div className="mt-4">
                <p className="mb-2 text-sm font-medium">
                  归因列表（共 {agg.items_total} 条，显示最近 {agg.items.length} 条）{category ? `（已筛选：${agg.distribution.find((d) => d.category === category)?.label ?? category}环节，点击分布卡取消）` : ''}
                </p>
                <DataTable
                  enableSearch={false}
                  pageSize={10}
                  data={agg.items}
                  getRowId={(row) => row.run_id}
                  totalLabel="条归因"
                  columns={columns}
                />
              </div>
            ) : (
              <EmptyState
                compact
                title="暂无失败/低分归因"
                description="终态运行出现 partial、失败、预算熔断或审批驳回后将自动归因落表；verified 干净运行不归因。"
              />
            )}
          </>
        ) : (
          <p className="text-sm text-muted-foreground">
            {loading ? '归因数据加载中…' : '归因数据暂未加载，可点击「刷新归因」。'}
          </p>
        )}

        {detail && (
          <div className="mt-4 rounded-lg border bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-semibold">
                归因详情 · {detail.run_id_short}
                <span className={`ml-2 inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${CATEGORY_TONE[detail.category] ?? CATEGORY_TONE.unknown}`}>
                  {detail.category_label}环节
                </span>
                {detail.tag_labels.map((t) => (
                  <Badge key={t} variant="warning" className="ml-1.5">{t}</Badge>
                ))}
              </p>
              <Button size="sm" variant="outline" onClick={() => setDetail(null)}>关闭详情</Button>
            </div>
            <p className="mt-2 text-sm leading-6">{detail.basis}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              置信度 {percent(detail.confidence)} · 标注方式 {detail.method === 'auto_model' ? '模型复核' : detail.method === 'manual' ? '人工标注' : '规则归因'}
              {' '}· 模型状态 {detail.model_status} · 更新于 {fmtTime(detail.updated_at)}
            </p>
            <div className="mt-3 grid gap-4 xl:grid-cols-2">
              <div>
                <p className="mb-2 text-sm font-medium">信号清单</p>
                <DescriptionList columns={2} items={Object.entries(SIGNAL_LABELS)
                  .filter(([k]) => detail.signals[k] !== undefined)
                  .map(([k, label]) => ({ label, value: signalText(k, detail.signals[k]) }))} />
                <p className="mb-2 mt-4 text-sm font-medium">证据引用</p>
                {detail.evidence_refs.length ? (
                  <ul className="space-y-1.5 text-sm">
                    {detail.evidence_refs.map((r, i) => (
                      <li key={i} className="rounded-md border bg-white px-2.5 py-1.5">
                        <span className="font-medium">{r.kind}</span>
                        <span className="text-muted-foreground"> = {signalText(r.kind, r.value)} · {r.note}</span>
                      </li>
                    ))}
                  </ul>
                ) : <p className="text-sm text-muted-foreground">无证据引用</p>}
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">
                  回放时间线（{detail.replay.timeline_count} 个 span）
                </p>
                <p className="mb-2 text-xs text-muted-foreground">{detail.replay.note}</p>
                <div className="max-h-80 space-y-1 overflow-y-auto pr-1">
                  {detail.replay.timeline.map((t) => (
                    <div key={t.seq} className="flex items-center justify-between gap-2 rounded-md border bg-white px-2.5 py-1.5 text-sm">
                      <span>
                        <span className="text-muted-foreground">#{t.seq}</span>{' '}
                        <span className="font-medium">{t.event_type}</span>
                        <span className="text-muted-foreground"> · {t.observation_type}</span>
                      </span>
                      <span className="shrink-0 text-xs text-muted-foreground">
                        {t.duration_ms != null ? `${t.duration_ms}ms · ` : ''}{fmtTime(t.created_at)}
                      </span>
                    </div>
                  ))}
                  {detail.replay.timeline.length === 0 && (
                    <p className="text-sm text-muted-foreground">
                      本地 trace 尚未生成（观测消费后可回放）。
                    </p>
                  )}
                </div>
                {Object.keys(detail.replay.scores).length > 0 && (
                  <>
                    <p className="mb-2 mt-4 text-sm font-medium">运行分数（scores）</p>
                    <DescriptionList columns={2} items={Object.entries(detail.replay.scores)
                      .map(([name, s]) => ({
                        label: name,
                        value: `${s.value}${s.comment ? `（${s.comment}）` : ''}`,
                      }))} />
                  </>
                )}
              </div>
            </div>
          </div>
        )}

        <div className="mt-4">
          <p className="mb-2 text-sm font-medium">
            回流 golden 候选（共 {candidateTotal} 条，待人工审核入集）
          </p>
          {candidates.length ? (
            <div className="space-y-2">
              {candidates.map((cand) => (
                <div key={cand.candidate_id} className="rounded-lg border bg-white px-3 py-2.5 text-sm">
                  <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${CATEGORY_TONE[cand.category] ?? CATEGORY_TONE.unknown}`}>
                    {cand.category_label}环节
                  </span>
                  <span className="ml-2 font-medium">{cand.goal || '（无目标文本）'}</span>
                  <span className="mt-1 block text-xs leading-5 text-muted-foreground">
                    来源运行 {cand.source_run_id.slice(0, 12)} · 期望：{cand.expected} · 状态：待审核
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              暂无回流候选；在归因列表点「生成候选」或上方「批量生成回流候选」。
            </p>
          )}
        </div>
      </div>
    </SectionCard>
  );
}
