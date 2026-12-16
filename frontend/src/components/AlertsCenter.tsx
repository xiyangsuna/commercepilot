import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { BellRing, CheckCircle2, ListPlus, RefreshCw, ScanSearch, TriangleAlert } from 'lucide-react';
import { friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, SectionCard, fmtTime, toast } from './shared';
import AgentHandoffBar from './AgentHandoffBar';
import { useLiveEvent } from '../live/hooks';

// ---- 经营告警本地接口封装：相对路径 + credentials。
// 协调者合并 api.ts 后可替换为 api.* 方法（签名见模块汇报）。
interface AlertItem {
  id: number; rule_code: string; rule_label: string;
  level: string; level_label: string; domain: string; domain_label: string;
  title: string; detail: string; evidence: Record<string, unknown>;
  suggested_action: string; entity_ref: string; status: string;
  status_label: string; todo_ref: string | null;
  created_at: string; updated_at: string;
}
interface AlertList {
  items: AlertItem[];
  summary: {
    total: number; open_high: number;
    by_status: Record<string, number>; by_level: Record<string, number>;
    by_domain: Record<string, number>;
  };
  rules: { code: string; label: string; domain: string; domain_label: string }[];
  notice: string | null;
}
interface RuleReport {
  rule_code: string; rule_label: string; status: string;
  hits: number; created: number; refreshed: number; note: string | null;
}
interface ScanReport {
  scan_id: number; scanned_at: string; rules: RuleReport[];
  created: number; refreshed: number; notice: string;
}
interface TodoResult {
  alert_id: number;
  todo: { title: string; detail: string; priority: string; domain: string };
  written_to: string | null; notice: string;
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
    console.warn('[alerts] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  }
  if (!response.ok) {
    let message = '';
    try {
      const data = (await response.json()) as { error?: { message?: string }; detail?: string };
      message = data.error?.message ?? data.detail ?? '';
    } catch { /* 非 JSON 错误走状态映射 */ }
    if (!message || !isUserFacingMessage(message)) {
      console.warn('[alerts] error detail suppressed for user:', path, response.status, message);
      message = statusFriendlyMessage(response.status);
    }
    throw new Error(message.trim());
  }
  return (await response.json()) as T;
}

const alertsApi = {
  list: (status: string, level: string, domain: string) =>
    p1Fetch<AlertList>(`/api/alerts?status=${status}&level=${level}&domain=${domain}`),
  scan: () => p1Fetch<ScanReport>('/api/alerts/scan', { method: 'POST', body: '{}' }),
  ack: (id: number, action: 'ack' | 'close') =>
    p1Fetch<AlertItem>(`/api/alerts/${id}/ack`, { method: 'PUT', body: JSON.stringify({ action }) }),
  toTodo: (id: number) => p1Fetch<TodoResult>(`/api/alerts/${id}/to-todo`, { method: 'POST', body: '{}' }),
};

const LEVEL_VARIANT: Record<string, 'danger' | 'warning' | 'muted'> = {
  high: 'danger', medium: 'warning', low: 'muted',
};
const STATUS_VARIANT: Record<string, 'danger' | 'info' | 'muted'> = {
  open: 'danger', acked: 'info', closed: 'muted',
};

const RULE_DESCRIPTIONS: Record<string, string> = {
  low_stock: '库存数量 ≤ 预警阈值（数量为 0 为高级别），读库存台账',
  refund_spike: '近 7 天退款率 ≥15% 且不低于前 7 天 1.5 倍（订单口径，无订单时回退销售金额口径并明示）',
  price_change: '近 7 天单次涨跌幅 ≥10%（≥25% 高级别），读价格历史',
  hotspot_velocity: '关注词命中且 velocity ≥2.0（有基线）或热度 ≥80',
  source_failure: '数据源状态为错误类（error/failed/down）',
};

export default function AlertsCenter() {
  const [data, setData] = useState<AlertList | null>(null);
  const [scanReport, setScanReport] = useState<ScanReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [filters, setFilters] = useState({ status: '', level: '', domain: '' });
  const [todoResult, setTodoResult] = useState<TodoResult | null>(null);

  const load = useCallback(async (silent = false) => {
    // deep2-dynamic：实时事件触发的静默刷新不闪 loading，列表原地更新。
    if (!silent) setLoading(true);
    setError('');
    try {
      setData(await alertsApi.list(filters.status, filters.level, filters.domain));
    } catch (err) {
      setError(friendlyError(err, '告警数据加载失败'));
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => { void load(); }, [load]);

  // deep2-dynamic：经营告警变化时自动更新，无需手动刷新。
  useLiveEvent('alerts.changed', () => { void load(true); });

  const doScan = async () => {
    setBusy(true);
    try {
      const report = await alertsApi.scan();
      setScanReport(report);
      toast.success(`扫描完成：新建告警 ${report.created} 条，刷新 ${report.refreshed} 条`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '告警扫描失败'));
    } finally {
      setBusy(false);
    }
  };

  const doAck = async (item: AlertItem, action: 'ack' | 'close') => {
    try {
      await alertsApi.ack(item.id, action);
      toast.success(action === 'ack' ? '告警已确认' : '告警已关闭');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '告警处置失败'));
    }
  };

  const doToTodo = async (item: AlertItem) => {
    try {
      const result = await alertsApi.toTodo(item.id);
      setTodoResult(result);
      toast.success(result.written_to ? '已转入今日待办' : '待办草稿已生成');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '转待办失败'));
    }
  };

  const columns: ColumnDef<AlertItem, unknown>[] = useMemo(() => [
    {
      accessorKey: 'level_label', header: '级别', size: 64,
      cell: ({ row }) => <Badge variant={LEVEL_VARIANT[row.original.level] ?? 'muted'}>{row.original.level_label}</Badge>,
    },
    {
      accessorKey: 'title', header: '告警',
      cell: ({ row }) => (
        <div>
          <p className="font-medium">{row.original.title}</p>
          <p className="text-xs text-muted-foreground">{row.original.rule_label} · {row.original.domain_label} · {fmtTime(row.original.created_at)}</p>
          <p className="mt-1 text-sm text-muted-foreground">{row.original.detail}</p>
          <p className="mt-1 text-xs">建议：{row.original.suggested_action}</p>
        </div>
      ),
    },
    {
      accessorKey: 'status_label', header: '状态', size: 84,
      cell: ({ row }) => <Badge variant={STATUS_VARIANT[row.original.status] ?? 'muted'}>{row.original.status_label}</Badge>,
    },
    {
      id: 'actions', header: '处置', size: 260,
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-1">
          {row.original.status === 'open' && (
            <Button variant="outline" size="sm" onClick={() => void doAck(row.original, 'ack')}><CheckCircle2 /> 确认</Button>
          )}
          {row.original.status !== 'closed' && (
            <Button variant="outline" size="sm" onClick={() => void doAck(row.original, 'close')}>关闭</Button>
          )}
          <Button variant="outline" size="sm" onClick={() => void doToTodo(row.original)}><ListPlus /> 转待办</Button>
        </div>
      ),
    },
  ], [filters]);

  return (
    <PageShell
      title="经营告警"
      description="五条规则统一巡检经营风险：库存低水位、订单退款率突升、商品价格异动、热点速度异常、数据源失效。每条告警带依据数据与建议动作，可确认/关闭或转今日待办；依赖数据缺失的规则会明示跳过，不伪造告警。"
      breadcrumb={['市场洞察', '经营告警']}
      workflow="执行扫描 → 查看告警依据与建议 → 确认/关闭或转待办 → 复扫验证是否消除"
      extra={(
        <>
          <Button onClick={() => void doScan()} disabled={busy}><ScanSearch /> 执行扫描</Button>
          <Button variant="outline" onClick={() => void load()} disabled={loading}><RefreshCw /> 刷新</Button>
        </>
      )}
    >
      {loading ? <LoadingState label="正在加载告警数据…" variant="table" /> : error ? (
        <ErrorState text={error} onRetry={() => void load()} />
      ) : (
        <div className="space-y-4">
          <AgentHandoffBar
            domain="alerts"
            domainLabel="市场洞察"
            route="alerts"
            resourceIds={[]}
            selection={{
              filters: { status: filters.status, level: filters.level, domain: filters.domain },
              total: data?.summary.total ?? null,
              open: data?.summary.by_status.open ?? null,
              open_high: data?.summary.open_high ?? null,
            }}
            contextSummary={`告警 ${data?.summary.total ?? 0} 条 · 待处理 ${data?.summary.by_status.open ?? 0} 条 · 高级别 ${data?.summary.open_high ?? 0} 条`}
            presets={[
              { label: '扫描经营告警', instruction: '扫描当前经营告警并按影响排序，给出处置建议与责任归属；依赖数据缺失的规则明示跳过。', artifacts: ['anomaly_report', 'disposition_plan'], title: '告警扫描' },
              { label: '高级别告警处置', instruction: '针对高级别待处理告警逐条核对依据数据，给出处置顺序与验证方法。', artifacts: ['anomaly_report', 'disposition_plan'], title: '高级别告警处置' },
            ]}
          />
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="告警总数" value={data?.summary.total ?? 0} icon={<BellRing />} />
            <MetricCard title="待处理" value={data?.summary.by_status.open ?? 0} tone={(data?.summary.by_status.open ?? 0) > 0 ? 'danger' : 'default'} />
            <MetricCard title="高级别待处理" value={data?.summary.open_high ?? 0} icon={<TriangleAlert />} tone={(data?.summary.open_high ?? 0) > 0 ? 'danger' : 'default'} />
            <MetricCard title="已关闭" value={data?.summary.by_status.closed ?? 0} />
          </div>

          {scanReport && (
            <SectionCard title="最近扫描报告" description={`扫描于 ${fmtTime(scanReport.scanned_at)} · 新建 ${scanReport.created} 条 · 刷新 ${scanReport.refreshed} 条（同规则同实体未关闭告警不重复新建）`}>
              <div className="space-y-2">
                {scanReport.rules.map((r) => (
                  <div key={r.rule_code} className="flex flex-wrap items-center gap-2 text-sm">
                    <Badge variant={r.status === 'skipped' ? 'muted' : r.hits > 0 ? 'warning' : 'success'}>
                      {r.status === 'skipped' ? '跳过' : r.hits > 0 ? `命中 ${r.hits}` : '无命中'}
                    </Badge>
                    <span className="font-medium">{r.rule_label}</span>
                    <span className="text-muted-foreground">
                      {r.status === 'skipped' ? r.note : `新建 ${r.created} · 刷新 ${r.refreshed}${r.note ? ` · ${r.note}` : ''}`}
                    </span>
                  </div>
                ))}
              </div>
            </SectionCard>
          )}

          {todoResult && (
            <Alert>
              <AlertTitle>待办：{todoResult.todo.title}</AlertTitle>
              <AlertDescription>
                {todoResult.notice}（优先级：{todoResult.todo.priority}，域：{todoResult.todo.domain}）
              </AlertDescription>
            </Alert>
          )}

          <SectionCard title="告警列表" description="按级别排序（高→低）；点「转待办」生成今日待办草稿或直接写入待办表">
            <div className="mb-3 flex flex-wrap items-end gap-2">
              <FormField label="状态">
                <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option><option value="open">待处理</option><option value="acked">已确认</option><option value="closed">已关闭</option>
                </select>
              </FormField>
              <FormField label="级别">
                <select value={filters.level} onChange={(e) => setFilters({ ...filters, level: e.target.value })} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option><option value="high">高</option><option value="medium">中</option><option value="low">低</option>
                </select>
              </FormField>
              <FormField label="域">
                <select value={filters.domain} onChange={(e) => setFilters({ ...filters, domain: e.target.value })} className="h-9 rounded-md border bg-background px-2 text-sm">
                  <option value="">全部</option><option value="inventory">库存履约</option><option value="orders">交易中心</option><option value="products">商品中心</option><option value="market">市场洞察</option><option value="sources">数据分析</option>
                </select>
              </FormField>
            </div>
            {(data?.summary.total ?? 0) === 0 ? (
              Object.values(filters).some(Boolean) ? (
                <EmptyState title="没有符合筛选条件的告警" description="试试放宽状态、级别或域筛选。" action={{ label: '清除筛选', onClick: () => setFilters({ status: '', level: '', domain: '' }) }} />
              ) : (
                <EmptyState title="还没有告警" description="点右上角「执行扫描」，系统会按五条规则检查库存、退款、价格、热点与数据源。" />
              )
            ) : (
              <DataTable columns={columns} data={data?.items ?? []} getRowId={(r) => String(r.id)} emptyText="当前筛选下暂无告警" />
            )}
          </SectionCard>

          <SectionCard title="规则说明" description="五条规则的触发口径（依赖表不存在时对应规则跳过并在扫描报告中明示）">
            <div className="space-y-2 text-sm">
              {(data?.rules ?? []).map((r) => (
                <p key={r.code}><span className="font-medium">{r.label}</span>（{r.domain_label}）：{RULE_DESCRIPTIONS[r.code]}</p>
              ))}
            </div>
          </SectionCard>
        </div>
      )}
    </PageShell>
  );
}
