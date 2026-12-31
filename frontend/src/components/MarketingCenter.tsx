import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Calculator, CalendarDays, Gift, Megaphone, Percent, Plus, RefreshCw,
  Save, Search, ShoppingBag, Trash2, Truck, X,
} from 'lucide-react';
import { friendlyError } from '../api';
import AgentHandoffBar from './AgentHandoffBar';
import {
  marketingApi, type AdsDiagnosis, type CalcResult, type Campaign,
  type CampaignsList, type EffectReview, type PlanSummary, type RefNode,
} from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import {
  BatchBar, ColumnPicker, ListEmptyState, PageHeader, SavedViewTabs,
  useColumnVisibility, useUrlFilters, type SavedView,
} from '@/components/ui/list-kit';
import {
  DescriptionList, EmptyState, ErrorState, FormField, LoadingState, SectionCard,
  fmtDate, fmtTime, money, percent, toast,
} from './shared';

const PLATFORMS = [
  { value: 'taobao', label: '淘宝' }, { value: 'jd', label: '京东' },
  { value: 'pinduoduo', label: '拼多多' }, { value: 'douyin', label: '抖音' },
];
const CAMPAIGN_TYPES = [
  { value: 'major_sale', label: '大促' }, { value: 'regular', label: '日常促销' },
  { value: 'clearance', label: '清仓' }, { value: 'new_launch', label: '新品首发' },
];
const CAMPAIGN_STATUSES = [
  { value: 'preparing', label: '待开始' }, { value: 'ongoing', label: '进行中' },
  { value: 'ended', label: '已结束' }, { value: 'cancelled', label: '已取消' },
];
const platformLabel = (p: string) => PLATFORMS.find((x) => x.value === p)?.label ?? p;
const PAGE_SIZE = 20;
const EMPTY_PLANS: PlanSummary[] = [];

const COLUMNS = [
  { key: 'name', label: '活动', locked: true },
  { key: 'platform', label: '平台' },
  { key: 'window', label: '活动期' },
  { key: 'status', label: '状态' },
  { key: 'target', label: '目标' },
  { key: 'orders', label: '活动期订单' },
  { key: 'sales', label: '销售额' },
  { key: 'discount', label: '让利成本' },
  { key: 'gross', label: '毛利影响' },
];

const num = (v: string): number | undefined => {
  const n = Number(v);
  return v.trim() === '' || !Number.isFinite(n) ? undefined : n;
};

function StatusPill({ status, label }: { status: string; label: string }) {
  const variant = status === 'ongoing' ? 'success' : status === 'preparing' ? 'info' : status === 'ended' ? 'muted' : 'warning';
  return <Badge variant={variant}>{label}</Badge>;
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

function EffectReviewView({ eff }: { eff: EffectReview }) {
  if (!eff.has_order_data || !eff.aggregates) {
    return (
      <Alert>
        <AlertTitle>暂无活动效果数据</AlertTitle>
        <AlertDescription>
          {eff.note}
          {eff.next_action ? ` 下一步：${eff.next_action}` : ''}
        </AlertDescription>
      </Alert>
    );
  }
  const agg = eff.aggregates;
  return (
    <div className="space-y-3">
      <DescriptionList columns={3} items={[
        { label: '活动期订单', value: `${agg.order_count} 单` },
        { label: '销售额（实收）', value: money(agg.sales_cny) },
        { label: '销售件数', value: agg.units },
        { label: '客单价', value: money(agg.avg_order_value_cny) },
        { label: '目标 GMV 达成', value: eff.attainment?.gmv_rate != null ? percent(eff.attainment.gmv_rate) : '未设目标' },
        { label: '目标订单达成', value: eff.attainment?.orders_rate != null ? percent(eff.attainment.orders_rate) : '未设目标' },
      ]} />
      <p className="text-xs text-muted-foreground">{agg.basis} 统计窗口 {eff.window}，数据截至 {fmtTime(eff.data_as_of)}。</p>
      <div className="rounded-xl border p-4 text-sm leading-6">
        <p className="font-semibold">让利成本</p>
        {eff.discount?.estimable ? (
          <p>
            估算让利 {money(eff.discount.discount_cost_cny)}（触发 {eff.discount.triggered_orders} 单；
            方案：{(eff.discount.scheme_labels ?? []).join('、')}）。
          </p>
        ) : (
          <p className="text-muted-foreground">不可估算：{eff.discount?.basis}</p>
        )}
        {eff.discount?.estimable && <p className="text-xs text-muted-foreground">{eff.discount.basis}</p>}
      </div>
      <div className="rounded-xl border p-4 text-sm leading-6">
        <p className="font-semibold">毛利影响</p>
        {eff.gross && eff.gross.gross_profit_cny != null ? (
          <>
            <p>
              毛利额 {money(eff.gross.gross_profit_cny)} · 毛利率 {percent(eff.gross.gross_margin_rate)}
              {eff.gross.partial ? `（部分可得，成本覆盖 ${percent(eff.gross.cost_coverage_rate)}）` : ''}
              {eff.gross.margin_impact_cny != null ? ` · 毛利影响 ${money(eff.gross.margin_impact_cny)}` : ''}
            </p>
            <p className="text-xs text-muted-foreground">{eff.gross.basis}</p>
          </>
        ) : (
          <p className="text-muted-foreground">{eff.gross?.basis ?? '毛利不可得。'}</p>
        )}
        {eff.gross && eff.gross.missing_products.length > 0 && (
          <div className="mt-1">
            <p className="text-warning-foreground-deep">缺成本配置的商品：</p>
            <ul className="list-inside list-disc text-muted-foreground">
              {eff.gross.missing_products.map((m) => <li key={m.product}>{m.product}（{m.orders} 单）</li>)}
            </ul>
            {eff.gross.next_action && <p className="text-xs text-muted-foreground">下一步：{eff.gross.next_action}</p>}
          </div>
        )}
      </div>
    </div>
  );
}

type PromoKind = 'product_discount' | 'order_reduction' | 'buy_gift' | 'free_shipping';

const PROMO_KINDS: { key: PromoKind; label: string; desc: string; icon: typeof Percent }[] = [
  { key: 'product_discount', label: '商品折扣', desc: '指定商品按折扣率直降', icon: Percent },
  { key: 'order_reduction', label: '订单满减', desc: '订单满门槛减金额，可每满叠加', icon: ShoppingBag },
  { key: 'buy_gift', label: '买赠', desc: '买 X 赠 Y，按等效折扣率测算', icon: Gift },
  { key: 'free_shipping', label: '免邮', desc: '满门槛免邮，按预估运费测算让利', icon: Truck },
];

export default function MarketingCenter({ onNavigate }: { onNavigate?: (target: string) => void }) {
  const defaults = useMemo(() => ({
    tab: 'campaigns', view: 'all', q: '', platform: '', type: '', sort: 'start', page: '1',
  }), []);
  const { filters, setFilters, clearFilters, hasActive } = useUrlFilters(defaults);
  const page = Math.max(1, Number(filters.page) || 1);
  const queryClient = useQueryClient();
  const campaignsQuery = useQuery({
    queryKey: ['marketing', 'campaigns', filters.view, filters.platform, filters.type, filters.q, page, filters.sort],
    queryFn: () => marketingApi.campaigns({
      status: filters.view === 'all' ? '' : filters.view,
      platform: filters.platform, campaign_type: filters.type, q: filters.q,
      page, page_size: PAGE_SIZE, sort: filters.sort,
    }),
  });
  const data: CampaignsList | null = campaignsQuery.data ?? null;
  const loading = campaignsQuery.isPending;
  const error = campaignsQuery.isError ? friendlyError(campaignsQuery.error, '活动列表加载失败，请稍后重试') : '';
  const load = () => queryClient.invalidateQueries({ queryKey: ['marketing', 'campaigns'] });
  const [selected, setSelected] = useState<string[]>([]);
  const [detailId, setDetailId] = useState<string | null>(null);
  const detailQuery = useQuery({
    queryKey: ['marketing', 'campaign', detailId],
    queryFn: () => marketingApi.campaign(detailId as string),
    enabled: detailId != null,
  });
  const detail: Campaign | null = detailQuery.data ?? null;
  const detailLoading = detailId != null && detailQuery.isPending;
  useEffect(() => {
    if (detailQuery.isError) toast.error(friendlyError(detailQuery.error, '活动详情加载失败'));
  }, [detailQuery.isError, detailQuery.error]);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Campaign | null>(null);
  const [form, setForm] = useState({
    name: '', platform: 'taobao', start_date: '', end_date: '',
    campaign_type: 'regular', status: 'preparing', target_gmv_cny: '', target_orders: '', note: '',
  });
  const cols = useColumnVisibility('campaigns', COLUMNS);

  // 优惠向导
  const [promoKind, setPromoKind] = useState<PromoKind>('order_reduction');
  const [promo, setPromo] = useState({
    price_cny: '', quantity: '1', purchase_cost_cny: '', product_name: '',
    discount_rate: '0.8', threshold_cny: '200', amount_cny: '30', repeatable: false,
    buy_x: '2', gift_y: '1', shipping_face: '8', free_threshold: '99',
    plan_name: '', campaign_id: '',
  });
  const [calc, setCalc] = useState<CalcResult | null>(null);
  const [calcBusy, setCalcBusy] = useState(false);

  // 方案/广告/日历按 tab 启用拉取（替代原 tab 切换 effect 命令式拉取）。
  const plansQuery = useQuery({
    queryKey: ['marketing', 'plans'],
    queryFn: async () => (await marketingApi.plans()).items,
    enabled: filters.tab === 'promo',
  });
  const plans: PlanSummary[] = plansQuery.data ?? EMPTY_PLANS;
  const loadPlans = () => queryClient.invalidateQueries({ queryKey: ['marketing', 'plans'] });
  useEffect(() => {
    if (plansQuery.isError) toast.error(friendlyError(plansQuery.error, '方案列表加载失败'));
  }, [plansQuery.isError, plansQuery.error]);

  // 广告诊断 / 日历
  const [adsCsv, setAdsCsv] = useState('');
  const [adsBusy, setAdsBusy] = useState(false);
  const adsQuery = useQuery({
    queryKey: ['marketing', 'ads-diagnosis'],
    queryFn: () => marketingApi.adsDiagnosis(),
    enabled: filters.tab === 'ads',
  });
  const ads: AdsDiagnosis | null = adsQuery.data ?? null;
  const loadAds = () => queryClient.invalidateQueries({ queryKey: ['marketing', 'ads-diagnosis'] });
  useEffect(() => {
    if (adsQuery.isError) toast.error(friendlyError(adsQuery.error, '广告诊断加载失败'));
  }, [adsQuery.isError, adsQuery.error]);

  const calendarQuery = useQuery({
    queryKey: ['marketing', 'reference-calendar'],
    queryFn: () => marketingApi.referenceCalendar(),
    enabled: filters.tab === 'calendar',
  });
  const calendar: { items: RefNode[]; note: string } | null = calendarQuery.data ?? null;
  useEffect(() => {
    if (calendarQuery.isError) toast.error(friendlyError(calendarQuery.error, '参考日历加载失败'));
  }, [calendarQuery.isError, calendarQuery.error]);

  const openDetail = (id: string) => { setDetailId(id); };

  const openCreate = () => {
    setEditing(null);
    setForm({
      name: '', platform: 'taobao', start_date: '', end_date: '',
      campaign_type: 'regular', status: 'preparing', target_gmv_cny: '', target_orders: '', note: '',
    });
    setFormOpen(true);
  };

  const openEdit = (c: Campaign) => {
    setEditing(c);
    setForm({
      name: c.name, platform: c.platform, start_date: c.start_date, end_date: c.end_date,
      campaign_type: c.campaign_type, status: c.status,
      target_gmv_cny: c.target_gmv_cny != null ? String(c.target_gmv_cny) : '',
      target_orders: c.target_orders != null ? String(c.target_orders) : '',
      note: c.note ?? '',
    });
    setFormOpen(true);
  };

  const saveCampaign = async () => {
    const body = {
      name: form.name, platform: form.platform, start_date: form.start_date,
      end_date: form.end_date, campaign_type: form.campaign_type, status: form.status,
      target_gmv_cny: num(form.target_gmv_cny) ?? null,
      target_orders: num(form.target_orders) ?? null, note: form.note || null,
    };
    try {
      if (editing) {
        await marketingApi.updateCampaign(editing.id, body);
        toast.success('活动已更新');
      } else {
        await marketingApi.createCampaign(body);
        toast.success('活动已创建');
      }
      setFormOpen(false);
      void load();
      if (detail && editing && detail.id === editing.id) {
        void queryClient.invalidateQueries({ queryKey: ['marketing', 'campaign', editing.id] });
      }
    } catch (err) {
      toast.error(friendlyError(err, '保存活动失败'));
    }
  };

  const deleteCampaign = async (c: Campaign) => {
    try {
      await marketingApi.deleteCampaign(c.id);
      toast.success('活动已删除，其优惠方案保留但已解除关联');
      setDetailId(null);
      void load();
    } catch (err) {
      toast.error(friendlyError(err, '删除活动失败'));
    }
  };

  const bulkSetStatus = async (status: string, label: string) => {
    try {
      for (const id of selected) await marketingApi.updateCampaign(id, { status });
      toast.success(`已将 ${selected.length} 个活动设为${label}`);
      setSelected([]);
      void load();
    } catch (err) {
      toast.error(friendlyError(err, '批量更新失败'));
    }
  };

  const buildScheme = (): Record<string, unknown> => {
    if (promoKind === 'product_discount') {
      return { type: 'discount', rate: num(promo.discount_rate) ?? 1 };
    }
    if (promoKind === 'order_reduction') {
      return {
        type: 'full_reduction', threshold_cny: num(promo.threshold_cny) ?? 0,
        amount_cny: num(promo.amount_cny) ?? 0, repeatable: promo.repeatable,
      };
    }
    if (promoKind === 'buy_gift') {
      const x = num(promo.buy_x) ?? 1;
      const y = num(promo.gift_y) ?? 0;
      return { type: 'discount', rate: Math.round((x / (x + y)) * 1000) / 1000 };
    }
    return {
      type: 'coupon', threshold_cny: num(promo.free_threshold) ?? 0,
      face_cny: num(promo.shipping_face) ?? 0,
    };
  };

  const calcInput = () => ({
    price_cny: num(promo.price_cny), quantity: num(promo.quantity) ?? 1,
    purchase_cost_cny: num(promo.purchase_cost_cny) ?? null,
    product_name: promo.product_name, schemes: [buildScheme()],
  });

  const runCalc = async () => {
    setCalcBusy(true);
    try {
      setCalc(await marketingApi.calcPromo(calcInput()));
    } catch (err) {
      toast.error(friendlyError(err, '优惠测算失败'));
    } finally {
      setCalcBusy(false);
    }
  };

  const savePlan = async () => {
    try {
      await marketingApi.savePlan(
        promo.plan_name || `${PROMO_KINDS.find((k) => k.key === promoKind)?.label}方案`,
        calcInput(), promo.campaign_id || undefined);
      toast.success('方案已保存，挂活动后效果回看将按此规则估算让利');
      void loadPlans();
    } catch (err) {
      toast.error(friendlyError(err, '保存方案失败'));
    }
  };

  const importAds = async () => {
    setAdsBusy(true);
    try {
      const r = await marketingApi.importAds(adsCsv);
      toast.success(`已导入 ${r.imported} 条投放数据${r.skipped ? `，跳过 ${r.skipped} 条` : ''}`);
      void loadAds();
    } catch (err) {
      toast.error(friendlyError(err, '投放数据导入失败'));
    } finally {
      setAdsBusy(false);
    }
  };

  const views: SavedView[] = [
    { key: 'all', label: '全部活动', count: data?.status_counts.all ?? null },
    { key: 'ongoing', label: '进行中', count: data?.status_counts.ongoing ?? null },
    { key: 'preparing', label: '待开始', count: data?.status_counts.preparing ?? null },
    { key: 'ended', label: '已结束', count: data?.status_counts.ended ?? null },
    { key: 'cancelled', label: '已取消', count: data?.status_counts.cancelled ?? null },
  ];
  const emptyKind = data && data.status_counts.all === 0 ? 'no-data' : 'no-result';

  return (
    <div className="space-y-6">
      <p className="bx-kicker mb-2">MARKETING</p>
      <PageHeader
        title="活动策划"
        total={data?.status_counts.all ?? null}
        totalLabel="个活动"
        actions={(
          <>
            <Button variant="outline" onClick={() => setFilters({ tab: 'promo' })}><Calculator /> 新建优惠</Button>
            <Button onClick={openCreate}><Plus /> 新建活动</Button>
          </>
        )}
        overflow={(
          <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}><RefreshCw /> 刷新</Button>
        )}
      />
      <p className="text-xs text-muted-foreground">
        效果回收列口径：活动日期窗口内真实订单聚合，销售额为实收合计；让利为关联方案规则估算，毛利为商家成本配置口径（销售≠利润，未计佣金/广告/退货损耗）。无订单显示无数据。
      </p>
      {error && <ErrorState text={error} onRetry={() => void load()} />}

      <AgentHandoffBar
        domain="marketing"
        domainLabel="营销中心"
        route="marketing"
        resourceIds={selected}
        selection={{
          filters: { tab: filters.tab, view: filters.view, platform: filters.platform, type: filters.type, q: filters.q, sort: filters.sort },
          total_campaigns: data?.status_counts.all ?? null,
          selected_count: selected.length,
        }}
        contextSummary={`活动 ${data?.status_counts.all ?? '—'} 个 · 已选 ${selected.length} 个`}
        presets={[
          { label: '活动复盘与优化', instruction: '复盘当前活动效果（曝光、转化、毛利影响），给出优化方案与预算建议；先不要发布或改价。', artifacts: ['disposition_plan', 'review_report'], title: '活动复盘' },
          { label: '为已选活动拟方案', instruction: '为当前已选活动生成优化方案草稿（人群、让利、节奏），标注预期毛利影响；先不要发布。', artifacts: ['disposition_plan'], title: '活动优化方案' },
        ]}
      />

      <Tabs value={filters.tab} onValueChange={(tab) => setFilters({ tab })}>
        <TabsList>
          <TabsTrigger value="campaigns">我的活动</TabsTrigger>
          <TabsTrigger value="promo">优惠向导</TabsTrigger>
          <TabsTrigger value="ads"><Megaphone className="mr-1 h-4 w-4" />广告诊断</TabsTrigger>
          <TabsTrigger value="pricing">价格管理</TabsTrigger>
          <TabsTrigger value="calendar"><CalendarDays className="mr-1 h-4 w-4" />行业日历参考</TabsTrigger>
        </TabsList>

        <TabsContent value="campaigns" className="space-y-6">
          <SavedViewTabs views={views} active={filters.view}
            onChange={(view) => { setSelected([]); setFilters({ view, page: '1' }); }} />
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input value={filters.q} onChange={(e) => setFilters({ q: e.target.value, page: '1' })}
                placeholder="搜索活动名称" className="w-48 pl-8" />
            </div>
            <Select value={filters.platform || 'all'} onValueChange={(v) => setFilters({ platform: v === 'all' ? '' : v, page: '1' })}>
              <SelectTrigger className="w-32"><SelectValue placeholder="平台" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部平台</SelectItem>
                {PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={filters.type || 'all'} onValueChange={(v) => setFilters({ type: v === 'all' ? '' : v, page: '1' })}>
              <SelectTrigger className="w-32"><SelectValue placeholder="活动类型" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部类型</SelectItem>
                {CAMPAIGN_TYPES.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={filters.sort} onValueChange={(sort) => setFilters({ sort, page: '1' })}>
              <SelectTrigger className="w-32"><SelectValue placeholder="排序" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="start">开始日期</SelectItem>
                <SelectItem value="end">结束日期</SelectItem>
                <SelectItem value="created">创建时间</SelectItem>
              </SelectContent>
            </Select>
            <ColumnPicker columns={cols.columns} hidden={cols.hidden} onToggle={cols.toggle} />
            {hasActive && <Button variant="ghost" size="sm" onClick={clearFilters}><X /> 清除筛选</Button>}
          </div>

          {loading && !data ? <LoadingState variant="table" label="正在加载活动队列…" /> : data && data.total === 0 ? (
            <ListEmptyState kind={emptyKind} noun="活动"
              onClearFilters={emptyKind === 'no-result' ? clearFilters : undefined}
              onCreate={emptyKind === 'no-data' ? openCreate : undefined} />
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
                      {cols.visible('name') && <TableHead>活动</TableHead>}
                      {cols.visible('platform') && <TableHead>平台</TableHead>}
                      {cols.visible('window') && <TableHead>活动期</TableHead>}
                      {cols.visible('status') && <TableHead>状态</TableHead>}
                      {cols.visible('target') && <TableHead>目标</TableHead>}
                      {cols.visible('orders') && <TableHead className="text-right">活动期订单</TableHead>}
                      {cols.visible('sales') && <TableHead className="text-right">销售额</TableHead>}
                      {cols.visible('discount') && <TableHead className="text-right">让利成本</TableHead>}
                      {cols.visible('gross') && <TableHead className="text-right">毛利影响</TableHead>}
                      <TableHead className="text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(data?.items ?? []).map((c) => (
                      <TableRow key={c.id} className="cursor-pointer" onClick={() => void openDetail(c.id)}>
                        <TableCell onClick={(e) => e.stopPropagation()}>
                          <Checkbox aria-label={`选择 ${c.name}`} checked={selected.includes(c.id)}
                            onCheckedChange={(v) => setSelected((p) => (v ? [...p, c.id] : p.filter((x) => x !== c.id)))} />
                        </TableCell>
                        {cols.visible('name') && (
                          <TableCell>
                            <p className="font-medium">{c.name}</p>
                            <p className="text-xs text-muted-foreground">{c.campaign_type_label}</p>
                          </TableCell>
                        )}
                        {cols.visible('platform') && <TableCell>{platformLabel(c.platform)}</TableCell>}
                        {cols.visible('window') && <TableCell>{fmtDate(c.start_date)} 至 {fmtDate(c.end_date)}</TableCell>}
                        {cols.visible('status') && <TableCell><StatusPill status={c.status} label={c.status_label} /></TableCell>}
                        {cols.visible('target') && (
                          <TableCell className="text-sm">
                            {c.target_gmv_cny != null ? money(c.target_gmv_cny) : '—'}
                            {c.target_orders != null ? ` / ${c.target_orders} 单` : ''}
                          </TableCell>
                        )}
                        {cols.visible('orders') && (
                          <TableCell className="text-right tabular-nums">
                            {c.effect?.has_order_data ? c.effect.order_count : <span className="text-muted-foreground">无订单数据</span>}
                          </TableCell>
                        )}
                        {cols.visible('sales') && <TableCell className="text-right tabular-nums">{money(c.effect?.sales_cny)}</TableCell>}
                        {cols.visible('discount') && <TableCell className="text-right tabular-nums">{money(c.effect?.discount_cost_cny)}</TableCell>}
                        {cols.visible('gross') && (
                          <TableCell className="text-right tabular-nums">
                            {money(c.effect?.gross_profit_cny)}
                            {c.effect?.gross_partial ? <span className="text-xs text-warning-foreground-deep">（部分）</span> : ''}
                          </TableCell>
                        )}
                        <TableCell className="text-right">
                          <Button size="sm" variant="outline" onClick={(e) => { e.stopPropagation(); void openDetail(c.id); }}>详情与回看</Button>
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

        <TabsContent value="promo" className="space-y-6">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {PROMO_KINDS.map((k) => (
              <button key={k.key} onClick={() => { setPromoKind(k.key); setCalc(null); }}
                className={`rounded-xl border p-4 text-left transition-colors ${promoKind === k.key ? 'border-primary bg-primary/5' : 'hover:bg-accent'}`}>
                <k.icon className="mb-2 h-5 w-5" />
                <p className="font-medium">{k.label}</p>
                <p className="text-sm text-muted-foreground">{k.desc}</p>
              </button>
            ))}
          </div>

          <SectionCard title={`${PROMO_KINDS.find((k) => k.key === promoKind)?.label} · 资格与测算`}
            description="先填商品与成本，再填优惠资格与上限；测算为确定性计算，拿货价缺失时拒绝毛利结论。">
            <div className="grid gap-3 sm:grid-cols-3">
              <FormField label="商品售价（元）"><Input type="number" value={promo.price_cny} onChange={(e) => setPromo({ ...promo, price_cny: e.target.value })} /></FormField>
              <FormField label="购买件数"><Input type="number" value={promo.quantity} onChange={(e) => setPromo({ ...promo, quantity: e.target.value })} /></FormField>
              <FormField label="拿货价（元，可空按成本配置解析）"><Input type="number" value={promo.purchase_cost_cny} onChange={(e) => setPromo({ ...promo, purchase_cost_cny: e.target.value })} /></FormField>
              <FormField label="商品名（成本匹配）"><Input value={promo.product_name} onChange={(e) => setPromo({ ...promo, product_name: e.target.value })} /></FormField>
              {promoKind === 'product_discount' && (
                <FormField label="折扣率（0.8=8折）"><Input type="number" step="0.01" value={promo.discount_rate} onChange={(e) => setPromo({ ...promo, discount_rate: e.target.value })} /></FormField>
              )}
              {promoKind === 'order_reduction' && (
                <>
                  <FormField label="满减门槛（元）"><Input type="number" value={promo.threshold_cny} onChange={(e) => setPromo({ ...promo, threshold_cny: e.target.value })} /></FormField>
                  <FormField label="减额（元）"><Input type="number" value={promo.amount_cny} onChange={(e) => setPromo({ ...promo, amount_cny: e.target.value })} /></FormField>
                  <FormField label="每满叠加">
                    <label className="flex h-10 items-center gap-2 text-sm">
                      <Checkbox checked={promo.repeatable} onCheckedChange={(v) => setPromo({ ...promo, repeatable: !!v })} />
                      每满门槛叠加一次
                    </label>
                  </FormField>
                </>
              )}
              {promoKind === 'buy_gift' && (
                <>
                  <FormField label="买（件）"><Input type="number" value={promo.buy_x} onChange={(e) => setPromo({ ...promo, buy_x: e.target.value })} /></FormField>
                  <FormField label="赠（件）"><Input type="number" value={promo.gift_y} onChange={(e) => setPromo({ ...promo, gift_y: e.target.value })} /></FormField>
                  <p className="text-xs text-muted-foreground">买赠按等效折扣率测算：折扣率=买件数÷（买+赠），赠品成本按拿货价计入毛利。</p>
                </>
              )}
              {promoKind === 'free_shipping' && (
                <>
                  <FormField label="免邮门槛（元）"><Input type="number" value={promo.free_threshold} onChange={(e) => setPromo({ ...promo, free_threshold: e.target.value })} /></FormField>
                  <FormField label="预估单均运费（元）"><Input type="number" value={promo.shipping_face} onChange={(e) => setPromo({ ...promo, shipping_face: e.target.value })} /></FormField>
                  <p className="text-xs text-muted-foreground">免邮让利按预估单均运费测算，实际以物流结算为准。</p>
                </>
              )}
            </div>
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <Button disabled={calcBusy || !promo.price_cny} onClick={() => void runCalc()}><Calculator /> 测算毛利</Button>
              <FormField label="方案名称"><Input value={promo.plan_name} onChange={(e) => setPromo({ ...promo, plan_name: e.target.value })} placeholder="如：双11满200减30" className="w-48" /></FormField>
              <FormField label="挂到活动（排期）">
                <Select value={promo.campaign_id || 'none'} onValueChange={(v) => setPromo({ ...promo, campaign_id: v === 'none' ? '' : v })}>
                  <SelectTrigger className="w-52"><SelectValue placeholder="不挂活动" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">不挂活动</SelectItem>
                    {(data?.items ?? []).map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
                  </SelectContent>
                </Select>
              </FormField>
              <Button variant="outline" onClick={() => void savePlan()}><Save /> 保存方案</Button>
            </div>

            {calc && (
              <div className="mt-4 space-y-3">
                {calc.cost_note && <p className="text-sm text-warning-foreground-deep">{calc.cost_note}</p>}
                {calc.missing_items.length > 0 && (
                  <Alert><AlertTitle>毛利结论不可得</AlertTitle>
                    <AlertDescription>缺少：{calc.missing_items.join('、')}。补齐拿货价或商家成本配置后重新测算。</AlertDescription></Alert>
                )}
                <div className="overflow-x-auto rounded-lg border">
                  <Table>
                    <TableHeader><TableRow><TableHead>方案</TableHead><TableHead className="text-right">实收</TableHead><TableHead className="text-right">单件毛利</TableHead><TableHead className="text-right">毛利率</TableHead><TableHead>提示</TableHead></TableRow></TableHeader>
                    <TableBody>
                      {[calc.baseline, ...calc.schemes, calc.combined].filter(Boolean).map((s) => (
                        <TableRow key={s!.key}>
                          <TableCell className="font-medium">{s!.label}{!s!.triggered ? '（未触发）' : ''}</TableCell>
                          <TableCell className="text-right tabular-nums">{money(s!.received_cny)}</TableCell>
                          <TableCell className="text-right tabular-nums">{money(s!.unit_profit)}</TableCell>
                          <TableCell className="text-right tabular-nums">{percent(s!.margin_rate)}</TableCell>
                          <TableCell className="text-muted-foreground">{[...(s!.warnings ?? []), ...(s!.notes ?? [])].join('；') || '—'}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
                {calc.agent_advice && (
                  <div className="rounded-xl border p-4 text-sm leading-6">
                    <p className="font-semibold">活动建议（{calc.agent_advice.basis_label}）</p>
                    <p>{calc.agent_advice.summary}</p>
                    {calc.agent_advice.risks.map((r) => <p key={r} className="text-warning-foreground-deep">{r}</p>)}
                    {calc.agent_advice.actions.map((a) => <p key={a} className="text-muted-foreground">{a}</p>)}
                  </div>
                )}
                <p className="text-xs text-muted-foreground">{calc.note}</p>
              </div>
            )}
          </SectionCard>

          <SectionCard title="已保存方案" description="方案挂活动后，效果回看按其规则估算让利成本。">
            <div className="space-y-2">
              {plans.map((p) => (
                <div key={p.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border p-4 text-sm">
                  <div>
                    <p className="font-medium">{p.name}</p>
                    <p className="text-xs text-muted-foreground">
                      {p.campaign_name ? `活动：${p.campaign_name}` : '未挂活动'} · {fmtTime(p.created_at)}
                      {p.summary.schemes.map((s) => ` · ${s.label} 毛利率 ${percent(s.margin_rate)}`).join('')}
                    </p>
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => void marketingApi.deletePlan(p.id).then(() => { toast.success('方案已删除'); void loadPlans(); }).catch((e) => toast.error(friendlyError(e, '删除方案失败')))}>
                    <Trash2 /> 删除
                  </Button>
                </div>
              ))}
              {plans.length === 0 && <EmptyState compact title="暂无活动方案" description="在上方选类型测算后保存，方案会列在这里。" />}
            </div>
          </SectionCard>
        </TabsContent>

        <TabsContent value="ads" className="space-y-6">
          <SectionCard title="投放数据导入" description="粘贴平台投放报表 CSV（计划/曝光/点击/花费/成交等列自动识别），导入后按漏斗与行业参考区间诊断。">
            <Textarea value={adsCsv} onChange={(e) => setAdsCsv(e.target.value)} rows={6}
              placeholder="粘贴投放 CSV 内容" />
            <Button className="mt-3" disabled={adsBusy || !adsCsv.trim()} onClick={() => void importAds()}>
              <Megaphone /> 导入并诊断
            </Button>
          </SectionCard>
          {ads && !ads.has_data && (
            <Alert><AlertTitle>暂无投放数据</AlertTitle><AlertDescription>{ads.note}</AlertDescription></Alert>
          )}
          {ads?.has_data && (
            <div className="space-y-3">
              <p className="text-sm text-muted-foreground">{ads.note} {ads.benchmark.note}</p>
              {ads.plans.map((p) => (
                <SectionCard key={p.plan_name} title={p.plan_name}
                  description={[p.platform ? platformLabel(p.platform) : '', p.category ?? ''].filter(Boolean).join(' · ')}>
                  <DescriptionList columns={4} items={[
                    { label: '曝光', value: p.funnel.impressions ?? '—' },
                    { label: '点击', value: p.funnel.clicks ?? '—' },
                    { label: '花费', value: money(p.funnel.spend_cny ?? p.funnel.spend) },
                    { label: '成交额', value: money(p.funnel.conversion_amount_cny ?? p.funnel.conv_amount) },
                    { label: '点击率', value: percent(p.funnel.ctr) },
                    { label: '转化率', value: percent(p.funnel.cvr) },
                    { label: '投产比', value: p.funnel.roi != null ? Number(p.funnel.roi).toFixed(2) : '—' },
                    { label: '订单数', value: p.funnel.orders ?? '—' },
                  ]} />
                  {p.actions.map((a, i) => (
                    <p key={i} className="mt-2 text-sm leading-6">
                      <Badge variant={a.level === 'high' ? 'danger' : a.level === 'medium' ? 'warning' : 'info'}>{a.issue}</Badge>
                      <span className="ml-2 text-muted-foreground">{a.suggestion}</span>
                    </p>
                  ))}
                </SectionCard>
              ))}
            </div>
          )}
        </TabsContent>

        <TabsContent value="pricing">
          <SectionCard title="价格管理已移至商品中心"
            description="日常售价、渠道价与调价审批统一在商品中心「价格管理」维护；营销中心只负责活动与优惠让利，避免两处改价口径不一致。">
            {onNavigate ? (
              <Button onClick={() => onNavigate('products')}>前往商品中心价格管理</Button>
            ) : (
              <p className="text-sm text-muted-foreground">请从左侧导航进入「商品中心 → 价格管理」调整售价与渠道价。</p>
            )}
          </SectionCard>
        </TabsContent>

        <TabsContent value="calendar" className="space-y-6">
          {calendar ? (
            <p className="text-sm text-muted-foreground">{calendar.note}</p>
          ) : (
            <div className="h-3.5 w-1/3 animate-pulse rounded bg-primary/10" aria-busy="true" aria-label="正在加载活动日历…" />
          )}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {!calendar && Array.from({ length: 3 }).map((_, i) => <div key={i} className="h-24 animate-pulse rounded-lg bg-primary/10" aria-hidden="true" />)}
            {(calendar?.items ?? []).map((n) => (
              <div key={n.key} className="bx-card p-6">
                <p className="font-medium">{n.name} <Badge variant="muted">参考</Badge></p>
                <p className="mt-1 text-sm text-muted-foreground">典型档期：{n.window}</p>
                <p className="text-sm text-muted-foreground">适用平台：{n.platforms.map(platformLabel).join('、')}</p>
                <p className="mt-2 text-sm leading-6">{n.tip}</p>
                <Button size="sm" variant="outline" className="mt-3"
                  onClick={() => { setFilters({ tab: 'campaigns' }); openCreate(); }}>
                  按此节点排期活动
                </Button>
              </div>
            ))}
          </div>
        </TabsContent>
      </Tabs>

      <BatchBar count={selected.length} onClear={() => setSelected([])}>
        <Button size="sm" onClick={() => void bulkSetStatus('ongoing', '进行中')}>设为进行中</Button>
        <Button size="sm" variant="outline" onClick={() => void bulkSetStatus('ended', '已结束')}>设为已结束</Button>
        <Button size="sm" variant="outline" onClick={() => void bulkSetStatus('cancelled', '已取消')}>取消活动</Button>
      </BatchBar>

      <Sheet open={formOpen} onOpenChange={setFormOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle>{editing ? '编辑活动' : '新建活动'}</SheetTitle>
            <SheetDescription>活动期决定效果回看的订单窗口，平台决定订单过滤口径。</SheetDescription>
          </SheetHeader>
          <div className="mt-4 grid gap-3">
            <FormField label="活动名称"><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></FormField>
            <FormField label="平台">
              <Select value={form.platform} onValueChange={(v) => setForm({ ...form, platform: v })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>{PLATFORMS.map((p) => <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>)}</SelectContent>
              </Select>
            </FormField>
            <div className="grid grid-cols-2 gap-3">
              <FormField label="开始日期"><Input type="date" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></FormField>
              <FormField label="结束日期"><Input type="date" value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></FormField>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <FormField label="活动类型">
                <Select value={form.campaign_type} onValueChange={(v) => setForm({ ...form, campaign_type: v })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>{CAMPAIGN_TYPES.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}</SelectContent>
                </Select>
              </FormField>
              <FormField label="状态">
                <Select value={form.status} onValueChange={(v) => setForm({ ...form, status: v })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>{CAMPAIGN_STATUSES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
                </Select>
              </FormField>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <FormField label="目标销售额（元）"><Input type="number" value={form.target_gmv_cny} onChange={(e) => setForm({ ...form, target_gmv_cny: e.target.value })} /></FormField>
              <FormField label="目标订单数"><Input type="number" value={form.target_orders} onChange={(e) => setForm({ ...form, target_orders: e.target.value })} /></FormField>
            </div>
            <FormField label="备注"><Textarea value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} rows={2} /></FormField>
            <Button disabled={!form.name.trim() || !form.start_date || !form.end_date} onClick={() => void saveCampaign()}>
              {editing ? '保存修改' : '创建活动'}
            </Button>
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={detail !== null || detailLoading} onOpenChange={(open) => { if (!open) setDetailId(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>活动详情{detail ? `：${detail.name}` : ''}</SheetTitle>
            <SheetDescription>方案测算与效果回看：活动期真实订单、让利估算与毛利影响。</SheetDescription>
          </SheetHeader>
          <div className="mt-4 space-y-5">
            {detailLoading || !detail ? <LoadingState variant="list" label="正在加载活动详情…" /> : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusPill status={detail.status} label={detail.status_label} />
                  <Badge variant="muted">{platformLabel(detail.platform)}</Badge>
                  <Badge variant="muted">{detail.campaign_type_label}</Badge>
                  <span className="text-sm text-muted-foreground">{fmtDate(detail.start_date)} 至 {fmtDate(detail.end_date)}</span>
                </div>
                <DescriptionList columns={2} items={[
                  { label: '目标销售额', value: money(detail.target_gmv_cny) },
                  { label: '目标订单数', value: detail.target_orders ?? '未设' },
                  { label: '备注', value: detail.note ?? '—' },
                  { label: '最近更新', value: fmtTime(detail.updated_at) },
                ]} />
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => openEdit(detail)}>编辑活动</Button>
                  <Button size="sm" variant="outline" onClick={() => { setPromo({ ...promo, campaign_id: detail.id }); setDetailId(null); setFilters({ tab: 'promo' }); }}>
                    为本活动配优惠
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => void deleteCampaign(detail)}><Trash2 /> 删除</Button>
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">效果回看</h3>
                  {detail.effect_review
                    ? <EffectReviewView eff={detail.effect_review} />
                    : <div className="space-y-2" aria-busy="true" aria-label="正在加载效果回看…">{Array.from({ length: 3 }).map((_, i) => <div key={i} className="h-3.5 animate-pulse rounded bg-primary/10" aria-hidden="true" />)}</div>}
                </div>

                <div>
                  <h3 className="mb-2 text-sm font-semibold">关联优惠方案（{detail.plans?.length ?? 0}）</h3>
                  {(detail.plans ?? []).length === 0 ? (
                    <EmptyState compact title="暂无活动方案" description="点击「为本活动配优惠」在向导中测算并保存，效果回看将按方案规则估算让利。" />
                  ) : (
                    <ul className="space-y-2">
                      {(detail.plans ?? []).map((p) => (
                        <li key={p.id} className="rounded-xl border p-4 text-sm leading-6">
                          <p className="font-medium">{p.name}</p>
                          <p className="text-muted-foreground">
                            {p.summary.schemes.map((s) => `${s.label} 毛利率 ${percent(s.margin_rate)}`).join('；') || '无方案测算摘要'}
                            {p.cost_note ? ` · ${p.cost_note}` : ''}
                          </p>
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
