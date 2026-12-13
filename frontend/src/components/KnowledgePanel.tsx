import { useCallback, useEffect, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { ExternalLink, Eye, Import, RefreshCw } from 'lucide-react';
import type { Playbook } from '../types';
import { PLAYBOOK_SCENES } from '../types';
import { api } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MarketBadge, PageShell, ProvenanceBadge, SectionCard, toast } from './shared';

const ORIGIN_META: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'muted' }> = {
  fetched: { label: '抓取摄入', variant: 'info' },
  curated: { label: '精选种子', variant: 'success' },
  imported: { label: '用户导入', variant: 'warning' },
};

function OriginBadge({ origin }: { origin: string }) {
  const meta = ORIGIN_META[origin] ?? { label: origin, variant: 'muted' as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export default function KnowledgePanel() {
  const [items, setItems] = useState<Playbook[]>([]);
  const [total, setTotal] = useState(0);
  const [q, setQ] = useState('');
  const [scene, setScene] = useState('全部');
  const [market, setMarket] = useState('both');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState<Playbook | null>(null);
  const [importUrl, setImportUrl] = useState('');
  const [importText, setImportText] = useState('');
  const [importTitle, setImportTitle] = useState('');
  const [importScene, setImportScene] = useState('选品');
  const [importMarket, setImportMarket] = useState('both');
  const [importErrors, setImportErrors] = useState<Record<string, string>>({});
  const [importing, setImporting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.playbooks(q, scene, market);
      setItems(result.items);
      setTotal(result.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : '知识库加载失败');
    } finally {
      setLoading(false);
    }
  }, [market, q, scene]);

  useEffect(() => { void load(); }, [load]);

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
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '导入失败');
    } finally {
      setImporting(false);
    }
  };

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
      description="Agent 的 playbook 经验记忆：选品、定价、Listing、客服、广告、合规、物流与复购方法沉淀，供分析与客服引用。"
      breadcrumb={['CommercePilot', '智能支撑', '知识库']}
      workflow="搜索场景经验（1 步）→ 查看步骤详情 → 导入新经验供后续分析引用"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新知识库</Button>}
    >
      <div className="grid gap-4 xl:grid-cols-3">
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
            <Button variant="outline" onClick={() => void load()}>查询</Button>
          </div>
          {loading ? <LoadingState label="正在加载知识库…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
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
                  {playbook.evidence && <p className="rounded-md bg-card p-3 text-sm text-muted-foreground">证据：{playbook.evidence}</p>}
                </div>
              )}
            />
          ) : <EmptyState text="当前筛选下没有 playbook，请调整关键词或导入新经验" />}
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
            <div className="grid gap-3 sm:grid-cols-2">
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
