import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { BadgeCheck, BadgeX, ClipboardList, FileBarChart, HelpCircle, RefreshCw, Sparkles } from 'lucide-react';
import { friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, SectionCard, fmtTime, toast } from './shared';

// ---- 结论事后验证面板（数据分析）：面板式组件，供协调者嵌入经营复盘页。
// 本地接口封装：相对路径 + credentials；协调者合并 api.ts 后可替换为
// api.* 方法（签名见模块汇报）。
interface VerificationCheck {
  metric: string; expected: number; actual: number; rule: string; passed: boolean;
}
interface Hypothesis {
  id: number; source_type: string; source_type_label: string; source_id: string;
  product: string; conclusion: string;
  expected_margin_rate: number | null; expected_units: number | null;
  verify_deadline: string; status: string; status_label: string;
  actual_margin_rate: number | null; actual_units: number | null;
  actual_amount: number | null; overdue: boolean;
  verification: {
    checks: VerificationCheck[]; missing: string[];
    actuals: { basis: string; margin_basis?: string; cost_coverage?: number } | null;
  } | null;
  created_at: string; verified_at: string | null;
}
interface HypothesisList {
  items: Hypothesis[]; total: number;
  summary: Record<string, number>; notice: string | null;
}
interface SyncReport {
  created: number; skipped_existing: number; skipped_invalid: number;
  sources: { source: string; label: string; available: boolean; scanned: number; created: number; note: string }[];
}
interface ReportObject {
  object_id: string; type: string; type_label: string; title: string;
  source: string; created_at: string; summary: string;
}
interface ReportObjects {
  items: ReportObject[]; total: number;
  sources: { source: string; label: string; available: boolean; count: number; note?: string }[];
  notice: string;
}

async function p1Fetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (error) {
    console.warn('[hypotheses] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[hypotheses] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

const hypoApi = {
  list: (status: string) => p1Fetch<HypothesisList>(`/api/hypotheses?status=${status}`),
  create: (body: Record<string, unknown>) =>
    p1Fetch<Hypothesis>('/api/hypotheses', { method: 'POST', body: JSON.stringify(body) }),
  sync: () => p1Fetch<SyncReport>('/api/hypotheses/sync-conclusions', { method: 'POST', body: '{}' }),
  verify: (id: number) => p1Fetch<Hypothesis>(`/api/hypotheses/${id}/verify`, { method: 'POST', body: '{}' }),
  expectations: (id: number, body: Record<string, unknown>) =>
    p1Fetch<Hypothesis>(`/api/hypotheses/${id}/expectations`, { method: 'PUT', body: JSON.stringify(body) }),
  reportObjects: () => p1Fetch<ReportObjects>('/api/reports/objects'),
};

const STATUS_VARIANT: Record<string, 'success' | 'danger' | 'warning' | 'info'> = {
  verified_true: 'success', verified_false: 'danger',
  insufficient_data: 'warning', pending: 'info',
};

function pct(v: number | null | undefined): string {
  return v == null ? '—' : `${(v * 100).toFixed(1)}%`;
}

export default function HypothesesPanel() {
  const [data, setData] = useState<HypothesisList | null>(null);
  const [objects, setObjects] = useState<ReportObjects | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [statusFilter, setStatusFilter] = useState('');
  const [syncReport, setSyncReport] = useState<SyncReport | null>(null);
  const [form, setForm] = useState({ product: '', conclusion: '', margin: '', units: '', deadline: '' });
  const [expectEdits, setExpectEdits] = useState<Record<number, { margin: string; units: string }>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [list, objs] = await Promise.all([hypoApi.list(statusFilter), hypoApi.reportObjects()]);
      setData(list);
      setObjects(objs);
    } catch (err) {
      setError(friendlyError(err, '结论验证数据加载失败'));
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => { void load(); }, [load]);

  const doCreate = async () => {
    if (!form.product.trim() || !form.conclusion.trim()) {
      toast.error('请填写商品名与结论内容');
      return;
    }
    if (!form.margin && !form.units) {
      toast.error('预期毛利率与预期销量至少填写一项');
      return;
    }
    setBusy(true);
    try {
      await hypoApi.create({
        product: form.product.trim(),
        conclusion: form.conclusion.trim(),
        expected_margin_rate: form.margin ? Number(form.margin) / 100 : null,
        expected_units: form.units ? Number(form.units) : null,
        verify_deadline: form.deadline,
      });
      toast.success('假设已登记，待验证');
      setForm({ product: '', conclusion: '', margin: '', units: '', deadline: '' });
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '假设登记失败'));
    } finally {
      setBusy(false);
    }
  };

  const doSync = async () => {
    setBusy(true);
    try {
      const report = await hypoApi.sync();
      setSyncReport(report);
      toast.success(`结论同步完成：新登记 ${report.created} 条假设`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '结论同步失败'));
    } finally {
      setBusy(false);
    }
  };

  const doVerify = async (item: Hypothesis) => {
    setBusy(true);
    try {
      const result = await hypoApi.verify(item.id);
      toast.success(`验证完成：${result.status_label}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '假设验证失败'));
    } finally {
      setBusy(false);
    }
  };

  const saveExpectations = async (item: Hypothesis) => {
    const edit = expectEdits[item.id];
    if (!edit || (!edit.margin && !edit.units)) {
      toast.error('请填写预期毛利率或预期销量');
      return;
    }
    try {
      await hypoApi.expectations(item.id, {
        expected_margin_rate: edit.margin ? Number(edit.margin) / 100 : null,
        expected_units: edit.units ? Number(edit.units) : null,
      });
      toast.success('预期指标已补充，可执行验证');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '预期指标保存失败'));
    }
  };

  const columns: ColumnDef<Hypothesis, unknown>[] = useMemo(() => [
    {
      accessorKey: 'status_label', header: '验证状态', size: 120,
      cell: ({ row }) => (
        <div className="space-y-1">
          <Badge variant={STATUS_VARIANT[row.original.status] ?? 'muted'}>{row.original.status_label}</Badge>
          {row.original.overdue && <p className="text-xs text-red-600">已过验证期限</p>}
        </div>
      ),
    },
    {
      accessorKey: 'conclusion', header: '结论与预期',
      cell: ({ row }) => {
        const h = row.original;
        const noExpect = h.expected_margin_rate == null && h.expected_units == null;
        const edit = expectEdits[h.id] ?? { margin: '', units: '' };
        return (
          <div>
            <p className="font-medium">{h.product}</p>
            <p className="text-sm text-muted-foreground">{h.conclusion}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              来源：{h.source_type_label} · 预期毛利率 {pct(h.expected_margin_rate)} · 预期销量 {h.expected_units ?? '—'} 件 · 期限 {h.verify_deadline}
            </p>
            {h.verification && (
              <div className="mt-1 space-y-0.5 text-xs">
                {h.verification.checks.map((ch) => (
                  <p key={ch.metric} className={ch.passed ? 'text-emerald-700' : 'text-red-600'}>
                    {ch.passed ? '✓' : '✗'} {ch.metric}：实际 {ch.metric === '毛利率' ? pct(ch.actual) : ch.actual} / 预期 {ch.metric === '毛利率' ? pct(ch.expected) : ch.expected}（{ch.rule}）
                  </p>
                ))}
                {h.verification.missing.map((m) => (
                  <p key={m} className="text-amber-700">数据不足：{m}</p>
                ))}
                {h.verification.actuals && (
                  <p className="text-muted-foreground">对账口径：{h.verification.actuals.basis}{h.verification.actuals.margin_basis ? `；${h.verification.actuals.margin_basis}` : ''}</p>
                )}
              </div>
            )}
            {noExpect && (
              <div className="mt-2 flex flex-wrap items-end gap-2">
                <FormField label="预期毛利率%">
                  <Input value={edit.margin} onChange={(e) => setExpectEdits({ ...expectEdits, [h.id]: { ...edit, margin: e.target.value } })} placeholder="如 30" className="w-24" />
                </FormField>
                <FormField label="预期销量">
                  <Input value={edit.units} onChange={(e) => setExpectEdits({ ...expectEdits, [h.id]: { ...edit, units: e.target.value } })} placeholder="如 100" className="w-24" />
                </FormField>
                <Button size="sm" variant="outline" onClick={() => void saveExpectations(h)}>补充预期</Button>
              </div>
            )}
          </div>
        );
      },
    },
    {
      accessorKey: 'actual_units', header: '实际值', size: 140,
      cell: ({ row }) => (
        <div className="text-sm">
          <p>销量：{row.original.actual_units ?? '—'}</p>
          <p>毛利率：{pct(row.original.actual_margin_rate)}</p>
          <p className="text-xs text-muted-foreground">{row.original.verified_at ? `验证于 ${fmtTime(row.original.verified_at)}` : '尚未验证'}</p>
        </div>
      ),
    },
    {
      id: 'actions', header: '操作', size: 100,
      cell: ({ row }) => (
        <Button size="sm" disabled={busy} onClick={() => void doVerify(row.original)}>
          {row.original.status === 'verified_true' ? <BadgeCheck /> : row.original.status === 'verified_false' ? <BadgeX /> : <HelpCircle />}
          验证
        </Button>
      ),
    },
  ], [expectEdits, busy, statusFilter]);

  const objectColumns: ColumnDef<ReportObject, unknown>[] = useMemo(() => [
    {
      accessorKey: 'type_label', header: '类型', size: 100,
      cell: ({ row }) => <Badge variant="outline">{row.original.type_label}</Badge>,
    },
    {
      accessorKey: 'title', header: '标题',
      cell: ({ row }) => (
        <div>
          <p className="font-medium">{row.original.title}</p>
          <p className="text-xs text-muted-foreground">{row.original.summary}</p>
        </div>
      ),
    },
    { accessorKey: 'created_at', header: '时间', size: 150, cell: ({ row }) => fmtTime(row.original.created_at) },
  ], []);

  return (
    <div className="space-y-4">
      <SectionCard
        title="结论事后验证"
        description="选品/分析结论登记为假设（预期毛利率/销量+验证期限），事后用销售/订单数据对账：销量达预期 80%、毛利率不低于预期-5 个百分点视为达标；数据不足时明示缺项，不下成立/不成立结论。"
        extra={(
          <>
            <Button size="sm" onClick={() => void doSync()} disabled={busy}><Sparkles /> 同步结论</Button>
            <Button size="sm" variant="outline" onClick={() => void load()} disabled={loading}><RefreshCw /> 刷新</Button>
          </>
        )}
      >
        {loading ? <LoadingState label="正在加载假设数据…" variant="table" /> : error ? (
          <ErrorState text={error} onRetry={() => void load()} />
        ) : (
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <MetricCard title="待验证" value={data?.summary.pending ?? 0} icon={<HelpCircle />} />
              <MetricCard title="已验证成立" value={data?.summary.verified_true ?? 0} icon={<BadgeCheck />} tone="success" />
              <MetricCard title="已验证不成立" value={data?.summary.verified_false ?? 0} icon={<BadgeX />} tone={(data?.summary.verified_false ?? 0) > 0 ? 'danger' : 'default'} />
              <MetricCard title="数据不足" value={data?.summary.insufficient_data ?? 0} hint="缺销售/成本数据" />
            </div>

            {syncReport && (
              <Alert>
                <AlertTitle>结论同步报告</AlertTitle>
                <AlertDescription>
                  新登记 {syncReport.created} 条，已存在跳过 {syncReport.skipped_existing} 条，无效跳过 {syncReport.skipped_invalid} 条。
                  {syncReport.sources.map((s) => ` ${s.label}：${s.available ? `扫描 ${s.scanned} 条` : '不可用'}（${s.note}）`).join('；')}
                </AlertDescription>
              </Alert>
            )}

            <div className="rounded-md border p-3">
              <p className="mb-2 flex items-center gap-1 text-sm font-medium"><ClipboardList className="h-4 w-4" /> 手工登记假设</p>
              <div className="flex flex-wrap items-end gap-2">
                <FormField label="商品名"><Input value={form.product} onChange={(e) => setForm({ ...form, product: e.target.value })} placeholder="与销售数据商品名一致" className="w-48" /></FormField>
                <FormField label="结论内容"><Input value={form.conclusion} onChange={(e) => setForm({ ...form, conclusion: e.target.value })} placeholder="如：香薰品类可做" className="w-64" /></FormField>
                <FormField label="预期毛利率%"><Input value={form.margin} onChange={(e) => setForm({ ...form, margin: e.target.value })} placeholder="如 30" className="w-24" /></FormField>
                <FormField label="预期销量"><Input value={form.units} onChange={(e) => setForm({ ...form, units: e.target.value })} placeholder="如 100" className="w-24" /></FormField>
                <FormField label="验证期限"><Input type="date" value={form.deadline} onChange={(e) => setForm({ ...form, deadline: e.target.value })} className="w-40" /></FormField>
                <Button onClick={() => void doCreate()} disabled={busy}>登记假设</Button>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">预期毛利率与预期销量至少填一项；期限缺省 30 天。自动同步的分析结论无结构化预期，可在列表中补充后再验证。</p>
            </div>

            <div className="flex items-end gap-2">
              <FormField label="验证状态筛选">
                <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option>
                  <option value="pending">待验证</option>
                  <option value="verified_true">已验证成立</option>
                  <option value="verified_false">已验证不成立</option>
                  <option value="insufficient_data">数据不足</option>
                </select>
              </FormField>
            </div>

            {(data?.total ?? 0) === 0 ? (
              statusFilter ? (
                <EmptyState title="没有符合筛选条件的结论" description="试试切换到全部状态查看。" action={{ label: '清除筛选', onClick: () => setStatusFilter('') }} />
              ) : (
                <EmptyState title="还没有待验证的结论" description="手工登记一条选品或分析结论，或点「同步结论」自动登记既有分析结论与选品预测。" />
              )
            ) : (
              <DataTable columns={columns} data={data?.items ?? []} getRowId={(r) => String(r.id)} emptyText="当前筛选下暂无假设" />
            )}
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="报表对象库"
        description="聚合经营报告、已完成分析运行、复盘结论与假设验证记录；各数据源可用性明示。"
        extra={<FileBarChart className="h-4 w-4 text-muted-foreground" />}
      >
        {objects ? (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              {objects.sources.map((s) => (
                <Badge key={s.source} variant={s.available ? 'info' : 'muted'}>
                  {s.label}：{s.available ? `${s.count} 个` : `不可用${s.note ? `（${s.note}）` : ''}`}
                </Badge>
              ))}
            </div>
            {objects.total === 0 ? (
              <EmptyState compact title="暂无报表对象" description="完成一次分析运行、生成复盘周报或验证一条假设后，这里会聚合展示。" />
            ) : (
              <DataTable columns={objectColumns} data={objects.items} getRowId={(r) => r.object_id} emptyText="暂无报表对象" />
            )}
          </div>
        ) : (
          <LoadingState label="正在加载报表对象库…" variant="table" />
        )}
      </SectionCard>
    </div>
  );
}
