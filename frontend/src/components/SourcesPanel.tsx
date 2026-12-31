import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Import, RefreshCw, TriangleAlert } from 'lucide-react';
import type { SourceItem } from '../types';
import { normalizeSourceHealth } from '../types';
import { api, friendlyError } from '../api';
import ConnectorStatusCard from './ConnectorStatusCard';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, ProvenanceBadge, SectionCard, StatusBadge, fmtTime, toast } from './shared';

const UNLOCK_HINT: Record<string, string> = {
  shopme: '解锁：邮件申请 navi@shopmeagent.com 获取官方密钥，在系统配置中填入后自动启用淘宝/天猫/小红书商品数据。',
  sorftime: '解锁：注册获取免费 Account-SK，配置 SORFTIME_KEY 环境变量后启用跨境商品数据。',
};

function healthOf(source: SourceItem): string {
  // 后端个别源 health_status 为原始 status（如 ok）：归一到四档健康口径再呈现/筛选。
  const raw = source.health_status ?? normalizeSourceHealth(source);
  const map: Record<string, string> = {
    ok: 'connected', available: 'connected', error: 'failed', disabled: 'not_configured', needs_login: 'needs_key',
  };
  return map[raw] ?? raw;
}

export default function SourcesPanel() {
  const [items, setItems] = useState<SourceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [healthFilter, setHealthFilter] = useState('all');
  const [tierFilter, setTierFilter] = useState('all');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [refreshing, setRefreshing] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [sourceName, setSourceName] = useState('手动导入');
  const [jsonText, setJsonText] = useState('[{"topic":"示例热点","heat":80}]');
  const [importErrors, setImportErrors] = useState<Record<string, string>>({});
  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.sources();
      setItems(result.items);
    } catch (err) {
      setError(friendlyError(err, '数据源加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = useMemo(() => items.filter((source) => {
    if (healthFilter !== 'all' && healthOf(source) !== healthFilter) return false;
    if (tierFilter !== 'all' && source.tier !== tierFilter) return false;
    return true;
  }), [healthFilter, items, tierFilter]);

  const connected = items.filter((source) => healthOf(source) === 'connected');
  const needsKey = items.filter((source) => healthOf(source) === 'needs_key');
  const failed = items.filter((source) => healthOf(source) === 'failed');
  const totalRecords = items.reduce((sum, source) => sum + (source.last_count ?? 0), 0);
  const tiers = [...new Set(items.map((source) => source.tier))].sort();

  const refreshOne = async (source: SourceItem) => {
    setRefreshing(source.id);
    try {
      const result = await api.refreshSource(source.id);
      toast[result.ok ? 'success' : 'warning'](result.ok ? `${source.name} 刷新成功，新增 ${result.count} 条` : `${source.name} 刷新失败：${result.error ?? '未知错误'}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '刷新失败'));
    } finally {
      setRefreshing('');
    }
  };

  const refreshSelected = async () => {
    const targets = items.filter((source) => selectedIds.includes(source.id));
    if (!targets.length) {
      toast.warning('请先勾选要刷新的数据源');
      return;
    }
    setRefreshing('selected');
    let success = 0;
    let failedCount = 0;
    for (const source of targets) {
      try {
        const result = await api.refreshSource(source.id);
        if (result.ok) success += 1;
        else failedCount += 1;
      } catch {
        failedCount += 1;
      }
    }
    toast[failedCount ? 'warning' : 'success'](`批量刷新完成：成功 ${success} 个，失败 ${failedCount} 个`);
    setSelectedIds([]);
    await load();
    setRefreshing('');
  };

  const refreshAll = async () => {
    setRefreshing('all');
    try {
      const result = await api.refreshSources();
      const success = result.results.filter((item) => item.ok).length;
      toast.success(`全量刷新完成：${success}/${result.results.length} 个数据源成功`);
      await load();
      setRefreshKey((key) => key + 1);
    } catch (err) {
      toast.error(friendlyError(err, '全量刷新失败'));
    } finally {
      setRefreshing('');
    }
  };

  const importRecords = async () => {
    const errors: Record<string, string> = {};
    if (!sourceName.trim()) errors.name = '请输入来源名称';
    let records: unknown;
    try {
      records = JSON.parse(jsonText);
      if (!Array.isArray(records)) errors.json = 'JSON 必须是数组';
      else if (!records.length) errors.json = '至少导入一条记录';
    } catch {
      errors.json = 'JSON 格式不正确，请检查引号、逗号与括号';
    }
    setImportErrors(errors);
    if (Object.keys(errors).length) return;
    setImporting(true);
    setImportResult('');
    try {
      const result = await api.importSource(sourceName.trim(), records);
      setImportResult(`已导入 ${result.imported} 条${result.errors.length ? `；错误 ${result.errors.length} 条：${result.errors.slice(0, 3).join('；')}` : ''}`);
      toast.success(`已导入 ${result.imported} 条记录`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '导入失败'));
    } finally {
      setImporting(false);
    }
  };

  const columns: ColumnDef<SourceItem, unknown>[] = [
    {
      accessorKey: 'name',
      header: '数据源',
      size: 220,
      cell: ({ row }) => (
        <span>
          <span className="flex flex-wrap items-center gap-2"><span className="font-medium">{row.original.name}</span><ProvenanceBadge item={row.original} /></span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.detail || '—'}</span>
          {UNLOCK_HINT[row.original.id] && <span className="mt-1 block text-xs leading-5 text-warning-foreground-deep">{UNLOCK_HINT[row.original.id]}</span>}
        </span>
      ),
    },
    { accessorKey: 'platform', header: '平台', size: 105 },
    { accessorKey: 'tier', header: '层级', size: 72, cell: ({ row }) => <Badge variant="secondary">{row.original.tier}</Badge> },
    { accessorKey: 'method', header: '接入方式', size: 140 },
    { id: 'health', accessorFn: (row) => healthOf(row), header: '健康状态', size: 100, cell: ({ row }) => <StatusBadge status={healthOf(row.original)} /> },
    { accessorKey: 'last_success_at', header: '最近成功', size: 140, cell: ({ row }) => fmtTime(row.original.last_success_at ?? row.original.last_ok_at ?? row.original.data_time ?? row.original.last_checked) },
    { accessorKey: 'last_count', header: '最近条数', size: 92, cell: ({ row }) => row.original.last_count ?? '—' },
    {
      id: 'latency', accessorFn: (row) => row.last_latency_ms ?? null, header: '最近延迟', size: 100,
      cell: ({ row }) => row.original.last_latency_ms == null
        ? <span className="text-muted-foreground">暂无探活样本</span>
        : <span className={row.original.last_latency_ms > 3000 ? 'text-warning-foreground-deep' : undefined}>{Math.round(row.original.last_latency_ms)}ms</span>,
    },
    {
      id: 'last_error', accessorFn: (row) => row.last_error ?? '', header: '最近错误', size: 200,
      cell: ({ row }) => row.original.last_error
        ? <span className="text-xs leading-5 text-muted-foreground">{row.original.last_error.slice(0, 80)}</span>
        : <span className="text-muted-foreground">—</span>,
    },
    { accessorKey: 'ttl_minutes', header: 'TTL', size: 76, cell: ({ row }) => row.original.ttl_minutes == null ? '—' : `${row.original.ttl_minutes} 分钟` },
    {
      id: 'actions',
      header: '操作',
      size: 104,
      enableSorting: false,
      cell: ({ row }) => <Button variant="outline" size="sm" disabled={refreshing === row.original.id} onClick={(event) => { event.stopPropagation(); void refreshOne(row.original); }}><RefreshCw /> 刷新</Button>,
    },
  ];

  return (
    <PageShell
      title="数据源与连接器"
      kicker="SOURCES"
      subtitle="治理真实数据入口与通知通道：公开源健康、商品源密钥、手动导入、钉钉/飞书连接器与国内 MCP 状态。"
      description="治理真实数据入口与通知通道：公开源健康、商品源密钥、手动导入、钉钉/飞书连接器与国内 MCP 状态。"
      breadcrumb={['CommercePilot', '系统治理', '数据源与连接器']}
      workflow="查看健康状态（0 步）→ 刷新异常源或补密钥（1 步）→ 回到选品/热点验证真实数据"
      extra={<Button disabled={refreshing === 'all'} onClick={() => void refreshAll()}><RefreshCw /> 全量刷新</Button>}
    >
      {loading ? <LoadingState label="正在加载数据源…" variant="table" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="已连接真实源" value={connected.length} hint={`共 ${items.length} 个数据源`} tone="success" />
            <MetricCard title="待配置密钥数据源" value={needsKey.length} hint="商品真实结论依赖补齐密钥" tone={needsKey.length ? 'warning' : 'success'} />
            <MetricCard title="失败数据源" value={failed.length} hint="失败源不会静默回退为样本结论" tone={failed.length ? 'danger' : 'success'} />
            <MetricCard title="最近抓取总条数" value={totalRecords.toLocaleString('zh-CN')} hint="按各源最近一次成功计数汇总" />
          </div>

          <Alert variant="info" className="mt-4">
            <TriangleAlert className="h-4 w-4" />
            <AlertTitle>数据出境与合规说明</AlertTitle>
            <AlertDescription>Shopme 等商品搜索会把关键词发送到第三方服务；B 层用户授权适配器默认关闭，只做导入兼容，不绕登录墙、不破解验证码、不使用假账号。密钥只写入后端环境变量，页面不回显。</AlertDescription>
          </Alert>

          <SectionCard title="数据源健康矩阵" description="每源状态 / 最近条数 / 最近延迟一览（真实探活口径，无探活样本诚实标注）；下方表格支持筛选、排序与批量刷新" className="mt-8">
            <div className="mb-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4" aria-label="数据源健康矩阵">
              {items.map((source) => {
                const health = healthOf(source);
                const dot = health === 'connected' || health === 'ok' ? 'bg-success'
                  : health === 'failed' ? 'bg-destructive'
                    : health === 'needs_key' || health === 'not_configured' ? 'bg-warning' : 'bg-muted-foreground/50';
                return (
                  <div key={source.id} className="rounded-lg border px-3 py-2 text-sm">
                    <p className="flex items-center gap-1.5 font-medium">
                      <span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} aria-hidden />
                      <span className="min-w-0 flex-1 truncate">{source.name}</span>
                      <StatusBadge status={health} />
                    </p>
                    <p className="mt-1 text-xs leading-5 text-muted-foreground">
                      {source.last_count != null ? `最近 ${source.last_count} 条` : '暂无条数样本'}
                      {source.last_latency_ms != null ? ` · 延迟 ${Math.round(source.last_latency_ms)}ms` : ' · 暂无探活样本'}
                      {source.truth_tier_label ? ` · ${source.truth_tier_label}` : ''}
                    </p>
                    {source.last_error && <p className="mt-0.5 truncate text-xs text-danger-foreground-deep" title={source.last_error}>{source.last_error}</p>}
                  </div>
                );
              })}
            </div>
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <Select value={healthFilter} onValueChange={setHealthFilter}>
                <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部健康状态</SelectItem>
                  <SelectItem value="connected">已连接</SelectItem>
                  <SelectItem value="needs_key">待配置密钥</SelectItem>
                  <SelectItem value="failed">请求失败</SelectItem>
                  <SelectItem value="not_configured">未配置</SelectItem>
                </SelectContent>
              </Select>
              <Select value={tierFilter} onValueChange={setTierFilter}>
                <SelectTrigger className="w-[130px]"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部层级</SelectItem>
                  {tiers.map((tier) => <SelectItem key={tier} value={tier}>{tier} 层</SelectItem>)}
                </SelectContent>
              </Select>
              <Button variant="outline" disabled={!selectedIds.length || refreshing === 'selected'} onClick={() => void refreshSelected()}><RefreshCw /> 批量刷新已选</Button>
              <span className="text-sm text-muted-foreground">已选 {selectedIds.length} 个</span>
            </div>
            {filtered.length ? (
              <DataTable
                columns={columns}
                data={filtered}
                getRowId={(row) => row.id}
                searchPlaceholder="搜索数据源/平台/说明…"
                enableSelection
                selectedIds={selectedIds}
                onSelectionChange={(ids) => setSelectedIds(ids)}
                pageSize={10}
                totalLabel="个数据源"
              />
            ) : items.length ? <EmptyState title="没有符合筛选条件的数据源" description="试试放宽健康状态或层级筛选。" action={{ label: '清除筛选', onClick: () => { setHealthFilter('all'); setTierFilter('all'); } }} /> : <EmptyState title="暂无数据源" description="当前没有可展示的数据源，刷新后重试。" action={{ label: '全量刷新', onClick: () => void refreshAll() }} />}
          </SectionCard>

          <div className="mt-8 grid gap-5 xl:grid-cols-3">
            <SectionCard title="手动导入数据" description="C 层导入：JSON 数组，适合供应商报价、平台导出或人工整理热点">
              <div className="space-y-4">
                <FormField label="来源名称" error={importErrors.name}>
                  <Input value={sourceName} onChange={(event) => setSourceName(event.target.value)} placeholder="例如：1688 供应商报价-2026-12" />
                </FormField>
                <FormField label="JSON 记录" error={importErrors.json} hint="必须是 JSON 数组；每条记录建议包含 topic/name、price、source 等字段">
                  <Textarea value={jsonText} rows={8} className="font-mono text-xs" onChange={(event) => setJsonText(event.target.value)} />
                </FormField>
                <Button className="w-full" disabled={importing} onClick={() => void importRecords()}><Import /> 导入数据</Button>
                {importResult && <p className="rounded-md border border-success-border bg-success-subtle p-3 text-sm text-success">{importResult}</p>}
              </div>
            </SectionCard>
            <div className="xl:col-span-2">
              <ConnectorStatusCard refreshKey={refreshKey} />
            </div>
          </div>
        </>
      )}
    </PageShell>
  );
}
