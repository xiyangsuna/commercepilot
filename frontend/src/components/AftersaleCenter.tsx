import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColumnDef } from '@tanstack/react-table';
import { Check, Copy, Eye, Headset, ImageOff, RefreshCw, Search, X } from 'lucide-react';
import { friendlyError } from '../api';
import AgentHandoffBar from './AgentHandoffBar';
import { aftersaleApi, type AftersaleCase, type AftersaleDetail, type AftersaleStage } from '../api';
import { Badge } from '@/components/ui/badge';
import PlatformLinkBadge from './PlatformLinkBadge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { BatchBar, ColumnPicker, ListEmptyState, PageHeader, SavedViewTabs, useColumnVisibility, useUrlFilters } from '@/components/ui/list-kit';
import { DataTable, DescriptionList, ErrorState, LoadingState, fmtTime, money, toast } from './shared';

const STAGE_META: Record<AftersaleStage, { label: string; variant: 'warning' | 'info' | 'danger' }> = {
  refund: { label: '退款', variant: 'warning' },
  return: { label: '退货', variant: 'info' },
  negotiating: { label: '协商中', variant: 'danger' },
};

const PLATFORMS = [
  { value: 'all', label: '全部渠道' },
  { value: 'taobao', label: '淘宝' },
  { value: 'pinduoduo', label: '拼多多' },
  { value: 'douyin', label: '抖音电商' },
  { value: 'jd', label: '京东' },
  { value: 'manual', label: '手工' },
];

const COLUMN_DEFS = [
  { key: 'case', label: '售后件', locked: true },
  { key: 'stage', label: '阶段' },
  { key: 'amount', label: '退款金额' },
  { key: 'reason', label: '退款原因' },
  { key: 'tickets', label: '关联工单' },
  { key: 'latest', label: '最近动态' },
  { key: 'actions', label: '操作', locked: true },
];

const URL_DEFAULTS = { stage: 'all', platform: 'all', keyword: '', demo: 'show' };

const EMPTY_ITEMS: AftersaleCase[] = [];
const EMPTY_VIEWS: Record<string, number> = { all: 0, refund: 0, return: 0, negotiating: 0 };

export default function AftersaleCenter({ onTransferToSupport }: {
  /** 转客服后跳客服处理（协调者在 App.tsx 接线；缺省仅提示）。 */
  onTransferToSupport?: (ticketId: string) => void;
}) {
  const { filters, setFilters, clearFilters, hasActive } = useUrlFilters(URL_DEFAULTS);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [busy, setBusy] = useState('');
  const [decideNote, setDecideNote] = useState('');
  const { hidden, toggle, visible } = useColumnVisibility('aftersale', COLUMN_DEFS);

  const queryClient = useQueryClient();
  // 批 6：列表迁 useQuery，key 带全部 URL 筛选参数；刷新统一走领域前缀失效。
  const listQuery = useQuery({
    queryKey: ['aftersale', 'list', {
      stage: filters.stage, platform: filters.platform, keyword: filters.keyword, demo: filters.demo,
    }],
    queryFn: () => aftersaleApi.list({
      stage: filters.stage,
      platform: filters.platform === 'all' ? undefined : filters.platform,
      keyword: filters.keyword || undefined,
      includeDemo: filters.demo !== 'hide',
    }),
  });
  const items = listQuery.data?.items ?? EMPTY_ITEMS;
  const views = listQuery.data?.views ?? EMPTY_VIEWS;
  const loading = listQuery.isPending;
  const error = listQuery.error ? friendlyError(listQuery.error, '售后列表加载失败') : '';
  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['aftersale'] }),
    [queryClient],
  );

  // 批 6：详情迁 useQuery(enabled: !!id)，点开行/详情按钮时只记 id。
  const detailQuery = useQuery({
    queryKey: ['aftersale', 'detail', detailId],
    queryFn: () => aftersaleApi.detail(detailId!),
    enabled: !!detailId,
  });
  const detail: AftersaleDetail | null = detailQuery.data ?? null;
  const detailLoading = !!detailId && detailQuery.isPending;
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '售后详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = useCallback((item: AftersaleCase) => {
    setDecideNote('');
    setDetailId(item.id);
    // 与原命令式拉取一致：每次打开都拉最新详情。
    void queryClient.invalidateQueries({ queryKey: ['aftersale', 'detail', item.id] });
  }, [queryClient]);

  const decide = useCallback(async (item: AftersaleCase, decision: 'agree' | 'reject' | 'transfer') => {
    setBusy(`${item.id}:${decision}`);
    try {
      const result = await aftersaleApi.decide(item.id, decision, decideNote);
      toast.success(result.message);
      if (decision === 'transfer' && result.ticket_id) {
        onTransferToSupport?.(result.ticket_id);
      }
      // 详情若正打开同一件，领域失效会连带 refetch 详情 query（失败时保留旧详情展示）。
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '售后处理失败'));
    } finally {
      setBusy('');
    }
  }, [decideNote, detail?.id, load, onTransferToSupport]);

  const batchDecide = useCallback(async (decision: 'agree' | 'reject') => {
    const targets = items.filter((item) => selectedIds.includes(item.id));
    if (!targets.length) return;
    setBusy(`batch:${decision}`);
    let ok = 0;
    const failed: string[] = [];
    for (const target of targets) {
      try {
        await aftersaleApi.decide(target.id, decision, decideNote);
        ok += 1;
      } catch (err) {
        failed.push(`${target.order_no ?? target.id}：${friendlyError(err, '处理失败')}`);
      }
    }
    toast[failed.length ? 'warning' : 'success'](
      `批量${decision === 'agree' ? '同意退款' : '拒绝退款'}完成：成功 ${ok} 件，失败 ${failed.length} 件${failed.length ? `（${failed.join('；')}）` : ''}`);
    setSelectedIds([]);
    setBusy('');
    await load();
  }, [decideNote, items, load, selectedIds]);

  const copyOrderNo = useCallback(async (orderNo: string | null) => {
    if (!orderNo) return;
    try {
      await navigator.clipboard.writeText(orderNo);
      toast.success('订单号已复制');
    } catch {
      toast.warning('浏览器未允许复制，请手动复制订单号');
    }
  }, []);

  const columns = useMemo<ColumnDef<AftersaleCase, unknown>[]>(() => {
    const all: (ColumnDef<AftersaleCase, unknown> & { key: string })[] = [
      {
        key: 'case', accessorKey: 'order_no', header: '售后件', size: 300,
        cell: ({ row }) => (
          <span>
            <span className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{row.original.order_no ?? '未关联订单'}</span>
              {row.original.order_no && (
                <button type="button" aria-label="复制订单号" className="text-muted-foreground hover:text-foreground"
                  onClick={(event) => { event.stopPropagation(); void copyOrderNo(row.original.order_no); }}>
                  <Copy className="h-3.5 w-3.5" />
                </button>
              )}
              <Badge variant="secondary">{row.original.platform_label ?? '—'}</Badge>
              {row.original.is_demo && <Badge variant="muted">示例数据</Badge>}
              {row.original.kind === 'ticket' && <Badge variant="outline">工单件</Badge>}
            </span>
            <span className="mt-1 block text-xs leading-5 text-muted-foreground">
              {row.original.buyer_label} · {row.original.product_name ?? '商品未关联'}{row.original.sku ? ` · ${row.original.sku}` : ''}
            </span>
            <span className="mt-1 block text-xs text-muted-foreground">
              订单状态：{row.original.order_status_label ?? '—'}
              {row.original.payment_status_label ? ` · 付款：${row.original.payment_status_label}` : ''}
              {row.original.fulfillment_status_label ? ` · 履约：${row.original.fulfillment_status_label}` : ''}
            </span>
          </span>
        ),
      },
      {
        key: 'stage', accessorKey: 'stage', header: '阶段', size: 100,
        cell: ({ row }) => <Badge variant={STAGE_META[row.original.stage].variant}>{row.original.stage_label}</Badge>,
      },
      {
        key: 'amount', accessorKey: 'refund_amount', header: '退款金额', size: 110,
        cell: ({ row }) => (
          <span className="text-right">
            {row.original.refund_amount == null ? '—' : money(row.original.refund_amount)}
            {row.original.amount != null && row.original.refund_amount !== row.original.amount && (
              <span className="block text-xs text-muted-foreground">订单 {money(row.original.amount)}</span>
            )}
          </span>
        ),
      },
      {
        key: 'reason', accessorKey: 'reason_label', header: '退款原因', size: 170,
        cell: ({ row }) => (
          <span>
            <span className="block">{row.original.reason_label}</span>
            <span className="block text-xs text-muted-foreground">{row.original.reason_source}</span>
            <span className="block text-xs text-muted-foreground">{row.original.evidence_note}</span>
          </span>
        ),
      },
      {
        key: 'tickets', accessorKey: 'ticket_count', header: '关联工单', size: 110,
        cell: ({ row }) => row.original.ticket_count
          ? `${row.original.ticket_count} 张${row.original.open_ticket_count ? `（${row.original.open_ticket_count} 待处理）` : ''}`
          : '无',
      },
      {
        key: 'latest', accessorKey: 'latest_at', header: '最近动态', size: 150,
        cell: ({ row }) => fmtTime(row.original.latest_at),
      },
      {
        key: 'actions', id: 'actions', header: '操作', size: 300, enableSorting: false,
        cell: ({ row }) => (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={(event) => { event.stopPropagation(); void openDetail(row.original); }}>
              <Eye /> 详情
            </Button>
            {(row.original.order_status === 'refunding' || row.original.open_ticket_count > 0) && (
              <>
                <Button size="sm" disabled={busy.startsWith(row.original.id)}
                  onClick={(event) => { event.stopPropagation(); void decide(row.original, 'agree'); }}>
                  <Check /> 同意退款
                </Button>
                <Button variant="destructive" size="sm" disabled={busy.startsWith(row.original.id)}
                  onClick={(event) => { event.stopPropagation(); void decide(row.original, 'reject'); }}>
                  <X /> 拒绝
                </Button>
              </>
            )}
            <Button variant="outline" size="sm" disabled={busy.startsWith(row.original.id)}
              onClick={(event) => { event.stopPropagation(); void decide(row.original, 'transfer'); }}>
              <Headset /> 转客服
            </Button>
          </div>
        ),
      },
    ];
    return all.filter((col) => visible(col.key));
  }, [busy, copyOrderNo, decide, openDetail, visible]);

  const selectedCases = items.filter((item) => selectedIds.includes(item.id));
  const batchDecidable = selectedCases.filter(
    (item) => item.order_status === 'refunding' || item.open_ticket_count > 0);

  return (
    <div className="page-shell">
      <nav aria-label="面包屑" className="mb-2 flex items-center gap-1 text-xs text-muted-foreground">
        <span>交易中心</span>
        <span aria-hidden>/</span>
        <span className="font-medium text-foreground">售后工单</span>
      </nav>
      <p className="bx-kicker mb-2">AFTERSALE</p>
      <PageHeader
        title="售后工单"
        total={views.all}
        totalLabel="待处理售后"
        actions={<><PlatformLinkBadge /><Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button></>}
      />
      <p className="mt-1 text-sm text-muted-foreground">交易中心 · 按订单聚合退款/退货协商，与客服咨询分开处理。</p>

      <AgentHandoffBar
        domain="aftersale"
        domainLabel="交易中心"
        route="aftersale"
        resourceIds={selectedIds}
        selection={{
          filters: { stage: filters.stage, platform: filters.platform, keyword: filters.keyword, demo: filters.demo },
          views, selected_count: selectedIds.length,
        }}
        contextSummary={`待处理售后 ${views.all} 单 · 协商中 ${views.negotiating} 单 · 已选 ${selectedIds.length} 单`}
        presets={[
          { label: '梳理售后积压', instruction: '梳理当前售后工单积压，按金额与时效排序，给出每单的处置建议与话术草稿；先不要发送。', artifacts: ['support_draft', 'disposition_plan'], title: '售后积压梳理' },
          { label: '为已选售后拟方案', instruction: '针对当前已选售后单，结合订单与政策依据给出退款/退货处置方案与协商话术草稿；先不要发送。', artifacts: ['support_draft'], title: '售后处置方案' },
        ]}
        className="mt-3"
      />

      <div className="mt-4">
        <SavedViewTabs
          active={filters.stage}
          onChange={(stage) => setFilters({ stage })}
          views={[
            { key: 'all', label: '全部', count: views.all },
            { key: 'refund', label: '退款', count: views.refund },
            { key: 'return', label: '退货', count: views.return },
            { key: 'negotiating', label: '协商中', count: views.negotiating, tone: views.negotiating ? 'danger' : 'default' },
          ]}
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-[260px]">
          <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input placeholder="搜索订单号/买家/商品/原因…" value={filters.keyword}
            onChange={(event) => setFilters({ keyword: event.target.value })} className="w-full pl-8" />
        </div>
        <Select value={filters.platform} onValueChange={(platform) => setFilters({ platform })}>
          <SelectTrigger className="w-[140px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            {PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={filters.demo} onValueChange={(demo) => setFilters({ demo })}>
          <SelectTrigger className="w-[170px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="show">含示例数据</SelectItem>
            <SelectItem value="hide">只看真实售后</SelectItem>
          </SelectContent>
        </Select>
        <ColumnPicker columns={COLUMN_DEFS} hidden={hidden} onToggle={toggle} />
        {hasActive && <Button variant="ghost" size="sm" onClick={clearFilters}>清除筛选</Button>}
      </div>

      <div className="mt-3">
        {loading ? <LoadingState label="正在加载售后工单…" variant="table" />
          : error ? <ErrorState text={error} onRetry={() => void load()} />
            : items.length ? (
              <DataTable
                columns={columns}
                data={items}
                getRowId={(row) => row.id}
                enableSearch={false}
                enableSelection
                selectedIds={selectedIds}
                onSelectionChange={(ids) => setSelectedIds(ids)}
                pageSize={15}
                totalLabel="件售后"
                onRowClick={(row) => void openDetail(row)}
              />
            ) : (
              <ListEmptyState
                kind={hasActive ? 'no-result' : 'no-data'}
                noun="售后工单"
                onClearFilters={clearFilters}
              />
            )}
      </div>

      <BatchBar count={selectedIds.length} onClear={() => setSelectedIds([])}>
        <Button size="sm" disabled={!batchDecidable.length || busy.startsWith('batch')}
          onClick={() => void batchDecide('agree')}>
          <Check /> 批量同意退款（{batchDecidable.length}）
        </Button>
        <Button size="sm" variant="destructive" disabled={!batchDecidable.length || busy.startsWith('batch')}
          onClick={() => void batchDecide('reject')}>
          <X /> 批量拒绝
        </Button>
      </BatchBar>

      <Sheet open={!!detail || detailLoading} onOpenChange={(open) => { if (!open) setDetailId(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle>售后详情</SheetTitle>
            <SheetDescription>核对订单、退款原因与协商历史后裁决；裁决会写入订单状态与处理记录。</SheetDescription>
          </SheetHeader>
          {detailLoading && !detail ? <LoadingState label="正在加载售后详情…" variant="list" /> : detail && (
            <div className="mt-5 space-y-5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={STAGE_META[detail.stage].variant}>{detail.stage_label}</Badge>
                <Badge variant="secondary">{detail.platform_label ?? '未关联订单'}</Badge>
                {detail.is_demo && <Badge variant="muted">示例数据</Badge>}
                <span className="text-sm text-muted-foreground">订单号：{detail.order_no ?? '未关联订单'}</span>
                {detail.order_no && (
                  <Button variant="ghost" size="sm" onClick={() => void copyOrderNo(detail.order_no)}><Copy /> 复制</Button>
                )}
              </div>

              <div>
                <p className="mb-2 text-sm font-medium">订单信息</p>
                <DescriptionList items={[
                  { label: '买家', value: detail.buyer_label },
                  { label: '商品', value: detail.product_name ?? '未关联订单' },
                  { label: '规格', value: detail.sku ?? '—' },
                  { label: '订单金额', value: money(detail.amount) },
                  { label: '退款金额', value: detail.refund_amount == null ? '—' : money(detail.refund_amount) },
                  { label: '订单状态', value: detail.order_status_label ?? '—' },
                  { label: '付款 / 履约', value: `${detail.payment_status_label ?? '—'} / ${detail.fulfillment_status_label ?? '—'}` },
                  { label: '下单时间', value: fmtTime(detail.ordered_at) },
                ]} />
              </div>

              <div>
                <p className="mb-2 text-sm font-medium">退款原因</p>
                <p className="rounded-lg border bg-muted/40 p-3 text-sm leading-6">
                  {detail.reason_label}
                  <span className="block text-xs text-muted-foreground">来源：{detail.reason_source}</span>
                </p>
              </div>

              <div>
                <p className="mb-2 text-sm font-medium">买家凭证</p>
                {detail.has_evidence ? (
                  <p className="rounded-lg border bg-muted/40 p-3 text-sm">买家已上传 {detail.evidence.length} 项凭证，请在订单渠道后台核对原件。</p>
                ) : (
                  <p className="flex items-center gap-2 rounded-lg border border-dashed bg-muted/40 p-3 text-sm text-muted-foreground">
                    <ImageOff className="h-4 w-4" /> 买家未上传凭证。如需凭证核实，可转客服请买家补充。
                  </p>
                )}
              </div>

              <div>
                <p className="mb-2 text-sm font-medium">协商历史</p>
                {detail.timeline.length ? (
                  <ol className="space-y-3 border-l pl-4">
                    {detail.timeline.map((event, index) => (
                      <li key={index} className="relative text-sm">
                        <span className="absolute left-[-21px] top-1.5 h-2.5 w-2.5 rounded-full bg-primary" />
                        <span className="flex flex-wrap items-center gap-2">
                          <Badge variant={event.kind === 'buyer_request' ? 'warning' : event.kind === 'send_receipt' ? 'success' : 'secondary'}>
                            {event.kind === 'buyer_request' ? '买家诉求' : event.kind === 'send_receipt' ? '发送回执' : event.kind === 'order_status' ? '订单状态' : '处理记录'}
                          </Badge>
                          <span className="text-xs text-muted-foreground">{fmtTime(event.at)} · {event.actor}</span>
                        </span>
                        <span className="mt-1 block leading-6">{event.text}</span>
                      </li>
                    ))}
                  </ol>
                ) : <p className="text-sm text-muted-foreground">暂无协商记录。</p>}
              </div>

              <div>
                <p className="mb-2 text-sm font-medium">裁决备注（可选，写入处理记录）</p>
                <Textarea rows={2} value={decideNote} placeholder="如：同意退款，商品寄回后验收"
                  onChange={(event) => setDecideNote(event.target.value)} />
              </div>
              <div className="flex flex-wrap gap-2 pb-4">
                {detail.available_actions.includes('agree') && (
                  <Button disabled={busy.startsWith(detail.id)} onClick={() => void decide(detail, 'agree')}>
                    <Check /> 同意退款
                  </Button>
                )}
                {detail.available_actions.includes('reject') && (
                  <Button variant="destructive" disabled={busy.startsWith(detail.id)} onClick={() => void decide(detail, 'reject')}>
                    <X /> 拒绝退款
                  </Button>
                )}
                {detail.available_actions.includes('transfer') && (
                  <Button variant="outline" disabled={busy.startsWith(detail.id)} onClick={() => void decide(detail, 'transfer')}>
                    <Headset /> 转客服处理
                  </Button>
                )}
              </div>
            </div>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}
