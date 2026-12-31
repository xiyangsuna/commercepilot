import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { BookOpen, ExternalLink, Eye, RefreshCw, ShieldCheck } from 'lucide-react';
import type { Playbook } from '../types';
import { PLAYBOOK_SCENES } from '../types';
import { api, friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { DataTable, DescriptionList, EmptyState, ErrorState, LoadingState, MarketBadge, PageShell, ProvenanceBadge, SectionCard } from './shared';

const ORIGIN_META: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'muted' }> = {
  fetched: { label: '抓取摄入', variant: 'info' },
  curated: { label: '精选经验', variant: 'success' },
  imported: { label: '用户导入', variant: 'warning' },
};

function OriginBadge({ origin }: { origin: string }) {
  const meta = ORIGIN_META[origin] ?? { label: origin, variant: 'muted' as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

const EMPTY_ITEMS: Playbook[] = [];

export default function KnowledgePanel() {
  const queryClient = useQueryClient();
  const [q, setQ] = useState('');
  const [scene, setScene] = useState('全部');
  const [market, setMarket] = useState('both');
  const [detail, setDetail] = useState<Playbook | null>(null);
  // deep-placement：运营端知识库只读检索；导入与沉淀审批在管理后台知识库管理。

  const playbooksQuery = useQuery({
    queryKey: ['knowledge', 'playbooks', q, scene, market],
    queryFn: () => api.playbooks(q, scene, market),
  });
  const items = playbooksQuery.data?.items ?? EMPTY_ITEMS;
  const total = playbooksQuery.data?.total ?? 0;
  const loading = playbooksQuery.isPending;
  const error = playbooksQuery.isError ? friendlyError(playbooksQuery.error, '知识库加载失败') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['knowledge'] });

  const columns: ColumnDef<Playbook, unknown>[] = [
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

  return (
    <PageShell
      title="知识库"
      kicker="KNOWLEDGE"
      subtitle="Agent 的 playbook 经验记忆：选品、定价、Listing、客服、广告、合规、物流与复购方法沉淀，供分析与客服引用。本页只读检索；导入与沉淀审批在管理后台知识库管理。"
      description="Agent 的 playbook 经验记忆：选品、定价、Listing、客服、广告、合规、物流与复购方法沉淀，供分析与客服引用。本页只读检索；导入与沉淀审批在管理后台知识库管理。"
      breadcrumb={['Agent 团队中心', '知识库']}
      workflow="搜索场景经验（1 步）→ 查看步骤详情 → 分析与客服自动引用"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新知识库</Button>}
    >
      <div className="grid gap-5 xl:grid-cols-3">
        <SectionCard title="Playbook 列表" description={`共 ${total} 条经验；支持场景、市场与关键词筛选`} className="xl:col-span-2">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Input placeholder="搜索经验关键词…" value={q} onChange={(event) => setQ(event.target.value)} className="w-full max-w-[240px]" />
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
            <Button variant="outline" onClick={() => void load()}>查询</Button>
          </div>
          {loading ? <LoadingState label="正在加载知识库…" variant="list" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
            <DataTable
              columns={columns}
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
                description="新经验导入在管理后台知识库管理，导入后下次选品与分析会自动引用。"
                action={{ label: '重新加载知识库', onClick: () => void load() }}
              />
            )
          )}
        </SectionCard>

        <SectionCard title="知识治理说明" description="本页只读检索；写动作在管理后台">
          <div className="space-y-4 text-sm leading-6">
            <div className="rounded-lg border border-info-border bg-info-subtle p-3 text-accent-foreground">
              <p className="flex items-center gap-2 font-medium"><ShieldCheck className="h-4 w-4" /> 导入与沉淀审批在管理后台</p>
              <p className="mt-1">经验导入、复盘结论沉淀审批属于知识治理，在管理后台「知识库管理」完成；运营端只检索查看，分析与客服会自动引用已沉淀条目。</p>
            </div>
            <div>
              <p className="mb-2 flex items-center gap-2 font-medium"><BookOpen className="h-4 w-4" /> 条目来源</p>
              <DescriptionList columns={1} items={[
                { label: '抓取摄入', value: '公开源真抓取的经验帖' },
                { label: '精选经验', value: '策展的经验条目（带真实来源链接）' },
                { label: '用户导入', value: '管理员在管理后台导入的经验' },
                { label: '复盘沉淀', value: '经营复盘结论经管理后台批准后写入' },
              ]} />
            </div>
            <p className="text-xs leading-5 text-muted-foreground">外部链接内容以来源页面为准；条目详情中的原文链接可打开核对。发现条目过期或错误时，请在管理后台知识库管理处理。</p>
          </div>
        </SectionCard>
      </div>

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
                  <p className="mt-2 rounded-lg border bg-muted/40 p-3 text-sm leading-6">{detail.evidence}</p>
                </div>
              )}
            </div>
          )}
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
