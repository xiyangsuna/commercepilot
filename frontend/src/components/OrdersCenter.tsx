import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle, Archive, ArchiveRestore, Check, Copy, Download, FileUp,
  MoreHorizontal, Plus, Printer, RefreshCw, Search, TicketPlus, Truck,
} from 'lucide-react';
import { friendlyError } from '../api';
import AgentHandoffBar from './AgentHandoffBar';
import {
  RaError, ordersApi, type ExportRecord, type OrderDetail, type OrderItem,
  type OrdersListResult,
} from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import PlatformLinkBadge from './PlatformLinkBadge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Progress } from '@/components/ui/progress';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Textarea } from '@/components/ui/textarea';
import {
  BatchBar, ColumnPicker, ListEmptyState, PageHeader, SavedViewTabs,
  useColumnVisibility, useUrlFilters, type ColumnDef,
} from '@/components/ui/list-kit';
import {
  DescriptionList, ErrorState, LoadingState, SectionCard, fmtTime, money, toast,
} from './shared';

/**
 * 交易中心订单管理（R-A 真实商家工作流重构）。
 * 页头=标题+计数+主操作+溢出菜单；首屏=状态队列页签+工具栏+表格；
 * 双轴状态（付款×履约）、发货倒计时、批量栏、异常横幅+异常视图；
 * 详情双列抽屉+时间线（事件与内部备注混排）。驻场 Agent 为 Order Agent
 * （App 层按域映射渲染，本页不写死其他 Agent 文案）。
 */

const FILTER_DEFAULTS = {
  view: 'all', q: '', platform: '', sort: 'ordered_desc',
  page: '1', pageSize: '20', from: '', to: '',
};

const COLUMNS: ColumnDef[] = [
  { key: 'order', label: '订单', locked: true },
  { key: 'channel', label: '渠道' },
  { key: 'product', label: '商品', locked: true },
  { key: 'quantity', label: '数量' },
  { key: 'goods', label: '商品金额' },
  { key: 'paid', label: '实付', locked: true },
  { key: 'settlement', label: '结算' },
  { key: 'payment', label: '付款状态' },
  { key: 'fulfillment', label: '履约状态' },
  { key: 'deadline', label: '发货时限' },
  { key: 'buyer', label: '买家' },
  { key: 'ordered', label: '下单时间' },
];

const STATUS_LABELS: Record<string, string> = {
  pending_pay: '待付款', pending_ship: '待发货', shipped: '已发货',
  completed: '已完成', refunding: '退款中', refunded: '已退款', cancelled: '已取消',
};

const PAYMENT_VARIANT: Record<string, 'warning' | 'success' | 'danger' | 'muted'> = {
  unpaid: 'warning', paid: 'success', refunding: 'danger', refunded: 'muted', closed: 'muted',
};
const FULFILLMENT_VARIANT: Record<string, 'warning' | 'info' | 'success' | 'danger' | 'muted'> = {
  not_started: 'muted', pending: 'warning', shipped: 'info',
  delivered: 'success', after_sales: 'danger', cancelled: 'muted',
};

const PLATFORMS = [
  { value: 'taobao', label: '淘宝' }, { value: 'pinduoduo', label: '拼多多' },
  { value: 'douyin', label: '抖音' }, { value: 'jd', label: '京东' },
  { value: 'manual', label: '手工' },
];

const EMPTY_ITEMS: OrderItem[] = [];
const EMPTY_ANOMALIES: Anomaly[] = [];
const EMPTY_REASONS: { code: string; label: string }[] = [];

interface Anomaly {
  type: string; type_label: string; severity: string;
  order_id: number | null; order_no: string; platform_label: string;
  product_name: string; basis: string; suggestion: string;
}

function countdownText(o: OrderItem): { text: string; overdue: boolean } | null {
  if (o.status !== 'pending_ship' || o.ship_hours_left == null) return null;
  if (o.ship_overdue) {
    return { text: `已超时 ${Math.abs(o.ship_hours_left).toFixed(0)} 小时`, overdue: true };
  }
  const h = o.ship_hours_left;
  return { text: h >= 24 ? `剩余 ${(h / 24).toFixed(1)} 天` : `剩余 ${h.toFixed(0)} 小时`, overdue: false };
}

export default function OrdersCenter() {
  const { filters, setFilters, clearFilters, hasActive } = useUrlFilters(FILTER_DEFAULTS);
  const [searchText, setSearchText] = useState(filters.q);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const { hidden, toggle, visible } = useColumnVisibility('orders', COLUMNS);

  const [overflowOpen, setOverflowOpen] = useState(false);
  const [panel, setPanel] = useState<'import' | 'create' | 'exports' | ''>('');
  const [csvText, setCsvText] = useState('');
  const [importPlatform, setImportPlatform] = useState('');
  const [report, setReport] = useState<Record<string, any> | null>(null);
  const [form, setForm] = useState({
    order_no: '', platform: 'manual', product_name: '', sku: '', quantity: '1',
    amount: '', goods: '', freight: '', discount: '', buyer_nick: '',
    province: '', city: '', status: 'pending_ship',
  });
  const [exports, setExports] = useState<ExportRecord[]>([]);
  const [ticketed, setTicketed] = useState<Record<string, string>>({});
  const [newReason, setNewReason] = useState('');

  const [shipOpen, setShipOpen] = useState(false);
  const [shipCarrier, setShipCarrier] = useState('');
  const [shipTrackings, setShipTrackings] = useState<Record<number, string>>({});
  const [shipResults, setShipResults] = useState<{ order_id: number; ok: boolean; order_no: string; error?: string; note?: string }[] | null>(null);

  const [detailId, setDetailId] = useState<number | null>(null);
  const [carrier, setCarrier] = useState('');
  const [trackingNo, setTrackingNo] = useState('');
  const [noteText, setNoteText] = useState('');

  const [printOrders, setPrintOrders] = useState<OrderItem[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);

  const page = Math.max(1, Number(filters.page) || 1);
  const pageSize = Math.max(1, Number(filters.pageSize) || 20);

  const queryClient = useQueryClient();
  // 批 6：列表迁 useQuery，key 带视图/搜索/渠道/排序/日期/分页全部参数。
  const listQuery = useQuery({
    queryKey: ['orders', 'list', {
      view: filters.view, q: filters.q, platform: filters.platform, sort: filters.sort,
      page, pageSize, from: filters.from, to: filters.to,
    }],
    queryFn: () => ordersApi.list({
      view: filters.view, q: filters.q, platform: filters.platform,
      sort: filters.sort, page, pageSize,
      dateFrom: filters.from, dateTo: filters.to,
    }),
  });
  const data: OrdersListResult | null = listQuery.data ?? null;
  const loading = listQuery.isPending;
  const error = listQuery.error ? friendlyError(listQuery.error, '订单列表加载失败，请稍后重试') : '';
  const noPermission = listQuery.error instanceof RaError && listQuery.error.status === 403;
  // 异常巡检 / 原因字典+统计 / 适配器说明均为挂载拉取，一并迁 query；失败时各自回落空态，不阻塞主列表（原口径）。
  const scanQuery = useQuery({ queryKey: ['orders', 'anomaly-scan', 48], queryFn: () => ordersApi.anomalyScan(48) });
  const anomalies = (scanQuery.data?.anomalies as Anomaly[] | undefined) ?? EMPTY_ANOMALIES;
  const scanBasis = String(scanQuery.data?.basis_note ?? '');
  const reasonsQuery = useQuery({
    queryKey: ['orders', 'reasons'],
    queryFn: async () => {
      const [dict, stats] = await Promise.all([
        ordersApi.reasonDictionary(), ordersApi.reasonStats()]);
      return { reasons: dict.items ?? EMPTY_REASONS, stats };
    },
  });
  const reasons = reasonsQuery.data?.reasons ?? EMPTY_REASONS;
  const reasonStats: Record<string, any> | null = reasonsQuery.data?.stats ?? null;
  const adaptersQuery = useQuery({ queryKey: ['orders', 'adapters'], queryFn: () => ordersApi.adapters() });
  const adaptersNote = adaptersQuery.data?.note ?? '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['orders'] }),
    [queryClient],
  );
  const runScan = load;
  const loadReasons = load;

  // 批 6：详情迁 useQuery(enabled: !!id)。
  const detailQuery = useQuery({
    queryKey: ['orders', 'detail', detailId],
    queryFn: () => ordersApi.detail(detailId!),
    enabled: detailId != null,
  });
  const detail: OrderDetail | null = detailQuery.data ?? null;
  const detailLoading = detailId != null && detailQuery.isPending;
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '订单详情加载失败'));
  }, [detailQuery.error]);

  useEffect(() => { setSelected(new Set()); }, [filters.view, filters.q, filters.platform, page]);

  const views = useMemo(() => (data?.views ?? []).map((v) => ({
    ...v,
    tone: v.key === 'anomaly' && v.count > 0 ? 'danger' as const
      : v.key === 'pending_ship' && v.count > 0 ? 'warning' as const : 'default' as const,
  })), [data]);

  const totalAll = useMemo(
    () => data?.views.find((v) => v.key === 'all')?.count ?? data?.total ?? 0, [data]);
  const anomalyCount = useMemo(
    () => data?.views.find((v) => v.key === 'anomaly')?.count ?? anomalies.length,
    [data, anomalies]);

  const items = data?.items ?? EMPTY_ITEMS;
  const selectedOrders = useMemo(
    () => items.filter((o) => selected.has(o.id)), [items, selected]);
  const shippable = selectedOrders.filter((o) => o.status === 'pending_ship');

  const toggleSelect = (id: number, checked: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  };
  const togglePage = (checked: boolean) => {
    setSelected(checked ? new Set(items.map((o) => o.id)) : new Set());
  };

  const copyOrderNo = async (no: string) => {
    try {
      await navigator.clipboard.writeText(no);
      toast.success(`订单号 ${no} 已复制`);
    } catch {
      toast.error('复制失败，请手动复制');
    }
  };

  const openDetail = useCallback((id: number) => {
    setTrackingNo('');
    setNoteText('');
    setDetailId(id);
    // 与原命令式拉取一致：每次打开都拉最新详情。
    void queryClient.invalidateQueries({ queryKey: ['orders', 'detail', id] });
  }, [queryClient]);

  // 领域失效会连带 refetch 列表、原因与（打开中的）详情 query。
  const refreshDetail = useCallback(async (_id: number) => {
    await load();
    await loadReasons();
  }, [load, loadReasons]);

  const doImport = async () => {
    if (!csvText.trim()) { toast.error('请先选择导出表文件或粘贴 CSV 内容'); return; }
    setBusy(true);
    try {
      const rep = await ordersApi.importCsv(csvText, importPlatform);
      setReport(rep);
      toast.success(`导入完成：新建 ${rep.created}，状态更新 ${rep.updated}，冲突 ${rep.conflicts.length}，失败 ${rep.failed.length}`);
      await load();
      await runScan();
    } catch (err) {
      toast.error(friendlyError(err, '导入失败，请检查导出表格式后重试'));
    } finally { setBusy(false); }
  };

  const doCreate = async () => {
    setBusy(true);
    try {
      await ordersApi.create({
        order_no: form.order_no, platform: form.platform,
        product_name: form.product_name, sku: form.sku,
        quantity: Number(form.quantity) || 1, amount: Number(form.amount) || 0,
        goods_amount: form.goods ? Number(form.goods) : null,
        freight_amount: form.freight ? Number(form.freight) : null,
        discount_amount: form.discount ? Number(form.discount) : null,
        buyer_nick: form.buyer_nick, province: form.province, city: form.city,
        status: form.status,
      });
      toast.success('订单已补录');
      setPanel('');
      setForm({ order_no: '', platform: 'manual', product_name: '', sku: '', quantity: '1', amount: '', goods: '', freight: '', discount: '', buyer_nick: '', province: '', city: '', status: 'pending_ship' });
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '补录失败，请检查填写内容'));
    } finally { setBusy(false); }
  };

  const doExport = async (scope: 'filter' | 'selected') => {
    setBusy(true);
    try {
      const rec = await ordersApi.exportOrders({
        platform: filters.platform, q: filters.q, view: filters.view,
        date_from: filters.from, date_to: filters.to,
      });
      toast.success(`导出已生成：${rec.filename}（${rec.row_count} 行）`);
      await ordersApi.downloadExport(rec.id, rec.filename);
      const hist = await ordersApi.exportHistory();
      setExports(hist.items);
      if (scope === 'selected') setPanel('exports');
    } catch (err) {
      toast.error(friendlyError(err, '导出失败，请稍后重试'));
    } finally { setBusy(false); }
  };

  const openExports = async () => {
    setPanel(panel === 'exports' ? '' : 'exports');
    try {
      const hist = await ordersApi.exportHistory();
      setExports(hist.items);
    } catch (err) {
      toast.error(friendlyError(err, '导出历史加载失败'));
    }
  };

  const doBatchShip = async () => {
    if (!shipCarrier.trim()) { toast.error('请填写物流公司'); return; }
    setBusy(true);
    try {
      const map: Record<string, string> = {};
      shippable.forEach((o) => {
        const v = (shipTrackings[o.id] ?? '').trim();
        if (v) map[String(o.id)] = v;
      });
      const res = await ordersApi.batchShip(
        selectedOrders.map((o) => o.id), shipCarrier.trim(), map);
      setShipResults(res.results);
      toast.success(`批量发货完成：成功 ${res.success_count}，失败 ${res.failed_count}`);
      await load();
      await runScan();
    } catch (err) {
      toast.error(friendlyError(err, '批量发货失败'));
    } finally { setBusy(false); }
  };

  const doBatchArchive = async (archived: boolean) => {
    setBusy(true);
    try {
      const res = await ordersApi.batchArchive([...selected], archived);
      toast.success(archived
        ? `已归档 ${res.success_count} 单`
        : `已取消归档 ${res.success_count} 单`);
      setSelected(new Set());
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '归档操作失败'));
    } finally { setBusy(false); }
  };

  const doPrint = () => {
    if (!selectedOrders.length) return;
    setPrintOrders(selectedOrders);
    window.setTimeout(() => window.print(), 80);
  };

  const doShipOne = async () => {
    if (!detail) return;
    if (!carrier.trim() || !trackingNo.trim()) {
      toast.error('请填写物流公司与物流单号');
      return;
    }
    setBusy(true);
    try {
      await ordersApi.ship(detail.id, carrier.trim(), trackingNo.trim());
      toast.success('发货已登记，订单状态变为已发货');
      await refreshDetail(detail.id);
      await runScan();
    } catch (err) {
      toast.error(friendlyError(err, '发货登记失败'));
    } finally { setBusy(false); }
  };

  const doStatus = async (target: string) => {
    if (!detail) return;
    setBusy(true);
    try {
      await ordersApi.changeStatus(detail.id, target);
      toast.success(`状态已变更为${STATUS_LABELS[target] ?? target}`);
      await refreshDetail(detail.id);
    } catch (err) {
      toast.error(friendlyError(err, '状态变更失败'));
    } finally { setBusy(false); }
  };

  const doTagReason = async (code: string) => {
    if (!detail) return;
    setBusy(true);
    try {
      await ordersApi.tagReason(detail.id, code);
      toast.success('退款原因已打标');
      await refreshDetail(detail.id);
    } catch (err) {
      toast.error(friendlyError(err, '打标失败'));
    } finally { setBusy(false); }
  };

  const doAddNote = async () => {
    if (!detail || !noteText.trim()) return;
    setBusy(true);
    try {
      await ordersApi.addNote(detail.id, noteText.trim());
      setNoteText('');
      toast.success('内部备注已添加（仅商家可见）');
      await refreshDetail(detail.id);
    } catch (err) {
      toast.error(friendlyError(err, '备注添加失败'));
    } finally { setBusy(false); }
  };

  const doTicket = async (a: Anomaly) => {
    if (!a.order_id) return;
    const key = `${a.type}-${a.order_id}`;
    try {
      const r = await ordersApi.anomalyTicket(a.order_id, a.type);
      setTicketed((prev) => ({ ...prev, [key]: String(r.ticket_id ?? '') }));
      toast.success('已转售后工单，可在售后处理中跟进');
    } catch (err) {
      toast.error(friendlyError(err, '转工单失败，请稍后重试'));
    }
  };

  const doAddReason = async () => {
    if (!newReason.trim()) return;
    try {
      await ordersApi.addReason(newReason.trim());
      setNewReason('');
      await loadReasons();
      toast.success('原因已加入字典');
    } catch (err) {
      toast.error(friendlyError(err, '新增原因失败'));
    }
  };

  const summary = data?.summary;
  const isFiltered = hasActive;
  const emptyKind = noPermission ? 'no-permission'
    : totalAll === 0 && !isFiltered ? 'no-data' : 'no-result';

  return (
    <div className="page-shell">
      <style>{`@media print {
        body * { visibility: hidden; }
        #ra-print-area, #ra-print-area * { visibility: visible; }
        #ra-print-area { position: absolute; inset: 0; padding: 16px; }
      }`}</style>

      <p className="bx-kicker mb-2">ORDERS</p>
      <PageHeader
        title="订单管理"
        total={totalAll}
        totalLabel="共"
        actions={(
          <>
            <PlatformLinkBadge />
            <Button size="sm" onClick={() => setPanel(panel === 'create' ? '' : 'create')}>
              <Plus /> 手工补录
            </Button>
            <Button size="sm" variant="outline" onClick={() => { void load(); void runScan(); }}>
              <RefreshCw /> 刷新
            </Button>
          </>
        )}
        overflow={(
          <div className="relative">
            <Button size="sm" variant="outline" onClick={() => setOverflowOpen((v) => !v)} aria-label="更多操作">
              <MoreHorizontal />
            </Button>
            {overflowOpen && (
              <div className="absolute right-0 z-30 mt-1 w-44 rounded-md border bg-popover p-1 shadow-md">
                <button className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => { setPanel('import'); setOverflowOpen(false); }}>
                  <FileUp className="h-4 w-4" /> 导入订单
                </button>
                <button className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => { setOverflowOpen(false); void doExport('filter'); }}>
                  <Download className="h-4 w-4" /> 导出订单
                </button>
                <button className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => { setOverflowOpen(false); void openExports(); }}>
                  <Archive className="h-4 w-4" /> 导出历史
                </button>
              </div>
            )}
          </div>
        )}
      />
      <p className="mt-1 text-xs text-muted-foreground">
        指标口径：当前视图筛选后全集 · 数据来源：平台导出表导入 / 手工补录 · 发货时限为下单后 48 小时
      </p>

      <AgentHandoffBar
        domain="orders"
        domainLabel="交易中心"
        route="orders"
        resourceIds={[...selected].map(String)}
        selection={{
          filters: { view: filters.view, q: filters.q, platform: filters.platform, sort: filters.sort, from: filters.from, to: filters.to },
          total: totalAll, anomaly_count: anomalyCount,
          selected_count: selected.size,
          shippable_selected: shippable.length,
        }}
        contextSummary={`订单 ${totalAll} 单 · 异常 ${anomalyCount} 单 · 已选 ${selected.size} 单`}
        presets={[
          { label: '巡检订单异常', instruction: '巡检当前筛选下订单异常，优先处理影响发货的问题，给我可执行方案；先不要给客户发消息。', artifacts: ['anomaly_report', 'disposition_plan'], title: '订单异常巡检' },
          { label: '处理已选订单', instruction: '针对当前已选订单逐单核对履约状态与风险，给出处理顺序与话术草稿；先不要发送。', artifacts: ['disposition_plan', 'support_draft'], title: '已选订单处理' },
        ]}
        className="mt-3"
      />

      {anomalyCount > 0 && filters.view !== 'anomaly' && (
        <Alert variant="warning" className="mt-3">
          <AlertTriangle className="h-4 w-4" />
          <AlertTitle>Order Agent 巡检发现 {anomalyCount} 个异常订单</AlertTitle>
          <AlertDescription>
            <span>{scanBasis || '含超时未发货、退款激增或地址异常。'}</span>
            <Button size="sm" variant="outline" className="ml-2"
              onClick={() => setFilters({ view: 'anomaly', page: '1' })}>
              查看异常队列
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {panel === 'import' && (
        <SectionCard
          title="导入订单（平台导出表）"
          description={`支持淘宝/拼多多/抖音商家后台导出表，自动识别平台列名；重复导入更新状态，金额冲突标注不覆盖。${adaptersNote}`}
          className="mt-4"
        >
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-3">
              <input ref={fileRef} type="file" accept=".csv,.txt" className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (!f) return;
                  void f.text().then((t) => { setCsvText(t); toast.success(`已读取文件 ${f.name}，点击开始导入`); })
                    .catch(() => toast.error('文件读取失败，请重试或粘贴内容'));
                }} />
              <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>
                <FileUp /> 选择导出表文件
              </Button>
              <Select value={importPlatform || 'auto'} onValueChange={(v) => setImportPlatform(v === 'auto' ? '' : v)}>
                <SelectTrigger className="w-36"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">自动识别平台</SelectItem>
                  <SelectItem value="taobao">淘宝</SelectItem>
                  <SelectItem value="pinduoduo">拼多多</SelectItem>
                  <SelectItem value="douyin">抖音</SelectItem>
                </SelectContent>
              </Select>
              <Button size="sm" disabled={busy} onClick={() => void doImport()}>开始导入</Button>
            </div>
            <Textarea
              placeholder="或粘贴导出表 CSV（首行表头，如淘宝「订单编号,宝贝标题,买家应付货款,订单状态,买家会员名,订单创建时间」；含运费/优惠列时自动拆分金额构成）"
              value={csvText} onChange={(e) => setCsvText(e.target.value)} rows={4}
            />
            {report && (
              <Alert>
                <AlertTitle>导入报告 · {report.platform_label || '未识别平台'}（批次 {report.batch_id}）</AlertTitle>
                <AlertDescription>
                  <p>总行数 {report.total_rows} · 新建 {report.created} · 状态更新 {report.updated} · 无变化 {report.unchanged} · 冲突 {report.conflicts.length} · 失败 {report.failed.length}</p>
                  {(report.conflicts as any[]).map((c, i) => (
                    <p key={i}>冲突 {c.order_no}：{c.note}</p>
                  ))}
                  {(report.failed as any[]).map((f, i) => (
                    <p key={i}>失败 第{f.line}行：{f.reason}</p>
                  ))}
                </AlertDescription>
              </Alert>
            )}
          </div>
        </SectionCard>
      )}

      {panel === 'create' && (
        <SectionCard title="手工补录订单" description="金额构成（商品金额/运费/优惠）可空，不填则详情明示缺项，不推算。" className="mt-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <div><Label>订单号</Label><Input value={form.order_no} onChange={(e) => setForm({ ...form, order_no: e.target.value })} /></div>
            <div>
              <Label>渠道</Label>
              <Select value={form.platform} onValueChange={(v) => setForm({ ...form, platform: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>{PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div><Label>商品名</Label><Input value={form.product_name} onChange={(e) => setForm({ ...form, product_name: e.target.value })} /></div>
            <div><Label>SKU/规格</Label><Input value={form.sku} onChange={(e) => setForm({ ...form, sku: e.target.value })} /></div>
            <div><Label>数量</Label><Input value={form.quantity} onChange={(e) => setForm({ ...form, quantity: e.target.value })} /></div>
            <div><Label>实付金额（元）</Label><Input value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></div>
            <div><Label>商品金额（可空）</Label><Input value={form.goods} onChange={(e) => setForm({ ...form, goods: e.target.value })} /></div>
            <div><Label>运费（可空）</Label><Input value={form.freight} onChange={(e) => setForm({ ...form, freight: e.target.value })} /></div>
            <div><Label>优惠（可空）</Label><Input value={form.discount} onChange={(e) => setForm({ ...form, discount: e.target.value })} /></div>
            <div><Label>买家昵称（脱敏存储）</Label><Input value={form.buyer_nick} onChange={(e) => setForm({ ...form, buyer_nick: e.target.value })} /></div>
            <div><Label>收货省份</Label><Input value={form.province} onChange={(e) => setForm({ ...form, province: e.target.value })} /></div>
            <div><Label>收货城市</Label><Input value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} /></div>
            <div>
              <Label>状态</Label>
              <Select value={form.status} onValueChange={(v) => setForm({ ...form, status: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {Object.entries(STATUS_LABELS).map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          <div className="mt-3 flex gap-2">
            <Button size="sm" disabled={busy} onClick={() => void doCreate()}>保存订单</Button>
            <Button size="sm" variant="outline" onClick={() => setPanel('')}>取消</Button>
          </div>
        </SectionCard>
      )}

      {panel === 'exports' && (
        <SectionCard title="导出历史" description="同步生成的 CSV 记录（当前筛选口径），可重复下载。" className="mt-4">
          {exports.length === 0 ? (
            <p className="text-sm text-muted-foreground">暂无导出记录。用溢出菜单「导出订单」生成第一份。</p>
          ) : (
            <div className="space-y-2">
              {exports.map((ex) => (
                <div key={ex.id} className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm">
                  <span className="font-medium">{ex.filename}</span>
                  <span className="text-muted-foreground">{ex.row_count} 行 · {fmtTime(ex.created_at)}</span>
                  <Button size="sm" variant="outline" className="ml-auto"
                    onClick={() => void ordersApi.downloadExport(ex.id, ex.filename)
                      .catch((err) => toast.error(friendlyError(err, '下载失败')))}>
                    <Download /> 下载
                  </Button>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      )}

      <div className="mt-4">
        <SavedViewTabs views={views} active={filters.view}
          onChange={(key) => setFilters({ view: key, page: '1' })} />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1">
          <Input className="w-56" placeholder="订单号 / 商品 / 买家" value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') setFilters({ q: searchText.trim(), page: '1' }); }} />
          <Button size="sm" variant="outline" onClick={() => setFilters({ q: searchText.trim(), page: '1' })}>
            <Search /> 搜索
          </Button>
        </div>
        <Select value={filters.platform || 'all'} onValueChange={(v) => setFilters({ platform: v === 'all' ? '' : v, page: '1' })}>
          <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部渠道</SelectItem>
            {PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={filters.sort} onValueChange={(v) => setFilters({ sort: v, page: '1' })}>
          <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="ordered_desc">下单时间 ↓</SelectItem>
            <SelectItem value="ordered_asc">下单时间 ↑</SelectItem>
            <SelectItem value="amount_desc">实付金额 ↓</SelectItem>
            <SelectItem value="amount_asc">实付金额 ↑</SelectItem>
          </SelectContent>
        </Select>
        <Input type="date" className="w-36" value={filters.from}
          onChange={(e) => setFilters({ from: e.target.value, page: '1' })} />
        <span className="text-muted-foreground">至</span>
        <Input type="date" className="w-36" value={filters.to}
          onChange={(e) => setFilters({ to: e.target.value, page: '1' })} />
        <div className="ml-auto flex items-center gap-2">
          {summary && (
            <span className="text-xs text-muted-foreground">
              筛选后 {summary.order_count} 单 · 实付 {money(summary.total_amount)} · 商品金额 {money(summary.goods_amount)}（{summary.goods_amount_coverage} 单有拆分）
            </span>
          )}
          <ColumnPicker columns={COLUMNS} hidden={hidden} onToggle={toggle} />
        </div>
      </div>

      {filters.view === 'anomaly' && anomalies.length > 0 && (
        <div className="mt-3 space-y-2">
          <p className="text-xs text-muted-foreground">Order Agent 异常巡检口径：{scanBasis}</p>
          {anomalies.map((a, i) => {
            const key = `${a.type}-${a.order_id}`;
            return (
              <Alert key={`${key}-${i}`} variant={a.severity === 'high' ? 'destructive' : 'warning'}>
                <AlertTriangle className="h-4 w-4" />
                <AlertTitle>{a.type_label}{a.order_no ? ` · ${a.platform_label} ${a.order_no}` : ''}{a.product_name ? ` · ${a.product_name}` : ''}</AlertTitle>
                <AlertDescription>
                  <p>判定口径：{a.basis}</p>
                  <p>处置建议：{a.suggestion}</p>
                  <div className="mt-2 flex gap-2">
                    {a.order_id && <Button size="sm" variant="outline" onClick={() => void openDetail(a.order_id!)}>查看订单</Button>}
                    {a.order_id && (ticketed[key]
                      ? <Badge variant="success">已转工单 {ticketed[key]}</Badge>
                      : <Button size="sm" variant="outline" onClick={() => void doTicket(a)}><TicketPlus /> 转售后工单</Button>)}
                  </div>
                </AlertDescription>
              </Alert>
            );
          })}
        </div>
      )}

      <div className="mt-3 rounded-lg border">
        {loading ? (
          <LoadingState label="正在加载订单…" variant="table" />
        ) : error ? (
          <ErrorState text={error} onRetry={() => void load()} />
        ) : items.length === 0 ? (
          <ListEmptyState
            kind={emptyKind}
            noun="订单"
            onImport={() => setPanel('import')}
            onCreate={() => setPanel('create')}
            onClearFilters={() => { clearFilters(); setSearchText(''); }}
          />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-10">
                  <Checkbox
                    checked={items.length > 0 && selected.size === items.length}
                    onCheckedChange={(c) => togglePage(Boolean(c))}
                    aria-label="全选本页"
                  />
                </TableHead>
                <TableHead>订单号</TableHead>
                {visible('channel') && <TableHead>渠道</TableHead>}
                <TableHead>商品</TableHead>
                {visible('quantity') && <TableHead className="text-right">数量</TableHead>}
                {visible('goods') && <TableHead className="text-right">商品金额</TableHead>}
                <TableHead className="text-right">实付</TableHead>
                {visible('settlement') && <TableHead className="text-right">结算</TableHead>}
                {visible('payment') && <TableHead>付款</TableHead>}
                {visible('fulfillment') && <TableHead>履约</TableHead>}
                {visible('deadline') && <TableHead>发货时限</TableHead>}
                {visible('buyer') && <TableHead>买家</TableHead>}
                {visible('ordered') && <TableHead>下单时间</TableHead>}
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((o) => {
                const cd = countdownText(o);
                return (
                  <TableRow key={o.id} className="cursor-pointer" onClick={() => void openDetail(o.id)}>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <Checkbox checked={selected.has(o.id)}
                        onCheckedChange={(c) => toggleSelect(o.id, Boolean(c))}
                        aria-label={`选择订单 ${o.order_no}`} />
                    </TableCell>
                    <TableCell>
                      <span className="inline-flex items-center gap-1 font-medium">
                        {o.order_no}
                        <button className="text-muted-foreground hover:text-foreground" aria-label="复制订单号"
                          onClick={(e) => { e.stopPropagation(); void copyOrderNo(o.order_no); }}>
                          <Copy className="h-3.5 w-3.5" />
                        </button>
                      </span>
                      {o.archived && <Badge variant="muted" className="ml-1">已归档</Badge>}
                    </TableCell>
                    {visible('channel') && <TableCell><Badge variant="secondary">{o.platform_label}</Badge></TableCell>}
                    <TableCell>
                      <p className="max-w-56 truncate">{o.product_name}</p>
                      {o.sku && <p className="text-xs text-muted-foreground">{o.sku}</p>}
                    </TableCell>
                    {visible('quantity') && <TableCell className="text-right">{o.quantity}</TableCell>}
                    {visible('goods') && <TableCell className="text-right">{o.goods_amount == null ? '-' : money(o.goods_amount)}</TableCell>}
                    <TableCell className="text-right font-medium">{money(o.amount)}</TableCell>
                    {visible('settlement') && (
                      <TableCell className="text-right">
                        {o.settlement_amount == null ? '-' : money(o.settlement_amount)}
                      </TableCell>
                    )}
                    {visible('payment') && (
                      <TableCell><Badge variant={PAYMENT_VARIANT[o.payment_status] ?? 'muted'}>{o.payment_status_label}</Badge></TableCell>
                    )}
                    {visible('fulfillment') && (
                      <TableCell><Badge variant={FULFILLMENT_VARIANT[o.fulfillment_status] ?? 'muted'}>{o.fulfillment_status_label}</Badge></TableCell>
                    )}
                    {visible('deadline') && (
                      <TableCell>
                        {cd
                          ? <span className={cd.overdue ? 'font-medium text-destructive' : 'text-muted-foreground'}>{cd.text}</span>
                          : <span className="text-muted-foreground">-</span>}
                      </TableCell>
                    )}
                    {visible('buyer') && <TableCell>{o.buyer_nick || '-'}</TableCell>}
                    {visible('ordered') && <TableCell className="whitespace-nowrap">{String(o.ordered_at).slice(0, 16)}</TableCell>}
                    <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                      <Button size="sm" variant="ghost" onClick={() => void openDetail(o.id)}>详情</Button>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </div>

      {data && data.total > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted-foreground">
            共 {data.total} 单 · 第 {data.page} / {data.total_pages} 页
          </span>
          <Select value={String(pageSize)} onValueChange={(v) => setFilters({ pageSize: v, page: '1' })}>
            <SelectTrigger className="w-24"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="10">10 / 页</SelectItem>
              <SelectItem value="20">20 / 页</SelectItem>
              <SelectItem value="50">50 / 页</SelectItem>
            </SelectContent>
          </Select>
          <div className="ml-auto flex gap-2">
            <Button size="sm" variant="outline" disabled={page <= 1}
              onClick={() => setFilters({ page: String(page - 1) })}>上一页</Button>
            <Button size="sm" variant="outline" disabled={page >= data.total_pages}
              onClick={() => setFilters({ page: String(page + 1) })}>下一页</Button>
          </div>
        </div>
      )}

      <BatchBar count={selected.size} onClear={() => setSelected(new Set())}>
        <Button size="sm" disabled={!shippable.length}
          onClick={() => { setShipOpen(true); setShipResults(null); }}>
          <Truck /> 批量发货{shippable.length ? `（${shippable.length}）` : ''}
        </Button>
        <Button size="sm" variant="outline" onClick={doPrint}><Printer /> 打印拣货单</Button>
        <Button size="sm" variant="outline" onClick={() => void doExport('selected')}>
          <Download /> 导出
        </Button>
        {filters.view === 'archived' ? (
          <Button size="sm" variant="outline" onClick={() => void doBatchArchive(false)}>
            <ArchiveRestore /> 取消归档
          </Button>
        ) : (
          <Button size="sm" variant="outline" onClick={() => void doBatchArchive(true)}>
            <Archive /> 归档
          </Button>
        )}
      </BatchBar>

      {reasonStats && reasonStats.total_refund_orders > 0 && (
        <SectionCard
          title="退款原因分布"
          description="口径：退款中+已退款订单。退款订单在详情中打标后，这里汇总主因供复盘。"
          className="mt-4"
        >
          <div className="space-y-3">
            <p className="text-sm text-muted-foreground">
              退款订单 {reasonStats.total_refund_orders} 单 · 金额 {money(reasonStats.total_refund_amount)} · 未打标 {reasonStats.untagged.count} 单
            </p>
            {(reasonStats.distribution as any[]).map((g) => (
              <div key={g.reason_code} className="flex items-center gap-3">
                <span className="w-28 shrink-0 text-sm">{g.reason_label}</span>
                <Progress value={Math.round(g.share * 100)} className="flex-1" />
                <span className="w-40 shrink-0 text-sm text-muted-foreground">{g.count} 单 · {Math.round(g.share * 100)}% · {money(g.amount)}</span>
              </div>
            ))}
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground">原因字典：</span>
            {reasons.map((r) => <Badge key={r.code} variant="secondary">{r.label}</Badge>)}
            <Input className="w-36" placeholder="新增原因" value={newReason} onChange={(e) => setNewReason(e.target.value)} />
            <Button size="sm" variant="outline" onClick={() => void doAddReason()}>加入字典</Button>
          </div>
        </SectionCard>
      )}

      {/* 批量发货弹窗 */}
      <Sheet open={shipOpen} onOpenChange={(open) => { if (!open) setShipOpen(false); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>批量发货</SheetTitle>
            <SheetDescription>
              已选 {selectedOrders.length} 单，其中待发货 {shippable.length} 单。单号可逐单填写，留空记录为单号待补，不编造。
            </SheetDescription>
          </SheetHeader>
          <div className="space-y-4 px-4 pb-6">
            <div>
              <Label>物流公司</Label>
              <Input value={shipCarrier} onChange={(e) => setShipCarrier(e.target.value)} placeholder="如 中通快递" />
            </div>
            <div className="space-y-2">
              {selectedOrders.map((o) => (
                <div key={o.id} className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium">{o.order_no}</p>
                    <p className="truncate text-xs text-muted-foreground">{o.product_name} ×{o.quantity}</p>
                  </div>
                  {o.status === 'pending_ship' ? (
                    <Input className="w-44" placeholder="物流单号（可空）"
                      value={shipTrackings[o.id] ?? ''}
                      onChange={(e) => setShipTrackings({ ...shipTrackings, [o.id]: e.target.value })} />
                  ) : (
                    <Badge variant="muted">{o.status_label}，不可发货</Badge>
                  )}
                </div>
              ))}
            </div>
            <Button disabled={busy || !shippable.length} onClick={() => void doBatchShip()}>
              {busy ? '发货中…' : `确认发货（${shippable.length} 单）`}
            </Button>
            {shipResults && (
              <div className="space-y-1">
                <p className="text-sm font-medium">发货结果</p>
                {shipResults.map((r) => (
                  <p key={r.order_id} className="flex items-center gap-2 text-sm">
                    {r.ok
                      ? <Check className="h-4 w-4 text-success" />
                      : <AlertTriangle className="h-4 w-4 text-destructive" />}
                    <span>{r.order_no || `#${r.order_id}`}</span>
                    <span className="text-muted-foreground">
                      {r.ok ? (r.note ? `已发货（${r.note}）` : '已发货') : r.error}
                    </span>
                  </p>
                ))}
              </div>
            )}
          </div>
        </SheetContent>
      </Sheet>

      {/* 订单详情抽屉：双列 + 时间线 */}
      <Sheet open={detailLoading || Boolean(detail)}
        onOpenChange={(open) => { if (!open) setDetailId(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-4xl">
          <SheetHeader>
            <SheetTitle>
              订单详情{detail ? ` · ${detail.order_no}` : ''}
              {detail && (
                <button className="ml-2 align-middle text-muted-foreground hover:text-foreground"
                  aria-label="复制订单号" onClick={() => void copyOrderNo(detail.order_no)}>
                  <Copy className="h-4 w-4" />
                </button>
              )}
            </SheetTitle>
            <SheetDescription>
              {detail ? `${detail.platform_label} · 下单 ${String(detail.ordered_at).slice(0, 19)} · 来源：${detail.source === 'import' ? '平台导出表导入' : '手工补录'}` : '正在加载订单信息…'}
            </SheetDescription>
          </SheetHeader>
          {detailLoading || !detail ? (
            <LoadingState label="正在加载订单详情…" variant="list" />
          ) : (
            <div className="space-y-4 px-4 pb-6">
              {(detail.status === 'refunding' || detail.after_sales.tickets.length > 0) && (
                <Alert variant="warning">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>进行中售后</AlertTitle>
                  <AlertDescription>
                    {detail.status === 'refunding' && <p>订单处于退款中，请跟进售后处理并打标退款原因。</p>}
                    {detail.after_sales.tickets.map((t) => (
                      <p key={t.id}>工单 {t.id} · {t.category} · {t.status} · {fmtTime(t.created_at)}</p>
                    ))}
                  </AlertDescription>
                </Alert>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={PAYMENT_VARIANT[detail.payment_status] ?? 'muted'}>付款：{detail.payment_status_label}</Badge>
                <Badge variant={FULFILLMENT_VARIANT[detail.fulfillment_status] ?? 'muted'}>履约：{detail.fulfillment_status_label}</Badge>
                {detail.tags.map((t) => <Badge key={t} variant="secondary">{t}</Badge>)}
                <div className="ml-auto flex flex-wrap gap-2">
                  {detail.allowed_transitions.map((t) => (
                    <Button key={t} size="sm" variant="outline" disabled={busy} onClick={() => void doStatus(t)}>
                      改为{STATUS_LABELS[t] ?? t}
                    </Button>
                  ))}
                  <Button size="sm" variant="ghost" disabled={busy}
                    onClick={() => void ordersApi.batchArchive([detail.id], !detail.archived)
                      .then(() => refreshDetail(detail.id))
                      .catch((err) => toast.error(friendlyError(err, '归档操作失败')))}>
                    {detail.archived ? '取消归档' : '归档'}
                  </Button>
                </div>
              </div>

              <div className="grid gap-5 lg:grid-cols-[1fr_300px]">
                <div className="space-y-4">
                  <SectionCard title="行项目">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>商品</TableHead><TableHead>规格</TableHead>
                          <TableHead className="text-right">单价</TableHead>
                          <TableHead className="text-right">数量</TableHead>
                          <TableHead className="text-right">行金额</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.items.map((it, i) => (
                          <TableRow key={i}>
                            <TableCell>{it.product_name}</TableCell>
                            <TableCell>{it.sku || '-'}</TableCell>
                            <TableCell className="text-right">{it.unit_price == null ? '-' : money(it.unit_price)}</TableCell>
                            <TableCell className="text-right">{it.quantity}</TableCell>
                            <TableCell className="text-right">{money(it.line_amount)}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                    <p className="mt-2 text-xs text-muted-foreground">{detail.items[0]?.amount_basis}</p>
                  </SectionCard>

                  <SectionCard title="支付构成">
                    <DescriptionList items={[
                      { label: '商品金额', value: detail.amount_breakdown.goods_amount == null ? '未提供' : money(detail.amount_breakdown.goods_amount) },
                      { label: '运费', value: detail.amount_breakdown.freight_amount == null ? '未提供' : money(detail.amount_breakdown.freight_amount) },
                      { label: '优惠', value: detail.amount_breakdown.discount_amount == null ? '未提供' : money(detail.amount_breakdown.discount_amount) },
                      { label: '实付', value: money(detail.amount_breakdown.paid_amount) },
                      { label: '结算', value: detail.amount_breakdown.settlement_amount == null ? detail.settlement_status_label : `${money(detail.amount_breakdown.settlement_amount)}（${detail.settlement_status_label}）` },
                    ]} />
                    <p className="mt-2 text-xs text-muted-foreground">
                      {detail.amount_breakdown.basis}
                      {detail.amount_breakdown.missing.length > 0 && ` 缺项：${detail.amount_breakdown.missing.join('、')}。`}
                    </p>
                  </SectionCard>

                  <SectionCard title="履约物流">
                    {detail.logistics.latest ? (
                      <p className="text-sm">
                        {detail.logistics.latest.carrier} · {detail.logistics.latest.tracking_no || '单号待补'} · {fmtTime(detail.logistics.latest.shipped_at)}
                      </p>
                    ) : (
                      <p className="text-sm text-muted-foreground">{detail.logistics.note}</p>
                    )}
                    {detail.status === 'pending_ship' && (
                      <div className="mt-3 rounded-md border p-3">
                        <p className="mb-2 flex items-center gap-2 text-sm font-medium"><Truck className="h-4 w-4" /> 发货登记</p>
                        <div className="flex flex-wrap items-end gap-2">
                          <div><Label>物流公司</Label><Input className="w-36" value={carrier} onChange={(e) => setCarrier(e.target.value)} /></div>
                          <div><Label>物流单号</Label><Input className="w-48" value={trackingNo} onChange={(e) => setTrackingNo(e.target.value)} /></div>
                          <Button size="sm" disabled={busy} onClick={() => void doShipOne()}>登记发货</Button>
                        </div>
                        {countdownText(detail) && (
                          <p className={`mt-2 text-xs ${countdownText(detail)!.overdue ? 'text-destructive' : 'text-muted-foreground'}`}>
                            发货时限：{countdownText(detail)!.text}（下单后 48 小时）
                          </p>
                        )}
                      </div>
                    )}
                  </SectionCard>

                  <SectionCard title="售后">
                    {detail.after_sales.tickets.length === 0 ? (
                      <p className="text-sm text-muted-foreground">{detail.after_sales.note}</p>
                    ) : (
                      <div className="space-y-2">
                        {detail.after_sales.tickets.map((t) => (
                          <div key={t.id} className="rounded-md border px-3 py-2 text-sm">
                            <p className="font-medium">工单 {t.id} · {t.category} · {t.status}</p>
                            <p className="mt-0.5 text-xs text-muted-foreground">{fmtTime(t.created_at)} · {t.text_excerpt}</p>
                          </div>
                        ))}
                      </div>
                    )}
                    {(detail.status === 'refunding' || detail.status === 'refunded') && (
                      <div className="mt-3">
                        <p className="mb-2 text-sm font-medium">退款原因打标（当前：{detail.reason_label || '未打标'}）</p>
                        <div className="flex flex-wrap gap-2">
                          {reasons.map((r) => (
                            <Button key={r.code} size="sm"
                              variant={detail.reason_code === r.code ? 'default' : 'outline'}
                              disabled={busy} onClick={() => void doTagReason(r.code)}>
                              {r.label}
                            </Button>
                          ))}
                        </div>
                      </div>
                    )}
                  </SectionCard>
                </div>

                <div className="space-y-4">
                  <SectionCard title="买家与地址">
                    <DescriptionList columns={1} items={[
                      { label: '买家', value: detail.buyer_nick || '-' },
                      { label: '收货省市', value: [detail.province, detail.city].filter(Boolean).join(' ') || '未填写' },
                      { label: '渠道', value: detail.platform_label },
                      { label: '来源', value: detail.source === 'import' ? `导入（批次 ${detail.import_batch_id}）` : '手工补录' },
                    ]} />
                  </SectionCard>
                  <SectionCard title="风险提示">
                    {detail.risks.length === 0 ? (
                      <p className="text-sm text-muted-foreground">暂无风险提示</p>
                    ) : (
                      <div className="space-y-2">
                        {detail.risks.map((r) => (
                          <p key={r.type} className="text-sm">
                            <Badge variant="warning" className="mr-1">{r.label}</Badge>
                            <span className="text-muted-foreground">{r.detail}</span>
                          </p>
                        ))}
                      </div>
                    )}
                  </SectionCard>
                  <SectionCard title="标签">
                    {detail.tags.length === 0 ? (
                      <p className="text-sm text-muted-foreground">暂无标签</p>
                    ) : (
                      <div className="flex flex-wrap gap-1">
                        {detail.tags.map((t) => <Badge key={t} variant="secondary">{t}</Badge>)}
                      </div>
                    )}
                  </SectionCard>
                </div>
              </div>

              <SectionCard title="时间线" description="订单事件与内部备注混排；内部备注仅商家可见，不会发给买家。">
                <div className="space-y-0">
                  {detail.operation_log.map((e, i) => (
                    <div key={`${e.type}-${i}`} className="relative flex gap-3 pb-4">
                      <div className="flex flex-col items-center">
                        <span className={`mt-1 h-2.5 w-2.5 rounded-full ${e.internal ? 'bg-warning' : 'bg-primary'}`} />
                        {i < detail.operation_log.length - 1 && <span className="w-px flex-1 bg-border" />}
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="text-sm">
                          <span className="font-medium">{e.label}</span>
                          {e.internal && <Badge variant="warning" className="ml-1">内部</Badge>}
                          <span className="ml-2 text-xs text-muted-foreground">{e.actor} · {fmtTime(e.created_at)}</span>
                        </p>
                        {e.note && <p className="mt-0.5 wrap-break-word text-sm text-muted-foreground">{e.note}</p>}
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-2 flex gap-2">
                  <Input placeholder="添加内部备注（仅商家可见）" value={noteText}
                    onChange={(e) => setNoteText(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') void doAddNote(); }} />
                  <Button size="sm" disabled={busy || !noteText.trim()} onClick={() => void doAddNote()}>添加备注</Button>
                </div>
              </SectionCard>
            </div>
          )}
        </SheetContent>
      </Sheet>

      {/* 打印拣货单（仅打印时可见） */}
      <div id="ra-print-area" className="hidden print:block">
        <h2 style={{ fontSize: 18, fontWeight: 600 }}>拣货单（{printOrders.length} 单）</h2>
        <table style={{ width: '100%', borderCollapse: 'collapse', marginTop: 12 }}>
          <thead>
            <tr>
              {['订单号', '渠道', '商品', '规格', '数量', '收货省市', '买家'].map((h) => (
                <th key={h} style={{ border: '1px solid #999', padding: 6, textAlign: 'left' }}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {printOrders.map((o) => (
              <tr key={o.id}>
                <td style={{ border: '1px solid #999', padding: 6 }}>{o.order_no}</td>
                <td style={{ border: '1px solid #999', padding: 6 }}>{o.platform_label}</td>
                <td style={{ border: '1px solid #999', padding: 6 }}>{o.product_name}</td>
                <td style={{ border: '1px solid #999', padding: 6 }}>{o.sku || '-'}</td>
                <td style={{ border: '1px solid #999', padding: 6 }}>{o.quantity}</td>
                <td style={{ border: '1px solid #999', padding: 6 }}>{[o.province, o.city].filter(Boolean).join(' ') || '-'}</td>
                <td style={{ border: '1px solid #999', padding: 6 }}>{o.buyer_nick || '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
