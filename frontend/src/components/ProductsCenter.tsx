import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle, Archive, Check, Download, FileUp, History, MoreHorizontal,
  PackagePlus, RefreshCw, Search, Sparkles, X,
} from 'lucide-react';
import { friendlyError } from '../api';
import AgentHandoffBar from './AgentHandoffBar';
import {
  RaError, productsApi, type ExportRecord, type PriceProposal,
  type ProductDetail, type ProductItem, type ProductsListResult,
} from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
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
  DescriptionList, ErrorState, FormField, LoadingState, SectionCard,
  fmtTime, money, percent, toast,
} from './shared';

/**
 * 商品中心「在售商品」+「价格管理」（R-A 真实商家工作流重构）。
 * 页头=标题+计数+主操作+溢出菜单；首屏=保存视图页签+工具栏+表格；
 * 身份列缩略图（无图类目首字占位，不用假图）、批量上下架/批量改价、
 * SKU 矩阵编辑、可售天数、上架就绪诊断；价格管理页签承接渠道价表、
 * 调价待审集合、价格历史与定价建议。
 */

const FILTER_DEFAULTS = {
  tab: 'list', view: 'all', q: '', channel: 'all', lifecycle: 'all',
  sort: 'created_desc', page: '1', pageSize: '20',
};

const COLUMNS: ColumnDef[] = [
  { key: 'product', label: '商品', locked: true },
  { key: 'channel', label: '渠道' },
  { key: 'price', label: '售价', locked: true },
  { key: 'cost', label: '成本价' },
  { key: 'margin', label: '售价毛利率（未扣费）' },
  { key: 'stock', label: '库存' },
  { key: 'sellable', label: '可售天数' },
  { key: 'status', label: '状态', locked: true },
  { key: 'lifecycle', label: '生命周期' },
  { key: 'source', label: '来源' },
  { key: 'updated', label: '更新时间' },
];

const PLATFORMS = [
  { value: 'taobao', label: '淘宝' }, { value: 'pinduoduo', label: '拼多多' },
  { value: 'douyin', label: '抖音' }, { value: 'jd', label: '京东' },
  { value: 'other', label: '其他' },
];
const STATUSES = [
  { value: 'on_sale', label: '在售' }, { value: 'off_sale', label: '下架' },
  { value: 'draft', label: '草稿' },
];
const LIFECYCLES = [
  { value: 'new', label: '新品' }, { value: 'growth', label: '成长期' },
  { value: 'mature', label: '成熟期' }, { value: 'decline', label: '衰退期' },
];
const STATUS_VARIANT: Record<string, 'success' | 'muted' | 'warning'> = {
  on_sale: 'success', off_sale: 'muted', draft: 'warning',
};

const EMPTY_ITEMS: ProductItem[] = [];
const EMPTY_PROPOSALS: PriceProposal[] = [];
const EMPTY_HISTORY: Record<string, any>[] = [];
const EMPTY_ADAPTERS: Record<string, any>[] = [];

interface HistoryCase {
  case_id: string; keyword: string; verdict: string | null;
  created_at: string | null; conclusion_excerpt: string;
  outcome: { product?: string | null } | null;
}

function marginRate(p: { price_cny: number | null; cost_cny: number | null }): number | null {
  if (p.price_cny == null || p.cost_cny == null || p.price_cny <= 0) return null;
  return (p.price_cny - p.cost_cny) / p.price_cny;
}

function ProductThumb({ p }: { p: ProductItem }) {
  if (p.image_url) {
    return <img src={p.image_url} alt={p.name} className="h-10 w-10 shrink-0 rounded-md border object-cover" />;
  }
  const ch = (p.category || p.name || '商').trim().charAt(0) || '商';
  return (
    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md border bg-muted text-sm font-medium text-muted-foreground" aria-label="暂无商品图">
      {ch}
    </span>
  );
}

export default function ProductsCenter() {
  const { filters, setFilters, clearFilters, hasActive } = useUrlFilters(FILTER_DEFAULTS);
  const [searchText, setSearchText] = useState(filters.q);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const { hidden, toggle, visible } = useColumnVisibility('products', COLUMNS);

  const [overflowOpen, setOverflowOpen] = useState(false);
  const [panel, setPanel] = useState<'manual' | 'import' | 'selection' | 'exports' | ''>('');
  const [manual, setManual] = useState({
    name: '', platform: 'taobao', url: '', image_url: '', price: '', cost: '',
    stock: '', category: '', status: 'on_sale', lifecycle: 'new',
  });
  // 物料预填（Sidekick 模式）：上架物料生成后写入 cp_listing_prefill，
  // 本页挂载时消费——预填新建商品表单并高亮智能生成字段，保存后清除。
  const [prefillNote, setPrefillNote] = useState('');
  useEffect(() => {
    try {
      const raw = localStorage.getItem('cp_listing_prefill');
      if (!raw) return;
      const pf = JSON.parse(raw) as Record<string, unknown>;
      if (pf.source !== 'listing_agent') return;
      const skus = Array.isArray(pf.skus) ? pf.skus as Record<string, unknown>[] : [];
      setManual((m) => ({
        ...m,
        name: typeof pf.title === 'string' ? pf.title : m.name,
        category: typeof pf.category === 'string' ? pf.category : m.category,
        price: pf.price != null ? String(pf.price) : m.price,
        stock: skus[0]?.stock != null ? String(skus[0].stock) : m.stock,
      }));
      const gen = Array.isArray(pf.generated_fields) ? pf.generated_fields.join('、') : '';
      setPrefillNote(`已预填上架物料生成内容（${pf.angle_label ?? '智能生成'}版本${gen ? `，生成字段：${gen}` : ''}），请核对后保存建档。`);
      setPanel('manual');
    } catch { /* 预填解析失败不阻塞列表 */ }
  }, []);
  const [csvText, setCsvText] = useState('');
  const [importPlatform, setImportPlatform] = useState('taobao');
  const [importResult, setImportResult] = useState<Record<string, any> | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [selKeyword, setSelKeyword] = useState('');
  const [selPrice, setSelPrice] = useState('');
  const [selCases, setSelCases] = useState<HistoryCase[] | null>(null);
  const [selError, setSelError] = useState('');
  const [exports, setExports] = useState<ExportRecord[]>([]);

  const [bulkPriceMode, setBulkPriceMode] = useState(false);
  const [priceEdits, setPriceEdits] = useState<Record<string, { price: string; cost: string }>>({});
  const [bulkResults, setBulkResults] = useState<{ product_id: string; ok: boolean; name?: string; error?: string }[] | null>(null);

  const [detailId, setDetailId] = useState<string | null>(null);
  const [edit, setEdit] = useState({
    name: '', category: '', platform: 'taobao', price: '', cost: '', stock: '',
    image_url: '', url: '', status: 'on_sale', lifecycle: 'new',
  });
  const [skuEdits, setSkuEdits] = useState<Record<string, { sku_code: string; spec: string; price: string; cost: string; stock: string }>>({});
  const [skuForm, setSkuForm] = useState({ sku_code: '', spec: '', price: '', cost: '', stock: '' });
  const [noteText, setNoteText] = useState('');

  // 价格管理
  const [scanInfo, setScanInfo] = useState<Record<string, any> | null>(null);
  const [decidingId, setDecidingId] = useState('');
  const [pricingProductId, setPricingProductId] = useState('');
  const [targetMargin, setTargetMargin] = useState('30');
  const [pricingResult, setPricingResult] = useState<Record<string, any> | null>(null);
  const [channelPriceEdits, setChannelPriceEdits] = useState<Record<string, string>>({});

  const page = Math.max(1, Number(filters.page) || 1);
  const pageSize = Math.max(1, Number(filters.pageSize) || 20);
  const tab = filters.tab === 'pricing' ? 'pricing' : 'list';

  const queryClient = useQueryClient();
  // 批 6：列表迁 useQuery，key 带视图/搜索/渠道/生命周期/排序/分页全部参数。
  const listQuery = useQuery({
    queryKey: ['products', 'list', {
      view: filters.view, q: filters.q, channel: filters.channel,
      lifecycle: filters.lifecycle, sort: filters.sort, page, pageSize,
    }],
    queryFn: () => productsApi.list({
      view: filters.view, q: filters.q, channel: filters.channel,
      lifecycle: filters.lifecycle, sort: filters.sort, page, pageSize,
    }),
  });
  const data: ProductsListResult | null = listQuery.data ?? null;
  const loading = listQuery.isPending;
  const error = listQuery.error ? friendlyError(listQuery.error, '在售商品加载失败') : '';
  const noPermission = listQuery.error instanceof RaError && listQuery.error.status === 403;
  // 调价提议 / 适配器为挂载拉取；价格历史原仅在价格管理页签挂载拉取（enabled 对齐），失败各自回落空态（原口径）。
  const proposalsQuery = useQuery({ queryKey: ['products', 'proposals'], queryFn: () => productsApi.proposals() });
  const proposals = proposalsQuery.data?.items ?? EMPTY_PROPOSALS;
  const priceHistoryQuery = useQuery({
    queryKey: ['products', 'price-history', 50],
    queryFn: () => productsApi.priceHistory(50),
    enabled: tab === 'pricing',
  });
  const priceHistory = priceHistoryQuery.data?.items ?? EMPTY_HISTORY;
  const adaptersQuery = useQuery({ queryKey: ['products', 'adapters'], queryFn: () => productsApi.adapters() });
  const adapters = adaptersQuery.data?.items ?? EMPTY_ADAPTERS;
  const adaptersNote = adaptersQuery.data?.note ?? '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['products'] }),
    [queryClient],
  );
  const loadProposals = load;
  const loadPriceHistory = load;

  // 批 6：详情迁 useQuery(enabled: !!id)；数据到达后回填编辑表单与 SKU 编辑矩阵（原 openDetail 的回填逻辑）。
  const detailQuery = useQuery({
    queryKey: ['products', 'detail', detailId],
    queryFn: () => productsApi.detail(detailId!),
    enabled: !!detailId,
  });
  const detail: ProductDetail | null = detailQuery.data ?? null;
  const detailLoading = !!detailId && detailQuery.isPending;
  useEffect(() => {
    if (detailQuery.error) toast.error(friendlyError(detailQuery.error, '商品详情加载失败'));
  }, [detailQuery.error]);
  useEffect(() => {
    const d = detailQuery.data;
    if (!d) return;
    setEdit({
      name: d.name, category: d.category, platform: d.platform,
      price: d.price_cny != null ? String(d.price_cny) : '',
      cost: d.cost_cny != null ? String(d.cost_cny) : '',
      stock: d.stock != null ? String(d.stock) : '',
      image_url: d.image_url, url: d.url,
      status: d.status, lifecycle: d.lifecycle,
    });
    const edits: typeof skuEdits = {};
    d.skus.forEach((s) => {
      edits[s.id] = {
        sku_code: s.sku_code, spec: s.spec, price: String(s.price_cny),
        cost: s.cost_cny != null ? String(s.cost_cny) : '',
        stock: s.stock != null ? String(s.stock) : '',
      };
    });
    setSkuEdits(edits);
    // skuEdits 仅作回填目标，不入依赖。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detailQuery.data]);

  useEffect(() => { setSelected(new Set()); setBulkPriceMode(false); },
    [filters.view, filters.q, filters.channel, page]);

  const views = useMemo(() => (data?.views ?? []).map((v) => ({
    ...v,
    tone: (v.key === 'low_stock' || v.key === 'needs_price') && v.count > 0
      ? 'warning' as const : 'default' as const,
  })), [data]);
  const items = data?.items ?? EMPTY_ITEMS;
  const totalAll = data?.total_all ?? 0;
  const selectedProducts = useMemo(
    () => items.filter((p) => selected.has(p.id)), [items, selected]);

  const toggleSelect = (id: string, checked: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  };

  const openDetail = useCallback((id: string) => {
    setNoteText('');
    setDetailId(id);
    // 与原命令式拉取一致：每次打开都拉最新详情（失效该详情 key，挂载/已挂载均会 refetch）。
    void queryClient.invalidateQueries({ queryKey: ['products', 'detail', id] });
  }, [queryClient]);

  const submitManual = async () => {
    setBusy(true);
    try {
      const res = await productsApi.create({
        name: manual.name.trim(), platform: manual.platform, url: manual.url.trim(),
        image_url: manual.image_url.trim(),
        price_cny: manual.price ? Number(manual.price) : null,
        cost_cny: manual.cost ? Number(manual.cost) : null,
        stock: manual.stock ? Number(manual.stock) : null,
        category: manual.category.trim(), status: manual.status, lifecycle: manual.lifecycle,
      });
      toast.success(res.deduplicated
        ? `已存在同商品档案（${res.dedupe_reason ?? '去重'}），未重复建档`
        : `已建档：${res.product.name}`);
      setManual({ name: '', platform: 'taobao', url: '', image_url: '', price: '', cost: '', stock: '', category: '', status: 'on_sale', lifecycle: 'new' });
      if (prefillNote) { localStorage.removeItem('cp_listing_prefill'); setPrefillNote(''); }
      setPanel('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '建档失败'));
    } finally { setBusy(false); }
  };

  const submitImport = async () => {
    setBusy(true);
    setImportResult(null);
    try {
      const res = await productsApi.importCsv(csvText, importPlatform);
      setImportResult(res);
      toast.success(`导入完成：新建 ${res.created} 条，改价 ${res.price_updated} 条，去重跳过 ${res.skipped_duplicates} 条`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '导入失败'));
    } finally { setBusy(false); }
  };

  const searchSelection = async () => {
    if (selKeyword.trim().length < 2) { setSelError('关键词至少 2 个字'); return; }
    setBusy(true);
    setSelError('');
    try {
      const res = await productsApi.selectionHistory(selKeyword.trim());
      setSelCases((res.cases ?? []).filter((c) => c.verdict === 'go') as HistoryCase[]);
    } catch (err) {
      setSelCases(null);
      setSelError(friendlyError(err, '历史结论查询失败'));
    } finally { setBusy(false); }
  };

  const buildFromSelection = async (item: HistoryCase) => {
    setBusy(true);
    try {
      const name = item.outcome?.product || item.keyword || selKeyword.trim();
      const res = await productsApi.fromSelection({
        selection_id: item.case_id,
        candidate: { id: item.case_id, name, verdict: 'go' },
        price_cny: selPrice ? Number(selPrice) : null,
      });
      toast.success(res.deduplicated
        ? `该结论已建档（${res.dedupe_reason ?? '去重'}）`
        : `已从选品结论建档：${res.product.name}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '建档失败'));
    } finally { setBusy(false); }
  };

  const doBatchStatus = async (status: string) => {
    setBusy(true);
    try {
      const res = await productsApi.batchStatus([...selected], status);
      toast.success(`批量${status === 'on_sale' ? '上架' : '下架'}完成：成功 ${res.success_count}，失败 ${res.failed_count}`);
      setSelected(new Set());
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '批量操作失败'));
    } finally { setBusy(false); }
  };

  const startBulkPrice = () => {
    const edits: typeof priceEdits = {};
    selectedProducts.forEach((p) => {
      edits[p.id] = {
        price: p.price_cny != null ? String(p.price_cny) : '',
        cost: p.cost_cny != null ? String(p.cost_cny) : '',
      };
    });
    setPriceEdits(edits);
    setBulkResults(null);
    setBulkPriceMode(true);
  };

  const saveBulkPrice = async () => {
    const payload = selectedProducts
      .map((p) => ({
        product_id: p.id,
        price_cny: Number(priceEdits[p.id]?.price),
        cost_cny: priceEdits[p.id]?.cost === '' ? null : Number(priceEdits[p.id]?.cost),
      }))
      .filter((x) => Number.isFinite(x.price_cny));
    if (!payload.length) { toast.error('请填写要保存的售价'); return; }
    setBusy(true);
    try {
      const res = await productsApi.batchPrice(payload);
      setBulkResults(res.results);
      toast.success(`批量改价完成：成功 ${res.success_count}，失败 ${res.failed_count}`);
      await load();
      await loadPriceHistory();
    } catch (err) {
      toast.error(friendlyError(err, '批量改价失败'));
    } finally { setBusy(false); }
  };

  const doExport = async () => {
    setBusy(true);
    try {
      const rec = await productsApi.exportProducts({
        q: filters.q, view: filters.view,
        channel: filters.channel === 'all' ? '' : filters.channel,
      });
      toast.success(`导出已生成：${rec.filename}（${rec.row_count} 行）`);
      await productsApi.downloadExport(rec.id, rec.filename);
      const hist = await productsApi.exportHistory();
      setExports(hist.items);
    } catch (err) {
      toast.error(friendlyError(err, '导出失败，请稍后重试'));
    } finally { setBusy(false); }
  };

  const openExports = async () => {
    setPanel(panel === 'exports' ? '' : 'exports');
    try {
      const hist = await productsApi.exportHistory();
      setExports(hist.items);
    } catch (err) {
      toast.error(friendlyError(err, '导出历史加载失败'));
    }
  };

  const saveEdit = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      const body: Record<string, unknown> = {
        name: edit.name, category: edit.category, platform: edit.platform,
        status: edit.status, lifecycle: edit.lifecycle,
        url: edit.url, image_url: edit.image_url,
        cost_cny: edit.cost === '' ? null : Number(edit.cost),
        stock: edit.stock === '' ? null : Number(edit.stock),
      };
      if (edit.price !== '') body.price_cny = Number(edit.price);
      await productsApi.update(detail.id, body);
      toast.success('档案已保存（改价已写入价格历史）');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally { setBusy(false); }
  };

  const saveSkuMatrix = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      for (const sku of detail.skus) {
        const e = skuEdits[sku.id];
        if (!e) continue;
        await productsApi.updateSku(detail.id, sku.id, {
          sku_code: e.sku_code, spec: e.spec,
          price_cny: e.price ? Number(e.price) : undefined,
          cost_cny: e.cost === '' ? null : Number(e.cost),
          stock: e.stock === '' ? null : Number(e.stock),
        });
      }
      toast.success('SKU 矩阵已保存');
      await openDetail(detail.id);
    } catch (err) {
      toast.error(friendlyError(err, 'SKU 保存失败'));
    } finally { setBusy(false); }
  };

  const addSku = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      await productsApi.addSku(detail.id, {
        sku_code: skuForm.sku_code.trim(), spec: skuForm.spec.trim(),
        price_cny: skuForm.price ? Number(skuForm.price) : null,
        cost_cny: skuForm.cost ? Number(skuForm.cost) : null,
        stock: skuForm.stock ? Number(skuForm.stock) : null,
      });
      setSkuForm({ sku_code: '', spec: '', price: '', cost: '', stock: '' });
      toast.success('SKU 已添加');
      await openDetail(detail.id);
    } catch (err) {
      toast.error(friendlyError(err, 'SKU 添加失败'));
    } finally { setBusy(false); }
  };

  const addNote = async () => {
    if (!detail || !noteText.trim()) return;
    setBusy(true);
    try {
      await productsApi.addNote(detail.id, noteText.trim());
      setNoteText('');
      toast.success('内部备注已添加（仅商家可见）');
      await openDetail(detail.id);
    } catch (err) {
      toast.error(friendlyError(err, '备注添加失败'));
    } finally { setBusy(false); }
  };

  const runScan = async () => {
    setBusy(true);
    try {
      const res = await productsApi.scanPriceWatch();
      setScanInfo(res);
      toast.success(`巡检完成：扫描 ${res.scanned} 个在售商品，产出 ${res.proposal_count} 条调价提议`);
      await loadProposals();
    } catch (err) {
      toast.error(friendlyError(err, '价格巡检失败'));
    } finally { setBusy(false); }
  };

  const decide = async (proposal: PriceProposal, ok: boolean) => {
    setDecidingId(proposal.id);
    try {
      await productsApi.decideProposal(proposal.id, ok);
      toast.success(ok
        ? `已批准：${proposal.product_name} 售价改为 ${money(proposal.suggested_price)}`
        : `已驳回：${proposal.product_name} 保持现价`);
      await Promise.all([loadProposals(), load(), loadPriceHistory()]);
    } catch (err) {
      toast.error(friendlyError(err, '决策失败'));
    } finally { setDecidingId(''); }
  };

  const publishAllProposals = async () => {
    setBusy(true);
    try {
      let okCount = 0;
      for (const p of proposals) {
        await productsApi.decideProposal(p.id, true);
        okCount += 1;
      }
      toast.success(`已批量发布 ${okCount} 条调价`);
      await Promise.all([loadProposals(), load(), loadPriceHistory()]);
    } catch (err) {
      toast.error(friendlyError(err, '批量发布中断，请刷新后重试剩余提议'));
      await loadProposals();
    } finally { setBusy(false); }
  };

  const saveChannelPrice = async (p: ProductItem) => {
    const raw = channelPriceEdits[p.id];
    if (!raw) return;
    setBusy(true);
    try {
      await productsApi.batchPrice([{ product_id: p.id, price_cny: Number(raw) }]);
      toast.success(`${p.name} 渠道价已更新`);
      await Promise.all([load(), loadPriceHistory()]);
    } catch (err) {
      toast.error(friendlyError(err, '改价失败'));
    } finally { setBusy(false); }
  };

  const runPricingSuggest = async () => {
    const product = items.find((p) => p.id === pricingProductId) ?? items[0];
    if (!product) { toast.error('当前列表无商品可测算'); return; }
    setBusy(true);
    try {
      const res = await productsApi.pricingSuggest({
        target_margin_rate: (Number(targetMargin) || 30) / 100,
        purchase_cost_cny: product.cost_cny,
        platform: product.platform, category: product.category,
        product_name: product.name, keyword: product.category || product.name,
      });
      setPricingResult({ ...res, product_name: product.name });
    } catch (err) {
      toast.error(friendlyError(err, '定价建议生成失败'));
    } finally { setBusy(false); }
  };

  const emptyKind = noPermission ? 'no-permission'
    : totalAll === 0 && !hasActive ? 'no-data' : 'no-result';
  const pricingProduct = items.find((p) => p.id === pricingProductId);

  return (
    <div className="page-shell">
      <p className="bx-kicker mb-2">PRODUCTS</p>
      <PageHeader
        title="在售商品"
        total={totalAll}
        totalLabel="共"
        actions={(
          <>
            <Button size="sm" onClick={() => setPanel(panel === 'manual' ? '' : 'manual')}>
              <PackagePlus /> 新建商品
            </Button>
            <Button size="sm" variant="outline" onClick={() => void load()}>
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
              <div className="absolute right-0 z-30 mt-1 w-48 rounded-md border bg-popover p-1 shadow-md">
                <button className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => { setPanel('import'); setOverflowOpen(false); }}>
                  <FileUp className="h-4 w-4" /> CSV 导入
                </button>
                <button className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => { setPanel('selection'); setOverflowOpen(false); }}>
                  <Sparkles className="h-4 w-4" /> 从选品结论建档
                </button>
                <button className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => { setOverflowOpen(false); void doExport(); }}>
                  <Download className="h-4 w-4" /> 导出商品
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
        指标口径：当前视图筛选后全集 · 数据来源：手工 / CSV 导入 / 选品结论 / 上架物料建档 · 可售天数=库存÷近30日日均销量（按商品名匹配订单）
      </p>

      <AgentHandoffBar
        domain="products"
        domainLabel="商品中心"
        route="products"
        resourceIds={[...selected]}
        selection={{
          filters: { q: filters.q, view: filters.view, channel: filters.channel, lifecycle: filters.lifecycle, sort: filters.sort },
          tab, total: totalAll, page_items: items.length,
          selected_count: selected.size,
          pending_proposal_ids: proposals.slice(0, 20).map((p) => p.id),
          pending_proposals: proposals.length,
        }}
        contextSummary={`在售 ${totalAll} 个 · 已选 ${selected.size} 个 · 待审调价 ${proposals.length} 条`}
        presets={[
          { label: '价格巡检', instruction: '巡检当前筛选下在售商品的价格与竞品变化，给出调价建议（先生成提议，不要直接改价），标注证据与毛利影响。', artifacts: ['disposition_plan'], title: '价格巡检' },
          { label: '核对待审调价', instruction: '逐条核对当前待审调价提议的证据与毛利影响，给出批准/驳回建议与理由；不要直接改价。', artifacts: ['disposition_plan'], title: '调价提议核对' },
          { label: '优化已选商品物料', instruction: '为当前已选商品优化标题与卖点草稿，标注改动理由；先不要发布。', artifacts: ['listing_draft'], title: '商品物料优化' },
        ]}
        className="mt-3"
      />

      <div className="mt-3 flex gap-1 border-b" role="tablist" aria-label="商品中心页签">
        {[{ key: 'list', label: '商品列表' }, { key: 'pricing', label: '价格管理' }].map((t) => (
          <button key={t.key} role="tab" aria-selected={tab === t.key}
            onClick={() => setFilters({ tab: t.key })}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm ${tab === t.key ? 'border-primary font-medium text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'}`}>
            {t.label}
            {t.key === 'pricing' && proposals.length > 0 && (
              <Badge variant="warning" className="px-1.5 py-0 text-[11px]">{proposals.length} 待审</Badge>
            )}
          </button>
        ))}
      </div>

      {panel === 'manual' && (
        <SectionCard title="手工录入在售商品" description="售价必填；成本价、库存可空，补齐后毛利率、可售天数与就绪诊断可算。" className="mt-4">
          <div className="grid gap-3 md:grid-cols-3">
            <FormField label="标题"><Input value={manual.name} onChange={(e) => setManual({ ...manual, name: e.target.value })} placeholder="如 车载座椅缝隙收纳盒" /></FormField>
            <FormField label="渠道">
              <Select value={manual.platform} onValueChange={(v) => setManual({ ...manual, platform: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>{PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}</SelectContent>
              </Select>
            </FormField>
            <FormField label="类目"><Input value={manual.category} onChange={(e) => setManual({ ...manual, category: e.target.value })} placeholder="如 汽车用品" /></FormField>
            <FormField label="售价（元）"><Input type="number" min="0" step="0.01" value={manual.price} onChange={(e) => setManual({ ...manual, price: e.target.value })} /></FormField>
            <FormField label="成本价（元，可空）"><Input type="number" min="0" step="0.01" value={manual.cost} onChange={(e) => setManual({ ...manual, cost: e.target.value })} /></FormField>
            <FormField label="库存（可空）"><Input type="number" min="0" step="1" value={manual.stock} onChange={(e) => setManual({ ...manual, stock: e.target.value })} /></FormField>
            <FormField label="商品链接"><Input value={manual.url} onChange={(e) => setManual({ ...manual, url: e.target.value })} placeholder="https://…" /></FormField>
            <FormField label="图片链接"><Input value={manual.image_url} onChange={(e) => setManual({ ...manual, image_url: e.target.value })} placeholder="https://…（主图）" /></FormField>
            <FormField label="状态">
              <Select value={manual.status} onValueChange={(v) => setManual({ ...manual, status: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>{STATUSES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
              </Select>
            </FormField>
            <FormField label="生命周期">
              <Select value={manual.lifecycle} onValueChange={(v) => setManual({ ...manual, lifecycle: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>{LIFECYCLES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
              </Select>
            </FormField>
          </div>
          {prefillNote && (
            <p className="mt-3 rounded-md border border-primary/40 bg-primary/5 px-3 py-2 text-xs text-foreground">{prefillNote}</p>
          )}
          <Button className="mt-3" size="sm" onClick={() => void submitManual()} disabled={busy}>{busy ? '建档中…' : '建档'}</Button>
        </SectionCard>
      )}

      {panel === 'import' && (
        <SectionCard title="CSV 导入（平台后台导出同步）" description="列名自动映射（商品名/标题、平台、链接、售价/一口价、成本价、状态、类目、库存、图片、SKU编码、规格）。重复行按平台+链接+售价去重；同链接改价更新并写价格历史。" className="mt-4">
          <div className="flex flex-wrap items-center gap-2">
            <FormField label="默认渠道">
              <Select value={importPlatform} onValueChange={setImportPlatform}>
                <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
                <SelectContent>{PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}</SelectContent>
              </Select>
            </FormField>
            <input ref={fileRef} type="file" accept=".csv,text/csv" className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                void f.text().then((t) => { setCsvText(t); toast.success(`已读取文件 ${f.name}`); })
                  .catch(() => toast.error('文件读取失败，请重新选择'));
              }} />
            <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}><FileUp /> 选择 CSV 文件</Button>
          </div>
          <Textarea className="mt-3 min-h-28 font-mono text-xs" value={csvText} onChange={(e) => setCsvText(e.target.value)}
            placeholder={'商品名称,平台,宝贝链接,一口价,成本价,库存,状态\n车载收纳盒,淘宝,https://item.taobao.com/item.htm?id=…,129,58,200,在售'} />
          <Button className="mt-3" size="sm" onClick={() => void submitImport()} disabled={busy || !csvText.trim()}>{busy ? '导入中…' : '开始导入'}</Button>
          {importResult && (
            <Alert className="mt-3">
              <AlertTitle>导入报告</AlertTitle>
              <AlertDescription>
                <p>共 {importResult.total_rows} 行：新建 {importResult.created}、改价 {importResult.price_updated}、SKU 更新 {importResult.skus_upserted}、去重跳过 {importResult.skipped_duplicates}、失败 {importResult.failed}。</p>
                {(importResult.failures as any[]).map((f) => <p key={f.row}>第 {f.row} 行：{f.reason}</p>)}
                <p className="mt-1 text-xs">{importResult.note}</p>
              </AlertDescription>
            </Alert>
          )}
        </SectionCard>
      )}

      {panel === 'selection' && (
        <SectionCard title="从选品结论建档" description="按关键词查历史选品结论，只列可上架结论；建档时可填售价（不填建为草稿）。" className="mt-4">
          <div className="flex flex-wrap items-end gap-2">
            <FormField label="关键词"><Input className="w-52" value={selKeyword} onChange={(e) => setSelKeyword(e.target.value)} placeholder="如 车载收纳" /></FormField>
            <FormField label="售价（元，可空）"><Input className="w-36" type="number" min="0" step="0.01" value={selPrice} onChange={(e) => setSelPrice(e.target.value)} /></FormField>
            <Button variant="outline" size="sm" onClick={() => void searchSelection()} disabled={busy}>查结论</Button>
          </div>
          {selError && <p className="mt-2 text-sm text-destructive">{selError}</p>}
          {selCases && (selCases.length === 0 ? (
            <p className="mt-3 text-sm text-muted-foreground">该关键词暂无可上架历史结论。先去选品决策跑一轮分析，结论沉淀后可在此建档。</p>
          ) : (
            <div className="mt-3 space-y-2">
              {selCases.map((item) => (
                <div key={item.case_id} className="flex flex-wrap items-center gap-2 rounded-md border p-3">
                  <Badge variant="success">可上架</Badge>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium">{item.outcome?.product || item.keyword}</p>
                    <p className="truncate text-xs text-muted-foreground">{item.conclusion_excerpt || '（无结论摘要）'} · {fmtTime(item.created_at)}</p>
                  </div>
                  <Button size="sm" onClick={() => void buildFromSelection(item)} disabled={busy}>建档</Button>
                </div>
              ))}
            </div>
          ))}
        </SectionCard>
      )}

      {panel === 'exports' && (
        <SectionCard title="导出历史" description="同步生成的 CSV 记录（当前筛选口径），可重复下载。" className="mt-4">
          {exports.length === 0 ? (
            <p className="text-sm text-muted-foreground">暂无导出记录。用溢出菜单「导出商品」生成第一份。</p>
          ) : (
            <div className="space-y-2">
              {exports.map((ex) => (
                <div key={ex.id} className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-sm">
                  <span className="font-medium">{ex.filename}</span>
                  <span className="text-muted-foreground">{ex.row_count} 行 · {fmtTime(ex.created_at)}</span>
                  <Button size="sm" variant="outline" className="ml-auto"
                    onClick={() => void productsApi.downloadExport(ex.id, ex.filename)
                      .catch((err) => toast.error(friendlyError(err, '下载失败')))}>
                    <Download /> 下载
                  </Button>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      )}

      {tab === 'list' && (
        <>
          <div className="mt-2">
            <SavedViewTabs views={views} active={filters.view}
              onChange={(key) => setFilters({ view: key, page: '1' })} />
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1">
              <Input className="w-52" placeholder="搜商品名 / 类目" value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') setFilters({ q: searchText.trim(), page: '1' }); }} />
              <Button size="sm" variant="outline" onClick={() => setFilters({ q: searchText.trim(), page: '1' })}>
                <Search /> 搜索
              </Button>
            </div>
            <Select value={filters.channel} onValueChange={(v) => setFilters({ channel: v, page: '1' })}>
              <SelectTrigger className="w-36"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部渠道（{totalAll}）</SelectItem>
                {(data?.channels ?? []).map((c) => (
                  <SelectItem key={c.value} value={c.value}>{c.label}（{c.count}）</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={filters.lifecycle} onValueChange={(v) => setFilters({ lifecycle: v, page: '1' })}>
              <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部阶段</SelectItem>
                {LIFECYCLES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={filters.sort} onValueChange={(v) => setFilters({ sort: v, page: '1' })}>
              <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="created_desc">创建时间 ↓</SelectItem>
                <SelectItem value="created_asc">创建时间 ↑</SelectItem>
                <SelectItem value="price_desc">售价 ↓</SelectItem>
                <SelectItem value="price_asc">售价 ↑</SelectItem>
                <SelectItem value="updated_desc">更新时间 ↓</SelectItem>
                <SelectItem value="name_asc">名称 A-Z</SelectItem>
              </SelectContent>
            </Select>
            <div className="ml-auto flex items-center gap-2">
              {proposals.length > 0 && (
                <Button size="sm" variant="outline" onClick={() => setFilters({ tab: 'pricing' })}>
                  调价待审 {proposals.length} 条
                </Button>
              )}
              <ColumnPicker columns={COLUMNS} hidden={hidden} onToggle={toggle} />
            </div>
          </div>

          {bulkPriceMode && (
            <Alert className="mt-3">
              <AlertTitle>批量改价（表格内编辑）</AlertTitle>
              <AlertDescription>
                <p>直接在表格中修改已选商品的售价/成本价，保存后写入价格历史。</p>
                <div className="mt-2 flex gap-2">
                  <Button size="sm" disabled={busy} onClick={() => void saveBulkPrice()}>保存改价</Button>
                  <Button size="sm" variant="outline" onClick={() => setBulkPriceMode(false)}>退出编辑</Button>
                </div>
                {bulkResults && (
                  <div className="mt-2 space-y-1">
                    {bulkResults.map((r) => (
                      <p key={r.product_id} className="flex items-center gap-2 text-sm">
                        {r.ok ? <Check className="h-4 w-4 text-success" /> : <X className="h-4 w-4 text-danger-foreground-deep" />}
                        {r.name ?? r.product_id}{r.ok ? ' 已更新' : `：${r.error}`}
                      </p>
                    ))}
                  </div>
                )}
              </AlertDescription>
            </Alert>
          )}

          <div className="mt-3 rounded-lg border">
            {loading ? (
              <LoadingState label="正在加载在售商品…" variant="table" />
            ) : error ? (
              <ErrorState text={error} onRetry={() => void load()} />
            ) : items.length === 0 ? (
              <ListEmptyState
                kind={emptyKind}
                noun="商品"
                onImport={() => setPanel('import')}
                onCreate={() => setPanel('manual')}
                onClearFilters={() => { clearFilters(); setSearchText(''); }}
              />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-10">
                      <Checkbox
                        checked={items.length > 0 && selected.size === items.length}
                        onCheckedChange={(c) => setSelected(c ? new Set(items.map((p) => p.id)) : new Set())}
                        aria-label="全选本页"
                      />
                    </TableHead>
                    <TableHead>商品</TableHead>
                    {visible('channel') && <TableHead>渠道</TableHead>}
                    <TableHead className="text-right">售价</TableHead>
                    {visible('cost') && <TableHead className="text-right">成本价</TableHead>}
                    {visible('margin') && <TableHead className="text-right">售价毛利率（未扣费）</TableHead>}
                    {visible('stock') && <TableHead className="text-right">库存</TableHead>}
                    {visible('sellable') && <TableHead className="text-right">可售天数</TableHead>}
                    <TableHead>状态</TableHead>
                    {visible('lifecycle') && <TableHead>生命周期</TableHead>}
                    {visible('source') && <TableHead>来源</TableHead>}
                    {visible('updated') && <TableHead>更新</TableHead>}
                    <TableHead className="text-right">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((p) => {
                    const editing = bulkPriceMode && selected.has(p.id);
                    return (
                      <TableRow key={p.id} className="cursor-pointer" onClick={() => void openDetail(p.id)}>
                        <TableCell onClick={(e) => e.stopPropagation()}>
                          <Checkbox checked={selected.has(p.id)}
                            onCheckedChange={(c) => toggleSelect(p.id, Boolean(c))}
                            aria-label={`选择商品 ${p.name}`} />
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-2">
                            <ProductThumb p={p} />
                            <div className="min-w-0">
                              <p className="max-w-52 truncate font-medium">{p.name}</p>
                              <p className="text-xs text-muted-foreground">{p.category || '未分类'}</p>
                            </div>
                          </div>
                        </TableCell>
                        {visible('channel') && <TableCell><Badge variant="secondary">{p.platform_label}</Badge></TableCell>}
                        <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                          {editing ? (
                            <Input className="ml-auto w-24 text-right" type="number" min="0" step="0.01"
                              value={priceEdits[p.id]?.price ?? ''}
                              onChange={(e) => setPriceEdits({ ...priceEdits, [p.id]: { price: e.target.value, cost: priceEdits[p.id]?.cost ?? '' } })} />
                          ) : (p.price_cny != null ? money(p.price_cny) : '-')}
                        </TableCell>
                        {visible('cost') && (
                          <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                            {editing ? (
                              <Input className="ml-auto w-24 text-right" type="number" min="0" step="0.01"
                                value={priceEdits[p.id]?.cost ?? ''}
                                onChange={(e) => setPriceEdits({ ...priceEdits, [p.id]: { price: priceEdits[p.id]?.price ?? '', cost: e.target.value } })} />
                            ) : (p.cost_cny != null ? money(p.cost_cny) : '-')}
                          </TableCell>
                        )}
                        {visible('margin') && <TableCell className="text-right">{percent(marginRate(p))}</TableCell>}
                        {visible('stock') && (
                          <TableCell className="text-right">
                            {p.stock == null ? <span className="text-muted-foreground">未维护</span> : p.stock}
                          </TableCell>
                        )}
                        {visible('sellable') && (
                          <TableCell className="text-right" title={p.sellable_basis}>
                            {p.sellable_days == null ? '-' : `${p.sellable_days} 天`}
                          </TableCell>
                        )}
                        <TableCell><Badge variant={STATUS_VARIANT[p.status] ?? 'muted'}>{p.status_label}</Badge></TableCell>
                        {visible('lifecycle') && <TableCell>{p.lifecycle_label}</TableCell>}
                        {visible('source') && <TableCell className="text-sm text-muted-foreground">{p.source_label}</TableCell>}
                        {visible('updated') && <TableCell className="whitespace-nowrap">{fmtTime(p.updated_at)}</TableCell>}
                        <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                          <Button size="sm" variant="ghost" onClick={() => void openDetail(p.id)}>详情</Button>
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
              <span className="text-muted-foreground">共 {data.total} 件 · 第 {data.page} / {data.total_pages} 页</span>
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

          <BatchBar count={selected.size} onClear={() => { setSelected(new Set()); setBulkPriceMode(false); }}>
            <Button size="sm" disabled={busy} onClick={() => void doBatchStatus('on_sale')}>批量上架</Button>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => void doBatchStatus('off_sale')}>批量下架</Button>
            <Button size="sm" variant="outline" onClick={startBulkPrice}>批量改价</Button>
          </BatchBar>

          <SectionCard title="平台 API 直连适配器" description={adaptersNote || '直连需商家本人授权，未配置前以 CSV 导入同步。'} className="mt-4">
            <div className="grid gap-3 md:grid-cols-2">
              {adapters.map((a) => (
                <div key={a.platform} className="rounded-md border p-3">
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{a.platform_label}</span>
                    <Badge variant="warning">待商家授权配置</Badge>
                  </div>
                  <p className="mt-2 text-sm leading-6">{a.access_path}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{a.sync_note}</p>
                </div>
              ))}
            </div>
          </SectionCard>
        </>
      )}

      {tab === 'pricing' && (
        <div className="mt-4 space-y-4">
          {proposals.length > 0 && (
            <SectionCard
              title={`调价待审集合（${proposals.length} 条）`}
              description="PriceWatch 按竞品价格带产出的调价提议，逐条审或批量发布后才改价并写价格历史。"
              extra={(
                <Button size="sm" disabled={busy} onClick={() => void publishAllProposals()}>
                  批量发布全部
                </Button>
              )}
            >
              <div className="space-y-3">
                {proposals.map((p) => (
                  <div key={p.id} className="rounded-md border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{p.product_name}</span>
                      <Badge variant="secondary">{p.channel_label}</Badge>
                      <span className="text-sm">{money(p.current_price)} → <span className="font-semibold">{money(p.suggested_price)}</span></span>
                      <span className="text-xs text-muted-foreground">{fmtTime(p.created_at)}</span>
                      <div className="ml-auto flex gap-2">
                        <Button size="sm" disabled={decidingId === p.id} onClick={() => void decide(p, true)}>
                          <Check /> 批准
                        </Button>
                        <Button size="sm" variant="outline" disabled={decidingId === p.id} onClick={() => void decide(p, false)}>
                          <X /> 驳回
                        </Button>
                      </div>
                    </div>
                    <p className="mt-2 text-sm leading-6">{p.basis}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {p.margin_impact.status === 'ok'
                        ? `毛利率 ${percent(p.margin_impact.margin_rate_now)} → ${percent(p.margin_impact.margin_rate_suggested)}（按成本价估算，未含平台费/运费）`
                        : '毛利影响不可算：缺成本价，补齐后可评估。'}
                      {p.evidence.price_band
                        ? ` · 竞品带 ¥${p.evidence.price_band.min}–¥${p.evidence.price_band.max}（中位 ¥${p.evidence.price_band.median}，带价样本 ${p.evidence.priced_count ?? '-'} 个）`
                        : ''}
                    </p>
                  </div>
                ))}
              </div>
            </SectionCard>
          )}

          <SectionCard
            title="渠道价表"
            description="当前筛选口径下的渠道售价与成本价，可直接改价（写价格历史）。口径：售价为档案价，售价毛利率按（售价-成本价）/售价，未扣平台费/运费/广告/退货损失；选品页为扣费后净毛利口径。"
            extra={(
              <Button size="sm" variant="outline" disabled={busy} onClick={() => void runScan()}>
                <RefreshCw className={busy ? 'animate-spin' : ''} /> 价格巡检
              </Button>
            )}
          >
            {scanInfo && (
              <Alert className="mb-3">
                <AlertTitle>最近巡检：扫描 {scanInfo.scanned} 个在售商品，提议 {scanInfo.proposal_count} 条</AlertTitle>
                <AlertDescription>
                  {(scanInfo.skipped as any[] ?? []).map((s) => (
                    <p key={s.product_id}>{s.name}：{s.reason}</p>
                  ))}
                  <p className="mt-1 text-xs">{scanInfo.basis_note}</p>
                </AlertDescription>
              </Alert>
            )}
            {proposals.length === 0 && (
              <p className="mb-3 text-sm text-muted-foreground">暂无待审调价提议。点「价格巡检」比对在售售价与竞品价格带，样本不足时明示证据不足、不提议。</p>
            )}
            {loading ? (
              <LoadingState label="正在加载渠道价…" variant="table" />
            ) : items.length === 0 ? (
              <p className="text-sm text-muted-foreground">当前筛选下无商品。先在商品列表建档或导入。</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>商品</TableHead><TableHead>渠道</TableHead>
                    <TableHead className="text-right">售价</TableHead>
                    <TableHead className="text-right">成本价</TableHead>
                    <TableHead className="text-right">售价毛利率（未扣费）</TableHead>
                    <TableHead className="text-right">改价</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((p) => (
                    <TableRow key={p.id}>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <ProductThumb p={p} />
                          <span className="max-w-52 truncate font-medium">{p.name}</span>
                        </div>
                      </TableCell>
                      <TableCell><Badge variant="secondary">{p.platform_label}</Badge></TableCell>
                      <TableCell className="text-right">{p.price_cny != null ? money(p.price_cny) : '-'}</TableCell>
                      <TableCell className="text-right">{p.cost_cny != null ? money(p.cost_cny) : '-'}</TableCell>
                      <TableCell className="text-right">{percent(marginRate(p))}</TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1">
                          <Input className="w-24 text-right" type="number" min="0" step="0.01" placeholder="新售价"
                            value={channelPriceEdits[p.id] ?? ''}
                            onChange={(e) => setChannelPriceEdits({ ...channelPriceEdits, [p.id]: e.target.value })} />
                          <Button size="sm" variant="outline" disabled={busy || !channelPriceEdits[p.id]}
                            onClick={() => void saveChannelPrice(p)}>保存</Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </SectionCard>

          <SectionCard title="定价建议" description="按成本价与目标毛利率测算建议售价，并定位竞品价格带；缺成本价时明示不可算，不编造。">
            <div className="flex flex-wrap items-end gap-3">
              <FormField label="商品">
                <Select value={pricingProductId || items[0]?.id || ''} onValueChange={setPricingProductId}>
                  <SelectTrigger className="w-64"><SelectValue placeholder="选择商品" /></SelectTrigger>
                  <SelectContent>
                    {items.map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField label="目标毛利率（%）">
                <Input className="w-28" type="number" min="1" max="90" value={targetMargin}
                  onChange={(e) => setTargetMargin(e.target.value)} />
              </FormField>
              <Button size="sm" disabled={busy || !items.length} onClick={() => void runPricingSuggest()}>
                生成建议
              </Button>
            </div>
            {pricingProduct && pricingProduct.cost_cny == null && (
              <p className="mt-2 text-sm text-warning">该商品未填成本价，定价建议将明示缺项；先在商品详情补成本价。</p>
            )}
            {pricingResult && (
              <Alert className="mt-3">
                <AlertTitle>定价建议 · {pricingResult.product_name}</AlertTitle>
                <AlertDescription>
                  {pricingResult.status === 'ok' || pricingResult.suggested_price_cny != null ? (
                    <p>
                      建议售价 <span className="font-semibold">{money(pricingResult.suggested_price_cny)}</span>
                      {pricingResult.price_band_position
                        ? ` · 价格带定位：${pricingResult.price_band_position.label ?? ''}`
                        : ' · 无价格带定位（带价样本不足，仅按成本与目标毛利率计算）'}
                    </p>
                  ) : (
                    <p>当前不可算：{pricingResult.status === 'insufficient_data'
                      ? `缺项 ${(pricingResult.missing_items ?? []).join('、') || '关键成本项'}`
                      : '目标毛利率在当前成本结构下不可行，请下调目标或补齐成本项'}。</p>
                  )}
                </AlertDescription>
              </Alert>
            )}
          </SectionCard>

          <SectionCard title="价格历史" description="全部商品价格变更记录（建档/手工/导入/巡检批准），最新在前。">
            {priceHistory.length === 0 ? (
              <p className="text-sm text-muted-foreground">暂无价格记录。建档或改价后这里会出现真实历史。</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>商品</TableHead><TableHead>渠道</TableHead>
                    <TableHead className="text-right">旧价</TableHead>
                    <TableHead className="text-right">新价</TableHead>
                    <TableHead>来源</TableHead><TableHead>时间</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {priceHistory.map((h, i) => (
                    <TableRow key={i}>
                      <TableCell>{h.product_name}</TableCell>
                      <TableCell>{h.platform_label}</TableCell>
                      <TableCell className="text-right">{h.old_price == null ? '-' : money(h.old_price)}</TableCell>
                      <TableCell className="text-right font-medium">{money(h.new_price)}</TableCell>
                      <TableCell><Badge variant="secondary">{h.source_label}</Badge></TableCell>
                      <TableCell>{fmtTime(h.created_at)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </SectionCard>
        </div>
      )}

      {/* 商品详情抽屉 */}
      <Sheet open={detailLoading || Boolean(detail)}
        onOpenChange={(open) => { if (!open) setDetailId(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle>{detail?.name ?? '商品详情'}</SheetTitle>
            <SheetDescription>基本信息、就绪诊断、SKU 矩阵、价格历史与操作日志</SheetDescription>
          </SheetHeader>
          {detailLoading || !detail ? (
            <LoadingState label="正在加载详情…" variant="list" />
          ) : (
            <div className="space-y-5 px-4 pb-6">
              {!detail.readiness.ready && (
                <Alert variant="warning">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>上架就绪诊断：{detail.readiness.passed}/{detail.readiness.total} 通过</AlertTitle>
                  <AlertDescription>
                    {detail.readiness.checks.map((c) => (
                      <p key={c.key} className="flex items-center gap-2">
                        {c.passed
                          ? <Check className="h-4 w-4 text-success" />
                          : <X className="h-4 w-4 text-danger-foreground-deep" />}
                        <span>{c.label}：{c.detail}</span>
                      </p>
                    ))}
                  </AlertDescription>
                </Alert>
              )}
              {detail.readiness.ready && (
                <p className="flex items-center gap-2 text-sm text-success">
                  <Check className="h-4 w-4" /> 上架就绪诊断全部通过（标题/图片/类目/价格/库存）
                </p>
              )}

              <div className="flex items-start gap-3">
                <ProductThumb p={detail} />
                <DescriptionList items={[
                  { label: '渠道', value: detail.platform_label },
                  { label: '状态', value: detail.status_label },
                  { label: '生命周期', value: detail.lifecycle_label },
                  { label: '来源', value: detail.source_label },
                  { label: '类目', value: detail.category || '-' },
                  { label: '售价毛利率（未扣费）', value: percent(marginRate(detail)) },
                  { label: '库存', value: detail.stock == null ? '未维护' : detail.stock },
                  { label: '可售天数', value: detail.sellable_days == null ? `-（${detail.sellable_basis}）` : `${detail.sellable_days} 天（近30日销量 ${detail.sales_30d}）` },
                  { label: '更新时间', value: fmtTime(detail.updated_at) },
                ]} />
              </div>
              {detail.missing_fields.length > 0 && (
                <p className="text-xs text-muted-foreground">缺项：{detail.missing_fields.join('、')}（补齐后诊断与毛利测算更完整）</p>
              )}

              <div>
                <h3 className="mb-2 text-sm font-semibold">编辑档案</h3>
                <div className="grid grid-cols-2 gap-3">
                  <FormField label="标题"><Input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></FormField>
                  <FormField label="类目"><Input value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })} /></FormField>
                  <FormField label="渠道">
                    <Select value={edit.platform} onValueChange={(v) => setEdit({ ...edit, platform: v })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>{PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}</SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="上下架状态">
                    <Select value={edit.status} onValueChange={(v) => setEdit({ ...edit, status: v })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>{STATUSES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="售价（元）"><Input type="number" min="0" step="0.01" value={edit.price} onChange={(e) => setEdit({ ...edit, price: e.target.value })} /></FormField>
                  <FormField label="成本价（元，空=未填）"><Input type="number" min="0" step="0.01" value={edit.cost} onChange={(e) => setEdit({ ...edit, cost: e.target.value })} /></FormField>
                  <FormField label="库存（空=未维护）"><Input type="number" min="0" step="1" value={edit.stock} onChange={(e) => setEdit({ ...edit, stock: e.target.value })} /></FormField>
                  <FormField label="生命周期">
                    <Select value={edit.lifecycle} onValueChange={(v) => setEdit({ ...edit, lifecycle: v })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>{LIFECYCLES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
                    </Select>
                  </FormField>
                  <FormField label="图片链接"><Input value={edit.image_url} onChange={(e) => setEdit({ ...edit, image_url: e.target.value })} /></FormField>
                  <FormField label="商品链接"><Input value={edit.url} onChange={(e) => setEdit({ ...edit, url: e.target.value })} /></FormField>
                </div>
                <Button className="mt-3" size="sm" onClick={() => void saveEdit()} disabled={busy}>
                  {busy ? '保存中…' : '保存档案'}
                </Button>
              </div>

              <div>
                <h3 className="mb-2 text-sm font-semibold">SKU 矩阵（{detail.skus.length}）</h3>
                {detail.skus.length === 0 ? (
                  <p className="text-sm text-muted-foreground">暂无 SKU。单规格商品可不加；多规格时按 SKU 维护编码/规格/售价/成本价/库存。</p>
                ) : (
                  <>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>编码</TableHead><TableHead>规格</TableHead>
                          <TableHead className="text-right">售价</TableHead>
                          <TableHead className="text-right">成本价</TableHead>
                          <TableHead className="text-right">库存</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {detail.skus.map((sku) => {
                          const e = skuEdits[sku.id] ?? { sku_code: '', spec: '', price: '', cost: '', stock: '' };
                          return (
                            <TableRow key={sku.id}>
                              <TableCell><Input value={e.sku_code} onChange={(ev) => setSkuEdits({ ...skuEdits, [sku.id]: { ...e, sku_code: ev.target.value } })} /></TableCell>
                              <TableCell><Input value={e.spec} onChange={(ev) => setSkuEdits({ ...skuEdits, [sku.id]: { ...e, spec: ev.target.value } })} /></TableCell>
                              <TableCell><Input className="text-right" type="number" min="0" step="0.01" value={e.price} onChange={(ev) => setSkuEdits({ ...skuEdits, [sku.id]: { ...e, price: ev.target.value } })} /></TableCell>
                              <TableCell><Input className="text-right" type="number" min="0" step="0.01" value={e.cost} onChange={(ev) => setSkuEdits({ ...skuEdits, [sku.id]: { ...e, cost: ev.target.value } })} /></TableCell>
                              <TableCell><Input className="text-right" type="number" min="0" step="1" value={e.stock} onChange={(ev) => setSkuEdits({ ...skuEdits, [sku.id]: { ...e, stock: ev.target.value } })} /></TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                    <Button className="mt-2" size="sm" onClick={() => void saveSkuMatrix()} disabled={busy}>
                      保存 SKU 矩阵
                    </Button>
                  </>
                )}
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
                  <Input placeholder="SKU 编码" value={skuForm.sku_code} onChange={(e) => setSkuForm({ ...skuForm, sku_code: e.target.value })} />
                  <Input placeholder="规格" value={skuForm.spec} onChange={(e) => setSkuForm({ ...skuForm, spec: e.target.value })} />
                  <Input type="number" min="0" step="0.01" placeholder="售价" value={skuForm.price} onChange={(e) => setSkuForm({ ...skuForm, price: e.target.value })} />
                  <Input type="number" min="0" step="0.01" placeholder="成本价" value={skuForm.cost} onChange={(e) => setSkuForm({ ...skuForm, cost: e.target.value })} />
                  <Input type="number" min="0" step="1" placeholder="库存" value={skuForm.stock} onChange={(e) => setSkuForm({ ...skuForm, stock: e.target.value })} />
                </div>
                <Button className="mt-2" size="sm" variant="outline" onClick={() => void addSku()} disabled={busy}>添加 SKU</Button>
              </div>

              <div>
                <h3 className="mb-2 flex items-center gap-1 text-sm font-semibold">
                  <History className="h-4 w-4" /> 价格历史（{detail.price_history.length}）
                </h3>
                {detail.price_history.length === 0 ? (
                  <p className="text-sm text-muted-foreground">暂无价格记录（草稿补价后开始留痕）。</p>
                ) : (
                  <div className="space-y-1">
                    {[...detail.price_history].reverse().map((h, i) => (
                      <div key={`${h.created_at}-${i}`} className="flex flex-wrap items-center gap-2 rounded-md border px-2 py-1.5 text-sm">
                        <span>{h.old_price != null ? `${money(h.old_price)} → ` : ''}<span className="font-medium">{money(h.new_price)}</span></span>
                        <Badge variant="secondary">{h.source_label}</Badge>
                        {h.sku_id && <Badge variant="outline">SKU {detail.skus.find((s) => s.id === h.sku_id)?.sku_code || h.sku_id}</Badge>}
                        <span className="ml-auto text-xs text-muted-foreground">{fmtTime(h.created_at)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <h3 className="mb-2 text-sm font-semibold">操作日志</h3>
                <div>
                  {detail.operation_log.map((e, i) => (
                    <div key={`${e.type}-${i}`} className="relative flex gap-3 pb-3">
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
                        {e.detail && <p className="mt-0.5 wrap-break-word text-sm text-muted-foreground">{e.detail}</p>}
                      </div>
                    </div>
                  ))}
                </div>
                <div className="mt-2 flex gap-2">
                  <Input placeholder="添加内部备注（仅商家可见）" value={noteText}
                    onChange={(e) => setNoteText(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') void addNote(); }} />
                  <Button size="sm" disabled={busy || !noteText.trim()} onClick={() => void addNote()}>添加备注</Button>
                </div>
              </div>
            </div>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}
