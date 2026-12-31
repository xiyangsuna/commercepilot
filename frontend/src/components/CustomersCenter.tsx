import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Download, Headset, History, MessageSquare, NotebookPen, Package,
  RefreshCw, Search, Tag, X,
} from 'lucide-react';
import { friendlyError } from '../api';
import AgentHandoffBar from './AgentHandoffBar';
import {
  customersApi, type CustomerDetail, type CustomersList, type CommerceExportRecord,
  type UnlinkedList,
} from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Textarea } from '@/components/ui/textarea';
import {
  BatchBar, ColumnPicker, ListEmptyState, PageHeader, SavedViewTabs,
  useColumnVisibility, useUrlFilters, type SavedView,
} from '@/components/ui/list-kit';
import { DescriptionList, EmptyState, ErrorState, LoadingState, fmtTime, money, toast } from './shared';

const ORDER_STATUS_LABELS: Record<string, string> = {
  pending_ship: '待发货', shipped: '已发货', completed: '已完成',
  refunding: '退款中', refunded: '已退款', cancelled: '已取消',
};
const TICKET_CATEGORY_LABELS: Record<string, string> = {
  complaint: '投诉', return: '退货退款', address_change: '改地址',
  order_status: '订单状态', pre_sale: '售前咨询',
};
const PLATFORM_LABELS: Record<string, string> = {
  taobao: '淘宝', pinduoduo: '拼多多', douyin: '抖音', jd: '京东', manual: '手工',
};
const PAGE_SIZE = 20;

const COLUMNS = [
  { key: 'label', label: '客户', locked: true },
  { key: 'segments', label: '人群/标签' },
  { key: 'purchase_count', label: '购买次数' },
  { key: 'purchase_amount', label: '购买金额' },
  { key: 'avg', label: '客单价' },
  { key: 'last_order', label: '最近购买' },
  { key: 'consults', label: '咨询次数' },
  { key: 'last_consult', label: '最近咨询' },
  { key: 'risk', label: '风险标注' },
];

function RiskBadge({ level }: { level: string }) {
  if (level === '高') return <Badge variant="danger">风险 高</Badge>;
  if (level === '中') return <Badge variant="warning">风险 中</Badge>;
  if (level === '低') return <Badge variant="info">风险 低</Badge>;
  return <Badge variant="muted">无风险标记</Badge>;
}

function Pager({ page, totalPages, total, onPage }: {
  page: number; totalPages: number; total: number; onPage: (p: number) => void;
}) {
  if (totalPages <= 1) return <p className="text-sm text-muted-foreground">共 {total} 条</p>;
  return (
    <div className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">共 {total} 条 · 第 {page}/{totalPages} 页</span>
      <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => onPage(page - 1)}>上一页</Button>
      <Button size="sm" variant="outline" disabled={page >= totalPages} onClick={() => onPage(page + 1)}>下一页</Button>
    </div>
  );
}

export default function CustomersCenter({ onOpenSupport }: { onOpenSupport?: () => void }) {
  const defaults = useMemo(() => ({ view: 'all', q: '', sort: 'recent', risk: '', page: '1' }), []);
  const { filters, setFilters, clearFilters, hasActive } = useUrlFilters(defaults);
  const page = Math.max(1, Number(filters.page) || 1);
  const [selected, setSelected] = useState<string[]>([]);
  const [bulkTag, setBulkTag] = useState('');
  const [detailKey, setDetailKey] = useState<string | null>(null);
  const [newTag, setNewTag] = useState('');
  const [newNote, setNewNote] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<CommerceExportRecord[]>([]);
  const cols = useColumnVisibility('customers', COLUMNS);

  const queryClient = useQueryClient();
  // 批 6：列表迁 useQuery，key 带视图/搜索/排序/风险/分页；unlinked 视图的双拉取（未关联列表 + 计数用列表）保留在同一 queryFn。
  const listQuery = useQuery({
    queryKey: ['customers', 'list', {
      view: filters.view, q: filters.q, sort: filters.sort, risk: filters.risk, page,
    }],
    queryFn: async (): Promise<{ data: CustomersList; unlinked: UnlinkedList | null }> => {
      if (filters.view === 'unlinked') {
        const unlinkedRes = await customersApi.unlinked(page, PAGE_SIZE);
        const listRes = await customersApi.list({ page: 1, page_size: 1 });
        return { data: listRes, unlinked: unlinkedRes };
      }
      const listRes = await customersApi.list({
        q: filters.q, page, page_size: PAGE_SIZE, sort: filters.sort,
        risk: filters.risk, segment: filters.view === 'all' ? '' : filters.view,
      });
      return { data: listRes, unlinked: null };
    },
  });
  const data: CustomersList | null = listQuery.data?.data ?? null;
  const unlinked: UnlinkedList | null = listQuery.data?.unlinked ?? null;
  const loading = listQuery.isPending;
  const error = listQuery.error ? friendlyError(listQuery.error, '客户档案加载失败，请稍后重试') : '';
  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['customers'] }),
    [queryClient],
  );

  // 批 6：详情迁 useQuery(enabled: !!key)。
  const detailQuery = useQuery({
    queryKey: ['customers', 'detail', detailKey],
    queryFn: () => customersApi.detail(detailKey!),
    enabled: !!detailKey,
  });
  const detail: CustomerDetail | null = detailQuery.data ?? null;
  const detailLoading = !!detailKey && detailQuery.isPending;
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '客户详情加载失败'));
  }, [detailQuery.error]);

  const openDetail = (key: string) => {
    setDetailKey(key);
    // 与原命令式拉取一致：每次打开都拉最新详情。
    void queryClient.invalidateQueries({ queryKey: ['customers', 'detail', key] });
  };

  const refreshDetail = async () => {
    await load();
  };

  const views: SavedView[] = [
    { key: 'all', label: '全部客户', count: data?.segment_counts.all ?? null },
    { key: 'repeat', label: '复购客户', count: data?.segment_counts.repeat ?? null },
    { key: 'high_value', label: '高价值客户', count: data?.segment_counts.high_value ?? null },
    { key: 'risk', label: '风险客户', count: data?.segment_counts.risk ?? null, tone: 'danger' },
    { key: 'tagged', label: '已打标签', count: data?.segment_counts.tagged ?? null },
    { key: 'unlinked', label: '未关联咨询', count: data?.unlinked_count ?? null, tone: 'warning' },
  ];

  const doExport = async () => {
    try {
      const rec = await customersApi.exportCsv({
        q: filters.q, segment: filters.view === 'all' || filters.view === 'unlinked' ? '' : filters.view,
        risk: filters.risk,
      });
      toast.success(rec.notice ?? `已导出 ${rec.rows} 位客户`);
      window.open(rec.download_path, '_blank');
    } catch (err) {
      toast.error(friendlyError(err, '导出失败'));
    }
  };

  const openHistory = async () => {
    setHistoryOpen(true);
    try {
      setHistory((await customersApi.exportHistory()).items);
    } catch (err) {
      toast.error(friendlyError(err, '导出历史加载失败'));
    }
  };

  const bulkAddTag = async () => {
    if (!bulkTag.trim() || selected.length === 0) return;
    try {
      for (const key of selected) await customersApi.addTag(key, bulkTag.trim());
      toast.success(`已给 ${selected.length} 位客户打上「${bulkTag.trim()}」`);
      setBulkTag('');
      setSelected([]);
      void load();
    } catch (err) {
      toast.error(friendlyError(err, '批量打标签失败'));
    }
  };

  const toggleSelect = (key: string, checked: boolean) =>
    setSelected((prev) => (checked ? [...prev, key] : prev.filter((k) => k !== key)));

  const emptyKind = data && data.segment_counts.all === 0 ? 'no-data' : 'no-result';

  return (
    <div className="space-y-6">
      <p className="bx-kicker mb-2">CUSTOMERS</p>
      <PageHeader
        title="客户档案"
        total={data?.segment_counts.all ?? null}
        totalLabel="位客户"
        actions={(
          <>
            {onOpenSupport && <Button variant="outline" onClick={onOpenSupport}><Headset /> 客服处理</Button>}
            <Button onClick={() => void doExport()}><Download /> 导出客户</Button>
          </>
        )}
        overflow={(
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={() => void openHistory()}><History /> 导出历史</Button>
            <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}><RefreshCw /> 刷新</Button>
          </div>
        )}
      />
      <p className="text-xs text-muted-foreground">
        口径：订单买家昵称与客服工单联系人只读聚合；购买金额为订单实收合计，演示工单默认排除
        {data ? `（已排除 ${data.demo_tickets_excluded} 张）` : ''}。数据截至 {fmtTime(data?.data_as_of)}。
        {data?.segment_rules ?? ''}
      </p>

      {data && !data.orders_ready && data.orders_notice && (
        <Alert>
          <AlertTitle>订单数据尚未并入</AlertTitle>
          <AlertDescription>{data.orders_notice}</AlertDescription>
        </Alert>
      )}
      {error && <ErrorState text={error} onRetry={() => void load()} />}

      <AgentHandoffBar
        domain="customers"
        domainLabel="客户中心"
        route="customers"
        resourceIds={selected}
        selection={{
          filters: { view: filters.view, q: filters.q, sort: filters.sort, risk: filters.risk },
          total_customers: data?.segment_counts.all ?? null,
          selected_count: selected.length,
        }}
        contextSummary={`客户 ${data?.segment_counts.all ?? '—'} 位 · 已选 ${selected.length} 位`}
        presets={[
          { label: '识别高风险客户', instruction: '基于订单与售后记录识别当前筛选下高风险/高价值客户，给出分层跟进建议与话术草稿；先不要发送。', artifacts: ['disposition_plan'], title: '客户分层跟进' },
          { label: '为已选客户拟跟进', instruction: '为当前已选客户逐个生成跟进要点与话术草稿，标注依据（订单/售后记录）；先不要发送。', artifacts: ['support_draft'], title: '客户跟进草稿' },
        ]}
      />

      <SavedViewTabs
        views={views}
        active={filters.view}
        onChange={(view) => { setSelected([]); setFilters({ view, page: '1' }); }}
      />

      {filters.view !== 'unlinked' && (
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              value={filters.q}
              onChange={(e) => setFilters({ q: e.target.value, page: '1' })}
              placeholder="搜索客户昵称或标签"
              className="w-52 pl-8"
            />
          </div>
          <Select value={filters.sort} onValueChange={(sort) => setFilters({ sort, page: '1' })}>
            <SelectTrigger className="w-36"><SelectValue placeholder="排序" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="recent">最近活跃</SelectItem>
              <SelectItem value="amount">购买金额</SelectItem>
              <SelectItem value="orders">购买次数</SelectItem>
              <SelectItem value="consults">咨询次数</SelectItem>
            </SelectContent>
          </Select>
          <Select value={filters.risk || 'all'} onValueChange={(v) => setFilters({ risk: v === 'all' ? '' : v, page: '1' })}>
            <SelectTrigger className="w-32"><SelectValue placeholder="风险等级" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部风险</SelectItem>
              <SelectItem value="高">风险 高</SelectItem>
              <SelectItem value="中">风险 中</SelectItem>
              <SelectItem value="低">风险 低</SelectItem>
              <SelectItem value="无">无风险</SelectItem>
            </SelectContent>
          </Select>
          <ColumnPicker columns={cols.columns} hidden={cols.hidden} onToggle={cols.toggle} />
          {hasActive && (
            <Button variant="ghost" size="sm" onClick={clearFilters}><X /> 清除筛选</Button>
          )}
        </div>
      )}

      {loading && !data ? <LoadingState variant="table" label="正在聚合客户档案…" /> : filters.view === 'unlinked' ? (
        <div className="space-y-3">
          <p className="text-sm text-muted-foreground">{unlinked?.link_rule} {unlinked?.notice}</p>
          {unlinked && unlinked.total === 0 ? (
            <ListEmptyState kind="no-data" noun="未关联咨询" />
          ) : (
            <>
              <div className="overflow-x-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>工单</TableHead><TableHead>分类</TableHead>
                      <TableHead>咨询内容</TableHead><TableHead>关联订单</TableHead>
                      <TableHead>未关联原因</TableHead><TableHead>时间</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(unlinked?.items ?? []).map((t) => (
                      <TableRow key={t.ticket_id}>
                        <TableCell className="font-medium">{t.ticket_id}</TableCell>
                        <TableCell>{TICKET_CATEGORY_LABELS[t.category] ?? t.category}</TableCell>
                        <TableCell className="max-w-xs truncate">{t.text}</TableCell>
                        <TableCell>{t.order_id ?? '—'}</TableCell>
                        <TableCell className="text-muted-foreground">{t.unlinked_reason}</TableCell>
                        <TableCell>{fmtTime(t.created_at)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <Pager page={page} totalPages={unlinked?.total_pages ?? 0} total={unlinked?.total ?? 0}
                onPage={(p) => setFilters({ page: String(p) })} />
            </>
          )}
        </div>
      ) : data && data.total === 0 ? (
        <ListEmptyState
          kind={emptyKind}
          noun="客户"
          onClearFilters={emptyKind === 'no-result' ? clearFilters : undefined}
          onImport={emptyKind === 'no-data' ? () => toast.info('请在交易中心导入订单，或等待客服工单产生联系人后自动聚合') : undefined}
        />
      ) : (
        <div className="space-y-3">
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">
                    <Checkbox
                      aria-label="全选本页"
                      checked={data != null && data.items.length > 0 && data.items.every((i) => selected.includes(i.key))}
                      onCheckedChange={(v) => setSelected(v ? (data?.items.map((i) => i.key) ?? []) : [])}
                    />
                  </TableHead>
                  {cols.visible('label') && <TableHead>客户</TableHead>}
                  {cols.visible('segments') && <TableHead>人群/标签</TableHead>}
                  {cols.visible('purchase_count') && <TableHead className="text-right">购买次数</TableHead>}
                  {cols.visible('purchase_amount') && <TableHead className="text-right">购买金额</TableHead>}
                  {cols.visible('avg') && <TableHead className="text-right">客单价</TableHead>}
                  {cols.visible('last_order') && <TableHead>最近购买</TableHead>}
                  {cols.visible('consults') && <TableHead className="text-right">咨询次数</TableHead>}
                  {cols.visible('last_consult') && <TableHead>最近咨询</TableHead>}
                  {cols.visible('risk') && <TableHead>风险标注</TableHead>}
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(data?.items ?? []).map((c) => (
                  <TableRow key={c.key} className="cursor-pointer" onClick={() => void openDetail(c.key)}>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <Checkbox aria-label={`选择 ${c.label}`} checked={selected.includes(c.key)}
                        onCheckedChange={(v) => toggleSelect(c.key, !!v)} />
                    </TableCell>
                    {cols.visible('label') && <TableCell className="font-medium">{c.label}</TableCell>}
                    {cols.visible('segments') && (
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {c.segment_labels.map((s) => <Badge key={s} variant="info">{s}</Badge>)}
                          {c.tags.map((t) => <Badge key={t} variant="muted">{t}</Badge>)}
                          {c.segment_labels.length === 0 && c.tags.length === 0 && <span className="text-muted-foreground">—</span>}
                        </div>
                      </TableCell>
                    )}
                    {cols.visible('purchase_count') && <TableCell className="text-right tabular-nums">{c.purchase_count}</TableCell>}
                    {cols.visible('purchase_amount') && <TableCell className="text-right tabular-nums">{money(c.purchase_amount)}</TableCell>}
                    {cols.visible('avg') && <TableCell className="text-right tabular-nums">{money(c.avg_order_amount)}</TableCell>}
                    {cols.visible('last_order') && <TableCell>{fmtTime(c.last_order_at)}</TableCell>}
                    {cols.visible('consults') && <TableCell className="text-right tabular-nums">{c.consultation_count}</TableCell>}
                    {cols.visible('last_consult') && <TableCell>{fmtTime(c.last_consultation_at)}</TableCell>}
                    {cols.visible('risk') && (
                      <TableCell>
                        <div className="flex flex-wrap items-center gap-1">
                          <RiskBadge level={c.risk_level} />
                          {c.risk_flags.map((f) => (
                            <Badge key={f.code} variant={f.level === '高' ? 'danger' : f.level === '中' ? 'warning' : 'info'}>{f.label}</Badge>
                          ))}
                        </div>
                      </TableCell>
                    )}
                    <TableCell className="text-right">
                      <Button size="sm" variant="outline" onClick={(e) => { e.stopPropagation(); void openDetail(c.key); }}>查看档案</Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pager page={page} totalPages={data?.total_pages ?? 0} total={data?.total ?? 0}
            onPage={(p) => setFilters({ page: String(p) })} />
        </div>
      )}

      <BatchBar count={selected.length} onClear={() => setSelected([])}>
        <Input value={bulkTag} onChange={(e) => setBulkTag(e.target.value)} placeholder="标签名" className="h-8 w-32" />
        <Button size="sm" onClick={() => void bulkAddTag()} disabled={!bulkTag.trim()}><Tag /> 批量打标签</Button>
        <Button size="sm" variant="outline" onClick={() => void doExport()}><Download /> 导出当前筛选</Button>
      </BatchBar>

      <Sheet open={historyOpen} onOpenChange={setHistoryOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle>客户导出历史</SheetTitle>
            <SheetDescription>导出按生成时筛选口径快照，文件可重复下载。</SheetDescription>
          </SheetHeader>
          <div className="mt-4 space-y-2">
            {history.length === 0 ? (
              <EmptyState compact title="暂无导出记录" description="点击「导出客户」生成第一份导出文件。" />
            ) : history.map((h) => (
              <div key={h.id} className="flex items-center justify-between gap-2 rounded-xl border p-4 text-sm">
                <div>
                  <p className="font-medium">{h.filename} · {h.rows} 行</p>
                  <p className="text-xs text-muted-foreground">{h.filter_desc} · {fmtTime(h.created_at)}</p>
                </div>
                <Button size="sm" variant="outline" onClick={() => window.open(h.download_path, '_blank')}>下载</Button>
              </div>
            ))}
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={detail !== null || detailLoading} onOpenChange={(open) => { if (!open) setDetailKey(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>客户档案{detail ? `：${detail.label}` : ''}</SheetTitle>
            <SheetDescription>订单、咨询与内部备注混合时间线；内部备注仅商家可见。</SheetDescription>
          </SheetHeader>
          <div className="mt-4 space-y-5">
            {detailLoading || !detail ? <LoadingState variant="list" label="正在加载客户详情…" /> : (
              <>
                <div className="flex flex-wrap gap-1.5">
                  {detail.segment_labels.map((s) => <Badge key={s} variant="info">{s}</Badge>)}
                  <RiskBadge level={detail.risk_level} />
                </div>
                <DescriptionList columns={2} items={[
                  { label: '数据来源', value: detail.profile.source_desc },
                  { label: '涉及渠道', value: detail.profile.platforms.map((p) => PLATFORM_LABELS[p] ?? p).join('、') || '—' },
                  { label: '首次活跃', value: fmtTime(detail.profile.first_activity_at) },
                  { label: '最近活跃', value: fmtTime(detail.profile.last_activity_at) },
                  { label: '购买次数', value: detail.stats.purchase_count },
                  { label: '购买金额', value: money(detail.stats.purchase_amount) },
                  { label: '客单价', value: money(detail.stats.avg_order_amount) },
                  { label: '最近购买', value: fmtTime(detail.stats.last_purchase_at) },
                  { label: '退款订单', value: detail.stats.refund_order_count },
                  { label: '咨询/工单', value: `${detail.stats.consultation_count} / ${detail.stats.ticket_count}` },
                ]} />
                <p className="text-xs text-muted-foreground">{detail.stats.basis} 数据截至 {fmtTime(detail.data_as_of)}。</p>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">自定义标签</h3>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {detail.tags.map((t) => (
                      <Badge key={t} variant="muted">
                        {t}
                        <button aria-label={`删除标签 ${t}`} className="ml-1"
                          onClick={() => void customersApi.removeTag(detail.key, t).then(refreshDetail).catch((e) => toast.error(friendlyError(e, '删除标签失败')))}>
                          <X className="h-3 w-3" />
                        </button>
                      </Badge>
                    ))}
                    <Input value={newTag} onChange={(e) => setNewTag(e.target.value)} placeholder="新标签" className="h-8 w-28" />
                    <Button size="sm" variant="outline" disabled={!newTag.trim()}
                      onClick={() => void customersApi.addTag(detail.key, newTag.trim()).then(() => { setNewTag(''); return refreshDetail(); }).catch((e) => toast.error(friendlyError(e, '添加标签失败')))}>
                      添加
                    </Button>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">{detail.segment_rules}</p>
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">风险标注</h3>
                  {detail.risk_flags.length === 0 ? (
                    <p className="text-sm text-muted-foreground">未命中风险规则。</p>
                  ) : (
                    <ul className="space-y-2">
                      {detail.risk_flags.map((f) => (
                        <li key={f.code} className="rounded-xl border p-4 text-sm leading-6">
                          <Badge variant={f.level === '高' ? 'danger' : f.level === '中' ? 'warning' : 'info'}>{f.label} · {f.level}</Badge>
                          <p className="mt-1 text-muted-foreground">依据：{f.basis}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="mt-2 text-xs leading-5 text-muted-foreground">{detail.risk_rules}</p>
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">客户时间线</h3>
                  <ol className="space-y-3 border-l pl-4">
                    {detail.timeline.map((e, i) => (
                      <li key={`${e.type}-${e.ref_id}-${i}`} className="relative text-sm">
                        <span className="absolute left-[-21px] top-0.5 rounded-full bg-background p-0.5">
                          {e.type === 'order' ? <Package className="h-3.5 w-3.5" />
                            : e.type === 'note' ? <NotebookPen className="h-3.5 w-3.5" />
                            : <MessageSquare className="h-3.5 w-3.5" />}
                        </span>
                        <p className="font-medium">
                          {e.title}
                          {e.type === 'note' && <Badge variant="warning" className="ml-2">内部备注{e.author ? ` · ${e.author}` : ''}</Badge>}
                          <span className="ml-2 font-normal text-muted-foreground">{fmtTime(e.at)}</span>
                        </p>
                        <p className="text-muted-foreground">{e.detail}</p>
                      </li>
                    ))}
                  </ol>
                  <div className="mt-3 space-y-2">
                    <Textarea value={newNote} onChange={(e) => setNewNote(e.target.value)}
                      placeholder="添加内部备注（仅商家可见，不发送给买家）" rows={2} />
                    <Button size="sm" disabled={!newNote.trim()}
                      onClick={() => void customersApi.addNote(detail.key, newNote.trim()).then(() => { setNewNote(''); return refreshDetail(); }).catch((e) => toast.error(friendlyError(e, '添加备注失败')))}>
                      保存备注
                    </Button>
                  </div>
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">订单记录（{detail.orders.length}）</h3>
                  {!detail.orders_ready ? (
                    <p className="text-sm text-muted-foreground">{detail.orders_notice}</p>
                  ) : detail.orders.length === 0 ? (
                    <p className="text-sm text-muted-foreground">该客户暂无订单记录（仅咨询未下单）。</p>
                  ) : (
                    <div className="overflow-x-auto rounded-lg border">
                      <Table>
                        <TableHeader>
                          <TableRow><TableHead>订单号</TableHead><TableHead>渠道</TableHead><TableHead>状态</TableHead><TableHead className="text-right">金额</TableHead><TableHead>时间</TableHead></TableRow>
                        </TableHeader>
                        <TableBody>
                          {detail.orders.map((o) => (
                            <TableRow key={o.id}>
                              <TableCell className="font-medium">{o.id}</TableCell>
                              <TableCell>{o.platform ? (PLATFORM_LABELS[o.platform] ?? o.platform) : '—'}</TableCell>
                              <TableCell>{ORDER_STATUS_LABELS[o.status ?? ''] ?? o.status ?? '未知状态'}</TableCell>
                              <TableCell className="text-right tabular-nums">{money(o.amount)}</TableCell>
                              <TableCell>{fmtTime(o.created_at)}</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  )}
                </div>

                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <h3 className="text-sm font-semibold">咨询工单（{detail.tickets.length}）</h3>
                    {onOpenSupport && detail.tickets.length > 0 && (
                      <Button size="sm" variant="outline" onClick={onOpenSupport}><Headset /> 去客服处理</Button>
                    )}
                  </div>
                  {detail.tickets.length === 0 ? (
                    <p className="text-sm text-muted-foreground">该客户暂无咨询工单。</p>
                  ) : (
                    <ul className="space-y-2">
                      {detail.tickets.map((t) => (
                        <li key={t.id} className="rounded-xl border p-4 text-sm leading-6">
                          <span className="font-medium">{t.id}</span>
                          <Badge variant="muted" className="ml-2">{TICKET_CATEGORY_LABELS[t.category] ?? t.category}</Badge>
                          <span className="ml-2 text-muted-foreground">{fmtTime(t.created_at)}</span>
                          <p className="text-muted-foreground">{t.text}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
