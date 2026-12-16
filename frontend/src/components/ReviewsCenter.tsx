import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { ClipboardList, MessageSquareWarning, RefreshCw, Star, Upload, Wrench } from 'lucide-react';
import { friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, fmtTime, toast } from './shared';
import AgentHandoffBar from './AgentHandoffBar';

// ---- 评价管理本地接口封装：相对路径 + credentials。
// 协调者合并 api.ts 后可替换为 api.* 方法（签名见模块汇报）。
interface ReviewItem {
  id: number; platform: string; platform_label: string;
  product_name: string; product_id: string | null;
  rating: number | null; content: string; reviewed_at: string;
  buyer_nick: string; sentiment: string; sentiment_label: string;
  sentiment_basis: string; attribution: string; attribution_label: string;
  attribution_tags: { code: string; label: string; hits: string[] }[];
  status: string; status_label: string; created_at: string;
}
interface Distribution { code: string; label: string; count: number; share?: number }
interface ReviewList {
  items: ReviewItem[]; total: number;
  sentiment_distribution: Distribution[];
  attribution_distribution: Distribution[];
  status_distribution: Distribution[];
  avg_rating: number | null; notice: string | null;
}
interface ImportReport {
  total_rows: number; created: number; deduped: number;
  failed: { line: number; reason: string }[];
  fields_mapped: Record<string, string>;
}
interface ImproveAction { target: string; action: string; basis: string }
interface ImproveResult {
  review_id: number; needs_improvement: boolean; actions: ImproveAction[];
  attribution_label?: string; product_name?: string; notice: string;
  todo: { improvement_id: number; title: string; detail: string; priority: string; written_to: string; notice: string | null } | null;
}
interface Improvement {
  id: number; review_id: number; attribution: string; todo_title: string;
  todo_detail: string; status: string; created_at: string;
}

async function p1Fetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[reviews] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[reviews] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

const reviewsApi = {
  list: (q: { platform: string; sentiment: string; attribution: string; status: string; keyword: string }) =>
    p1Fetch<ReviewList>(`/api/reviews?platform=${encodeURIComponent(q.platform)}&sentiment=${q.sentiment}&attribution=${q.attribution}&status=${q.status}&keyword=${encodeURIComponent(q.keyword)}`),
  importCsv: (csvText: string) =>
    p1Fetch<ImportReport>('/api/reviews/import', { method: 'POST', body: JSON.stringify({ csv_text: csvText }) }),
  update: (id: number, body: Record<string, unknown>) =>
    p1Fetch<ReviewItem>(`/api/reviews/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  improve: (id: number, createTodo: boolean) =>
    p1Fetch<ImproveResult>(`/api/reviews/${id}/improve-suggestion`, { method: 'POST', body: JSON.stringify({ create_todo: createTodo }) }),
  improvements: () => p1Fetch<{ items: Improvement[]; total: number }>('/api/reviews/improvements'),
};

const SENTIMENT_VARIANT: Record<string, 'success' | 'warning' | 'danger'> = {
  positive: 'success', neutral: 'warning', negative: 'danger',
};
const STATUS_OPTIONS = [
  { value: 'unhandled', label: '未处理' },
  { value: 'replied', label: '已回复' },
  { value: 'improved', label: '已改进' },
];
const SAMPLE_CSV = '平台,商品名称,评分,评价内容,评价时间,买家昵称\n淘宝,车载香氛固体香薰,5,味道很好闻物流也快,2026-12-10,小明\n淘宝,车载香氛固体香薰,1,和图片完全不一样色差严重,2026-12-11,阿丽';

export default function ReviewsCenter() {
  const [data, setData] = useState<ReviewList | null>(null);
  const [improvements, setImprovements] = useState<Improvement[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [filters, setFilters] = useState({ platform: '', sentiment: '', attribution: '', status: '', keyword: '' });
  const [csvText, setCsvText] = useState('');
  const [importReport, setImportReport] = useState<ImportReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<ReviewItem | null>(null);
  const [improve, setImprove] = useState<ImproveResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [list, imps] = await Promise.all([reviewsApi.list(filters), reviewsApi.improvements()]);
      setData(list);
      setImprovements(imps.items);
    } catch (err) {
      setError(friendlyError(err, '评价数据加载失败'));
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => { void load(); }, [load]);

  const doImport = async () => {
    if (!csvText.trim()) { toast.error('请先粘贴评价 CSV 内容'); return; }
    setBusy(true);
    try {
      const report = await reviewsApi.importCsv(csvText);
      setImportReport(report);
      toast.success(`评价导入完成：新建 ${report.created} 条，去重 ${report.deduped} 条`);
      setCsvText('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '评价导入失败'));
    } finally {
      setBusy(false);
    }
  };

  const changeStatus = async (item: ReviewItem, status: string) => {
    try {
      await reviewsApi.update(item.id, { status });
      toast.success(`评价 #${item.id} 已标记为「${STATUS_OPTIONS.find((s) => s.value === status)?.label ?? status}」`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '状态更新失败'));
    }
  };

  const loadImprove = async (item: ReviewItem, createTodo: boolean) => {
    setBusy(true);
    try {
      const result = await reviewsApi.improve(item.id, createTodo);
      setImprove(result);
      if (result.todo) {
        toast.success('修补待办已生成');
        await load();
      }
    } catch (err) {
      toast.error(friendlyError(err, '修补建议生成失败'));
    } finally {
      setBusy(false);
    }
  };

  const columns: ColumnDef<ReviewItem, unknown>[] = useMemo(() => [
    {
      accessorKey: 'sentiment_label', header: '情感', size: 76,
      cell: ({ row }) => <Badge variant={SENTIMENT_VARIANT[row.original.sentiment] ?? 'muted'}>{row.original.sentiment_label}</Badge>,
    },
    {
      accessorKey: 'product_name', header: '商品', size: 160,
      cell: ({ row }) => (
        <div>
          <p className="font-medium">{row.original.product_name || '未标注商品'}</p>
          <p className="text-xs text-muted-foreground">{row.original.platform_label}{row.original.product_id ? ' · 已关联在售商品' : ''}</p>
        </div>
      ),
    },
    {
      accessorKey: 'content', header: '评价内容',
      cell: ({ row }) => <span className="line-clamp-2 text-sm">{row.original.content || '（无文字评价）'}</span>,
    },
    {
      accessorKey: 'rating', header: '评分', size: 64,
      cell: ({ row }) => row.original.rating != null ? `${row.original.rating} 星` : '无评分',
    },
    {
      accessorKey: 'attribution_label', header: '归因', size: 92,
      cell: ({ row }) => <Badge variant="outline">{row.original.attribution_label}</Badge>,
    },
    {
      accessorKey: 'status', header: '处理状态', size: 128,
      cell: ({ row }) => (
        <select
          value={row.original.status}
          onChange={(e) => void changeStatus(row.original, e.target.value)}
          className="h-8 rounded-md border bg-background px-2 text-sm"
          aria-label="处理状态"
        >
          {STATUS_OPTIONS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
      ),
    },
    {
      id: 'actions', header: '操作', size: 120,
      cell: ({ row }) => (
        <Button variant="outline" size="sm" onClick={() => { setDetail(row.original); setImprove(null); }}>
          <Wrench /> 修补建议
        </Button>
      ),
    },
  ], [filters]);

  const negativeCount = data?.sentiment_distribution.find((d) => d.code === 'negative')?.count ?? 0;
  const unhandledCount = data?.status_distribution.find((d) => d.code === 'unhandled')?.count ?? 0;

  return (
    <PageShell
      title="评价管理"
      description="导入平台评价后自动打情感与归因标签：差评按归因生成标题/详情/规格说明/包装修补动作，处理进度（未处理/已回复/已改进）可追踪。买家昵称脱敏存储。"
      breadcrumb={['客户中心', '评价管理']}
      workflow="导入评价 CSV → 查看情感/归因分布 → 差评生成修补建议并转待办 → 跟踪处理状态"
      extra={<Button variant="outline" onClick={() => void load()} disabled={loading}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载评价数据…" variant="table" /> : error ? (
        <ErrorState text={error} onRetry={() => void load()} />
      ) : (
        <div className="space-y-4">
          <AgentHandoffBar
            domain="reviews"
            domainLabel="客户中心"
            route="reviews"
            resourceIds={[]}
            selection={{
              filters: { sentiment: filters.sentiment, attribution: filters.attribution, status: filters.status, keyword: filters.keyword },
              total: data?.total ?? null,
              negative_count: negativeCount,
              unhandled_count: unhandledCount,
            }}
            contextSummary={`评价 ${data?.total ?? 0} 条 · 差评 ${negativeCount} 条 · 未处理 ${unhandledCount} 条`}
            presets={[
              { label: '差评归因与回复草稿', instruction: '归因当前筛选下差评（商品/物流/服务），按商品汇总问题并生成回复草稿；先不要发送。', artifacts: ['support_draft', 'review_report'], title: '差评归因' },
              { label: '物料修补清单', instruction: '基于差评归因生成物料修补清单（标题/详情/规格说明/包装），按影响排序；先不要发布。', artifacts: ['listing_draft', 'disposition_plan'], title: '物料修补清单' },
            ]}
          />
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="评价总数" value={data?.total ?? 0} icon={<ClipboardList />} />
            <MetricCard title="平均评分" value={data?.avg_rating != null ? `${data.avg_rating} 星` : '暂无'} icon={<Star />} />
            <MetricCard title="差评数" value={negativeCount} hint="需优先修补物料" icon={<MessageSquareWarning />} tone={negativeCount > 0 ? 'danger' : 'default'} />
            <MetricCard title="未处理" value={unhandledCount} hint="待回复或待改进" />
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <SectionCard title="情感分布" description="评分映射（≥4 好评、=3 中评、≤2 差评）+ 关键词规则">
              <div className="space-y-2">
                {(data?.sentiment_distribution ?? []).map((d) => (
                  <div key={d.code} className="flex items-center gap-3 text-sm">
                    <Badge variant={SENTIMENT_VARIANT[d.code] ?? 'muted'}>{d.label}</Badge>
                    <div className="h-2 flex-1 rounded bg-muted">
                      <div className="h-2 rounded bg-primary" style={{ width: `${Math.round((d.share ?? 0) * 100)}%` }} />
                    </div>
                    <span className="w-20 text-right text-muted-foreground">{d.count} 条 · {Math.round((d.share ?? 0) * 100)}%</span>
                  </div>
                ))}
              </div>
            </SectionCard>
            <SectionCard title="归因分布" description="关键词规则打标：质量/物流/描述不符/价格/服务/包装/尺码/其他">
              {(data?.attribution_distribution ?? []).length === 0 ? (
                <EmptyState compact title="暂无归因数据" description="导入评价后，这里会自动统计差评归因分布。" />
              ) : (
                <div className="flex flex-wrap gap-2">
                  {(data?.attribution_distribution ?? []).map((d) => (
                    <Badge key={d.code} variant="outline">{d.label} · {d.count}</Badge>
                  ))}
                </div>
              )}
            </SectionCard>
          </div>

          <SectionCard title="导入评价" description="粘贴平台评价导出 CSV（列名支持：平台/商品名称/评分/评价内容/评价时间/买家昵称等），按内容哈希去重">
            <div className="space-y-3">
              <FormField label="评价 CSV">
                <Textarea value={csvText} onChange={(e) => setCsvText(e.target.value)} placeholder={SAMPLE_CSV} rows={5} />
              </FormField>
              <div className="flex gap-2">
                <Button onClick={() => void doImport()} disabled={busy}><Upload /> 导入并打标</Button>
                <Button variant="outline" onClick={() => setCsvText(SAMPLE_CSV)}>填入示例</Button>
              </div>
              {importReport && (
                <Alert>
                  <AlertTitle>导入报告</AlertTitle>
                  <AlertDescription>
                    共 {importReport.total_rows} 行：新建 {importReport.created} 条，去重 {importReport.deduped} 条
                    {importReport.failed.length > 0 && `，失败 ${importReport.failed.length} 行（${importReport.failed.map((f) => `第${f.line}行：${f.reason}`).join('；')}）`}
                  </AlertDescription>
                </Alert>
              )}
            </div>
          </SectionCard>

          <SectionCard title="评价列表" description="可按平台/情感/归因/处理状态筛选；差评点「修补建议」生成物料修补动作">
            <div className="mb-3 flex flex-wrap items-end gap-2">
              <FormField label="情感">
                <select value={filters.sentiment} onChange={(e) => setFilters({ ...filters, sentiment: e.target.value })} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option><option value="positive">好评</option><option value="neutral">中评</option><option value="negative">差评</option>
                </select>
              </FormField>
              <FormField label="归因">
                <select value={filters.attribution} onChange={(e) => setFilters({ ...filters, attribution: e.target.value })} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option>
                  {['quality', 'description', 'size', 'logistics', 'packaging', 'price', 'service', 'other'].map((c) => (
                    <option key={c} value={c}>{({ quality: '质量', description: '描述不符', size: '尺码', logistics: '物流', packaging: '包装', price: '价格', service: '服务', other: '其他' } as Record<string, string>)[c]}</option>
                  ))}
                </select>
              </FormField>
              <FormField label="处理状态">
                <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option>
                  {STATUS_OPTIONS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </select>
              </FormField>
              <FormField label="关键词">
                <Input value={filters.keyword} onChange={(e) => setFilters({ ...filters, keyword: e.target.value })} placeholder="商品名或评价内容" className="w-48" />
              </FormField>
            </div>
            {(data?.total ?? 0) === 0 ? (
              Object.values(filters).some(Boolean) ? (
                <EmptyState title="没有符合筛选条件的评价" description="试试放宽情感、归因或处理状态筛选，或清除关键词。" action={{ label: '清除筛选', onClick: () => setFilters({ platform: '', sentiment: '', attribution: '', status: '', keyword: '' }) }} />
              ) : (
                <EmptyState title="还没有评价" description="导入平台评价导出 CSV 后，这里会展示情感与归因分布、差评修补建议。" />
              )
            ) : (
              <DataTable columns={columns} data={data?.items ?? []} getRowId={(r) => String(r.id)} emptyText="当前筛选下暂无评价" />
            )}
          </SectionCard>

          <SectionCard title="修补待办记录" description="由差评修补建议生成的待办">
            {improvements.length === 0 ? (
              <EmptyState compact title="暂无修补待办" description="在差评上点「修补建议」并生成待办后，这里会记录修补动作。" />
            ) : (
              <div className="space-y-2">
                {improvements.map((imp) => (
                  <div key={imp.id} className="rounded-md border p-3 text-sm">
                    <p className="font-medium">{imp.todo_title}</p>
                    <p className="mt-1 text-muted-foreground">{imp.todo_detail}</p>
                    <p className="mt-1 text-xs text-muted-foreground">评价 #{imp.review_id} · {fmtTime(imp.created_at)} · {imp.status === 'pending' ? '待执行' : imp.status === 'done' || imp.status === 'completed' ? '已完成' : '待执行'}</p>
                  </div>
                ))}
              </div>
            )}
          </SectionCard>
        </div>
      )}

      <Sheet open={detail != null} onOpenChange={(open) => { if (!open) { setDetail(null); setImprove(null); } }}>
        <SheetContent>
          <SheetHeader>
            <SheetTitle>评价详情与修补建议</SheetTitle>
            <SheetDescription>差评按归因规则生成物料修补动作（标题/详情/规格说明/包装/服务）</SheetDescription>
          </SheetHeader>
          {detail && (
            <div className="mt-4 space-y-4 text-sm">
              <div className="space-y-1">
                <p><span className="text-muted-foreground">商品：</span>{detail.product_name || '未标注'}（{detail.platform_label}）</p>
                <p><span className="text-muted-foreground">评分：</span>{detail.rating != null ? `${detail.rating} 星` : '无评分'} · {detail.sentiment_label} · 归因 {detail.attribution_label}</p>
                <p><span className="text-muted-foreground">买家：</span>{detail.buyer_nick} · {detail.reviewed_at || '时间未标注'}</p>
                <p className="rounded-md bg-muted p-2">{detail.content || '（无文字评价）'}</p>
                <p className="text-xs text-muted-foreground">情感判定依据：{detail.sentiment_basis}</p>
                {detail.attribution_tags.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    归因命中：{detail.attribution_tags.map((t) => `${t.label}（${t.hits.join('、') || '无关键词'}）`).join('；')}
                  </p>
                )}
              </div>
              <div className="flex gap-2">
                <Button size="sm" disabled={busy} onClick={() => void loadImprove(detail, false)}>生成修补建议</Button>
                <Button size="sm" variant="outline" disabled={busy} onClick={() => void loadImprove(detail, true)}>生成并转待办</Button>
              </div>
              {improve && (
                <div className="space-y-2">
                  <Alert>
                    <AlertTitle>{improve.needs_improvement ? `修补建议（归因：${improve.attribution_label}）` : '无需修补'}</AlertTitle>
                    <AlertDescription>{improve.notice}</AlertDescription>
                  </Alert>
                  {improve.actions.map((a, i) => (
                    <div key={i} className="rounded-md border p-3">
                      <Badge variant="info">{a.target}</Badge>
                      <p className="mt-1">{a.action}</p>
                      <p className="mt-1 text-xs text-muted-foreground">{a.basis}</p>
                    </div>
                  ))}
                  {improve.todo && (
                    <Alert>
                      <AlertTitle>待办已生成：{improve.todo.title}</AlertTitle>
                      <AlertDescription>{improve.todo.notice ?? `已写入 ${improve.todo.written_to}`}</AlertDescription>
                    </Alert>
                  )}
                </div>
              )}
              <div>
                <Label>处理状态</Label>
                <select
                  value={detail.status}
                  onChange={(e) => { void changeStatus(detail, e.target.value); setDetail({ ...detail, status: e.target.value }); }}
                  className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm"
                >
                  {STATUS_OPTIONS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </select>
              </div>
            </div>
          )}
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
