import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { Check, ExternalLink, Eye, Import, RefreshCw, X } from 'lucide-react';
import type { Playbook } from '../../types';
import { PLAYBOOK_SCENES } from '../../types';
import { api, friendlyError } from '../../api';
import { knowledgeFetch } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MarketBadge, MetricCard, PageShell, ProvenanceBadge, SectionCard, StatusBadge, fmtTime, toast } from '../shared';

// deep-placement：管理后台「知识库管理」。知识治理动作集中于此：playbook
// 列表检索、经验导入（POST /api/knowledge/import）、复盘结论沉淀审批
// （GET /api/review/deep/conclusions/draft + POST .../approve）与已沉淀
// 记录查询。运营端知识库页只读检索。

interface ConclusionDraft {
  title: string;
  body: string;
  category?: string;
  evidence?: Record<string, unknown>;
}

interface ConclusionRecord {
  id: number;
  title: string;
  category?: string;
  status: string;
  approved_by?: string;
  playbook_id?: string | null;
  created_at?: string;
}

const ORIGIN_META: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'muted' }> = {
  fetched: { label: '抓取摄入', variant: 'info' },
  curated: { label: '精选种子', variant: 'success' },
  imported: { label: '用户导入', variant: 'warning' },
  review: { label: '复盘沉淀', variant: 'info' },
};

function OriginBadge({ origin }: { origin: string }) {
  const meta = ORIGIN_META[origin] ?? { label: origin, variant: 'muted' as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

/** 结论草稿/沉淀记录接口（api.ts 补齐前组件内封装，错误统一走 friendlyError）。 */

const EVIDENCE_KEY_LABELS: Record<string, string> = {
  count: '出现次数', high_severity_count: '高严重度次数', examples: '样本数', pattern: '失败模式',
  analysis_id: '分析编号', ticket_id: '工单编号', rate: '比率', score: '评分', confidence: '置信度',
  source: '来源', window: '统计窗口', total: '总数',
};

function evidenceText(evidence?: Record<string, unknown>): string {
  if (!evidence) return '';
  return Object.entries(evidence)
    .map(([key, value]) => {
      const label = EVIDENCE_KEY_LABELS[key] ?? key;
      const rendered = Array.isArray(value) ? `${value.length} 条`
        : typeof value === 'number' ? value.toFixed(4).replace(/\.?0+$/, '')
        : typeof value === 'boolean' ? (value ? '是' : '否')
        : value && typeof value === 'object' ? `${Object.keys(value as Record<string, unknown>).length} 项`
        : String(value ?? '—');
      return `${label}：${rendered}`;
    })
    .join('；');
}

const EMPTY_PLAYBOOKS: Playbook[] = [];
const EMPTY_DRAFTS: ConclusionDraft[] = [];
const EMPTY_RECORDS: ConclusionRecord[] = [];

export default function KnowledgeAdmin() {
  const [q, setQ] = useState('');
  const [scene, setScene] = useState('全部');
  const [market, setMarket] = useState('both');
  const [detail, setDetail] = useState<Playbook | null>(null);
  const [importUrl, setImportUrl] = useState('');
  const [importText, setImportText] = useState('');
  const [importTitle, setImportTitle] = useState('');
  const [importScene, setImportScene] = useState('选品');
  const [importMarket, setImportMarket] = useState('both');
  const [importErrors, setImportErrors] = useState<Record<string, string>>({});
  const [importing, setImporting] = useState(false);
  const [deciding, setDeciding] = useState('');

  // 批 6：拉取改 react-query（playbook 列表 key 带筛选参数；结论草稿/记录合并一条 query，
  // queryFn 只调 api.ts 门面既有 knowledgeFetch，不新写 fetch）。
  const queryClient = useQueryClient();
  const playbooksQuery = useQuery({
    queryKey: ['admin', 'playbooks', q, scene, market],
    queryFn: () => api.playbooks(q, scene, market),
  });
  const items: Playbook[] = playbooksQuery.data?.items ?? EMPTY_PLAYBOOKS;
  const total = playbooksQuery.data?.total ?? 0;
  const conclusionsQuery = useQuery({
    queryKey: ['admin', 'conclusions'],
    queryFn: async () => {
      const [draftResult, recordResult] = await Promise.all([
        knowledgeFetch<{ items: ConclusionDraft[] }>('/api/review/deep/conclusions/draft'),
        knowledgeFetch<{ items: ConclusionRecord[] }>('/api/review/deep/conclusions'),
      ]);
      return { drafts: draftResult.items ?? EMPTY_DRAFTS, records: recordResult.items ?? EMPTY_RECORDS };
    },
  });
  const drafts: ConclusionDraft[] = conclusionsQuery.data?.drafts ?? EMPTY_DRAFTS;
  const records: ConclusionRecord[] = conclusionsQuery.data?.records ?? EMPTY_RECORDS;
  const loading = playbooksQuery.isPending || conclusionsQuery.isPending;
  const loadError = playbooksQuery.error ?? conclusionsQuery.error;
  const error = loadError ? friendlyError(loadError, '知识库管理数据加载失败') : '';

  const loadPlaybooks = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['admin', 'playbooks'] }),
    [queryClient],
  );
  const loadConclusions = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['admin', 'conclusions'] }),
    [queryClient],
  );
  const load = useCallback(async () => {
    await loadPlaybooks();
    await loadConclusions();
  }, [loadPlaybooks, loadConclusions]);

  const importPlaybook = async () => {
    const errors: Record<string, string> = {};
    if (!importUrl.trim() && !importText.trim()) errors.source = '链接与文本至少填写一项';
    if (importUrl.trim()) {
      try { new URL(importUrl.trim()); } catch { errors.url = '请输入有效链接'; }
    }
    if (!importScene) errors.scene = '请选择场景';
    setImportErrors(errors);
    if (Object.keys(errors).length) return;
    setImporting(true);
    try {
      const created = await api.importPlaybook({
        url: importUrl.trim() || undefined,
        text: importText.trim() || undefined,
        title: importTitle.trim() || undefined,
        scene: importScene,
        market: importMarket,
      });
      toast.success(`已导入 playbook：${created.title}`);
      setImportUrl('');
      setImportText('');
      setImportTitle('');
      await loadPlaybooks();
    } catch (err) {
      toast.error(friendlyError(err, '导入失败'));
    } finally {
      setImporting(false);
    }
  };

  const decideDraft = async (draft: ConclusionDraft, approved: boolean) => {
    setDeciding(draft.title);
    try {
      await api.reviewDepositPlaybook({
        title: draft.title,
        body: draft.body,
        approved,
        approved_by: '管理员',
        category: draft.category ?? '',
        evidence: draft.evidence ?? {},
      });
      toast.success(approved ? '结论已批准并沉淀为 playbook' : '结论已驳回，未写入 playbook');
      await Promise.all([loadConclusions(), loadPlaybooks()]);
    } catch (err) {
      toast.error(friendlyError(err, approved ? '沉淀失败' : '驳回失败'));
    } finally {
      setDeciding('');
    }
  };

  const importedCount = items.filter((item) => item.origin === 'imported').length;
  const writtenCount = records.filter((record) => record.status === 'written').length;

  const playbookColumns: ColumnDef<Playbook, unknown>[] = [
    {
      accessorKey: 'title',
      header: '经验条目',
      size: 320,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.steps.length} 个步骤{row.original.evidence ? ` · ${row.original.evidence.slice(0, 60)}` : ''}</span>
        </span>
      ),
    },
    { accessorKey: 'scene', header: '场景', size: 100, cell: ({ row }) => <Badge variant="secondary">{row.original.scene}</Badge> },
    { accessorKey: 'market', header: '市场', size: 90, cell: ({ row }) => <MarketBadge m={row.original.market} /> },
    { accessorKey: 'origin', header: '来源', size: 110, cell: ({ row }) => <OriginBadge origin={row.original.origin} /> },
    { id: 'provenance', header: '数据来源', size: 110, enableSorting: false, cell: ({ row }) => <ProvenanceBadge item={row.original} /> },
    {
      accessorKey: 'source_url',
      header: '原文',
      size: 90,
      enableSorting: false,
      cell: ({ row }) => row.original.source_url ? <a className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline" href={row.original.source_url} target="_blank" rel="noreferrer" onClick={(event) => event.stopPropagation()}>打开 <ExternalLink className="h-3.5 w-3.5" /></a> : '—',
    },
    {
      id: 'actions',
      header: '操作',
      size: 100,
      enableSorting: false,
      cell: ({ row }) => <Button variant="outline" size="sm" onClick={(event) => { event.stopPropagation(); setDetail(row.original); }}><Eye /> 详情</Button>,
    },
  ];

  const recordColumns: ColumnDef<ConclusionRecord, unknown>[] = [
    { accessorKey: 'title', header: '结论', cell: ({ row }) => <span className="font-medium">{row.original.title}</span> },
    { accessorKey: 'category', header: '类目', size: 120, cell: ({ row }) => row.original.category || '—' },
    { accessorKey: 'status', header: '状态', size: 110, cell: ({ row }) => <StatusBadge status={row.original.status === 'written' ? 'completed' : row.original.status} /> },
    { accessorKey: 'playbook_id', header: 'Playbook', size: 140, cell: ({ row }) => row.original.playbook_id || '—' },
    { accessorKey: 'approved_by', header: '审批人', size: 110, cell: ({ row }) => row.original.approved_by || '—' },
    { accessorKey: 'created_at', header: '时间', size: 170, cell: ({ row }) => fmtTime(row.original.created_at) },
  ];

  return (
    <PageShell kicker="KNOWLEDGE" subtitle="知识治理集中于此：playbook 列表、经验导入与复盘结论沉淀审批。运营端知识库页只读检索，分析与客服自动引用已沉淀条目。"
      title="知识库管理"
      description="知识治理集中于此：playbook 列表、经验导入与复盘结论沉淀审批。运营端知识库页只读检索，分析与客服自动引用已沉淀条目。"
      breadcrumb={['CommercePilot', '配置中心', '知识库管理']}
      workflow="检索核对条目（0 步）→ 导入新经验或审批沉淀草稿（1 步）→ 运营端检索确认"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载知识库管理…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="Playbook 条目" value={total} hint="当前筛选口径" />
            <MetricCard title="待审批沉淀草稿" value={drafts.length} hint="批准后写入 playbook" tone={drafts.length ? 'warning' : 'success'} />
            <MetricCard title="已沉淀结论" value={writtenCount} hint={`沉淀记录共 ${records.length} 条`} tone="success" />
            <MetricCard title="用户导入条目" value={importedCount} hint="当前列表内 origin=imported" />
          </div>

          <div className="mt-4 grid gap-6 xl:grid-cols-3">
            <SectionCard title="Playbook 列表" description={`共 ${total} 条经验；支持场景、市场与关键词筛选`} className="xl:col-span-2">
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <Input placeholder="搜索经验关键词…" value={q} onChange={(event) => setQ(event.target.value)} className="w-[240px]" />
                <Select value={scene} onValueChange={setScene}>
                  <SelectTrigger className="w-[140px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="全部">全部场景</SelectItem>
                    {PLAYBOOK_SCENES.map((item) => <SelectItem key={item} value={item}>{item}</SelectItem>)}
                  </SelectContent>
                </Select>
                <Select value={market} onValueChange={setMarket}>
                  <SelectTrigger className="w-[140px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="both">双市场</SelectItem>
                    <SelectItem value="domestic">国内</SelectItem>
                    <SelectItem value="cross_border">跨境</SelectItem>
                  </SelectContent>
                </Select>
                <Button variant="outline" onClick={() => void loadPlaybooks().catch((err) => toast.error(friendlyError(err, '知识库加载失败')))}>查询</Button>
              </div>
              {items.length ? (
                <DataTable
                  columns={playbookColumns}
                  data={items}
                  getRowId={(row) => row.id}
                  enableSearch={false}
                  pageSize={10}
                  totalLabel="条经验"
                  onRowClick={setDetail}
                  renderExpanded={(playbook) => (
                    <div className="space-y-3">
                      <ol className="list-decimal space-y-2 pl-5 text-sm leading-6">
                        {playbook.steps.map((step, index) => <li key={`${step}-${index}`}>{step}</li>)}
                      </ol>
                      {playbook.evidence && <p className="rounded-md bg-card p-3 text-sm text-muted-foreground">{{ strong: '证据强度：强', medium: '证据强度：中', weak: '证据强度：弱' }[playbook.evidence] ?? `证据：${playbook.evidence}`}</p>}
                    </div>
                  )}
                />
              ) : (
                (q || scene !== '全部' || market !== 'both') ? (
                  <EmptyState
                    title="没有符合筛选条件的经验"
                    description="试试放宽关键词、场景或市场筛选。"
                    action={{ label: '清除筛选', onClick: () => { setQ(''); setScene('全部'); setMarket('both'); } }}
                  />
                ) : (
                  <EmptyState
                    title="还没有经验条目"
                    description="用右侧导入区把新经验沉淀进知识库，下次选品与分析会自动引用。"
                    action={{ label: '重新加载', onClick: () => void load() }}
                  />
                )
              )}
            </SectionCard>

            <SectionCard title="导入经验" description="粘贴文章链接或经验文本，系统抽取要点生成 playbook">
              <div className="space-y-4">
                <FormField label="文章链接" error={importErrors.url}>
                  <Input value={importUrl} onChange={(event) => setImportUrl(event.target.value)} placeholder="https://…" />
                </FormField>
                <FormField label="经验文本" error={importErrors.source} hint="链接与文本至少填写一项">
                  <Textarea value={importText} rows={6} onChange={(event) => setImportText(event.target.value)} placeholder="粘贴可复用的选品、定价、客服或投放经验…" />
                </FormField>
                <FormField label="标题（可选）">
                  <Input value={importTitle} onChange={(event) => setImportTitle(event.target.value)} placeholder="不填则由系统生成" />
                </FormField>
                <div className="grid gap-5 sm:grid-cols-2">
                  <FormField label="场景" error={importErrors.scene}>
                    <Select value={importScene} onValueChange={setImportScene}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>{PLAYBOOK_SCENES.map((item) => <SelectItem key={item} value={item}>{item}</SelectItem>)}</SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="市场">
                    <Select value={importMarket} onValueChange={setImportMarket}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="both">双市场</SelectItem>
                        <SelectItem value="domestic">国内</SelectItem>
                        <SelectItem value="cross_border">跨境</SelectItem>
                      </SelectContent>
                    </Select>
                  </FormField>
                </div>
                <Button className="w-full" disabled={importing} onClick={() => void importPlaybook()}><Import /> 导入并生成 Playbook</Button>
                <p className="text-xs leading-5 text-muted-foreground">导入后条目会进入知识库，后续深度分析与客服草稿可引用。外部链接内容以来源页面为准，请勿导入无权使用的受版权保护全文。</p>
              </div>
            </SectionCard>
          </div>

          <div className="mt-4 grid gap-6 xl:grid-cols-2">
            <SectionCard title="结论沉淀审批" description="经营复盘由归因与类目数据生成的结论草稿；批准后写入 playbook，驳回不写入">
              {drafts.length ? (
                <ul className="space-y-3">
                  {drafts.map((draft) => (
                    <li key={draft.title} className="bx-card p-5">
                      <p className="font-medium">{draft.title}</p>
                      <p className="mt-1 text-sm leading-6 text-muted-foreground">{draft.body}</p>
                      {evidenceText(draft.evidence) && <p className="mt-1 text-xs leading-5 text-muted-foreground">证据：{evidenceText(draft.evidence)}</p>}
                      <div className="mt-2 flex flex-wrap gap-2">
                        <Button size="sm" disabled={deciding === draft.title} onClick={() => void decideDraft(draft, true)}><Check /> 批准并沉淀</Button>
                        <Button size="sm" variant="destructive" disabled={deciding === draft.title} onClick={() => void decideDraft(draft, false)}><X /> 驳回</Button>
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState compact title="暂无结论草稿" description="草稿由经营复盘的归因与类目数据生成；有销售与预测数据后，这里会出现待审批草稿。" />
              )}
            </SectionCard>

            <SectionCard title="已沉淀记录" description="结论沉淀的审批留痕：状态、playbook id 与审批人">
              {records.length ? (
                <DataTable columns={recordColumns} data={records} getRowId={(row) => String(row.id)} searchPlaceholder="搜索结论…" pageSize={8} totalLabel="条记录" />
              ) : (
                <EmptyState compact title="暂无沉淀记录" description="批准一条结论草稿后，这里会记录沉淀状态与生成的 playbook id。" />
              )}
            </SectionCard>
          </div>
        </>
      )}

      <Sheet open={!!detail} onOpenChange={(open) => { if (!open) setDetail(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle>{detail?.title ?? 'Playbook 详情'}</SheetTitle>
            <SheetDescription>查看完整步骤、证据与来源信息。</SheetDescription>
          </SheetHeader>
          {detail && (
            <div className="mt-5 space-y-4">
              <DescriptionList items={[
                { label: '场景', value: <Badge variant="secondary">{detail.scene}</Badge> },
                { label: '市场', value: <MarketBadge m={detail.market} /> },
                { label: '来源', value: <OriginBadge origin={detail.origin} /> },
                { label: '数据来源', value: <ProvenanceBadge item={detail} /> },
                { label: '原文链接', value: detail.source_url ? <a className="text-primary underline-offset-4 hover:underline" href={detail.source_url} target="_blank" rel="noreferrer">{detail.source_url}</a> : '—', span: true },
              ]} />
              <div>
                <p className="text-sm font-medium">执行步骤</p>
                <ol className="mt-2 list-decimal space-y-2 pl-5 text-sm leading-6">
                  {detail.steps.map((step, index) => <li key={`${step}-${index}`}>{step}</li>)}
                </ol>
              </div>
              {detail.evidence && (
                <div>
                  <p className="text-sm font-medium">证据</p>
                  <p className="mt-2 rounded-2xl border bg-muted/40 p-5 text-sm leading-6">{detail.evidence}</p>
                </div>
              )}
            </div>
          )}
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
