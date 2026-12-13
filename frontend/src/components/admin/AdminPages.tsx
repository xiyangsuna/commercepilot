import { useCallback, useEffect, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { CheckCircle2, DatabaseBackup, RefreshCw, Save, ShieldAlert, TriangleAlert } from 'lucide-react';
import { api, healthInfo } from '../../api';
import type { AuditLogItem, AutomationLog, BackendUser, BackupItem, ConnectorStatus, EvalReport, EvolutionProposal, MerchantCostConfig, MerchantCostImportResult, RunListItem, SourceItem } from '../../types';
import { normalizeSourceHealth } from '../../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, fmtTime, money, percent, toast } from '../shared';

function langfuseConfigured(): boolean | null {
  const value = healthInfo?.langfuse;
  if (value == null) return null;
  if (typeof value === 'boolean') return value;
  return value.configured ?? value.enabled ?? null;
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
  const awaitingRuns = runs.filter((run) => run.status === 'awaiting_approval');
  const langfuse = langfuseConfigured();

  const issues = [
    ...needsKeySources.map((source) => ({ key: `source-${source.id}`, level: '高', title: `数据源待 Key：${source.name}`, detail: source.detail || '真实商品结论依赖该数据源', route: 'sources', label: '去配置' })),
    ...(evalReport && !evalReport.baseline_pass ? [{ key: 'eval', level: '高', title: '评估基线门禁未通过', detail: '未通过时不应放大自动动作', route: 'eval', label: '看门禁' }] : []),
    ...(failedLogs.length ? [{ key: 'logs', level: '中', title: `${failedLogs.length} 条自动化失败日志`, detail: '检查定时任务与数据源巡检', route: 'automation', label: '看自动化' }] : []),
    ...(pendingProposals.length ? [{ key: 'proposals', level: '中', title: `${pendingProposals.length} 个进化提案待审批`, detail: '批准后才进入后续合并流程', route: 'automation', label: '去审批' }] : []),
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
      {loading ? <LoadingState label="正在加载管理概览…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="数据源健康" value={`${connectedSources}/${sources.length}`} hint={needsKeySources.length ? `${needsKeySources.length} 个待 Key` : '无待 Key 数据源'} tone={needsKeySources.length ? 'warning' : 'success'} />
            <MetricCard title="连接器配置" value={connectors ? `${connectors.configured_count}/${connectors.total}` : '—'} hint={connectors ? `待审批 ${connectors.pending_approvals}` : '未返回'} tone={connectors?.configured_count ? 'success' : 'warning'} />
            <MetricCard title="评估门禁" value={evalReport ? (evalReport.baseline_pass ? '通过' : '未通过') : '—'} hint={evalReport ? `生成于 ${fmtTime(evalReport.generated_at)}` : '未返回'} tone={evalReport?.baseline_pass ? 'success' : 'danger'} />
            <MetricCard title="LLM / Langfuse" value={healthInfo?.executor ?? '—'} hint={`Langfuse ${langfuse == null ? '未上报' : langfuse ? '已配置' : '未配置'}`} tone={langfuse ? 'success' : 'warning'} />
          </div>
          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="治理待办" description="按风险排序的配置与门禁事项" className="xl:col-span-2">
              {issues.length ? <DataTable columns={columns} data={issues} getRowId={(row) => row.key} enableSearch={false} pageSize={8} totalLabel="项治理待办" /> : <EmptyState text="当前没有治理待办" />}
            </SectionCard>
            <SectionCard title="系统摘要" description="后端健康接口返回">
              <DescriptionList columns={1} items={[
                { label: '服务状态', value: healthInfo?.status ?? '—' },
                { label: '版本', value: healthInfo?.version ?? '—' },
                { label: '引擎模式', value: healthInfo?.engine_mode ?? '—' },
                { label: '执行器', value: healthInfo?.executor ?? '—' },
                { label: '知识库条目', value: healthInfo?.knowledge?.playbook_count ?? '—' },
                { label: '种子数据标记', value: healthInfo?.demo_data ? '后端仍含种子数据' : '否' },
                { label: '自动化总开关', value: healthInfo?.automation?.enabled == null ? '未上报' : healthInfo.automation.enabled ? '已启用' : '未启用' },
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

const COST_SOURCE_LABELS: Record<string, string> = { manual: '手动录入', csv_import: 'CSV 导入', factory_1688: '1688' };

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
      setError(err instanceof Error ? err.message : '商家成本配置加载失败');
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
      toast.error(err instanceof Error ? err.message : '保存失败');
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
      toast.error(err instanceof Error ? err.message : '删除失败');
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
      toast.error(err instanceof Error ? err.message : 'CSV 导入失败');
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
    { accessorKey: 'source', header: '来源', size: 92, cell: ({ row }) => <Badge variant="muted">{COST_SOURCE_LABELS[row.original.source] ?? row.original.source}</Badge> },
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
        <AlertTitle>后端持久化（/api/merchant/costs）</AlertTitle>
        <AlertDescription>配置保存在后端数据库，运营端选品分析直接读取；留空字段表示未配置，选品页会把缺失项列入「数据不足」清单，不使用默认值冒充。</AlertDescription>
      </Alert>

      <SectionCard title="成本配置列表" description="支持按平台/类目筛选；编辑回填表单，保存即覆盖同平台+类目+产品键" className="mt-4">
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <FormField label="平台筛选" className="w-[160px]"><Input value={filterPlatform} placeholder="如 taobao" onChange={(event) => setFilterPlatform(event.target.value)} /></FormField>
          <FormField label="类目筛选" className="w-[200px]"><Input value={filterCategory} placeholder="如 车载收纳" onChange={(event) => setFilterCategory(event.target.value)} /></FormField>
          <Button variant="outline" onClick={() => void load()}>查询</Button>
        </div>
        {loading ? <LoadingState label="正在加载成本配置…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : items.length ? (
          <DataTable columns={columns} data={items} getRowId={(row) => row.id} searchPlaceholder="搜索平台/类目/供应商…" pageSize={10} totalLabel="条成本配置" />
        ) : <EmptyState text="暂无成本配置。请在下方录入拿货价与费率，或导入供应商报价 CSV；配置前选品页会拒绝出结论。" />}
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

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.users();
      setUsers(result.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : '用户列表加载失败');
      setUsers([]);
    } finally {
      setLoading(false);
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
      toast.error(err instanceof Error ? err.message : '创建用户失败');
    } finally {
      setCreating(false);
    }
  };

  const columns: ColumnDef<BackendUser, unknown>[] = [
    { accessorKey: 'username', header: '账号', cell: ({ row }) => <span><span className="block font-medium">{row.original.username}</span><span className="text-xs text-muted-foreground">ID {row.original.id}{row.original.email ? ` · ${row.original.email}` : ''}</span></span> },
    {
      accessorKey: 'role',
      header: '角色',
      size: 150,
      cell: ({ row }) => <Badge variant={row.original.role === 'admin' ? 'warning' : 'info'}>{row.original.role === 'admin' ? 'admin 管理员' : 'operator 运营'}</Badge>,
    },
    { accessorKey: 'is_active', header: '状态', size: 90, cell: ({ row }) => row.original.is_active ? <Badge variant="success">启用</Badge> : <Badge variant="danger">停用</Badge> },
    { accessorKey: 'created_at', header: '创建时间', size: 170, cell: ({ row }) => fmtTime(row.original.created_at) },
    {
      id: 'scope',
      header: '可访问入口',
      enableSorting: false,
      cell: ({ row }) => row.original.role === 'admin' ? '运营端 + 管理后台' : '仅运营端',
    },
  ];

  return (
    <PageShell
      title="用户与角色管理"
      description="维护运营与管理员角色边界：operator 只能进入运营端，admin 可进入运营端与管理后台。用户数据来自后端真实接口。"
      breadcrumb={['CommercePilot', '管理后台', '用户与角色']}
      workflow="查看用户与权限矩阵（0 步）→ 新建运营账号（1 步）→ 用该账号验证管理端被拒"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      <div className="grid gap-4 xl:grid-cols-3">
        <SectionCard title="用户列表" description="后端 /api/auth/users 真实数据" className="xl:col-span-2">
          {loading ? <LoadingState label="正在加载用户…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : users.length ? (
            <DataTable columns={columns} data={users} getRowId={(row) => String(row.id)} searchPlaceholder="搜索用户…" pageSize={10} totalLabel="个用户" />
          ) : <EmptyState text="暂无用户" />}
          <p className="mt-3 text-xs leading-5 text-muted-foreground">后端暂未提供改角色/停用接口，角色在创建时确定；如需调整请新建账号并停用旧账号（停用接口待后端补充）。</p>
        </SectionCard>
        <div className="space-y-4">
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
                    <SelectItem value="admin">admin 管理员（双端）</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
              <Button disabled={creating} onClick={() => void create()}>{creating ? '创建中…' : '创建用户'}</Button>
            </div>
          </SectionCard>
          <SectionCard title="权限矩阵" description="双入口访问边界（后端中间件强制）">
            <DescriptionList columns={1} items={[
              { label: '运营端（/）', value: 'admin、operator 均可访问' },
              { label: '管理后台（/admin.html）', value: '仅 admin；operator 访问直接拒绝' },
              { label: '数据源与 Key 配置', value: '仅 admin' },
              { label: '商家成本配置', value: '仅 admin 修改，operator 在选品页使用后端解析结果' },
              { label: '评估门禁与自动化开关', value: '仅 admin' },
              { label: '客服发送与上架审批', value: '运营端人工审批，审批人绑定登录态并写审计' },
            ]} />
          </SectionCard>
        </div>
      </div>
    </PageShell>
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
      setError(err instanceof Error ? err.message : '审计日志加载失败');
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
      cell: ({ row }) => <span><span className="block font-medium">{row.original.actor}</span><span className="text-xs text-muted-foreground">{row.original.role}</span></span>,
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
          <span className="block">{row.original.target_type}{row.original.target_id ? ` · ${row.original.target_id}` : ''}</span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{JSON.stringify(row.original.detail).slice(0, 160)}</span>
        </span>
      ),
    },
    { accessorKey: 'ip', header: 'IP', size: 120 },
    { accessorKey: 'request_id', header: '请求 ID', size: 150, cell: ({ row }) => <span className="text-xs">{row.original.request_id || '—'}</span> },
  ];

  return (
    <PageShell
      title="审计日志"
      description="后端审计表记录登录、审批、配置变更、越权拒绝与备份操作，满足企业级可追溯要求。"
      breadcrumb={['CommercePilot', '管理后台', '审计日志']}
      workflow="按动作/操作者筛选（1 步）→ 定位异常事件 → 回到对应治理页处理"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新审计</Button>}
    >
      <SectionCard title="审计事件" description="后端 /api/audit/logs 真实数据，支持搜索、排序与分页">
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <FormField label="动作筛选" className="w-[200px]"><Input value={actionFilter} placeholder="如 login_failed" onChange={(event) => setActionFilter(event.target.value)} /></FormField>
          <FormField label="操作者筛选" className="w-[180px]"><Input value={actorFilter} placeholder="如 admin" onChange={(event) => setActorFilter(event.target.value)} /></FormField>
          <Button variant="outline" onClick={() => void load()}>查询</Button>
        </div>
        {loading ? <LoadingState label="正在加载审计日志…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : events.length ? (
          <DataTable columns={columns} data={events} getRowId={(row) => String(row.id)} searchPlaceholder="搜索操作者/动作/对象…" pageSize={12} totalLabel="条审计事件" />
        ) : <EmptyState text="暂无审计事件" />}
      </SectionCard>
    </PageShell>
  );
}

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

  const load = useCallback(async () => {
    const [sourcesR, connectorsR, backupsR] = await Promise.allSettled([api.sources(), api.connectorsStatus(), api.backups()]);
    if (sourcesR.status === 'fulfilled') setSources(sourcesR.value.items);
    if (connectorsR.status === 'fulfilled') setConnectors(connectorsR.value);
    if (backupsR.status === 'fulfilled') {
      setBackups(backupsR.value.items);
      setBackupKeep(backupsR.value.keep);
      setBackupError('');
    } else {
      setBackupError(backupsR.reason instanceof Error ? backupsR.reason.message : '备份列表加载失败');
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
      toast.error(err instanceof Error ? err.message : '备份失败');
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
      toast.error(err instanceof Error ? err.message : '恢复失败');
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
        <SectionCard title="后端健康详情" description={`最近检查：${checkedAt || '—'}`} className="xl:col-span-2">
          <DescriptionList items={[
            { label: '服务状态', value: healthInfo?.status ?? '—' },
            { label: '版本', value: healthInfo?.version ?? '—' },
            { label: '引擎模式', value: healthInfo?.engine_mode ?? '—' },
            { label: '执行器', value: healthInfo?.executor ?? '—' },
            { label: '模型', value: healthInfo?.model ?? healthInfo?.executor_detail?.model ?? '—' },
            { label: '知识库条目', value: healthInfo?.knowledge?.playbook_count ?? '—' },
            { label: '种子数据标记', value: healthInfo?.demo_data ? '后端仍含种子数据（品牌/选品等需治理）' : '否' },
            { label: 'Langfuse', value: langfuse == null ? '未上报' : langfuse ? '已配置' : '未配置' },
            { label: '自动化总开关', value: healthInfo?.automation?.enabled == null ? '未上报' : healthInfo.automation.enabled ? '已启用' : '未启用' },
            { label: '微调版本', value: healthInfo?.finetune?.active ?? healthInfo?.finetune?.adapter_version ?? '—' },
          ]} />
        </SectionCard>
        <SectionCard title="备份与恢复" description="后端 SQLite 在线备份，恢复前请先手动备份当前状态">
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
              ) : <EmptyState text="暂无备份记录，点击「立即备份」创建第一份" />}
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
  const langfuse = langfuseConfigured();

  useEffect(() => {
    void api.evalReport().then(setEvalReport).catch(() => setEvalReport(null));
    void api.llmStatus()
      .then(setLlmStatus)
      .catch((err) => setLlmError(err instanceof Error ? err.message : 'LLM 状态加载失败'));
  }, []);

  const llmJudge = evalReport?.judges.find((judge) => judge.name.toLowerCase().includes('llm'));
  const finetuneVersions = healthInfo?.finetune?.versions ?? [];

  return (
    <PageShell
      title="LLM 配置状态"
      description="执行器、模型、Langfuse 观测、LLM Judge 与微调版本状态；密钥只在后端环境变量中配置，页面不回显。"
      breadcrumb={['CommercePilot', '管理后台', 'LLM 配置状态']}
      workflow="查看模型与观测状态（0 步）→ 缺 Key 时在后端配置 → 回到评估中心确认 Judge 一致率"
    >
      {llmError && <Alert variant="destructive" className="mb-4"><TriangleAlert className="h-4 w-4" /><AlertTitle>LLM 状态加载失败</AlertTitle><AlertDescription>{llmError}</AlertDescription></Alert>}
      {llmStatus && !llmStatus.enabled && (
        <Alert variant="warning" className="mb-4">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>{llmStatus.mode_label}</AlertTitle>
          <AlertDescription>{llmStatus.note} 缺失：{(llmStatus.missing ?? []).join('；')}</AlertDescription>
        </Alert>
      )}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="运行模式" value={llmStatus?.mode_label ?? healthInfo?.engine_mode ?? '—'} hint={llmStatus ? '来自 /api/llm/status' : `引擎模式 ${healthInfo?.engine_mode ?? '—'}`} tone={llmStatus?.enabled ? 'success' : 'warning'} />
        <MetricCard title="Provider / 模型" value={llmStatus?.enabled ? `${llmStatus.provider ?? '—'} / ${llmStatus.model ?? '—'}` : (healthInfo?.model ?? healthInfo?.executor_detail?.model ?? '—')} hint={llmStatus?.enabled ? `网关 ${llmStatus.gateway ?? '—'} · 单次成本上限 ¥${llmStatus.max_cost_cny_per_run ?? '—'}` : '规则引擎模式下为 rule-engine'} tone={llmStatus?.enabled ? 'success' : 'warning'} />
        <MetricCard title="Langfuse" value={langfuse == null ? '未上报' : langfuse ? '已配置' : '未配置'} hint="配置后上报 Agent 轨迹与成本" tone={langfuse ? 'success' : 'warning'} />
        <MetricCard title="LLM Judge" value={llmJudge ? (llmJudge.available ? '可用' : '缺席') : '—'} hint={llmJudge?.note ?? '以评估报告为准'} tone={llmJudge?.available ? 'success' : 'warning'} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <SectionCard title="模型与执行器" description="后端健康接口返回" className="xl:col-span-2">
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
              <AlertDescription>真实 LLM 执行需要后端配置模型 Key 后切换执行器；未配置时系统使用规则引擎，不编造 LLM 输出。配置完成后请在评估中心确认 Judge 与黄金集指标。</AlertDescription>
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
        <SectionCard title="观测与 Judge" description="Langfuse 与评估 Judge 状态">
          <DescriptionList columns={1} items={[
            { label: 'Langfuse', value: langfuse == null ? '后端未上报' : langfuse ? '已配置' : '未配置' },
            { label: 'LLM Judge', value: llmJudge ? (llmJudge.available ? '可用' : '缺席') : '未返回' },
            { label: 'LLM Judge 一致率', value: percent(llmJudge?.agreement) },
            { label: 'LLM Judge Kappa', value: llmJudge?.kappa == null ? '—' : llmJudge.kappa.toFixed(3) },
            { label: '说明', value: llmJudge?.note ?? '配置 LLM Key 后本路 Judge 自动参与一致率计算' },
          ]} />
          {langfuse === false && (
            <Alert variant="info" className="mt-4">
              <CheckCircle2 className="h-4 w-4" />
              <AlertTitle>本地轨迹仍可用</AlertTitle>
              <AlertDescription>Langfuse 未配置时，分析轨迹与运行指标仍在本地页面回放；配置 Langfuse 后可获得跨运行成本与延迟聚合。</AlertDescription>
            </Alert>
          )}
        </SectionCard>
      </div>
    </PageShell>
  );
}
