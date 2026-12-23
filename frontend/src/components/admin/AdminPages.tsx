import { friendlyError } from '../../api';
import { useCallback, useEffect, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { CheckCircle2, DatabaseBackup, RefreshCw, Save, ShieldAlert, TriangleAlert } from 'lucide-react';
import { api, healthInfo } from '../../api';
import { loadSession } from '../../auth';
import type { AuditLogItem, AutomationLog, BackendUser, BackupItem, ConnectorStatus, EvalReport, EvolutionProposal, MerchantCostConfig, MerchantCostImportResult, RunListItem, SourceItem } from '../../types';
import { normalizeSourceHealth } from '../../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, fmtTime, money, percent, toast } from '../shared';

// 客服政策库页（模块 C）：组件在 PolicyAdmin.tsx，此处最小接线导出；
// AdminApp 增加 policies 路由与导航项后即可达（见模块汇报合并指令）。
export { PolicyAdmin } from './PolicyAdmin';
// E4 失败归因视图（AttributionPanel.tsx，白底默认），挂 LLM 配置页观测面板下
import { AttributionPanel } from './AttributionPanel';
import { RealStoreLoopAdmin } from './RealStoreLoopAdmin';

function langfuseConfigured(): boolean | null {
  const value = healthInfo?.langfuse;
  if (value == null) return null;
  if (typeof value === 'boolean') return value;
  return value.configured ?? value.enabled ?? null;
}

function langfuseInfo(): { host?: string; tracesUrl?: string; projectId?: string | null } {
  const value = healthInfo?.langfuse;
  if (value == null || typeof value === 'boolean') return {};
  return { host: value.host, tracesUrl: value.traces_url, projectId: value.project_id };
}

export function AdminOverview({ onNavigate }: { onNavigate: (route: string) => void }) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [sources, setSources] = useState<SourceItem[]>([]);
  const [connectors, setConnectors] = useState<ConnectorStatus | null>(null);
  const [evalReport, setEvalReport] = useState<EvalReport | null>(null);
  const [logs, setLogs] = useState<AutomationLog[]>([]);
  const [proposals, setProposals] = useState<EvolutionProposal[]>([]);
  const [runs, setRuns] = useState<RunListItem[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    const [sourcesR, connectorsR, evalR, logsR, proposalsR, runsR] = await Promise.allSettled([
      api.sources(),
      api.connectorsStatus(),
      api.evalReport(),
      api.automationLogs(),
      api.automationProposals(),
      api.runs(),
    ]);
    if (sourcesR.status === 'fulfilled') setSources(sourcesR.value.items);
    if (connectorsR.status === 'fulfilled') setConnectors(connectorsR.value);
    if (evalR.status === 'fulfilled') setEvalReport(evalR.value);
    if (logsR.status === 'fulfilled') setLogs(logsR.value);
    if (proposalsR.status === 'fulfilled') setProposals(proposalsR.value);
    if (runsR.status === 'fulfilled') setRuns(runsR.value.items);
    const failures = [sourcesR, connectorsR, evalR, logsR].filter((result) => result.status === 'rejected');
    if (failures.length === 4) setError('管理概览数据加载失败，请检查后端连接');
    setLoading(false);
  }, []);

  useEffect(() => { void load(); }, [load]);

  const connectedSources = sources.filter((source) => normalizeSourceHealth(source) === 'connected').length;
  const needsKeySources = sources.filter((source) => normalizeSourceHealth(source) === 'needs_key');
  const failedLogs = logs.filter((log) => ['failed', 'error'].includes(log.status));
  const pendingProposals = proposals.filter((proposal) => proposal.status === 'pending');
  const gateBlockedProposals = proposals.filter((proposal) => proposal.status === 'gate_blocked');
  const awaitingRuns = runs.filter((run) => run.status === 'awaiting_approval');
  const langfuse = langfuseConfigured();

  const issues = [
    ...needsKeySources.map((source) => ({ key: `source-${source.id}`, level: '高', title: `数据源待配置密钥：${source.name}`, detail: '真实商品结论依赖该数据源，配置密钥后可用', route: 'sources', label: '去配置' })),
    ...(evalReport && !evalReport.baseline_pass ? [{ key: 'eval', level: '高', title: '评估基线门禁未通过', detail: '未通过时不应放大自动动作', route: 'eval', label: '看门禁' }] : []),
    ...(failedLogs.length ? [{ key: 'logs', level: '中', title: `${failedLogs.length} 条自动化失败日志`, detail: '检查定时任务与数据源巡检', route: 'automation', label: '看自动化' }] : []),
    ...(pendingProposals.length ? [{ key: 'proposals', level: '中', title: `${pendingProposals.length} 个进化提案待审批`, detail: '批准后才进入后续合并流程', route: 'automation', label: '去审批' }] : []),
    ...(gateBlockedProposals.length ? [{ key: 'gate-blocked', level: '低', title: `${gateBlockedProposals.length} 个提案被门禁拦截`, detail: '未通过质量门禁，未进入审批队列；查看拦截规则分布', route: 'automation', label: '看门禁统计' }] : []),
    ...(awaitingRuns.length ? [{ key: 'runs', level: '中', title: `${awaitingRuns.length} 次运行待审批`, detail: '运行审批积压会影响运营闭环', route: 'runs', label: '看运行' }] : []),
    ...(connectors && connectors.configured_count === 0 ? [{ key: 'connectors', level: '中', title: '通知连接器尚未配置', detail: '钉钉/飞书 webhook 未配置，日报与审批卡无法推送', route: 'sources', label: '去配置' }] : []),
  ];

  const columns: ColumnDef<(typeof issues)[number], unknown>[] = [
    { accessorKey: 'level', header: '优先级', size: 88, cell: ({ row }) => <Badge variant={row.original.level === '高' ? 'danger' : 'warning'}>{row.original.level}</Badge> },
    { accessorKey: 'title', header: '治理事项', cell: ({ row }) => <span><span className="block font-medium">{row.original.title}</span><span className="mt-1 block text-xs text-muted-foreground">{row.original.detail}</span></span> },
    { id: 'action', header: '操作', size: 140, enableSorting: false, cell: ({ row }) => <Button size="sm" onClick={() => onNavigate(row.original.route)}>{row.original.label}</Button> },
  ];

  return (
    <PageShell
      title="管理概览"
      description="系统健康、数据源、连接器、评估门禁与自动化风险一屏总览；运营问题回到运营端处理，配置与治理问题在此处理。"
      breadcrumb={['CommercePilot', '管理后台', '管理概览']}
      workflow="查看治理风险（0 步）→ 进入配置页处理（1 步）→ 回到运营端验证真实数据"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载管理概览…" variant="kpi" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="数据源健康" value={`${connectedSources}/${sources.length}`} hint={needsKeySources.length ? `${needsKeySources.length} 个待配置密钥` : '无待配置密钥的数据源'} tone={needsKeySources.length ? 'warning' : 'success'} />
            <MetricCard title="连接器配置" value={connectors ? `${connectors.configured_count}/${connectors.total}` : '—'} hint={connectors ? `待审批 ${connectors.pending_approvals}` : '暂未加载'} tone={connectors?.configured_count ? 'success' : 'warning'} />
            <MetricCard title="评估门禁" value={evalReport ? (evalReport.baseline_pass ? '通过' : '未通过') : '—'} hint={evalReport ? `生成于 ${fmtTime(evalReport.generated_at)}` : '暂无评估报告'} tone={evalReport?.baseline_pass ? 'success' : 'danger'} />
            <MetricCard title="LLM / Langfuse" value={healthInfo?.executor ?? '—'} hint={`Langfuse ${langfuse == null ? '暂未上报' : langfuse ? '已配置' : '未配置'}`} tone={langfuse ? 'success' : 'warning'} />
          </div>
          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="治理待办" description="按风险排序的配置与门禁事项" className="xl:col-span-2">
              {issues.length ? <DataTable columns={columns} data={issues} getRowId={(row) => row.key} enableSearch={false} pageSize={8} totalLabel="项治理待办" /> : <EmptyState compact title="暂无治理待办" description="当前没有需要处理的配置与门禁事项；出现风险时这里会按优先级列出。" />}
            </SectionCard>
            <SectionCard title="系统摘要" description="系统健康与配置摘要">
              <DescriptionList columns={1} items={[
                { label: '服务状态', value: healthInfo?.status ?? '—' },
                { label: '版本', value: healthInfo?.version ?? '—' },
                { label: '引擎模式', value: healthInfo?.engine_mode ?? '—' },
                { label: '执行器', value: healthInfo?.executor ?? '—' },
                { label: '知识库条目', value: healthInfo?.knowledge?.playbook_count ?? '—' },
                { label: '种子数据标记', value: healthInfo?.demo_data ? '仍含演示种子数据' : '否' },
                { label: '自动化总开关', value: healthInfo?.automation?.enabled == null ? '暂未上报' : healthInfo.automation.enabled ? '已启用' : '未启用' },
              ]} />
            </SectionCard>
          </div>
        </>
      )}
    </PageShell>
  );
}

interface CostForm {
  id: string;
  platform: string;
  category: string;
  product_key: string;
  purchase_cost_cny: string;
  shipping_mode: 'fixed' | 'rate';
  shipping_cny: string;
  shipping_rate: string;
  platform_fee_rate: string;
  ad_rate: string;
  return_rate: string;
  return_loss_rate: string;
  supplier: string;
  note: string;
}

const EMPTY_COST_FORM: CostForm = {
  id: '', platform: 'taobao', category: '', product_key: '',
  purchase_cost_cny: '', shipping_mode: 'fixed', shipping_cny: '', shipping_rate: '',
  platform_fee_rate: '', ad_rate: '', return_rate: '', return_loss_rate: '',
  supplier: '', note: '',
};

const COST_SOURCE_LABELS: Record<string, string> = { manual: '手动录入', user: '商家录入', csv_import: 'CSV 导入', factory_1688: '1688', default: '默认·可改' };

function parseOptionalNumber(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseOptionalRate(value: string): number | null {
  const trimmed = value.trim().replace(/%$/, '');
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed)) return null;
  return value.trim().endsWith('%') || parsed > 1 ? parsed / 100 : parsed;
}

function OptionalRateField({ label, value, onChange, error }: { label: string; value: string; onChange: (value: string) => void; error?: string }) {
  const parsed = parseOptionalRate(value);
  return (
    <FormField label={label} hint={parsed == null ? '留空 = 未配置' : percent(parsed)} error={error}>
      <Input value={value} placeholder="如 5% 或 0.05，留空未配置" onChange={(event) => onChange(event.target.value)} />
    </FormField>
  );
}

export function MerchantCosts() {
  const [items, setItems] = useState<MerchantCostConfig[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [form, setForm] = useState<CostForm>(EMPTY_COST_FORM);
  const [formErrors, setFormErrors] = useState<Partial<Record<keyof CostForm, string>>>({});
  const [saving, setSaving] = useState(false);
  const [filterPlatform, setFilterPlatform] = useState('');
  const [filterCategory, setFilterCategory] = useState('');
  const [csvText, setCsvText] = useState('');
  const [csvPlatform, setCsvPlatform] = useState('taobao');
  const [csvCategory, setCsvCategory] = useState('');
  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState<MerchantCostImportResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.merchantCosts(filterPlatform.trim(), filterCategory.trim());
      setItems(result.items);
    } catch (err) {
      setError(friendlyError(err, '商家成本配置加载失败'));
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [filterPlatform, filterCategory]);

  useEffect(() => { void load(); }, [load]);

  const edit = (item: MerchantCostConfig) => {
    setForm({
      id: item.id,
      platform: item.platform,
      category: item.category,
      product_key: item.product_key,
      purchase_cost_cny: item.purchase_cost_cny == null ? '' : String(item.purchase_cost_cny),
      shipping_mode: item.shipping_rate != null && item.shipping_cny == null ? 'rate' : 'fixed',
      shipping_cny: item.shipping_cny == null ? '' : String(item.shipping_cny),
      shipping_rate: item.shipping_rate == null ? '' : String(item.shipping_rate),
      platform_fee_rate: item.platform_fee_rate == null ? '' : String(item.platform_fee_rate),
      ad_rate: item.ad_rate == null ? '' : String(item.ad_rate),
      return_rate: item.return_rate == null ? '' : String(item.return_rate),
      return_loss_rate: item.return_loss_rate == null ? '' : String(item.return_loss_rate),
      supplier: item.supplier ?? '',
      note: item.note ?? '',
    });
    setFormErrors({});
  };

  const save = async () => {
    const errors: Partial<Record<keyof CostForm, string>> = {};
    if (!form.platform.trim()) errors.platform = '平台不能为空';
    if (!form.category.trim()) errors.category = '类目不能为空（平台默认可用 *）';
    const purchase = parseOptionalNumber(form.purchase_cost_cny);
    if (form.purchase_cost_cny.trim() && (purchase == null || purchase <= 0)) errors.purchase_cost_cny = '拿货价必须大于 0';
    const shippingCny = form.shipping_mode === 'fixed' ? parseOptionalNumber(form.shipping_cny) : null;
    if (form.shipping_mode === 'fixed' && form.shipping_cny.trim() && (shippingCny == null || shippingCny < 0)) errors.shipping_cny = '运费不能为负';
    const shippingRate = form.shipping_mode === 'rate' ? parseOptionalRate(form.shipping_rate) : null;
    if (form.shipping_mode === 'rate' && form.shipping_rate.trim() && (shippingRate == null || shippingRate < 0 || shippingRate > 1)) errors.shipping_rate = '运费费率须在 0-100% 之间';
    const rates: Record<string, number | null> = {};
    (['platform_fee_rate', 'ad_rate', 'return_rate', 'return_loss_rate'] as const).forEach((field) => {
      rates[field] = parseOptionalRate(form[field]);
      if (form[field].trim() && (rates[field] == null || rates[field]! < 0 || rates[field]! > 1)) errors[field] = '费率须在 0-100% 之间';
    });
    setFormErrors(errors);
    if (Object.keys(errors).length) return;
    setSaving(true);
    try {
      const saved = await api.upsertMerchantCost({
        platform: form.platform.trim(),
        category: form.category.trim(),
        product_key: form.product_key.trim(),
        purchase_cost_cny: purchase,
        shipping_cny: shippingCny,
        shipping_rate: shippingRate,
        platform_fee_rate: rates.platform_fee_rate,
        ad_rate: rates.ad_rate,
        return_rate: rates.return_rate,
        return_loss_rate: rates.return_loss_rate,
        supplier: form.supplier.trim() || null,
        source: 'manual',
        note: form.note.trim() || null,
      });
      toast.success(`成本配置已保存：${saved.platform} / ${saved.category}${saved.product_key ? ` / ${saved.product_key}` : ''}，运营端选品分析将按此成本出结论`);
      setForm(EMPTY_COST_FORM);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (item: MerchantCostConfig) => {
    if (!window.confirm(`删除成本配置「${item.platform} / ${item.category}${item.product_key ? ` / ${item.product_key}` : ''}」？删除后该范围选品将因缺成本拒绝结论。`)) return;
    try {
      await api.deleteMerchantCost(item.id);
      toast.success('成本配置已删除');
      if (form.id === item.id) setForm(EMPTY_COST_FORM);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '删除失败'));
    }
  };

  const runImport = async () => {
    if (!csvText.trim()) {
      toast.warning('请先粘贴供应商报价 CSV');
      return;
    }
    setImporting(true);
    setImportResult(null);
    try {
      const result = await api.importMerchantCosts(csvText, csvPlatform.trim(), csvCategory.trim());
      setImportResult(result);
      if (result.imported > 0) toast.success(`CSV 导入完成：成功 ${result.imported} 条，跳过 ${result.skipped} 条`);
      else toast.warning('CSV 未导入任何配置，请查看下方错误报告');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, 'CSV 导入失败'));
    } finally {
      setImporting(false);
    }
  };

  const columns: ColumnDef<MerchantCostConfig, unknown>[] = [
    {
      id: 'scope',
      header: '平台 / 类目 / 产品键',
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.platform} · {row.original.category === '*' ? '平台默认' : row.original.category}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.product_key ? `产品键：${row.original.product_key}` : '类目级配置'}{row.original.supplier ? ` · ${row.original.supplier}` : ''}</span>
        </span>
      ),
    },
    { accessorKey: 'purchase_cost_cny', header: '拿货价', size: 92, cell: ({ row }) => money(row.original.purchase_cost_cny) },
    {
      id: 'shipping',
      header: '运费',
      size: 104,
      cell: ({ row }) => row.original.shipping_cny != null ? money(row.original.shipping_cny) : row.original.shipping_rate != null ? percent(row.original.shipping_rate) : '—',
    },
    { accessorKey: 'platform_fee_rate', header: '平台扣点', size: 84, cell: ({ row }) => percent(row.original.platform_fee_rate) },
    { accessorKey: 'ad_rate', header: '广告占比', size: 84, cell: ({ row }) => percent(row.original.ad_rate) },
    { accessorKey: 'return_rate', header: '退货率', size: 76, cell: ({ row }) => percent(row.original.return_rate) },
    { accessorKey: 'return_loss_rate', header: '退货损耗', size: 84, cell: ({ row }) => percent(row.original.return_loss_rate) },
    { accessorKey: 'source', header: '来源', size: 110, cell: ({ row }) => row.original.source === 'default'
      ? <Badge variant="warning">默认·可改</Badge>
      : <Badge variant="muted">{COST_SOURCE_LABELS[row.original.source] ?? row.original.source}</Badge> },
    { accessorKey: 'updated_at', header: '更新时间', size: 150, cell: ({ row }) => fmtTime(row.original.updated_at) },
    {
      id: 'actions',
      header: '操作',
      size: 130,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={() => edit(row.original)}>编辑</Button>
          <Button size="sm" variant="outline" onClick={() => void remove(row.original)}>删除</Button>
        </div>
      ),
    },
  ];

  return (
    <PageShell
      title="商家成本配置"
      description="商家真实拿货价与费率按平台+类目（可细化产品键）存后端；选品分析按产品键→类目→平台默认解析，未配置即拒绝出结论。"
      breadcrumb={['CommercePilot', '管理后台', '商家成本配置']}
      workflow="录入或导入供应商成本（1 步）→ 保存（1 步）→ 运营端选品页按真实成本出结论"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      <Alert variant="info">
        <ShieldAlert className="h-4 w-4" />
        <AlertTitle>配置保存在系统数据库</AlertTitle>
        <AlertDescription>配置保存后，运营端选品分析直接读取；留空字段表示未配置，选品页会把缺失项列入「数据不足」清单，不使用默认值冒充。</AlertDescription>
      </Alert>

      <SectionCard title="成本配置列表" description="支持按平台/类目筛选；编辑回填表单，保存即覆盖同平台+类目+产品键" className="mt-4">
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <FormField label="平台筛选" className="w-[160px]"><Input value={filterPlatform} placeholder="如 taobao" onChange={(event) => setFilterPlatform(event.target.value)} /></FormField>
          <FormField label="类目筛选" className="w-[200px]"><Input value={filterCategory} placeholder="如 车载收纳" onChange={(event) => setFilterCategory(event.target.value)} /></FormField>
          <Button variant="outline" onClick={() => void load()}>查询</Button>
        </div>
        {loading ? <LoadingState label="正在加载成本配置…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
          <DataTable columns={columns} data={items} getRowId={(row) => row.id} searchPlaceholder="搜索平台/类目/供应商…" pageSize={10} totalLabel="条成本配置" />
        ) : (filterPlatform || filterCategory) ? (
          <EmptyState title="没有符合筛选条件的成本配置" description="试试放宽平台或类目筛选。" action={{ label: '清除筛选', onClick: () => { setFilterPlatform(''); setFilterCategory(''); } }} />
        ) : (
          <EmptyState title="还没有成本配置" description="在下方录入拿货价与费率，或导入供应商报价 CSV；配置前选品页会拒绝出结论。" />
        )}
      </SectionCard>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <SectionCard title={form.id ? '编辑成本配置' : '新增成本配置'} description="拿货价决定利润结论；费率留空表示未配置（结论封顶为 WATCH）" className="xl:col-span-2">
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="平台" error={formErrors.platform} hint="如 taobao / jd / pinduoduo">
              <Input value={form.platform} onChange={(event) => setForm({ ...form, platform: event.target.value })} />
            </FormField>
            <FormField label="类目" error={formErrors.category} hint="平台默认填 *">
              <Input value={form.category} placeholder="如 车载收纳" onChange={(event) => setForm({ ...form, category: event.target.value })} />
            </FormField>
            <FormField label="产品键（可选）" hint="精确到单品时填，匹配商品名子串">
              <Input value={form.product_key} placeholder="如 座椅缝隙收纳盒" onChange={(event) => setForm({ ...form, product_key: event.target.value })} />
            </FormField>
            <FormField label="拿货价（元）" error={formErrors.purchase_cost_cny}>
              <Input type="number" min={0} step="0.01" value={form.purchase_cost_cny} placeholder="供应商报价" onChange={(event) => setForm({ ...form, purchase_cost_cny: event.target.value })} />
            </FormField>
            <FormField label="运费方式">
              <Select value={form.shipping_mode} onValueChange={(value) => setForm({ ...form, shipping_mode: value as CostForm['shipping_mode'] })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="fixed">固定运费（元）</SelectItem>
                  <SelectItem value="rate">运费费率（占售价）</SelectItem>
                </SelectContent>
              </Select>
            </FormField>
            {form.shipping_mode === 'fixed' ? (
              <FormField label="运费（元）" error={formErrors.shipping_cny}>
                <Input type="number" min={0} step="0.01" value={form.shipping_cny} placeholder="留空未配置" onChange={(event) => setForm({ ...form, shipping_cny: event.target.value })} />
              </FormField>
            ) : (
              <OptionalRateField label="运费费率" value={form.shipping_rate} error={formErrors.shipping_rate} onChange={(value) => setForm({ ...form, shipping_rate: value })} />
            )}
            <OptionalRateField label="平台扣点" value={form.platform_fee_rate} error={formErrors.platform_fee_rate} onChange={(value) => setForm({ ...form, platform_fee_rate: value })} />
            <OptionalRateField label="广告占比" value={form.ad_rate} error={formErrors.ad_rate} onChange={(value) => setForm({ ...form, ad_rate: value })} />
            <OptionalRateField label="退货率" value={form.return_rate} error={formErrors.return_rate} onChange={(value) => setForm({ ...form, return_rate: value })} />
            <OptionalRateField label="退货损耗率" value={form.return_loss_rate} error={formErrors.return_loss_rate} onChange={(value) => setForm({ ...form, return_loss_rate: value })} />
            <FormField label="供应商">
              <Input value={form.supplier} placeholder="如 义乌XX贸易" onChange={(event) => setForm({ ...form, supplier: event.target.value })} />
            </FormField>
            <FormField label="备注">
              <Input value={form.note} placeholder="如 MOQ 50，含包装" onChange={(event) => setForm({ ...form, note: event.target.value })} />
            </FormField>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button disabled={saving} onClick={() => void save()}><Save /> {saving ? '保存中…' : form.id ? '保存修改' : '保存配置'}</Button>
            <Button variant="outline" onClick={() => { setForm(EMPTY_COST_FORM); setFormErrors({}); }}>清空表单</Button>
          </div>
        </SectionCard>

        <SectionCard title="供应商报价 CSV 导入" description="粘贴报价表批量导入，逐行校验并返回错误报告">
          <div className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <FormField label="默认平台"><Input value={csvPlatform} onChange={(event) => setCsvPlatform(event.target.value)} /></FormField>
              <FormField label="默认类目"><Input value={csvCategory} placeholder="CSV 无类目列时使用" onChange={(event) => setCsvCategory(event.target.value)} /></FormField>
            </div>
            <FormField label="CSV 内容" hint="表头支持：平台，类目，产品键，拿货价，运费，平台扣点，广告占比，退货率，退货损耗率，供应商">
              <Textarea
                rows={7}
                value={csvText}
                placeholder={'平台,类目,产品键,拿货价,运费,平台扣点,供应商\ntaobao,车载收纳,座椅缝隙收纳盒,22,5,5%,义乌XX贸易'}
                onChange={(event) => setCsvText(event.target.value)}
              />
            </FormField>
            <FormField label="或选择 CSV 文件">
              <Input
                type="file"
                accept=".csv,text/csv,text/plain"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (!file) return;
                  void file.text().then(setCsvText).catch(() => toast.error('文件读取失败'));
                }}
              />
            </FormField>
            <Button disabled={importing} onClick={() => void runImport()}>{importing ? '导入中…' : '导入 CSV'}</Button>
            {importResult && (
              <Alert variant={importResult.errors.length ? 'warning' : 'success'}>
                <TriangleAlert className="h-4 w-4" />
                <AlertTitle>导入报告：成功 {importResult.imported} 条，跳过 {importResult.skipped} 条</AlertTitle>
                <AlertDescription>
                  {importResult.errors.length ? (
                    <ul className="mt-1 list-disc space-y-1 pl-5">
                      {importResult.errors.slice(0, 10).map((item, index) => <li key={index}>第 {item.row} 行：{item.error}</li>)}
                    </ul>
                  ) : '全部行校验通过，已写入成本配置列表。'}
                </AlertDescription>
              </Alert>
            )}
          </div>
        </SectionCard>
      </div>
    </PageShell>
  );
}

export function UsersRoles() {
  const [users, setUsers] = useState<BackendUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newRole, setNewRole] = useState<'admin' | 'operator'>('operator');
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [creating, setCreating] = useState(false);
  const [registrationEnabled, setRegistrationEnabled] = useState<boolean | null>(null);
  const [togglingRegistration, setTogglingRegistration] = useState(false);
  const [resetTarget, setResetTarget] = useState<BackendUser | null>(null);
  const [resetPassword, setResetPassword] = useState('');
  const [resetConfirm, setResetConfirm] = useState('');
  const [resetErrors, setResetErrors] = useState<Record<string, string>>({});
  const [resetting, setResetting] = useState(false);
  const session = loadSession();
  const actorRole = session?.user.role;
  const actorName = session?.user.username;
  const isOwner = actorRole === 'owner';

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.users();
      setUsers(result.items);
    } catch (err) {
      setError(friendlyError(err, '用户列表加载失败'));
      setUsers([]);
    } finally {
      setLoading(false);
    }
    try {
      const setting = await api.registrationSetting();
      setRegistrationEnabled(setting.registration_enabled);
    } catch {
      setRegistrationEnabled(null);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const create = async () => {
    const errors: Record<string, string> = {};
    if (!newUsername.trim()) errors.username = '请输入用户名';
    if (newPassword.length < 8) errors.password = '密码至少 8 位';
    setFormErrors(errors);
    if (Object.keys(errors).length) return;
    setCreating(true);
    try {
      const created = await api.createUser(newUsername.trim(), newPassword, newRole);
      toast.success(`用户已创建：${created.username}（${created.role}）`);
      setNewUsername('');
      setNewPassword('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '创建用户失败'));
    } finally {
      setCreating(false);
    }
  };

  const patch = async (user: BackendUser, body: { role?: string; is_active?: boolean }) => {
    try {
      const updated = await api.patchAccountUser(String(user.id), body);
      toast.success(`用户 ${user.username} 已更新：${updated.role ?? user.role} / ${updated.is_active === false ? '停用' : '启用'}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '更新用户失败，请稍后重试'));
      await load();
    }
  };

  const toggleRegistration = async () => {
    if (registrationEnabled === null) return;
    setTogglingRegistration(true);
    try {
      const setting = await api.setRegistrationSetting(!registrationEnabled);
      setRegistrationEnabled(setting.registration_enabled);
      toast.success(setting.registration_enabled ? '注册已开启，新用户可在运营端自助注册' : '注册已关闭，新用户需由管理员开通账号');
    } catch (err) {
      toast.error(friendlyError(err, '注册开关更新失败，请稍后重试'));
    } finally {
      setTogglingRegistration(false);
    }
  };

  const submitReset = async () => {
    if (!resetTarget) return;
    const errors: Record<string, string> = {};
    if (resetPassword.length < 8 || !/[A-Za-z]/.test(resetPassword) || !/\d/.test(resetPassword)) errors.password = '密码需为 8–128 位且同时包含字母和数字';
    if (resetConfirm !== resetPassword) errors.confirm = '两次输入的密码不一致';
    setResetErrors(errors);
    if (Object.keys(errors).length) return;
    setResetting(true);
    try {
      await api.resetUserPassword(String(resetTarget.id), resetPassword);
      toast.success(`用户 ${resetTarget.username} 的密码已重置，该用户需重新登录`);
      setResetTarget(null);
      setResetPassword('');
      setResetConfirm('');
    } catch (err) {
      toast.error(friendlyError(err, '重置密码失败，请稍后重试'));
    } finally {
      setResetting(false);
    }
  };

  const canManage = (user: BackendUser) => {
    if (user.role === 'owner') return false;
    if (user.username === actorName) return false;
    if (actorRole === 'admin' && user.role !== 'operator') return false;
    return true;
  };

  const roleBadge = (role: BackendUser['role']) => {
    if (role === 'owner') return <Badge variant="danger">owner 所有者</Badge>;
    if (role === 'admin') return <Badge variant="warning">admin 管理员</Badge>;
    return <Badge variant="info">operator 运营</Badge>;
  };

  const columns: ColumnDef<BackendUser, unknown>[] = [
    { accessorKey: 'username', header: '账号', cell: ({ row }) => <span><span className="block font-medium">{row.original.username}{row.original.username === actorName ? '（我）' : ''}</span><span className="text-xs text-muted-foreground">ID {row.original.id}{row.original.email ? ` · ${row.original.email}` : ''}</span></span> },
    {
      accessorKey: 'role',
      header: '角色',
      size: 220,
      cell: ({ row }) => (
        <span className="flex items-center gap-2">
          {roleBadge(row.original.role)}
          {canManage(row.original) ? (
            <select
              aria-label={`修改 ${row.original.username} 角色`}
              className="h-8 rounded-md border border-input bg-background px-2 text-xs"
              value={row.original.role}
              onChange={(event) => void patch(row.original, { role: event.target.value })}
            >
              <option value="operator">operator</option>
              {isOwner && <option value="admin">admin</option>}
            </select>
          ) : (
            <span className="text-xs text-muted-foreground">{row.original.role === 'owner' ? '不可降权' : '不可操作'}</span>
          )}
        </span>
      ),
    },
    {
      accessorKey: 'is_active',
      header: '状态',
      size: 170,
      cell: ({ row }) => (
        <span className="flex items-center gap-2">
          {row.original.is_active ? <Badge variant="success">启用</Badge> : <Badge variant="danger">停用</Badge>}
          <Button size="sm" variant="outline" disabled={!canManage(row.original)} onClick={() => void patch(row.original, { is_active: !row.original.is_active })}>
            {row.original.is_active ? '停用' : '启用'}
          </Button>
        </span>
      ),
    },
    {
      id: 'reset',
      header: '密码',
      size: 120,
      cell: ({ row }) => (
        <Button size="sm" variant="outline" disabled={!canManage(row.original)} onClick={() => { setResetTarget(row.original); setResetPassword(''); setResetConfirm(''); setResetErrors({}); }}>
          重置密码
        </Button>
      ),
    },
    { accessorKey: 'created_at', header: '创建时间', size: 170, cell: ({ row }) => fmtTime(row.original.created_at) },
    {
      id: 'scope',
      header: '可访问入口',
      enableSorting: false,
      cell: ({ row }) => row.original.role === 'operator' ? '仅运营端' : '运营端 + 管理后台',
    },
  ];

  return (
    <PageShell
      title="用户与角色管理"
      description="维护所有者、管理员与运营的角色边界：operator 只能进入运营端，admin 与 owner 可进入运营端与管理后台。用户数据为系统真实账号。"
      breadcrumb={['CommercePilot', '管理后台', '用户与角色']}
      workflow="查看用户与权限矩阵（0 步）→ 新建或管理账号（1 步）→ 用该账号验证权限边界"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      <div className="grid gap-4 xl:grid-cols-3">
        <SectionCard title="用户列表" description="账号与角色清单（owner 不可停用/降权）" className="xl:col-span-2">
          {loading ? <LoadingState label="正在加载用户…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : users.length ? (
            <DataTable columns={columns} data={users} getRowId={(row) => String(row.id)} searchPlaceholder="搜索用户…" pageSize={10} totalLabel="个用户" />
          ) : <EmptyState title="还没有用户账号" description="在右侧「新建用户」创建运营或管理员账号。" />}
          <p className="mt-3 text-xs leading-5 text-muted-foreground">改角色对已登录会话即时生效；停用会立即撤销该用户全部会话。管理员只能管理运营账号，管理员账号由所有者管理。</p>
          {resetTarget && (
            <div className="mt-4 space-y-3 rounded-md border border-border p-4">
              <p className="text-sm font-medium">重置用户 {resetTarget.username} 的密码</p>
              <p className="text-xs text-muted-foreground">重置后该用户旧密码立即失效、全部会话被撤销，需用新密码重新登录。</p>
              <FormField label="新密码" error={resetErrors.password}>
                <Input type="password" value={resetPassword} autoComplete="new-password" placeholder="8–128 位，含字母和数字" onChange={(event) => setResetPassword(event.target.value)} />
              </FormField>
              <FormField label="确认新密码" error={resetErrors.confirm}>
                <Input type="password" value={resetConfirm} autoComplete="new-password" placeholder="请再次输入新密码" onChange={(event) => setResetConfirm(event.target.value)} />
              </FormField>
              <div className="flex gap-2">
                <Button disabled={resetting} onClick={() => void submitReset()}>{resetting ? '重置中…' : '确认重置'}</Button>
                <Button variant="outline" disabled={resetting} onClick={() => setResetTarget(null)}>取消</Button>
              </div>
            </div>
          )}
        </SectionCard>
        <div className="space-y-4">
          <SectionCard title="开放注册" description="新用户自助注册开关（注册后为运营账号）">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-sm">注册状态</span>
                {registrationEnabled === null ? <Badge variant="muted">读取中…</Badge> : registrationEnabled ? <Badge variant="success">开放注册</Badge> : <Badge variant="danger">已关闭</Badge>}
              </div>
              <Button variant="outline" disabled={togglingRegistration || registrationEnabled === null} onClick={() => void toggleRegistration()}>
                {togglingRegistration ? '更新中…' : registrationEnabled ? '关闭注册' : '开启注册'}
              </Button>
              <p className="text-xs leading-5 text-muted-foreground">关闭后运营端登录页不再展示注册入口，未登录用户无法自助注册，只能由管理员在此新建账号。</p>
            </div>
          </SectionCard>
          <SectionCard title="新建用户" description="密码至少 8 位，创建后立即生效">
            <div className="space-y-3">
              <FormField label="用户名" error={formErrors.username}>
                <Input value={newUsername} autoComplete="off" placeholder="如 operator1" onChange={(event) => setNewUsername(event.target.value)} />
              </FormField>
              <FormField label="初始密码" error={formErrors.password}>
                <Input type="password" value={newPassword} autoComplete="new-password" placeholder="至少 8 位" onChange={(event) => setNewPassword(event.target.value)} />
              </FormField>
              <FormField label="角色">
                <Select value={newRole} onValueChange={(value) => setNewRole(value as 'admin' | 'operator')}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="operator">operator 运营（仅运营端）</SelectItem>
                    {isOwner && <SelectItem value="admin">admin 管理员（双端）</SelectItem>}
                  </SelectContent>
                </Select>
              </FormField>
              <Button disabled={creating} onClick={() => void create()}>{creating ? '创建中…' : '创建用户'}</Button>
            </div>
          </SectionCard>
          <SectionCard title="权限矩阵" description="三级角色访问边界（后端接口层强制）">
            <DescriptionList columns={1} items={[
              { label: '运营端（/）', value: 'owner、admin、operator 均可访问' },
              { label: '管理后台（/admin.html）', value: 'owner 与 admin；operator 访问直接拒绝' },
              { label: '用户管理', value: 'admin 仅管理运营账号；owner 管理管理员与运营账号；owner 不可停用/降权' },
              { label: '数据源与 Key 配置', value: '仅 admin/owner' },
              { label: '商家成本配置', value: '仅 admin/owner 修改，operator 在选品页使用后端解析结果' },
              { label: '评估门禁与自动化开关', value: '仅 admin/owner' },
              { label: '客服发送与上架审批', value: '运营端人工审批，审批人绑定登录态并写审计' },
            ]} />
          </SectionCard>
        </div>
      </div>
    </PageShell>
  );
}

const AUDIT_TARGET_LABELS: Record<string, string> = {
  user: '用户', merchant: '商家配置', selection: '选品', listing: '上架物料', support: '客服',
  watchlist: '关注清单', pipeline: '开店流水线', analysis: '深度分析', backup: '备份', orders: '订单',
  admin: '管理后台', system: '系统', products: '商品', inventory: '库存', automation: '自动化',
};

const AUDIT_ROLE_LABELS: Record<string, string> = { admin: '管理员', operator: '运营', system: '系统' };

const AUDIT_DETAIL_LABELS: Record<string, string> = {
  method: '请求方法', path: '请求路径', status_code: '状态码', reason: '原因',
  username: '用户名', role: '角色', count: '数量', filename: '文件名', size_bytes: '大小（字节）',
  proposal_id: '提案编号', run_id: '运行编号', ticket_id: '工单编号', order_id: '订单编号',
  product_id: '商品编号', source_id: '数据源编号', channel: '渠道', platform: '平台',
  from_status: '原状态', to_status: '新状态', decision: '决定', note: '备注',
};

const AUDIT_REASON_LABELS: Record<string, string> = {
  invalid_credentials: '用户名或密码错误', rate_limited: '登录过于频繁', forbidden: '无权限访问',
  not_found: '对象不存在', validation_error: '参数校验未通过',
};

function formatAuditDetailValue(key: string, value: unknown): string {
  if (value == null) return '—';
  if (typeof value === 'boolean') return value ? '是' : '否';
  if (typeof value === 'number') return String(value);
  if (typeof value === 'string') {
    if (key === 'reason') return AUDIT_REASON_LABELS[value] ?? value;
    if (key === 'role') return AUDIT_ROLE_LABELS[value] ?? value;
    return value;
  }
  if (Array.isArray(value)) return value.length ? `共 ${value.length} 项` : '无';
  return `共 ${Object.keys(value as Record<string, unknown>).length} 项`;
}

function AuditDetailView({ detail }: { detail: Record<string, unknown> }) {
  const entries = Object.entries(detail ?? {});
  if (!entries.length) return <span className="text-xs text-muted-foreground">无附加详情</span>;
  return (
    <span className="mt-1 block space-y-0.5">
      {entries.slice(0, 5).map(([key, value]) => (
        <span key={key} className="block text-xs leading-5 text-muted-foreground">
          <span className="font-medium text-foreground/70">{AUDIT_DETAIL_LABELS[key] ?? key}：</span>
          <span className="break-all">{formatAuditDetailValue(key, value)}</span>
        </span>
      ))}
      {entries.length > 5 && <span className="block text-xs text-muted-foreground">另有 {entries.length - 5} 项详情</span>}
    </span>
  );
}

const AUDIT_ACTION_LABELS: Record<string, string> = {
  login_success: '登录成功',
  login_failed: '登录失败',
  login_rate_limited: '登录限流',
  logout: '登出',
  'access.denied': '越权访问被拒',
  'user.create': '创建用户',
  'backup.create': '创建备份',
  'backup.restore': '恢复备份',
};

export function AuditLog() {
  const [events, setEvents] = useState<AuditLogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [actionFilter, setActionFilter] = useState('');
  const [actorFilter, setActorFilter] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.auditLogs(actionFilter.trim(), actorFilter.trim(), 200);
      setEvents(result.items);
    } catch (err) {
      setError(friendlyError(err, '审计日志加载失败'));
      setEvents([]);
    } finally {
      setLoading(false);
    }
  }, [actionFilter, actorFilter]);

  useEffect(() => { void load(); }, [load]);

  const columns: ColumnDef<AuditLogItem, unknown>[] = [
    { accessorKey: 'created_at', header: '时间', size: 170, cell: ({ row }) => fmtTime(row.original.created_at) },
    {
      accessorKey: 'actor',
      header: '操作者',
      size: 150,
      cell: ({ row }) => <span><span className="block font-medium">{row.original.actor}</span><span className="text-xs text-muted-foreground">{AUDIT_ROLE_LABELS[row.original.role] ?? row.original.role}</span></span>,
    },
    {
      accessorKey: 'action',
      header: '动作',
      size: 180,
      cell: ({ row }) => <span><span className="block font-medium">{AUDIT_ACTION_LABELS[row.original.action] ?? row.original.action}</span><span className="text-xs text-muted-foreground">{row.original.action}</span></span>,
    },
    {
      id: 'target',
      header: '对象',
      cell: ({ row }) => (
        <span>
          <span className="block">{AUDIT_TARGET_LABELS[row.original.target_type] ?? row.original.target_type}{row.original.target_id ? ` · ${row.original.target_id}` : ''}</span>
          <AuditDetailView detail={row.original.detail} />
        </span>
      ),
    },
    { accessorKey: 'ip', header: 'IP', size: 120 },
    { accessorKey: 'request_id', header: '请求 ID', size: 150, cell: ({ row }) => <span className="text-xs">{row.original.request_id || '—'}</span> },
  ];

  return (
    <PageShell
      title="审计日志"
      description="审计记录包含登录、审批、配置变更、越权拒绝与备份操作，满足企业级可追溯要求。"
      breadcrumb={['CommercePilot', '管理后台', '审计日志']}
      workflow="按动作/操作者筛选（1 步）→ 定位异常事件 → 回到对应治理页处理"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新审计</Button>}
    >
      <SectionCard title="审计事件" description="支持搜索、排序与分页">
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <FormField label="动作筛选" className="w-[200px]"><Input value={actionFilter} placeholder="如 login_failed" onChange={(event) => setActionFilter(event.target.value)} /></FormField>
          <FormField label="操作者筛选" className="w-[180px]"><Input value={actorFilter} placeholder="如 admin" onChange={(event) => setActorFilter(event.target.value)} /></FormField>
          <Button variant="outline" onClick={() => void load()}>查询</Button>
        </div>
        {loading ? <LoadingState label="正在加载审计日志…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : events.length ? (
          <DataTable columns={columns} data={events} getRowId={(row) => String(row.id)} searchPlaceholder="搜索操作者/动作/对象…" pageSize={12} totalLabel="条审计事件" />
        ) : (actionFilter || actorFilter) ? (
          <EmptyState title="没有符合筛选条件的审计事件" description="试试放宽动作或操作者筛选。" action={{ label: '清除筛选', onClick: () => { setActionFilter(''); setActorFilter(''); } }} />
        ) : (
          <EmptyState title="暂无审计事件" description="登录、审批、配置变更等操作发生后，审计事件会记录在这里。" />
        )}
      </SectionCard>
    </PageShell>
  );
}

const LLM_MISSING_LABELS: Record<string, string> = {
  DEEPSEEK_API_KEY: 'DeepSeek 密钥', DASHSCOPE_API_KEY: '百炼密钥', OPENAI_API_KEY: 'OpenAI 密钥',
};

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

export function SystemHealth() {
  const [sources, setSources] = useState<SourceItem[]>([]);
  const [connectors, setConnectors] = useState<ConnectorStatus | null>(null);
  const [backups, setBackups] = useState<BackupItem[]>([]);
  const [backupKeep, setBackupKeep] = useState<number | null>(null);
  const [backupError, setBackupError] = useState('');
  const [backupBusy, setBackupBusy] = useState(false);
  const [checkedAt, setCheckedAt] = useState('');
  const [probes, setProbes] = useState<Array<{ name: string; status: string; detail?: string; latency_ms?: number }>>([]);

  const load = useCallback(async () => {
    const [sourcesR, connectorsR, backupsR, healthR] = await Promise.allSettled([api.sources(), api.connectorsStatus(), api.backups(), api.healthDetail()]);
    if (healthR.status === 'fulfilled') {
      const raw = (healthR.value as { components?: unknown }).components;
      if (raw && typeof raw === 'object') {
        setProbes(Object.entries(raw as Record<string, { status?: string; detail?: unknown; latency_ms?: number }>).map(([name, v]) => ({
          name,
          status: v?.status ?? 'unknown',
          detail: typeof v?.detail === 'string' ? v.detail : undefined,
          latency_ms: v?.latency_ms,
        })));
      }
    }
    if (sourcesR.status === 'fulfilled') setSources(sourcesR.value.items);
    if (connectorsR.status === 'fulfilled') setConnectors(connectorsR.value);
    if (backupsR.status === 'fulfilled') {
      setBackups(backupsR.value.items);
      setBackupKeep(backupsR.value.keep);
      setBackupError('');
    } else {
      setBackupError(friendlyError(backupsR.reason, '备份列表加载失败'));
    }
    setCheckedAt(new Date().toLocaleString('zh-CN', { hour12: false }));
  }, []);

  useEffect(() => { void load(); }, [load]);

  const runBackup = async () => {
    setBackupBusy(true);
    try {
      const created = await api.createBackup();
      toast.success(`备份已创建：${created.filename}（${formatBytes(created.size_bytes)}）`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '备份失败'));
    } finally {
      setBackupBusy(false);
    }
  };

  const runRestore = async (item: BackupItem) => {
    if (!window.confirm(`恢复备份「${item.filename}」将覆盖当前数据库，确定继续？建议先手动备份当前状态。`)) return;
    setBackupBusy(true);
    try {
      await api.restoreBackup(item.filename);
      toast.success(`已恢复备份：${item.filename}，请刷新页面确认数据`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '恢复失败'));
    } finally {
      setBackupBusy(false);
    }
  };

  const connected = sources.filter((source) => normalizeSourceHealth(source) === 'connected').length;
  const failed = sources.filter((source) => normalizeSourceHealth(source) === 'failed').length;
  const langfuse = langfuseConfigured();

  return (
    <PageShell
      title="系统健康与备份"
      description="后端版本、引擎、知识库、数据源、连接器与备份就绪状态；未接入项明确标注，不假装已备份。"
      breadcrumb={['CommercePilot', '管理后台', '系统健康与备份']}
      workflow="查看健康状态（0 步）→ 处理失败数据源 → 备份接口就绪后在此执行备份与恢复演练"
      extra={<Button variant="outline" onClick={() => void load()}><RefreshCw /> 重新检查</Button>}
    >
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="服务状态" value={healthInfo?.status ?? '—'} hint={`版本 ${healthInfo?.version ?? '—'}`} tone={healthInfo?.status === 'ok' ? 'success' : 'warning'} />
        <MetricCard title="数据源健康" value={`${connected}/${sources.length}`} hint={`失败 ${failed} 个`} tone={failed ? 'danger' : 'success'} />
        <MetricCard title="连接器配置" value={connectors ? `${connectors.configured_count}/${connectors.total}` : '—'} hint="钉钉/飞书/企业微信/Webhook" tone={connectors?.configured_count ? 'success' : 'warning'} />
        <MetricCard title="备份状态" value={backupError ? '加载失败' : backups.length ? `${backups.length} 份` : '暂无备份'} hint={backups[0] ? `最近 ${fmtTime(backups[0].created_at)}` : '点击下方立即备份'} tone={backupError || !backups.length ? 'warning' : 'success'} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <SectionCard title="系统健康详情" description={`最近检查：${checkedAt || '—'}`} className="xl:col-span-2">
          <DescriptionList items={[
            { label: '服务状态', value: healthInfo?.status ?? '—' },
            { label: '版本', value: healthInfo?.version ?? '—' },
            { label: '引擎模式', value: healthInfo?.engine_mode ?? '—' },
            { label: '执行器', value: healthInfo?.executor ?? '—' },
            { label: '模型', value: healthInfo?.model ?? healthInfo?.executor_detail?.model ?? '—' },
            { label: '知识库条目', value: healthInfo?.knowledge?.playbook_count ?? '—' },
            { label: '种子数据标记', value: healthInfo?.demo_data ? '仍含演示种子数据（品牌/选品等需治理）' : '否' },
            { label: 'Langfuse', value: langfuse == null ? '暂未上报' : langfuse ? '已配置' : '未配置' },
            { label: '自动化总开关', value: healthInfo?.automation?.enabled == null ? '暂未上报' : healthInfo.automation.enabled ? '已启用' : '未启用' },
            { label: '微调版本', value: healthInfo?.finetune?.active ?? healthInfo?.finetune?.adapter_version ?? '—' },
          ]} />
          {probes.length > 0 && (
            <div className="mt-4">
              <p className="mb-2 text-sm font-medium">分项探针</p>
              <div className="flex flex-wrap gap-2">
                {probes.map((probe) => (
                  <Badge key={probe.name} variant={probe.status === 'ok' ? 'success' : probe.status === 'degraded' ? 'warning' : 'danger'}>
                    {probe.name}：{probe.status}{probe.latency_ms != null ? ` ${Math.round(probe.latency_ms)}ms` : ''}
                  </Badge>
                ))}
              </div>
              {probes.some((probe) => probe.detail) && (
                <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
                  {probes.filter((probe) => probe.detail).map((probe) => <li key={probe.name}>{probe.name}：{probe.detail}</li>)}
                </ul>
              )}
            </div>
          )}
        </SectionCard>
        <SectionCard title="备份与恢复" description="在线备份业务数据库，恢复前请先手动备份当前状态">
          {backupError ? (
            <ErrorState text={backupError} onRetry={() => void load()} />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Button disabled={backupBusy} onClick={() => void runBackup()}><DatabaseBackup /> {backupBusy ? '处理中…' : '立即备份'}</Button>
                <span className="text-sm text-muted-foreground">保留策略：最近 {backupKeep ?? '—'} 份</span>
              </div>
              {backups.length ? (
                <div className="mt-4">
                  <DataTable
                    enableSearch={false}
                    pageSize={8}
                    data={backups}
                    getRowId={(row) => String(row.id)}
                    totalLabel="份备份"
                    columns={[
                      { accessorKey: 'filename', header: '备份文件', cell: ({ row }) => <span><span className="block break-all font-medium">{row.original.filename}</span><span className="text-xs text-muted-foreground">{row.original.note || row.original.kind}</span></span> },
                      { accessorKey: 'size_bytes', header: '大小', size: 90, cell: ({ row }) => formatBytes(row.original.size_bytes) },
                      { accessorKey: 'created_at', header: '创建时间', size: 150, cell: ({ row }) => fmtTime(row.original.created_at) },
                      { accessorKey: 'exists', header: '文件', size: 80, cell: ({ row }) => row.original.exists ? <Badge variant="success">存在</Badge> : <Badge variant="danger">缺失</Badge> },
                      {
                        id: 'actions',
                        header: '操作',
                        size: 90,
                        enableSorting: false,
                        cell: ({ row }) => <Button size="sm" variant="outline" disabled={backupBusy || !row.original.exists} onClick={() => void runRestore(row.original)}>恢复</Button>,
                      },
                    ]}
                  />
                </div>
              ) : <EmptyState compact title="暂无备份记录" description="点击「立即备份」创建第一份备份。" action={{ label: '立即备份', onClick: () => void runBackup() }} />}
              <DescriptionList columns={1} className="mt-4" items={[
                { label: '备份对象', value: '业务数据库（含知识库、评估历史、运行轨迹、成本配置）' },
                { label: '恢复验收', value: '每月一次恢复演练并记录耗时与数据完整性' },
              ]} />
            </>
          )}
        </SectionCard>
      </div>
    </PageShell>
  );
}

export function LlmConfig() {
  const [evalReport, setEvalReport] = useState<EvalReport | null>(null);
  const [llmStatus, setLlmStatus] = useState<import('../../types').LlmStatus | null>(null);
  const [llmError, setLlmError] = useState('');
  const [chainHealth, setChainHealth] = useState<import('../../api').ChainHealthResult | null>(null);
  const [chainChecking, setChainChecking] = useState(false);
  const [obsPanel, setObsPanel] = useState<import('../../api').ObservabilityPanel | null>(null);
  const [obsLoading, setObsLoading] = useState(false);
  const langfuse = langfuseConfigured();

  const loadObsPanel = useCallback(async () => {
    setObsLoading(true);
    try {
      setObsPanel(await api.observabilityPanel());
    } catch {
      // 面板接口失败时保留上次数据，页面不抛原始异常。
    } finally {
      setObsLoading(false);
    }
  }, []);

  useEffect(() => {
    void api.evalReport().then(setEvalReport).catch(() => setEvalReport(null));
    void api.llmStatus()
      .then(setLlmStatus)
      .catch((err) => setLlmError(friendlyError(err, 'LLM 状态加载失败')));
    void api.chainHealth().then(setChainHealth).catch(() => setChainHealth(null));
    void loadObsPanel();
  }, [loadObsPanel]);

  const runChainCheck = async () => {
    setChainChecking(true);
    try {
      setChainHealth(await api.runChainHealth());
    } catch {
      // 自检接口失败时保留上次结果，页面不抛原始异常。
    } finally {
      setChainChecking(false);
    }
  };

  const llmJudge = evalReport?.judges.find((judge) => judge.name.toLowerCase().includes('llm'));
  const finetuneVersions = healthInfo?.finetune?.versions ?? [];

  return (
    <PageShell
      title="LLM 配置状态"
      description="执行器、模型、Langfuse 观测、LLM Judge 与微调版本状态；密钥只在后端环境变量中配置，页面不回显。"
      breadcrumb={['CommercePilot', '管理后台', 'LLM 配置状态']}
      workflow="查看模型与观测状态（0 步）→ 缺密钥时在系统配置中补齐 → 回到评估中心确认 Judge 一致率"
    >
      {llmError && <Alert variant="destructive" className="mb-4"><TriangleAlert className="h-4 w-4" /><AlertTitle>LLM 状态加载失败</AlertTitle><AlertDescription>{llmError}</AlertDescription></Alert>}
      {llmStatus && !llmStatus.enabled && (
        <Alert variant="warning" className="mb-4">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>{llmStatus.mode_label}</AlertTitle>
          <AlertDescription>{llmStatus.note} 缺失：{(llmStatus.missing ?? []).map((m) => LLM_MISSING_LABELS[m] ?? '模型密钥').filter((v, i, arr) => arr.indexOf(v) === i).join('、') || '模型密钥'}</AlertDescription>
        </Alert>
      )}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="运行模式" value={llmStatus?.mode_label ?? healthInfo?.engine_mode ?? '—'} hint={llmStatus ? '来自模型配置状态' : `引擎模式 ${healthInfo?.engine_mode ?? '—'}`} tone={llmStatus?.enabled ? 'success' : 'warning'} />
        <MetricCard title="Provider / 模型" value={llmStatus?.enabled ? `${llmStatus.provider ?? '—'} / ${llmStatus.model ?? '—'}` : (healthInfo?.model ?? healthInfo?.executor_detail?.model ?? '—')} hint={llmStatus?.enabled ? `网关 ${llmStatus.gateway ?? '—'} · 单次成本上限 ¥${llmStatus.max_cost_cny_per_run ?? '—'}` : '规则引擎模式下为 rule-engine'} tone={llmStatus?.enabled ? 'success' : 'warning'} />
        <MetricCard title="Langfuse" value={langfuse == null ? '暂未上报' : langfuse ? '已配置' : '未配置'} hint="配置后上报 Agent 轨迹与成本" tone={langfuse ? 'success' : 'warning'} />
        <MetricCard title="LLM Judge" value={llmJudge ? (llmJudge.available ? '可用' : '缺席') : '—'} hint={llmJudge?.note ?? '以评估报告为准'} tone={llmJudge?.available ? 'success' : 'warning'} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <SectionCard title="模型与执行器" description="模型与执行器状态" className="xl:col-span-2">
          <DescriptionList items={[
            { label: '执行器', value: healthInfo?.executor ?? '—' },
            { label: '执行器详情', value: healthInfo?.executor_detail?.executor ?? '—' },
            { label: '模型', value: healthInfo?.model ?? healthInfo?.executor_detail?.model ?? '—' },
            { label: '引擎模式', value: healthInfo?.engine_mode ?? '—' },
            { label: '微调激活版本', value: healthInfo?.finetune?.active ?? healthInfo?.finetune?.adapter_version ?? '—' },
            { label: '微调基础模型', value: healthInfo?.finetune?.base_model ?? finetuneVersions[0]?.base_model ?? '—' },
          ]} />
          {healthInfo?.executor === 'rule' && (
            <Alert variant="warning" className="mt-4">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>当前为规则引擎兜底</AlertTitle>
              <AlertDescription>真实 LLM 执行需要配置模型密钥后切换执行器；未配置时系统使用规则引擎，不编造 LLM 输出。配置完成后请在评估中心确认 Judge 与黄金集指标。</AlertDescription>
            </Alert>
          )}
          {finetuneVersions.length > 0 && (
            <div className="mt-4">
              <p className="mb-2 text-sm font-medium">微调版本</p>
              <DataTable
                enableSearch={false}
                pageSize={10}
                data={finetuneVersions}
                getRowId={(row, index) => row.version ?? String(index)}
                columns={[
                  { accessorKey: 'version', header: '版本', cell: ({ row }) => <span className="flex items-center gap-2"><span className="font-medium">{row.original.version ?? '—'}</span>{row.original.version === healthInfo?.finetune?.active && <Badge variant="success">激活</Badge>}</span> },
                  { accessorKey: 'data_version', header: '数据版本', cell: ({ row }) => row.original.data_version ?? '—' },
                  { accessorKey: 'base_model', header: '基础模型', cell: ({ row }) => row.original.base_model ?? '—' },
                ]}
              />
            </div>
          )}
        </SectionCard>
        <SectionCard title="观测与 Judge" description="Langfuse 全链路观测与评估 Judge 状态">
          <DescriptionList columns={1} items={[
            { label: 'Langfuse', value: langfuse == null ? '暂未上报' : langfuse ? '已配置（主通道）' : '未配置（本地兜底）' },
            { label: 'Langfuse Host', value: langfuseInfo().host ?? '—' },
            { label: '上报内容', value: '运行 trace 树（轮次/工具/Critic）· LLM generation（模型/用量/成本）· 评测 scores · 黄金集 Dataset' },
            { label: 'LLM Judge', value: llmJudge ? (llmJudge.available ? '可用' : '缺席') : '暂未加载' },
            { label: 'LLM Judge 一致率', value: percent(llmJudge?.agreement) },
            { label: 'LLM Judge Kappa', value: llmJudge?.kappa == null ? '—' : llmJudge.kappa.toFixed(3) },
            { label: '说明', value: llmJudge?.note ?? '配置模型密钥后本路 Judge 自动参与一致率计算' },
          ]} />
          {langfuse ? (
            <div className="mt-4 flex flex-wrap gap-2">
              <a href={langfuseInfo().tracesUrl ?? langfuseInfo().host} target="_blank" rel="noreferrer"
                 className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90">
                打开 Langfuse 观测台
              </a>
              <span className="self-center text-xs text-muted-foreground">trace 树 / generation 成本 / 评测 scores / Dataset 在 Langfuse 查看；本地回放保留为离线兜底</span>
            </div>
          ) : (
            <Alert variant="info" className="mt-4">
              <CheckCircle2 className="h-4 w-4" />
              <AlertTitle>本地轨迹兜底中</AlertTitle>
              <AlertDescription>Langfuse 未配置时轨迹与指标在本地回放，不阻塞运行。配置 LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY（可选 LANGFUSE_HOST / LANGFUSE_PROJECT_ID）后自动切换为主通道上报；云端免费版或自托管步骤见 docs/langfuse-integration.md。Langfuse 恢复后可用管理接口把离线轨迹补传。</AlertDescription>
            </Alert>
          )}
        </SectionCard>
      </div>
      <div className="mt-4">
        <SectionCard
          title="核心 Agent 链路自检"
          description="桥接源头 / 工具注册表 / 最近运行 / 执行器四件只读探活（不消耗 LLM 额度）"
          extra={<Button size="sm" variant="outline" disabled={chainChecking} onClick={() => void runChainCheck()}>{chainChecking ? '自检中…' : '立即复检'}</Button>}
        >
          {chainHealth ? (
            <DescriptionList columns={2} items={[
              { label: '自检结论', value: chainHealth.ok ? '链路健康' : '存在异常（见下）' },
              { label: '自检时间', value: new Date(chainHealth.checked_at).toLocaleString('zh-CN', { hour12: false }) },
              { label: '桥接源头', value: chainHealth.checks.bridge?.source_healthy ? `健康（${chainHealth.checks.bridge.latency_ms ?? '—'}ms）` : (chainHealth.checks.bridge?.note ?? '不可达，已回退文件队列') },
              { label: '工具注册表', value: `${chainHealth.checks.tools?.registered ?? '—'} 个工具 · 冒烟 ${chainHealth.checks.tools?.smoke?.ok ? '通过' : '失败'}` },
              { label: '最近一次运行', value: chainHealth.checks.last_run?.has_run ? `${chainHealth.checks.last_run.status ?? '—'}（${chainHealth.checks.last_run.steps ?? '—'} 步，${chainHealth.checks.last_run.stop_reason ?? '—'}）` : (chainHealth.checks.last_run?.note ?? '暂无') },
              { label: '执行器', value: chainHealth.checks.llm?.mode_label ?? chainHealth.checks.llm?.executor ?? '—' },
            ]} />
          ) : (
            <p className="text-sm text-muted-foreground">自检结果暂未加载，可点击「立即复检」探活。</p>
          )}
        </SectionCard>
      </div>
      <div className="mt-4">
        <SectionCard
          title="Codex 运行观测面板"
          description="默认引擎每次运行可回放、可打分：观测覆盖率、五指标、成本与证据新鲜度（本地双写，Langfuse 未连通时本地完整）"
          extra={<Button size="sm" variant="outline" disabled={obsLoading} onClick={() => void loadObsPanel()}>{obsLoading ? '刷新中…' : '刷新观测'}</Button>}
        >
          {obsPanel ? (
            <>
              <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <MetricCard title="观测覆盖率" value={obsPanel.coverage.coverage_rate == null ? '暂无终态运行' : percent(obsPanel.coverage.coverage_rate)} hint={`已观测 ${obsPanel.coverage.coverage_label} 个终态运行${obsPanel.coverage.unobserved_runs ? `，未观测 ${obsPanel.coverage.unobserved_runs} 个` : ''}`} tone={obsPanel.coverage.coverage_rate === 1 ? 'success' : 'warning'} />
                <MetricCard title="成功率 / 幻觉率近似" value={`${percent(obsPanel.five_metrics.success_rate)} / ${percent(obsPanel.five_metrics.hallucination_rate_approx)}`} hint={`近 ${obsPanel.five_metrics.runs} 个已观测运行聚合；幻觉率为无引用断言占比（近似）`} />
                <MetricCard title="每 verified 成本" value={obsPanel.cost.credits_per_verified == null ? '暂无 verified' : `${obsPanel.cost.credits_per_verified} credits`} hint={`累计 ${obsPanel.cost.total_credits} credits · verified ${obsPanel.cost.verified_runs} 个 · ${obsPanel.cost.cny_note}`} />
                <MetricCard title="证据新鲜度" value={percent(obsPanel.evidence_freshness.data_time_coverage)} hint={`data_time 覆盖 ${obsPanel.evidence_freshness.with_data_time}/${obsPanel.evidence_freshness.total} 条 · 超 ${obsPanel.evidence_freshness.stale_hours} 小时 ${obsPanel.evidence_freshness.stale_count} 条`} tone={obsPanel.evidence_freshness.data_time_coverage === 1 ? 'success' : 'warning'} />
              </div>
              <DescriptionList columns={2} className="mt-4" items={[
                { label: 'Langfuse 状态', value: obsPanel.langfuse.connection_label },
                { label: '后台观测轮询', value: obsPanel.poller.running ? `运行中（每 ${obsPanel.poller.interval_s} 秒离线消费）` : obsPanel.poller.enabled ? '未运行（打开本页已同步追赶）' : '已关闭（打开本页同步追赶）' },
                { label: '延迟 P50 / P95', value: `${obsPanel.five_metrics.latency_p50_ms ?? '—'}ms / ${obsPanel.five_metrics.latency_p95_ms ?? '—'}ms` },
                { label: '结构化校验失败率', value: percent(obsPanel.five_metrics.structured_validation_failure_rate) },
              ]} />
              {obsPanel.recent_runs.length > 0 ? (
                <div className="mt-4">
                  <p className="mb-2 text-sm font-medium">最近运行观测明细</p>
                  <DataTable
                    enableSearch={false}
                    pageSize={10}
                    data={obsPanel.recent_runs}
                    getRowId={(row) => row.run_id}
                    totalLabel="个运行"
                    columns={[
                      { accessorKey: 'run_id_short', header: '运行', cell: ({ row }) => <span className="font-medium">{row.original.run_id_short}</span> },
                      { accessorKey: 'run_status', header: '状态', size: 110, cell: ({ row }) => row.original.run_status },
                      { accessorKey: 'result_quality', header: '质量', size: 90, cell: ({ row }) => row.original.result_quality === 'verified' ? <Badge variant="success">verified</Badge> : row.original.result_quality ? <Badge variant="warning">{row.original.result_quality}</Badge> : '—' },
                      { accessorKey: 'credits', header: 'credits', size: 90, cell: ({ row }) => row.original.credits },
                      { accessorKey: 'evidence_count', header: '证据', size: 70, cell: ({ row }) => row.original.evidence_count },
                      { accessorKey: 'trace_event_count', header: '轨迹/分数', size: 100, cell: ({ row }) => `${row.original.trace_event_count} / ${row.original.score_count}` },
                      { accessorKey: 'langfuse_label', header: 'Langfuse', size: 150, cell: ({ row }) => row.original.langfuse_label },
                      { accessorKey: 'observed_at', header: '观测时间', size: 160, cell: ({ row }) => fmtTime(row.original.observed_at) },
                    ]}
                  />
                </div>
              ) : (
                <p className="mt-4 text-sm text-muted-foreground">暂无已观测的 Codex 运行；任务到达终态后将自动进入观测（本地轨迹与分数双写）。</p>
              )}
            </>
          ) : (
            <p className="text-sm text-muted-foreground">{obsLoading ? '观测数据加载中…' : '观测数据暂未加载，可点击「刷新观测」。'}</p>
          )}
        </SectionCard>
      </div>
      <div className="mt-4 bg-white">
        <AttributionPanel />
      </div>
      <div className="mt-4 bg-white">
        <RealStoreLoopAdmin />
      </div>
    </PageShell>
  );
}

interface ChannelItem {
  channel: string;
  label: string;
  adapter_status: string;
  access_path?: string;
  sync_note?: string;
  products?: number;
  orders?: number;
}

export function ChannelsAdmin() {
  const [items, setItems] = useState<ChannelItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await api.teamChannels();
      setItems((data.items ?? []) as ChannelItem[]);
    } catch (err) {
      setError(friendlyError(err, '渠道列表加载失败'));
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const columns: ColumnDef<ChannelItem, unknown>[] = [
    { accessorKey: 'label', header: '渠道', cell: ({ row }) => <span className="font-medium">{row.original.label}</span> },
    {
      accessorKey: 'adapter_status',
      header: '适配器状态',
      size: 140,
      cell: ({ row }) => row.original.adapter_status === 'connected'
        ? <Badge variant="success">已连接</Badge>
        : <Badge variant="warning">待配置</Badge>,
    },
    { accessorKey: 'products', header: '在售商品', size: 100, cell: ({ row }) => row.original.products ?? 0 },
    { accessorKey: 'orders', header: '订单', size: 100, cell: ({ row }) => row.original.orders ?? 0 },
    {
      id: 'access',
      header: '接入路径',
      cell: ({ row }) => (
        <span>
          <span className="block text-sm leading-5">{row.original.access_path ?? '—'}</span>
          {row.original.sync_note && <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.sync_note}</span>}
        </span>
      ),
    },
  ];

  return (
    <PageShell
      title="店铺与渠道"
      description="渠道是横切作用域：商品、订单、库存与成本均带渠道维度。平台直连需商家本人授权，未配置时走导出表导入同步。"
      breadcrumb={['CommercePilot', '管理后台', '店铺与渠道']}
      workflow="查看渠道状态 → 按接入路径完成平台授权 → 或先用导出表导入数据"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      <SectionCard title="渠道作用域与适配器" description="计数来自商品/订单台账按渠道统计；待配置渠道不造假同步数据">
        {loading ? <LoadingState label="正在加载渠道…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
          <DataTable columns={columns} data={items} getRowId={(row) => row.channel} searchPlaceholder="搜索渠道…" pageSize={10} totalLabel="个渠道" />
        ) : <EmptyState title="暂无渠道数据" description="导入商品或订单数据后，这里会按渠道统计作用域与适配器状态。" />}
      </SectionCard>
    </PageShell>
  );
}
