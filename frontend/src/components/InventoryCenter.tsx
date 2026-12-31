import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import PlatformLinkBadge from './PlatformLinkBadge';
import {
  ArrowLeftRight, ClipboardCheck, Download, History, PackagePlus,
  RefreshCw, Search, Truck, Upload, X,
} from 'lucide-react';
import { friendlyError } from '../api';
import AgentHandoffBar from './AgentHandoffBar';
import {
  inventoryApi, type DeductResult, type CommerceExportRecord, type ForecastResult,
  type InventoryList, type Purchase, type Shipment, type Sku, type SkuDetail,
  type Stocktake, type Supplier, type Transfer,
} from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import {
  BatchBar, ColumnPicker, ListEmptyState, PageHeader, SavedViewTabs,
  useColumnVisibility, useUrlFilters, type SavedView,
} from '@/components/ui/list-kit';
import { DescriptionList, EmptyState, ErrorState, FormField, LoadingState, SectionCard, fmtTime, money, toast } from './shared';

const CHANNEL_LABELS: Record<string, string> = {
  taobao: '淘宝', pinduoduo: '拼多多', douyin: '抖音', jd: '京东', manual: '手工',
};
const channelLabel = (c: string) => (c ? (CHANNEL_LABELS[c] ?? c) : '通用');
const PAGE_SIZE = 20;

const EMPTY_SUPPLIERS: Supplier[] = [];
const EMPTY_PURCHASES: Purchase[] = [];
const EMPTY_STOCKTAKES: Stocktake[] = [];
const EMPTY_TRANSFERS: Transfer[] = [];
const EMPTY_SHIPMENTS: Shipment[] = [];

const COLUMNS = [
  { key: 'sku', label: 'SKU', locked: true },
  { key: 'channel', label: '渠道' },
  { key: 'on_hand', label: '在手' },
  { key: 'available', label: '可用' },
  { key: 'committed', label: '已占用' },
  { key: 'in_transit', label: '在途' },
  { key: 'threshold', label: '预警阈值' },
  { key: 'sellable', label: '可售天数' },
  { key: 'sales30', label: '近30日销量' },
  { key: 'updated', label: '更新时间' },
];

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

function SellableCell({ sku }: { sku: Sku }) {
  if (sku.sellable_days == null) {
    return <span className="text-muted-foreground" title={sku.sellable_note ?? ''}>无销量数据</span>;
  }
  const tone = sku.sellable_days < 7 ? 'danger' : sku.sellable_days < 14 ? 'warning' : 'success';
  return <Badge variant={tone}>{sku.sellable_days} 天</Badge>;
}

export default function InventoryCenter({ initialTab = 'ledger' }: { initialTab?: string }) {
  const defaults = useMemo(() => ({ tab: initialTab, view: 'all', q: '', channel: '', sort: 'sku', page: '1' }), [initialTab]);
  const { filters, setFilters, clearFilters, hasActive } = useUrlFilters(defaults);
  const page = Math.max(1, Number(filters.page) || 1);
  const [selected, setSelected] = useState<string[]>([]);
  const [bulkThreshold, setBulkThreshold] = useState('');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [editQty, setEditQty] = useState('');
  const [editThreshold, setEditThreshold] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<CommerceExportRecord[]>([]);
  const cols = useColumnVisibility('inventory', COLUMNS);

  const [fcParams, setFcParams] = useState({ days: 30, lead: 7, review: 7 });
  const [activeStocktake, setActiveStocktake] = useState<Stocktake | null>(null);
  const [countedDraft, setCountedDraft] = useState<Record<string, string>>({});
  const [transferForm, setTransferForm] = useState({ sku_id: '', quantity: '', to_channel: '' });
  const [deductResult, setDeductResult] = useState<DeductResult | null>(null);
  const [skuForm, setSkuForm] = useState({ sku_code: '', product_name: '', spec: '', quantity: '0', alert_threshold: '0', warehouse: '', channel: '' });
  const [csvText, setCsvText] = useState('');
  const [importReport, setImportReport] = useState<{ imported: number; updated: number; deduped: number; failed: { line: number; reason: string }[] } | null>(null);
  const [supplierForm, setSupplierForm] = useState({ name: '', contact: '', categories: '', payment_terms: '' });
  const [purchaseForm, setPurchaseForm] = useState({ sku_id: '', quantity: '', unit_price: '', supplier_id: '' });

  const queryClient = useQueryClient();
  // 批 6：台账列表迁 useQuery，key 带搜索/视图/渠道/排序/分页；刷新统一走领域前缀失效。
  const listQuery = useQuery({
    queryKey: ['inventory', 'list', {
      q: filters.q, view: filters.view, channel: filters.channel, sort: filters.sort, page,
    }],
    queryFn: () => inventoryApi.list({
      q: filters.q, low_only: filters.view === 'low', channel: filters.channel,
      page, page_size: PAGE_SIZE, sort: filters.sort,
    }),
  });
  const data: InventoryList | null = listQuery.data ?? null;
  const loading = listQuery.isPending;
  const error = listQuery.error ? friendlyError(listQuery.error, '库存台账加载失败，请稍后重试') : '';
  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['inventory'] }),
    [queryClient],
  );

  // 批 6：各页签拉取迁 useQuery(enabled: 当前页签)，替代原按页签分发的 effect；失败仍以原友好文案 toast 提示。
  const forecastQuery = useQuery({
    queryKey: ['inventory', 'forecast', fcParams],
    queryFn: () => inventoryApi.forecast(fcParams.days, fcParams.lead, fcParams.review),
    enabled: filters.tab === 'forecast',
  });
  const forecast: ForecastResult | null = forecastQuery.data ?? null;
  const purchasesQuery = useQuery({
    queryKey: ['inventory', 'purchases'],
    queryFn: async () => {
      const [s, p] = await Promise.all([inventoryApi.suppliers(), inventoryApi.purchases()]);
      return { suppliers: s.items, purchases: p.items };
    },
    enabled: filters.tab === 'purchases',
  });
  const suppliers = purchasesQuery.data?.suppliers ?? EMPTY_SUPPLIERS;
  const purchases = purchasesQuery.data?.purchases ?? EMPTY_PURCHASES;
  const stocktakesQuery = useQuery({
    queryKey: ['inventory', 'stocktakes'],
    queryFn: () => inventoryApi.stocktakes(),
    enabled: filters.tab === 'stocktake',
  });
  const stocktakes = stocktakesQuery.data?.items ?? EMPTY_STOCKTAKES;
  const transfersQuery = useQuery({
    queryKey: ['inventory', 'transfers'],
    queryFn: () => inventoryApi.transfers(),
    enabled: filters.tab === 'transfer',
  });
  const transfers = transfersQuery.data?.items ?? EMPTY_TRANSFERS;
  const transferNotice: string | null = transfersQuery.data?.notice ?? null;
  const shipmentsQuery = useQuery({
    queryKey: ['inventory', 'shipments'],
    queryFn: () => inventoryApi.shipments(),
    enabled: filters.tab === 'shipments',
  });
  const shipments = shipmentsQuery.data?.items ?? EMPTY_SHIPMENTS;
  const shipmentsNotice: string | null = shipmentsQuery.data?.notice ?? null;

  const loadForecast = load;
  const loadPurchases = load;
  const loadStocktakes = load;
  const loadTransfers = load;

  useEffect(() => {
    if (forecastQuery.error) toast.error(friendlyError(forecastQuery.error, '补货建议加载失败'));
  }, [forecastQuery.error]);
  useEffect(() => {
    if (purchasesQuery.error) toast.error(friendlyError(purchasesQuery.error, '采购数据加载失败'));
  }, [purchasesQuery.error]);
  useEffect(() => {
    if (stocktakesQuery.error) toast.error(friendlyError(stocktakesQuery.error, '盘点单加载失败'));
  }, [stocktakesQuery.error]);
  useEffect(() => {
    if (transfersQuery.error) toast.error(friendlyError(transfersQuery.error, '调拨记录加载失败'));
  }, [transfersQuery.error]);
  useEffect(() => {
    if (shipmentsQuery.error) toast.error(friendlyError(shipmentsQuery.error, '发货记录加载失败'));
  }, [shipmentsQuery.error]);

  // 批 6：详情迁 useQuery(enabled: !!id)；数据到达后回填调整表单（原 openDetail 的回填逻辑）。
  const detailQuery = useQuery({
    queryKey: ['inventory', 'detail', detailId],
    queryFn: () => inventoryApi.detail(detailId!),
    enabled: !!detailId,
  });
  const detail: SkuDetail | null = detailQuery.data ?? null;
  const detailLoading = !!detailId && detailQuery.isPending;
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, 'SKU 详情加载失败'));
  }, [detailQuery.error]);
  useEffect(() => {
    const d = detailQuery.data;
    if (!d) return;
    setEditQty(String(d.sku.quantity));
    setEditThreshold(String(d.sku.alert_threshold));
  }, [detailQuery.data]);

  const openDetail = (id: string) => {
    setDetailId(id);
    // 与原命令式拉取一致：每次打开都拉最新详情。
    void queryClient.invalidateQueries({ queryKey: ['inventory', 'detail', id] });
  };

  const saveSkuEdit = async () => {
    if (!detail) return;
    try {
      await inventoryApi.update(detail.sku.id, {
        quantity: Number(editQty), alert_threshold: Number(editThreshold),
        note: '详情抽屉手工调整',
      });
      toast.success('已保存调整并写入变动流水');
      await openDetail(detail.sku.id);
      void load();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    }
  };

  const doBulkThreshold = async () => {
    const thr = Number(bulkThreshold);
    if (!Number.isFinite(thr) || selected.length === 0) return;
    try {
      const r = await inventoryApi.bulkThreshold(selected, thr);
      toast.success(r.notice);
      setSelected([]);
      setBulkThreshold('');
      void load();
    } catch (err) {
      toast.error(friendlyError(err, '批量调整失败'));
    }
  };

  const doExport = async () => {
    try {
      const rec = await inventoryApi.exportCsv({
        q: filters.q, low_only: filters.view === 'low', channel: filters.channel,
      });
      toast.success(rec.notice ?? `已导出 ${rec.rows} 个 SKU`);
      window.open(rec.download_path, '_blank');
    } catch (err) {
      toast.error(friendlyError(err, '导出失败'));
    }
  };

  const views: SavedView[] = [
    { key: 'all', label: '全部 SKU', count: data && filters.view === 'all' ? data.total : null },
    { key: 'low', label: '低库存', count: data?.low_stock_count ?? null, tone: 'danger' },
  ];
  const emptyKind = data && data.total === 0 && !hasActive ? 'no-data' : 'no-result';

  return (
    <div className="space-y-6">
      <p className="bx-kicker mb-2">INVENTORY</p>
      <PageHeader
        title="库存台账"
        total={data?.total ?? null}
        totalLabel="个 SKU"
        actions={(
          <>
            <PlatformLinkBadge />
            <Button variant="outline" onClick={() => setFilters({ tab: 'import' })}><PackagePlus /> 新建 SKU</Button>
            <Button onClick={() => void doExport()}><Download /> 导出库存</Button>
          </>
        )}
        overflow={(
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={() => { setHistoryOpen(true); void inventoryApi.exportHistory().then((r) => setHistory(r.items)).catch((e) => toast.error(friendlyError(e, '导出历史加载失败'))); }}>
              <History /> 导出历史
            </Button>
            <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}><RefreshCw /> 刷新</Button>
          </div>
        )}
      />
      <p className="text-xs text-muted-foreground">
        {data?.layer_basis ?? '数量口径：在手=台账库存；可用=在手−已占用（待发货订单）；在途=已下单未到货采购。'}
        {' '}数据截至 {fmtTime(data?.data_as_of)}。
        {data ? ` 当前筛选：在手合计 ${data.total_quantity} 件 · 可用 ${data.total_available} 件 · 在途 ${data.total_in_transit} 件 · 低库存 ${data.low_stock_count} 个。` : ''}
      </p>
      {error && <ErrorState text={error} onRetry={() => void load()} />}

      <AgentHandoffBar
        domain={filters.tab === 'shipments' ? 'shipments' : 'inventory'}
        domainLabel="库存履约"
        route={filters.tab === 'shipments' ? 'shipments' : 'inventory'}
        resourceIds={selected}
        selection={{
          filters: { tab: filters.tab, view: filters.view, q: filters.q, channel: filters.channel, sort: filters.sort },
          total_sku: data?.total ?? null,
          low_stock_count: data?.low_stock_count ?? null,
          selected_count: selected.length,
        }}
        contextSummary={`SKU ${data?.total ?? '—'} 个 · 低库存 ${data?.low_stock_count ?? '—'} 个 · 已选 ${selected.length} 个`}
        presets={filters.tab === 'shipments' ? [
          { label: '巡检发货异常', instruction: '巡检发货记录异常（超时未揽收、物流停滞），按影响排序给出处置方案；先不要给客户发消息。', artifacts: ['anomaly_report', 'disposition_plan'], title: '发货异常巡检' },
        ] : [
          { label: '生成补货建议', instruction: '根据当前库存与近期销量生成补货建议，标注缺货风险与可售天数；先不要下采购单。', artifacts: ['replenishment_plan'], title: '补货建议' },
          { label: '核对低库存 SKU', instruction: '逐个核对低库存 SKU 的可售天数与在途情况，给出补货优先级与数量建议。', artifacts: ['replenishment_plan', 'anomaly_report'], title: '低库存核对' },
        ]}
      />

      <Tabs value={filters.tab} onValueChange={(tab) => setFilters({ tab })}>
        <TabsList>
          <TabsTrigger value="ledger">库存台账</TabsTrigger>
          <TabsTrigger value="forecast">补货建议</TabsTrigger>
          <TabsTrigger value="stocktake"><ClipboardCheck className="mr-1 h-4 w-4" />盘点单</TabsTrigger>
          <TabsTrigger value="transfer"><ArrowLeftRight className="mr-1 h-4 w-4" />调拨单</TabsTrigger>
          <TabsTrigger value="purchases">供应商与采购</TabsTrigger>
          <TabsTrigger value="import">导入与建 SKU</TabsTrigger>
          <TabsTrigger value="shipments">发货记录与扣减</TabsTrigger>
        </TabsList>

        <TabsContent value="ledger" className="space-y-6">
          <SavedViewTabs views={views} active={filters.view}
            onChange={(view) => { setSelected([]); setFilters({ view, page: '1' }); }} />
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input value={filters.q} onChange={(e) => setFilters({ q: e.target.value, page: '1' })}
                placeholder="搜索 SKU 编码/商品名/规格" className="w-56 pl-8" />
            </div>
            <Select value={filters.channel || 'all'} onValueChange={(v) => setFilters({ channel: v === 'all' ? '' : v, page: '1' })}>
              <SelectTrigger className="w-32"><SelectValue placeholder="渠道" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部渠道</SelectItem>
                {(data?.channels ?? []).map((c) => <SelectItem key={c} value={c}>{channelLabel(c)}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={filters.sort} onValueChange={(sort) => setFilters({ sort, page: '1' })}>
              <SelectTrigger className="w-36"><SelectValue placeholder="排序" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="sku">SKU 编码</SelectItem>
                <SelectItem value="sellable_days">可售天数</SelectItem>
                <SelectItem value="quantity">在手数量</SelectItem>
                <SelectItem value="shortage">缺口量</SelectItem>
                <SelectItem value="updated">最近更新</SelectItem>
              </SelectContent>
            </Select>
            <ColumnPicker columns={cols.columns} hidden={cols.hidden} onToggle={cols.toggle} />
            {hasActive && <Button variant="ghost" size="sm" onClick={clearFilters}><X /> 清除筛选</Button>}
          </div>

          {loading && !data ? <LoadingState variant="table" label="正在加载库存台账…" /> : data && data.total === 0 ? (
            <ListEmptyState kind={emptyKind} noun="SKU"
              onClearFilters={emptyKind === 'no-result' ? clearFilters : undefined}
              onImport={emptyKind === 'no-data' ? () => setFilters({ tab: 'import' }) : undefined}
              onCreate={emptyKind === 'no-data' ? () => setFilters({ tab: 'import' }) : undefined} />
          ) : (
            <div className="space-y-3">
              <div className="overflow-x-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-10">
                        <Checkbox aria-label="全选本页"
                          checked={data != null && data.items.length > 0 && data.items.every((i) => selected.includes(i.id))}
                          onCheckedChange={(v) => setSelected(v ? (data?.items.map((i) => i.id) ?? []) : [])} />
                      </TableHead>
                      {cols.visible('sku') && <TableHead>SKU</TableHead>}
                      {cols.visible('channel') && <TableHead>渠道</TableHead>}
                      {cols.visible('on_hand') && <TableHead className="text-right">在手</TableHead>}
                      {cols.visible('available') && <TableHead className="text-right">可用</TableHead>}
                      {cols.visible('committed') && <TableHead className="text-right">已占用</TableHead>}
                      {cols.visible('in_transit') && <TableHead className="text-right">在途</TableHead>}
                      {cols.visible('threshold') && <TableHead className="text-right">预警阈值</TableHead>}
                      {cols.visible('sellable') && <TableHead>可售天数</TableHead>}
                      {cols.visible('sales30') && <TableHead className="text-right">近30日销量</TableHead>}
                      {cols.visible('updated') && <TableHead>更新时间</TableHead>}
                      <TableHead className="text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(data?.items ?? []).map((s) => (
                      <TableRow key={s.id} className="cursor-pointer" onClick={() => void openDetail(s.id)}>
                        <TableCell onClick={(e) => e.stopPropagation()}>
                          <Checkbox aria-label={`选择 ${s.sku_code}`} checked={selected.includes(s.id)}
                            onCheckedChange={(v) => setSelected((p) => (v ? [...p, s.id] : p.filter((x) => x !== s.id)))} />
                        </TableCell>
                        {cols.visible('sku') && (
                          <TableCell>
                            <p className="font-medium">{s.product_name}</p>
                            <p className="text-xs text-muted-foreground">{s.sku_code}{s.spec ? ` · ${s.spec}` : ''}{s.warehouse ? ` · ${s.warehouse}` : ''}</p>
                            {s.low_stock && <Badge variant="danger" className="mt-1">低库存</Badge>}
                          </TableCell>
                        )}
                        {cols.visible('channel') && <TableCell>{channelLabel(s.channel)}</TableCell>}
                        {cols.visible('on_hand') && <TableCell className="text-right tabular-nums">{s.on_hand}</TableCell>}
                        {cols.visible('available') && <TableCell className={`text-right tabular-nums ${s.available < 0 ? 'text-destructive' : ''}`}>{s.available}</TableCell>}
                        {cols.visible('committed') && <TableCell className="text-right tabular-nums">{s.committed}</TableCell>}
                        {cols.visible('in_transit') && <TableCell className="text-right tabular-nums">{s.in_transit}</TableCell>}
                        {cols.visible('threshold') && <TableCell className="text-right tabular-nums">{s.alert_threshold}</TableCell>}
                        {cols.visible('sellable') && <TableCell><SellableCell sku={s} /></TableCell>}
                        {cols.visible('sales30') && <TableCell className="text-right tabular-nums">{s.sales_qty_30d}</TableCell>}
                        {cols.visible('updated') && <TableCell>{fmtTime(s.updated_at)}</TableCell>}
                        <TableCell className="text-right">
                          <Button size="sm" variant="outline" onClick={(e) => { e.stopPropagation(); void openDetail(s.id); }}>详情</Button>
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
        </TabsContent>

        <TabsContent value="forecast" className="space-y-6">
          <div className="flex flex-wrap items-end gap-2">
            <FormField label="销量窗口（天）"><Input type="number" value={fcParams.days} className="w-24"
              onChange={(e) => setFcParams({ ...fcParams, days: Number(e.target.value) || 30 })} /></FormField>
            <FormField label="提前期（天）"><Input type="number" value={fcParams.lead} className="w-24"
              onChange={(e) => setFcParams({ ...fcParams, lead: Number(e.target.value) || 0 })} /></FormField>
            <FormField label="复核期（天）"><Input type="number" value={fcParams.review} className="w-24"
              onChange={(e) => setFcParams({ ...fcParams, review: Number(e.target.value) || 0 })} /></FormField>
            <Button onClick={() => void loadForecast()}>重新计算</Button>
          </div>
          {forecast && (
            <p className="text-xs text-muted-foreground">{forecast.basis} {forecast.notice ?? ''}</p>
          )}
          {forecast && !forecast.ready ? (
            <Alert>
              <AlertTitle>暂无销量依据</AlertTitle>
              <AlertDescription>
                {(forecast.missing ?? []).join('；') || forecast.notice}
                {' '}下一步：在交易中心导入订单后，这里会按可售天数给出补货建议。
              </AlertDescription>
            </Alert>
          ) : (
            <div className="overflow-x-auto rounded-lg border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>SKU</TableHead><TableHead>可售天数</TableHead>
                    <TableHead className="text-right">在手</TableHead>
                    <TableHead className="text-right">日均销量</TableHead>
                    <TableHead className="text-right">安全库存</TableHead>
                    <TableHead className="text-right">建议补货</TableHead>
                    <TableHead>预计售罄</TableHead><TableHead>状态</TableHead>
                    <TableHead className="text-right">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(forecast?.items ?? []).map((f) => (
                    <TableRow key={f.sku_id}>
                      <TableCell><p className="font-medium">{f.product_name}</p><p className="text-xs text-muted-foreground">{f.sku_code}</p></TableCell>
                      <TableCell>{f.turnover_days == null
                        ? <span className="text-muted-foreground">无销量数据</span>
                        : <Badge variant={f.turnover_days < 7 ? 'danger' : f.turnover_days < 14 ? 'warning' : 'success'}>{f.turnover_days} 天</Badge>}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.quantity}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.daily_avg}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.safety_stock}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.suggested_reorder_qty}</TableCell>
                      <TableCell>{f.projected_stockout_date ?? '—'}</TableCell>
                      <TableCell><Badge variant={f.status === '需补货' ? 'danger' : f.status === '关注' ? 'warning' : f.status === '无销量' ? 'muted' : 'success'}>{f.status}</Badge></TableCell>
                      <TableCell className="text-right">
                        <Button size="sm" variant="outline" disabled={f.suggested_reorder_qty <= 0}
                          onClick={() => void inventoryApi.forecastDraft(f.sku_id, f.suggested_reorder_qty)
                            .then(() => { toast.success('已生成采购草稿，去「供应商与采购」确认下单'); setFilters({ tab: 'purchases' }); })
                            .catch((e) => toast.error(friendlyError(e, '生成采购草稿失败')))}>
                          生成采购草稿
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </TabsContent>

        <TabsContent value="stocktake" className="space-y-6">
          <div className="flex items-center gap-2">
            <Button onClick={() => void inventoryApi.createStocktake()
              .then((st) => { setActiveStocktake(st); setCountedDraft({}); void loadStocktakes(); })
              .catch((e) => toast.error(friendlyError(e, '创建盘点单失败')))}>
              <ClipboardCheck /> 新建盘点单（全量 SKU）
            </Button>
            <span className="text-sm text-muted-foreground">创建时快照账面数量，录入实盘后完成盘点，差异自动调整库存并落流水。</span>
          </div>
          {stocktakes.length === 0 ? (
            <EmptyState compact title="还没有盘点单" description="点击上方「新建盘点单」开始第一次盘点，创建时快照账面数量。" />
          ) : (
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>盘点单</TableHead><TableHead>状态</TableHead><TableHead>进度</TableHead><TableHead>创建时间</TableHead><TableHead className="text-right">操作</TableHead></TableRow></TableHeader>
              <TableBody>
                {stocktakes.map((st) => (
                  <TableRow key={st.id}>
                    <TableCell className="font-medium">{st.id}</TableCell>
                    <TableCell>{st.status === 'completed' ? <Badge variant="success">已完成</Badge> : <Badge variant="info">盘点中</Badge>}</TableCell>
                    <TableCell>已录 {st.counted_count}/{st.total_items}</TableCell>
                    <TableCell>{fmtTime(st.created_at)}</TableCell>
                    <TableCell className="text-right">
                      <Button size="sm" variant="outline" onClick={() => void inventoryApi.stocktake(st.id).then(setActiveStocktake).catch((e) => toast.error(friendlyError(e, '盘点单加载失败')))}>
                        {st.status === 'completed' ? '查看' : '录入实盘'}
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          )}
          {activeStocktake && (
            <SectionCard title={`盘点单 ${activeStocktake.id}`}
              description={activeStocktake.status === 'completed'
                ? `已完成：调整 ${activeStocktake.summary?.adjusted_skus ?? 0} 个 SKU，盘盈 ${activeStocktake.summary?.surplus_qty ?? 0} 件，盘亏 ${activeStocktake.summary?.shortage_qty ?? 0} 件。`
                : '逐项录入实盘数量，未录入项完成时不调整。'}>
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader><TableRow><TableHead>SKU</TableHead><TableHead className="text-right">账面</TableHead><TableHead className="text-right">实盘</TableHead><TableHead className="text-right">差异</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {activeStocktake.items.map((it) => (
                      <TableRow key={it.sku_id}>
                        <TableCell><p className="font-medium">{it.product_name}</p><p className="text-xs text-muted-foreground">{it.sku_code}</p></TableCell>
                        <TableCell className="text-right tabular-nums">{it.book_qty}</TableCell>
                        <TableCell className="text-right">
                          {activeStocktake.status === 'completed' ? (it.counted_qty ?? '未录入') : (
                            <Input type="number" className="ml-auto w-24 text-right"
                              value={countedDraft[it.sku_id] ?? (it.counted_qty != null ? String(it.counted_qty) : '')}
                              onChange={(e) => setCountedDraft({ ...countedDraft, [it.sku_id]: e.target.value })}
                              onBlur={() => {
                                const v = countedDraft[it.sku_id];
                                if (v === undefined || v === '') return;
                                void inventoryApi.setCounted(activeStocktake.id, it.sku_id, Number(v))
                                  .then(setActiveStocktake)
                                  .catch((e) => toast.error(friendlyError(e, '录入失败')));
                              }} />
                          )}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {it.diff == null ? '—' : it.diff === 0 ? '0' : it.diff > 0 ? `+${it.diff}（盘盈）` : `${it.diff}（盘亏）`}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {activeStocktake.status !== 'completed' && (
                <Button className="mt-3" onClick={() => void inventoryApi.completeStocktake(activeStocktake.id)
                  .then((st) => { setActiveStocktake(st); toast.success('盘点完成，差异已调整库存并落流水'); void load(); void loadStocktakes(); })
                  .catch((e) => toast.error(friendlyError(e, '完成盘点失败')))}>
                  完成盘点并调整库存
                </Button>
              )}
            </SectionCard>
          )}
        </TabsContent>

        <TabsContent value="transfer" className="space-y-6">
          {transferNotice && (
            <Alert><AlertTitle>渠道说明</AlertTitle><AlertDescription>{transferNotice}</AlertDescription></Alert>
          )}
          <SectionCard title="新建调拨" description="在渠道间移动库存：源渠道扣减、目标渠道增加，双方各写变动流水。">
            <div className="flex flex-wrap items-end gap-2">
              <FormField label="源 SKU（当前页）">
                <Select value={transferForm.sku_id} onValueChange={(v) => setTransferForm({ ...transferForm, sku_id: v })}>
                  <SelectTrigger className="w-64"><SelectValue placeholder="选择 SKU" /></SelectTrigger>
                  <SelectContent>
                    {(data?.items ?? []).map((s) => (
                      <SelectItem key={s.id} value={s.id}>{s.sku_code} · {s.product_name}（{channelLabel(s.channel)}，在手 {s.on_hand}）</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField label="调拨数量"><Input type="number" className="w-28" value={transferForm.quantity}
                onChange={(e) => setTransferForm({ ...transferForm, quantity: e.target.value })} /></FormField>
              <FormField label="目标渠道">
                <Select value={transferForm.to_channel || 'universal'} onValueChange={(v) => setTransferForm({ ...transferForm, to_channel: v === 'universal' ? '' : v })}>
                  <SelectTrigger className="w-36"><SelectValue placeholder="目标渠道" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="universal">通用</SelectItem>
                    {Object.entries(CHANNEL_LABELS).map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}
                  </SelectContent>
                </Select>
              </FormField>
              <Button disabled={!transferForm.sku_id || !transferForm.quantity}
                onClick={() => void inventoryApi.createTransfer(transferForm.sku_id, Number(transferForm.quantity), transferForm.to_channel)
                  .then(() => { toast.success('调拨完成，双方库存已更新'); setTransferForm({ sku_id: '', quantity: '', to_channel: '' }); void loadTransfers(); void load(); })
                  .catch((e) => toast.error(friendlyError(e, '调拨失败')))}>
                确认调拨
              </Button>
            </div>
          </SectionCard>
          {transfers.length === 0 ? (
            <EmptyState compact title="暂无调拨记录" description="在上方选择 SKU 与目标渠道确认调拨后，这里会记录每次调拨。" />
          ) : (
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>调拨单</TableHead><TableHead>SKU</TableHead><TableHead className="text-right">数量</TableHead><TableHead>流向</TableHead><TableHead>时间</TableHead></TableRow></TableHeader>
              <TableBody>
                {transfers.map((t) => (
                  <TableRow key={t.id}>
                    <TableCell className="font-medium">{t.id}</TableCell>
                    <TableCell>{t.product_name}（{t.sku_code}）</TableCell>
                    <TableCell className="text-right tabular-nums">{t.quantity}</TableCell>
                    <TableCell>{channelLabel(t.from_channel)} → {channelLabel(t.to_channel)}</TableCell>
                    <TableCell>{fmtTime(t.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          )}
        </TabsContent>

        <TabsContent value="purchases" className="space-y-6">
          <div className="grid gap-3 lg:grid-cols-2">
            <SectionCard title="采购单" description="草稿 → 已下单（计入在途）→ 已到货（自动入库并写流水）。">
              <div className="mb-3 flex flex-wrap items-end gap-2">
                <FormField label="SKU（当前页）">
                  <Select value={purchaseForm.sku_id} onValueChange={(v) => setPurchaseForm({ ...purchaseForm, sku_id: v })}>
                    <SelectTrigger className="w-52"><SelectValue placeholder="选择 SKU" /></SelectTrigger>
                    <SelectContent>
                      {(data?.items ?? []).map((s) => <SelectItem key={s.id} value={s.id}>{s.sku_code} · {s.product_name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </FormField>
                <FormField label="数量"><Input type="number" className="w-24" value={purchaseForm.quantity}
                  onChange={(e) => setPurchaseForm({ ...purchaseForm, quantity: e.target.value })} /></FormField>
                <FormField label="单价（元）"><Input type="number" className="w-24" value={purchaseForm.unit_price}
                  onChange={(e) => setPurchaseForm({ ...purchaseForm, unit_price: e.target.value })} /></FormField>
                <FormField label="供应商（下单必填）">
                  <Select value={purchaseForm.supplier_id || 'none'} onValueChange={(v) => setPurchaseForm({ ...purchaseForm, supplier_id: v === 'none' ? '' : v })}>
                    <SelectTrigger className="w-40"><SelectValue placeholder="选择供应商" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="none">暂不指定</SelectItem>
                      {suppliers.map((s) => <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </FormField>
                <Button disabled={!purchaseForm.sku_id || !purchaseForm.quantity}
                  onClick={() => void inventoryApi.createPurchase({
                    sku_id: purchaseForm.sku_id, quantity: Number(purchaseForm.quantity),
                    unit_price: purchaseForm.unit_price ? Number(purchaseForm.unit_price) : null,
                    supplier_id: purchaseForm.supplier_id || null,
                  }).then(() => { toast.success('采购草稿已创建'); void loadPurchases(); })
                    .catch((e) => toast.error(friendlyError(e, '创建采购单失败')))}>
                  新建采购草稿
                </Button>
              </div>
              <div className="space-y-2">
                {purchases.map((p) => (
                  <div key={p.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border p-4 text-sm">
                    <div>
                      <p className="font-medium">{p.product_name}（{p.sku_code}）× {p.quantity}</p>
                      <p className="text-xs text-muted-foreground">
                        {p.supplier_name || '未指定供应商'} · {p.unit_price != null ? money(p.unit_price) : '单价未填'} · {fmtTime(p.created_at)}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant={p.status === 'received' ? 'success' : p.status === 'ordered' ? 'info' : 'muted'}>{p.status_label}</Badge>
                      {p.status === 'draft' && (
                        <Button size="sm" variant="outline" onClick={() => void inventoryApi.updatePurchase(p.id, { status: 'ordered' }).then(() => { toast.success('已下单，计入在途库存'); void loadPurchases(); void load(); }).catch((e) => toast.error(friendlyError(e, '下单失败')))}>确认下单</Button>
                      )}
                      {p.status === 'ordered' && (
                        <Button size="sm" onClick={() => void inventoryApi.receivePurchase(p.id).then(() => { toast.success('已到货入库'); void loadPurchases(); void load(); }).catch((e) => toast.error(friendlyError(e, '到货入库失败')))}>到货入库</Button>
                      )}
                    </div>
                  </div>
                ))}
                {purchases.length === 0 && <EmptyState compact title="暂无采购单" description="可从补货建议一键生成草稿，或在上方手工创建采购单。" />}
              </div>
            </SectionCard>
            <SectionCard title="供应商档案" description="维护供应商联系方式与账期，采购单可关联供应商。">
              <div className="mb-3 grid gap-2 sm:grid-cols-2">
                <FormField label="名称"><Input value={supplierForm.name} onChange={(e) => setSupplierForm({ ...supplierForm, name: e.target.value })} /></FormField>
                <FormField label="联系方式"><Input value={supplierForm.contact} onChange={(e) => setSupplierForm({ ...supplierForm, contact: e.target.value })} /></FormField>
                <FormField label="主营类目"><Input value={supplierForm.categories} onChange={(e) => setSupplierForm({ ...supplierForm, categories: e.target.value })} /></FormField>
                <FormField label="账期"><Input value={supplierForm.payment_terms} onChange={(e) => setSupplierForm({ ...supplierForm, payment_terms: e.target.value })} /></FormField>
              </div>
              <Button disabled={!supplierForm.name.trim()}
                onClick={() => void inventoryApi.createSupplier(supplierForm).then(() => { toast.success('供应商已添加'); setSupplierForm({ name: '', contact: '', categories: '', payment_terms: '' }); void loadPurchases(); }).catch((e) => toast.error(friendlyError(e, '添加供应商失败')))}>
                添加供应商
              </Button>
              <div className="mt-3 space-y-2">
                {suppliers.map((s) => (
                  <div key={s.id} className="flex items-center justify-between rounded-xl border p-4 text-sm">
                    <div>
                      <p className="font-medium">{s.name}</p>
                      <p className="text-xs text-muted-foreground">{[s.contact, s.categories, s.payment_terms].filter(Boolean).join(' · ') || '—'} · 采购 {s.purchase_count} 单</p>
                    </div>
                    <Button size="sm" variant="ghost" onClick={() => void inventoryApi.deleteSupplier(s.id).then(() => { toast.success('已删除'); void loadPurchases(); }).catch((e) => toast.error(friendlyError(e, '删除失败')))}>删除</Button>
                  </div>
                ))}
                {suppliers.length === 0 && <EmptyState compact title="暂无供应商档案" description="在上方填写名称后添加供应商，采购单可关联供应商。" />}
              </div>
            </SectionCard>
          </div>
        </TabsContent>

        <TabsContent value="import" className="space-y-6">
          <div className="grid gap-3 lg:grid-cols-2">
            <SectionCard title="手工新建 SKU" description="建档即写变动流水；同编码同渠道不可重复。">
              <div className="grid gap-2 sm:grid-cols-2">
                <FormField label="SKU 编码"><Input value={skuForm.sku_code} onChange={(e) => setSkuForm({ ...skuForm, sku_code: e.target.value })} /></FormField>
                <FormField label="商品名"><Input value={skuForm.product_name} onChange={(e) => setSkuForm({ ...skuForm, product_name: e.target.value })} /></FormField>
                <FormField label="规格"><Input value={skuForm.spec} onChange={(e) => setSkuForm({ ...skuForm, spec: e.target.value })} /></FormField>
                <FormField label="仓库/存放地"><Input value={skuForm.warehouse} onChange={(e) => setSkuForm({ ...skuForm, warehouse: e.target.value })} /></FormField>
                <FormField label="初始库存"><Input type="number" value={skuForm.quantity} onChange={(e) => setSkuForm({ ...skuForm, quantity: e.target.value })} /></FormField>
                <FormField label="预警阈值"><Input type="number" value={skuForm.alert_threshold} onChange={(e) => setSkuForm({ ...skuForm, alert_threshold: e.target.value })} /></FormField>
                <FormField label="渠道（空=通用）">
                  <Select value={skuForm.channel || 'universal'} onValueChange={(v) => setSkuForm({ ...skuForm, channel: v === 'universal' ? '' : v })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="universal">通用</SelectItem>
                      {Object.entries(CHANNEL_LABELS).map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </FormField>
              </div>
              <Button className="mt-3" disabled={!skuForm.sku_code.trim() || !skuForm.product_name.trim()}
                onClick={() => void inventoryApi.create({
                  sku_code: skuForm.sku_code, product_name: skuForm.product_name, spec: skuForm.spec,
                  quantity: Number(skuForm.quantity) || 0, alert_threshold: Number(skuForm.alert_threshold) || 0,
                  warehouse: skuForm.warehouse, channel: skuForm.channel,
                }).then(() => { toast.success('SKU 已建档'); setSkuForm({ sku_code: '', product_name: '', spec: '', quantity: '0', alert_threshold: '0', warehouse: '', channel: '' }); setFilters({ tab: 'ledger' }); void load(); })
                  .catch((e) => toast.error(friendlyError(e, '建档失败')))}>
                建档
              </Button>
            </SectionCard>
            <SectionCard title="CSV 导入" description="支持平台导出表：自动识别 SKU/商品/库存/阈值列，重复导入自动去重。">
              <Textarea value={csvText} onChange={(e) => setCsvText(e.target.value)} rows={8}
                placeholder={'粘贴 CSV 内容，例如：\nSKU编码,商品名,库存,预警阈值\nSKU-001,车载收纳盒,50,10'} />
              <div className="mt-3 flex items-center gap-2">
                <Button disabled={!csvText.trim()}
                  onClick={() => void inventoryApi.importCsv(csvText).then((r) => { setImportReport(r); toast.success(`导入完成：新增 ${r.imported}，更新 ${r.updated}，去重 ${r.deduped}`); void load(); }).catch((e) => toast.error(friendlyError(e, '导入失败')))}>
                  <Upload /> 导入
                </Button>
                <Label className="cursor-pointer text-sm text-muted-foreground underline">
                  选择文件
                  <input type="file" accept=".csv,text/csv" className="hidden"
                    onChange={(e) => { const f = e.target.files?.[0]; if (f) void f.text().then(setCsvText); }} />
                </Label>
              </div>
              {importReport && (
                <div className="mt-3 rounded-xl border p-4 text-sm leading-6">
                  <p>共 {importReport.imported + importReport.updated + importReport.deduped + importReport.failed.length} 行：新增 {importReport.imported} · 更新 {importReport.updated} · 去重 {importReport.deduped} · 失败 {importReport.failed.length}</p>
                  {importReport.failed.slice(0, 5).map((f) => (
                    <p key={f.line} className="text-destructive">第 {f.line} 行：{f.reason}</p>
                  ))}
                </div>
              )}
            </SectionCard>
          </div>
        </TabsContent>

        <TabsContent value="shipments" className="space-y-6">
          {shipmentsNotice && <Alert><AlertTitle>发货记录</AlertTitle><AlertDescription>{shipmentsNotice}</AlertDescription></Alert>}
          <div className="flex items-center gap-2">
            <Button variant="outline" onClick={() => void inventoryApi.deduct(true).then(setDeductResult).catch((e) => toast.error(friendlyError(e, '扣减预览失败')))}>
              <Truck /> 预览发货扣减
            </Button>
            <Button onClick={() => void inventoryApi.deduct(false).then((r) => { setDeductResult(r); toast.success('扣减完成，未匹配行已列明'); void load(); }).catch((e) => toast.error(friendlyError(e, '扣减失败')))}>
              执行发货扣减
            </Button>
            <span className="text-sm text-muted-foreground">默认不自动扣减；手动触发后按 SKU 编码/商品名匹配，重复执行自动跳过已扣减记录。</span>
          </div>
          {deductResult && (
            <div className="rounded-xl border p-4 text-sm leading-6">
              <p>{deductResult.dry_run ? '预览结果（未实际扣减）' : '扣减结果'}：已扣 {deductResult.deducted.length} 条 · 未匹配 {deductResult.unmatched.length} 条 · 已扣减跳过 {deductResult.already_deducted.length} 条</p>
              {deductResult.notice && <p className="text-muted-foreground">{deductResult.notice}</p>}
              {deductResult.unmatched.slice(0, 5).map((u, i) => (
                <p key={i} className="text-warning-foreground-deep">未匹配：{String(u.product_name ?? u.sku_code ?? '—')}（{String(u.reason ?? '无匹配 SKU')}）</p>
              ))}
            </div>
          )}
          {shipments.length === 0 ? (
            <EmptyState title="还没有发货记录" description="订单发货后，这里会显示物流公司、运单号与发货时间。" />
          ) : (
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>订单号</TableHead><TableHead>商品</TableHead><TableHead>物流</TableHead><TableHead>运单号</TableHead><TableHead>发货时间</TableHead></TableRow></TableHeader>
              <TableBody>
                {shipments.map((s) => (
                  <TableRow key={s.id}>
                    <TableCell className="font-medium">{s.order_id || '—'}</TableCell>
                    <TableCell>{s.product_name || s.sku_code || '—'}{s.quantity != null ? ` ×${s.quantity}` : ''}</TableCell>
                    <TableCell>{s.carrier || '—'}</TableCell>
                    <TableCell>{s.tracking_no || '—'}</TableCell>
                    <TableCell>{fmtTime(s.shipped_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          )}
        </TabsContent>
      </Tabs>

      <BatchBar count={selected.length} onClear={() => setSelected([])}>
        <Input type="number" value={bulkThreshold} onChange={(e) => setBulkThreshold(e.target.value)}
          placeholder="预警阈值" className="h-8 w-28" />
        <Button size="sm" onClick={() => void doBulkThreshold()} disabled={bulkThreshold === ''}>批量设阈值</Button>
        <Button size="sm" variant="outline" onClick={() => void doExport()}><Download /> 导出当前筛选</Button>
      </BatchBar>

      <Sheet open={historyOpen} onOpenChange={setHistoryOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle>库存导出历史</SheetTitle>
            <SheetDescription>导出按生成时筛选口径快照，文件可重复下载。</SheetDescription>
          </SheetHeader>
          <div className="mt-4 space-y-2">
            {history.length === 0 ? (
              <EmptyState compact title="暂无导出记录" description="点击「导出库存」生成第一份导出文件。" />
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

      <Sheet open={detail !== null || detailLoading} onOpenChange={(open) => { if (!open) setDetailId(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>SKU 详情{detail ? `：${detail.sku.product_name}` : ''}</SheetTitle>
            <SheetDescription>数量分层、周转与补货建议、变动流水时间线。</SheetDescription>
          </SheetHeader>
          <div className="mt-4 space-y-5">
            {detailLoading || !detail ? <LoadingState variant="list" label="正在加载 SKU 详情…" /> : (
              <>
                <DescriptionList columns={3} items={[
                  { label: 'SKU 编码', value: detail.sku.sku_code },
                  { label: '渠道', value: channelLabel(detail.sku.channel) },
                  { label: '规格/仓库', value: [detail.sku.spec, detail.sku.warehouse].filter(Boolean).join(' · ') || '—' },
                  { label: '在手', value: detail.sku.on_hand },
                  { label: '可用', value: detail.sku.available },
                  { label: '已占用', value: detail.sku.committed },
                  { label: '在途', value: detail.sku.in_transit },
                  { label: '预警阈值', value: detail.sku.alert_threshold },
                  { label: '可售天数', value: detail.sku.sellable_days == null ? '无销量数据' : `${detail.sku.sellable_days} 天` },
                ]} />
                <p className="text-xs text-muted-foreground">{detail.layer_basis} 数据截至 {fmtTime(detail.data_as_of)}。</p>

                <div className="rounded-xl border p-4">
                  <h3 className="mb-2 text-sm font-semibold">补货建议 · {detail.restock.status}</h3>
                  {detail.turnover.ready ? (
                    <p className="text-sm leading-6">
                      近30日销量 {detail.turnover.sales_qty_window} 件 · 日均 {detail.turnover.daily_avg} ·
                      安全库存 {detail.turnover.safety_stock} · 目标库存 {detail.turnover.target_stock}。
                      {detail.restock.next_action}
                    </p>
                  ) : (
                    <p className="text-sm leading-6 text-muted-foreground">
                      {(detail.turnover.missing ?? []).join('；')}。{detail.restock.next_action}
                    </p>
                  )}
                  <p className="mt-1 text-xs text-muted-foreground">{detail.turnover.basis}</p>
                  {detail.restock.suggested_reorder_qty != null && detail.restock.suggested_reorder_qty > 0 && (
                    <Button size="sm" className="mt-2"
                      onClick={() => void inventoryApi.forecastDraft(detail.sku.id, detail.restock.suggested_reorder_qty ?? undefined)
                        .then(() => { toast.success('已生成采购草稿'); setDetailId(null); setFilters({ tab: 'purchases' }); })
                        .catch((e) => toast.error(friendlyError(e, '生成采购草稿失败')))}>
                      按建议生成采购草稿
                    </Button>
                  )}
                </div>

                <div className="rounded-xl border p-4">
                  <h3 className="mb-2 text-sm font-semibold">调整库存</h3>
                  <div className="flex flex-wrap items-end gap-2">
                    <FormField label="在手数量"><Input type="number" className="w-28" value={editQty} onChange={(e) => setEditQty(e.target.value)} /></FormField>
                    <FormField label="预警阈值"><Input type="number" className="w-28" value={editThreshold} onChange={(e) => setEditThreshold(e.target.value)} /></FormField>
                    <Button onClick={() => void saveSkuEdit()}>保存调整</Button>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">保存后写入变动流水，可在下方时间线核查。</p>
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">变动流水时间线</h3>
                  <ol className="space-y-3 border-l pl-4">
                    {detail.timeline.map((e, i) => (
                      <li key={i} className="relative text-sm">
                        <span className="absolute left-[-21px] top-1 h-2 w-2 rounded-full bg-primary" />
                        <p className="font-medium">
                          {e.type_label}
                          <span className="ml-2 font-normal text-muted-foreground">{fmtTime(e.at)}</span>
                        </p>
                        <p className="text-muted-foreground">
                          {e.qty_before != null && e.qty_after != null
                            ? `数量 ${e.qty_before} → ${e.qty_after}${e.qty_delta ? `（${e.qty_delta > 0 ? '+' : ''}${e.qty_delta}）` : ''}`
                            : ''}
                          {e.note ? ` · ${e.note}` : ''}
                        </p>
                      </li>
                    ))}
                    {detail.timeline.length === 0 && <li><EmptyState compact title="暂无变动记录" description="该 SKU 产生入库、出库或调整后，这里会记录每次变动。" /></li>}
                  </ol>
                </div>
              </>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
