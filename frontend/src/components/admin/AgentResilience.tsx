// v22 执行韧性治理（管理端线5）：路线策略配置、绕路决策审计、韧性指标。
// 管理端只做治理：配置变更走既有配置版本机制（保存前影响预检、只影响
// 新运行、在途运行固定启动快照），审计只读引用运营端运行现场，不执行
// 任何业务动作。接口 /api/admin/agent-resilience/* 由协调者集成线1-3
// 后定版；接口未就绪（404）或无样本时诚实空状态，不造假数字。
// 指标口径与路线引擎设计见 docs/agent-resilience.md。
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight, Gauge, History, Plus, RefreshCw, Route, Save,
  ShieldCheck, Trash2, TriangleAlert,
} from 'lucide-react';
import { ApiError, friendlyError } from '../../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import {
  DataTable, DescriptionList, EmptyState, ErrorState, FormField,
  LoadingState, MetricCard, SectionCard, fmtTime, percent, toast,
} from '../shared';
import {
  agentAdminApi, confirmConfigImpact, opsRunUrl,
  ROUTE_GAP_LABELS, ROUTE_KIND_LABELS, ROUTE_OUTCOME_LABELS,
  type ResilienceMetrics, type ResiliencePolicyResp, type RoutePolicyValue,
  type RouteSwitchDetailResp, type RouteSwitchItem, type RouteSwitchListResp,
} from '../../api';

// 批 6：原自研 useResilienceLoader 已退场；三个 Tab 一律直用 useQuery。
// 404 = 韧性接口尚未上线，在各 queryFn 内承接为 notReady 诚实空态而非报错（原口径）。

function NotReadyState({ what }: { what: string }) {
  return (
    <EmptyState
      title="韧性接口尚未上线"
      description={`${what}依赖 /api/admin/agent-resilience/* 接口，路线引擎（线1-3）集成后由协调者定版上线。接口上线前此处保持诚实空状态，不展示任何模拟数字；运营端路线切换条目已按 route.* 事件契约预留，事件到达即自动呈现。`}
    />
  );
}

function SnapshotNote({ version, updatedBy, updatedAt }: {
  version?: number; updatedBy?: string | null; updatedAt?: string | null;
}) {
  return (
    <Alert>
      <ShieldCheck className="h-4 w-4" />
      <AlertTitle>路线策略只影响新运行</AlertTitle>
      <AlertDescription>
        在途运行固定其启动时的路线策略快照，不会被静默改变；新策略自保存后
        创建的运行起生效，保存前有影响预检、全程落审计。
        {version != null && (
          <> 当前生效版本 v{version}
            {updatedBy ? ` · 由 ${updatedBy} 于 ${fmtTime(updatedAt ?? '')} 保存` : ' · 尚未经管理端保存（env/默认口径）'}。</>
        )}
      </AlertDescription>
    </Alert>
  );
}

function outcomeBadge(outcome: string) {
  const variant = outcome === 'repaired' ? 'success'
    : outcome === 'exhausted' ? 'destructive'
      : outcome === 'failed' || outcome === 'evidence_rejected' ? 'warning' : 'info';
  return <Badge variant={variant}>{ROUTE_OUTCOME_LABELS[outcome] ?? outcome}</Badge>;
}

// ------------------------------------------------------------ 指标
function MetricsTab() {
  const mQuery = useQuery({
    queryKey: ['admin', 'resilience-metrics'],
    queryFn: async (): Promise<{ data: ResilienceMetrics | null; notReady: boolean }> => {
      try { return { data: await agentAdminApi.resilienceMetrics(), notReady: false }; }
      catch (err) {
        if (err instanceof ApiError && err.status === 404) return { data: null, notReady: true };
        throw err;
      }
    },
  });
  const m = {
    data: mQuery.data?.data ?? null,
    loading: mQuery.isPending,
    error: mQuery.error ? friendlyError(mQuery.error, '韧性指标加载失败') : '',
    notReady: mQuery.data?.notReady ?? false,
    reload: async () => { await mQuery.refetch(); },
  };

  if (m.loading && !m.data) return <LoadingState label="正在加载韧性指标…" variant="table" />;
  if (m.notReady) return <NotReadyState what="韧性指标" />;
  if (m.error) return <ErrorState text={m.error} onRetry={() => void m.reload()} />;
  const data = m.data;
  if (!data) return null;
  if (!data.available) {
    return (
      <EmptyState title="暂无韧性样本"
        description={data.note || '尚无运行产生路线事件；真实运行积累后指标在此按口径现算。'} />
    );
  }

  const rateTone = (r: number | null) => (r == null ? 'default' : r >= 0.8 ? 'success' : r >= 0.5 ? 'warning' : 'danger');
  const reasons = Object.entries(data.gap_distribution ?? {})
    .sort((a, b) => b[1] - a[1]);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="绕路成功率"
          value={data.detour_success_rate == null ? '暂无样本' : percent(data.detour_success_rate)}
          hint={data.detour_attempts
            ? `绕路成功 ${data.detour_succeeded} / 尝试 ${data.detour_attempts} 次 · 涉及 ${data.runs_with_detour} 个运行`
            : '尚无绕路尝试'}
          tone={rateTone(data.detour_success_rate)}
          caliber="绕路后达成该步目标的次数 ÷ 绕路尝试次数" />
        <MetricCard title="工具命中率"
          value={data.tool_hit_rate == null ? '暂无样本' : percent(data.tool_hit_rate)}
          hint={data.tool_calls
            ? `首选命中 ${data.tool_first_hit} / 工具调用 ${data.tool_calls} 次`
            : '尚无工具调用样本'}
          tone={rateTone(data.tool_hit_rate)}
          caliber="首选工具即产出可用结果的调用数 ÷ 工具调用总数" />
        <MetricCard title="参数一次成功率"
          value={data.param_first_try_rate == null ? '暂无样本' : percent(data.param_first_try_rate)}
          hint={data.tool_calls
            ? `参数一次通过 ${data.param_first_try_ok} / 工具调用 ${data.tool_calls} 次`
            : '尚无工具调用样本'}
          tone={rateTone(data.param_first_try_rate)}
          caliber="参数首次即通过校验并执行的调用数 ÷ 工具调用总数" />
        <MetricCard title="平均路线数"
          value={data.avg_routes_per_run == null ? '暂无样本' : data.avg_routes_per_run.toFixed(2)}
          hint={data.runs_measured
            ? `共 ${data.total_routes} 条路线 / ${data.runs_measured} 个运行 · 路线切换 ${data.route_switches} 次`
            : '尚无运行样本'}
          caliber="每运行实际走过的路线条数均值（首选路线计 1）" />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <SectionCard title="障碍任务集验收（单路阻断）"
          description="故意阻断单条路线（数据源/工具/查询），测 Agent 能否自动找到替代路线完成任务。">
          {data.obstacle?.available ? (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={data.obstacle.pass_rate != null && data.obstacle.pass_rate >= 0.8 ? 'success' : 'warning'}>
                  绕路成功率 {percent(data.obstacle.pass_rate)}
                </Badge>
                <span className="text-sm text-muted-foreground">
                  通过 {data.obstacle.passed} / {data.obstacle.total} 个障碍任务</span>
              </div>
              <p className="text-xs leading-5 text-muted-foreground">{data.obstacle.note}</p>
            </div>
          ) : (
            <EmptyState compact title="障碍任务集尚未运行"
              description={data.obstacle?.note ?? '路线引擎集成后运行障碍任务集，结果在此呈现（分母明示）。'} />
          )}
        </SectionCard>
        <SectionCard title="绕路原因分布"
          description="按 route.switched 的缺口类型（gap_kind，9 类）聚合，帮助定位最常阻断的环节。">
          {reasons.length === 0 ? (
            <EmptyState compact title="暂无绕路记录"
              description="发生路线切换后，这里按原因聚合次数。" />
          ) : (
            <DataTable
              data={reasons.map(([code, count]) => ({ code, count }))}
              getRowId={(r) => r.code}
              enableSearch={false}
              emptyText="暂无绕路记录"
              columns={[
                { id: 'reason', header: '绕路原因', cell: ({ row }) => (
                  <span>{ROUTE_GAP_LABELS[row.original.code] ?? row.original.code}
                    <span className="ml-2 font-mono text-xs text-muted-foreground">{row.original.code}</span></span>) },
                { accessorKey: 'count', header: '次数' },
                { id: 'share', header: '占比', cell: ({ row }) => (
                  data.route_switches ? percent(row.original.count / data.route_switches) : '—') },
              ]}
            />
          )}
        </SectionCard>
      </div>

      <SectionCard title="指标口径" description={data.basis}>
        <p className="text-xs leading-5 text-muted-foreground">
          {data.note} 生成于 {fmtTime(data.generated_at)}。比率一律带分母计数呈现；
          样本不足时显示「暂无样本」而非 0%。口径全文见 docs/agent-resilience.md。
        </p>
        <Button className="mt-3" variant="outline" size="sm" onClick={() => void m.reload()}>
          <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新指标</Button>
      </SectionCard>
    </div>
  );
}

// ------------------------------------------------------------ 路线策略
const CONTRACT_DEFAULT_POLICY: RoutePolicyValue = {
  enabled: true,
  max_total_attempts: 8,
  deadline_s: 180,
  default_route_time_budget_s: 30,
  min_route_score: 0.08,
  max_planned_routes: 14,
  source_priority: [],
  tool_weights: {},
  exhausted_policy: 'conclude_insufficient',
};

function linesOf(text: string): string[] {
  return text.split(/[\n,，]/).map((s) => s.trim()).filter(Boolean);
}

function PolicyTab() {
  const govQuery = useQuery({
    queryKey: ['admin', 'resilience-policy'],
    queryFn: async (): Promise<{ data: ResiliencePolicyResp | null; notReady: boolean }> => {
      try { return { data: await agentAdminApi.resiliencePolicy(), notReady: false }; }
      catch (err) {
        if (err instanceof ApiError && err.status === 404) return { data: null, notReady: true };
        throw err;
      }
    },
  });
  const gov = {
    data: govQuery.data?.data ?? null,
    loading: govQuery.isPending,
    error: govQuery.error ? friendlyError(govQuery.error, '路线策略加载失败') : '',
    notReady: govQuery.data?.notReady ?? false,
    reload: async () => { await govQuery.refetch(); },
  };
  const [value, setValue] = useState<RoutePolicyValue>(CONTRACT_DEFAULT_POLICY);
  const [sourceText, setSourceText] = useState('');
  const [weightRows, setWeightRows] = useState<{ key: string; weight: string }[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (gov.data) {
      const v = gov.data.config.value;
      setValue(v);
      setSourceText((v.source_priority ?? []).join('\n'));
      setWeightRows(Object.entries(v.tool_weights ?? {})
        .map(([key, weight]) => ({ key, weight: String(weight) })));
    }
  }, [gov.data]);

  if (gov.loading && !gov.data) return <LoadingState label="正在加载路线策略…" variant="table" />;
  if (gov.notReady) {
    return (
      <div className="space-y-4">
        <NotReadyState what="路线策略配置" />
        <Alert>
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>契约预留的策略字段（接口上线后可编辑）</AlertTitle>
          <AlertDescription>
            路线预算（总尝试上限 {CONTRACT_DEFAULT_POLICY.max_total_attempts} 次、总时限 {CONTRACT_DEFAULT_POLICY.deadline_s}s、
            单路线时间预算 {CONTRACT_DEFAULT_POLICY.default_route_time_budget_s}s、最低分阈值 {CONTRACT_DEFAULT_POLICY.min_route_score}）、数据源优先级、
            工具路由权重、路线耗尽策略。以上为契约默认示例，接口上线前不生效、不落库。
          </AlertDescription>
        </Alert>
      </div>
    );
  }
  if (gov.error) return <ErrorState text={gov.error} onRetry={() => void gov.reload()} />;
  const data = gov.data;
  if (!data) return null;

  const num = (raw: string, fallback: number) => {
    const n = Number(raw);
    return Number.isFinite(n) ? n : fallback;
  };

  const save = async () => {
    const toolWeights: Record<string, number> = {};
    for (const row of weightRows) {
      const key = row.key.trim();
      if (!key) continue;
      toolWeights[key] = num(row.weight, 1);
    }
    const next: RoutePolicyValue = {
      ...value,
      source_priority: linesOf(sourceText),
      tool_weights: toolWeights,
    };
    const ok = await confirmConfigImpact({
      kind: 'route_policy', target: 'agent-resilience',
      summary: `总尝试≤${next.max_total_attempts}、总时限 ${next.deadline_s}s、最低分 ${next.min_route_score}、数据源优先级 ${next.source_priority.length} 项、工具权重 ${Object.keys(toolWeights).length} 项`,
    });
    if (!ok) return;
    setSaving(true);
    try {
      await agentAdminApi.resiliencePolicyPut(next);
      toast.success('路线策略已保存（新版本，只影响新运行）');
      await gov.reload();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <SnapshotNote version={data.config.version}
        updatedBy={data.config.updated_by} updatedAt={data.config.updated_at} />
      <SectionCard title="路线预算" description="给绕路设上限：再韧性也不能无限重试烧预算。超限后按「路线耗尽策略」收尾并明示。">
        <div className="space-y-4">
          <label className="flex items-center gap-3 text-sm">
            <Switch checked={value.enabled}
              onCheckedChange={(c) => setValue({ ...value, enabled: c })} />
            启用路线引擎（关闭时单路失败直接按降级结论收尾，不自动绕路）</label>
          <div className="grid gap-4 md:grid-cols-2">
            <FormField label="路线总尝试上限" hint="RouteExecutor 全局尝试预算；1–32，契约默认 8。">
              <Input type="number" min={1} max={32} value={value.max_total_attempts}
                onChange={(e) => setValue({ ...value, max_total_attempts: num(e.target.value, 8) })} />
            </FormField>
            <FormField label="路线引擎总时限（秒）" hint="超过后停止尝试新路线并有界收尾；10–1800，契约默认 180。">
              <Input type="number" min={10} max={1800} value={value.deadline_s}
                onChange={(e) => setValue({ ...value, deadline_s: num(e.target.value, 180) })} />
            </FormField>
            <FormField label="单路线默认时间预算（秒）" hint="单条路线尝试的时间上限；5–600，契约默认 30。">
              <Input type="number" min={5} max={600} value={value.default_route_time_budget_s}
                onChange={(e) => setValue({ ...value, default_route_time_budget_s: num(e.target.value, 30) })} />
            </FormField>
            <FormField label="路线最低分阈值" hint="收益/成本评分低于此分的路线不进入尝试队列；0–1，契约默认 0.08。">
              <Input type="number" min={0} max={1} step="0.01" value={value.min_route_score}
                onChange={(e) => setValue({ ...value, min_route_score: num(e.target.value, 0.08) })} />
            </FormField>
            <FormField label="规划候选路线上限" hint="plan_routes 规划的候选路线条数上限；1–32，契约默认 14。">
              <Input type="number" min={1} max={32} value={value.max_planned_routes}
                onChange={(e) => setValue({ ...value, max_planned_routes: num(e.target.value, 14) })} />
            </FormField>
            <FormField label="路线耗尽策略" hint="所有路线都走不通时的收尾方式；两种都明示缺失与已尝试路线，不静默失败。">
              <select className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={value.exhausted_policy}
                onChange={(e) => setValue({ ...value, exhausted_policy: e.target.value as RoutePolicyValue['exhausted_policy'] })}>
                <option value="conclude_insufficient">按降级结论收尾（列缺口+已尝试路线）</option>
                <option value="ask_user">请求用户补充（行动卡，仅用户侧缺项）</option>
              </select>
            </FormField>
          </div>
        </div>
      </SectionCard>

      <div className="grid gap-4 xl:grid-cols-2">
        <SectionCard title="数据源优先级" description="首选数据源阻断时按此顺序找替代数据源；未列出的数据源按注册顺序兜底。">
          <FormField label="数据源 id（每行一个，靠前优先）"
            hint={data.source_catalog.length
              ? `已注册数据源：${data.source_catalog.map((s) => `${s.id}（${s.status}）`).join('、')}`
              : '数据源目录随接口上线后呈现。'}>
            <Textarea rows={6} value={sourceText}
              onChange={(e) => setSourceText(e.target.value)}
              placeholder={'api-direct\nweb-extract\nmerchant-config'} />
          </FormField>
        </SectionCard>
        <SectionCard title="工具路由权重" description="同一目标多个工具可选时按权重排序尝试；权重 0 表示停用该工具路线（不影响审批门）。">
          <div className="space-y-2">
            {weightRows.map((row, i) => (
              <div key={i} className="flex items-center gap-2">
                <Input className="flex-1" placeholder="工具名或类别前缀，如 domestic_price."
                  value={row.key}
                  onChange={(e) => setWeightRows(weightRows.map((r, j) => (j === i ? { ...r, key: e.target.value } : r)))} />
                <Input className="w-24" type="number" min={0} step="0.1" placeholder="权重"
                  value={row.weight}
                  onChange={(e) => setWeightRows(weightRows.map((r, j) => (j === i ? { ...r, weight: e.target.value } : r)))} />
                <Button size="sm" variant="outline"
                  onClick={() => setWeightRows(weightRows.filter((_, j) => j !== i))}>
                  <Trash2 className="h-3.5 w-3.5" /></Button>
              </div>
            ))}
            <Button size="sm" variant="outline"
              onClick={() => setWeightRows([...weightRows, { key: '', weight: '1' }])}>
              <Plus className="mr-1 h-3.5 w-3.5" />新增权重项</Button>
            <p className="text-xs leading-5 text-muted-foreground">
              未配置权重的工具按默认权重 1 参与排序；权重只影响尝试顺序，
              写动作仍走审批门，证据硬门不变。
            </p>
          </div>
        </SectionCard>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={saving} onClick={() => void save()}>
          <Save className="mr-1 h-3.5 w-3.5" />{saving ? '保存中…' : '保存路线策略'}</Button>
        <span className="text-xs text-muted-foreground">
          生效口径：{data.effective.source} · {data.effective.note}</span>
      </div>
    </div>
  );
}

// ------------------------------------------------------------ 绕路审计
function AuditTab() {
  const [page, setPage] = useState(1);
  const [q, setQ] = useState('');
  const [detail, setDetail] = useState<RouteSwitchItem | null>(null);
  const [detailNote, setDetailNote] = useState('');
  const listQuery = useQuery({
    queryKey: ['admin', 'resilience-switches', page, q],
    queryFn: async (): Promise<{ data: RouteSwitchListResp | null; notReady: boolean }> => {
      try { return { data: await agentAdminApi.resilienceSwitches({ page, pageSize: 20, q }), notReady: false }; }
      catch (err) {
        if (err instanceof ApiError && err.status === 404) return { data: null, notReady: true };
        throw err;
      }
    },
  });
  const list = {
    data: listQuery.data?.data ?? null,
    loading: listQuery.isPending,
    error: listQuery.error ? friendlyError(listQuery.error, '绕路审计加载失败') : '',
    notReady: listQuery.data?.notReady ?? false,
    reload: async () => { await listQuery.refetch(); },
  };

  // 批 6：决策详情改 query（key 带 switch_id）；详情接口不可用时在 queryFn 内
  // 回退列表行同源字段呈现（不编造），与原 catch 口径一致。
  const [detailItem, setDetailItem] = useState<RouteSwitchItem | null>(null);
  const detailQuery = useQuery({
    queryKey: ['admin', 'resilience-switch-detail', detailItem?.switch_id ?? ''],
    queryFn: async (): Promise<{ item: RouteSwitchItem; note: string }> => {
      const clicked = detailItem as RouteSwitchItem;
      try {
        const d: RouteSwitchDetailResp = await agentAdminApi.resilienceSwitchDetail(clicked.switch_id);
        return { item: d.item, note: d.note };
      } catch {
        return { item: clicked, note: '详情接口暂不可用，以下为列表行同源字段。' };
      }
    },
    enabled: detailItem != null,
  });
  const detailData = detailQuery.data;
  useEffect(() => {
    if (detailData) { setDetail(detailData.item); setDetailNote(detailData.note); }
  }, [detailData]);

  const openDetail = async (item: RouteSwitchItem) => {
    setDetail(item);
    setDetailNote('');
    if (detailItem?.switch_id === item.switch_id) { await detailQuery.refetch(); return; }
    setDetailItem(item);
  };

  if (list.loading && !list.data) return <LoadingState label="正在加载绕路审计…" variant="table" />;
  if (list.notReady) return <NotReadyState what="绕路决策审计" />;
  if (list.error) return <ErrorState text={list.error} onRetry={() => void list.reload()} />;
  const data = list.data;
  if (!data) return null;

  return (
    <div className="space-y-4">
      <SectionCard title="绕路决策审计（route.switched）"
        description={data.note || '每一次路线切换的 from/to/原因/收益全量留痕；运行深链只读引用运营端现场。'}>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Input className="max-w-xs" placeholder="按运行 ID / 路线 / 原因搜索" value={q}
            onChange={(e) => { setQ(e.target.value); setPage(1); }} />
          <Button variant="outline" size="sm" onClick={() => void list.reload()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" />刷新</Button>
          <span className="text-xs text-muted-foreground">
            第 {data.page} 页 · 共 {data.total} 次路线切换</span>
          <Button variant="outline" size="sm" disabled={page <= 1}
            onClick={() => setPage(page - 1)}>上一页</Button>
          <Button variant="outline" size="sm"
            disabled={page * data.page_size >= data.total}
            onClick={() => setPage(page + 1)}>下一页</Button>
        </div>
        {!data.available ? (
          <EmptyState title="暂无路线切换记录"
            description="运行中发生数据源/工具/查询/策略/模型切换时，决策记录会出现在这里。" />
        ) : (
          <DataTable
            data={data.items}
            getRowId={(s) => s.switch_id}
            enableSearch={false}
            emptyText="暂无路线切换记录"
            columns={[
              { id: 'at', header: '时间', size: 150, cell: ({ row }) => fmtTime(row.original.at ?? '') },
              { id: 'route', header: '路线切换', size: 300, cell: ({ row }) => (
                <span className="flex flex-wrap items-center gap-1 text-xs">
                  <Badge variant="info">{row.original.kind_label || ROUTE_KIND_LABELS[row.original.route_kind] || row.original.route_kind}</Badge>
                  <span className="font-mono">{row.original.from_route}</span>
                  <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>{row.original.route_title || row.original.to_route}</span>
                </span>) },
              { id: 'reason', header: '缺口原因', size: 200, cell: ({ row }) => (
                <span className="text-xs">{row.original.gap_kinds.length
                  ? row.original.gap_kinds.map((g) => ROUTE_GAP_LABELS[g] ?? g).join('、')
                  : row.original.reason || '—'}</span>) },
              { id: 'benefit', header: '收益', size: 220, cell: ({ row }) => (
                <span className="text-xs">{row.original.gain_label
                  || (row.original.evidence_ids.length ? `补到 ${row.original.evidence_ids.length} 条证据` : '—')}</span>) },
              { id: 'outcome', header: '结果', size: 110, cell: ({ row }) => outcomeBadge(row.original.outcome) },
              { id: 'run', header: '运行', size: 150, cell: ({ row }) => (
                <a className="font-mono text-xs text-primary underline"
                  href={opsRunUrl(row.original.run_id)} target="_blank" rel="noreferrer">
                  {row.original.run_id}</a>) },
              { id: 'action', header: '操作', size: 100, enableSorting: false, cell: ({ row }) => (
                <Button size="sm" variant="outline"
                  onClick={() => void openDetail(row.original)}>决策详情</Button>) },
            ]}
          />
        )}
      </SectionCard>

      {detail && (
        <SectionCard title={`绕路决策详情：${detail.kind_label || ROUTE_KIND_LABELS[detail.route_kind] || detail.route_kind}`}
          description={detailNote || '候选路线与评分来自路线引擎决策留痕（route.planned 全集），未入选路线同样呈现，便于复盘排序是否合理。'}>
          <div className="space-y-4">
            <DescriptionList columns={4} items={[
              { label: '切换时间', value: fmtTime(detail.at ?? '') },
              { label: '运行 / 步骤', value: `${detail.run_id}${detail.step_id ? ` · ${detail.step_id}` : ''}` },
              { label: '原路线 → 新路线', value: `${detail.from_route} → ${detail.route_title || detail.to_route}` },
              { label: '结果', value: ROUTE_OUTCOME_LABELS[detail.outcome] ?? detail.outcome },
              { label: '缺口类型', value: detail.gap_kinds.length ? detail.gap_kinds.map((g) => ROUTE_GAP_LABELS[g] ?? g).join('、') : '-' },
              { label: '切换原因', value: detail.reason || '-' },
              { label: '预期收益 / 评分', value: `${detail.gain_label || '-'} · 评分 ${detail.score ?? '-'}` },
              { label: '成本 / 尝试', value: `${detail.cost_tool_calls != null ? `${detail.cost_tool_calls} 次工具调用` : '-'} · ${detail.cost_credits != null ? `${detail.cost_credits} credits` : '-'} · 尝试 ${detail.attempts} 次` },
            ]} />
            <div>
              <h3 className="mb-2 text-sm font-semibold">候选路线（决策时全集）</h3>
              {detail.candidates.length === 0 ? (
                <EmptyState compact title="未记录候选集"
                  description="该次切换未留痕候选路线评分；新版路线引擎将全量记录。" />
              ) : (
                <DataTable data={detail.candidates}
                  getRowId={(c) => c.route_id}
                  enableSearch={false} emptyText="未记录候选集"
                  columns={[
                    { id: 'route', header: '候选路线', cell: ({ row }) => (
                      <span className="text-xs">{row.original.title || row.original.route_id}
                        <Badge className="ml-2" variant="info">{row.original.kind_label}</Badge>
                        {row.original.route_id === detail.to_route && (
                          <Badge className="ml-2" variant="success">已选</Badge>)}</span>) },
                    { id: 'score', header: '评分', cell: ({ row }) => row.original.score ?? '—' },
                    { id: 'gain', header: '预期收益', cell: ({ row }) => (
                      <span className="text-xs">{row.original.gain_label || '-'}</span>) },
                  ]} />
              )}
            </div>
            <p className="text-xs leading-5 text-muted-foreground">
              关联证据：{detail.evidence_ids.length ? detail.evidence_ids.join('、') : '无（该次绕路未产出证据）'}。
              在运营端查看运行现场：
              <a className="ml-1 text-primary underline" href={opsRunUrl(detail.run_id)}
                target="_blank" rel="noreferrer">打开运行（只读）</a>
            </p>
          </div>
        </SectionCard>
      )}
    </div>
  );
}

// ------------------------------------------------------------ 面板入口
export function AgentResilience() {
  const [tab, setTab] = useState('metrics');
  return (
    <div>
      <p className="mb-3 text-sm text-muted-foreground">
        执行韧性治理：任务不因单条路线被阻断而中断——数据源/工具/查询/策略/模型
        任一路线失败时，Agent 在路线预算内自动寻找替代路线继续执行，切换全程
        留痕。管理端只治理路线策略与审计决策，不执行业务动作。
      </p>
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4 flex h-auto flex-wrap">
          <TabsTrigger value="metrics"><Gauge className="mr-1.5 h-4 w-4" />韧性指标</TabsTrigger>
          <TabsTrigger value="policy"><Route className="mr-1.5 h-4 w-4" />路线策略</TabsTrigger>
          <TabsTrigger value="audit"><History className="mr-1.5 h-4 w-4" />绕路审计</TabsTrigger>
        </TabsList>
        <TabsContent value="metrics"><MetricsTab /></TabsContent>
        <TabsContent value="policy"><PolicyTab /></TabsContent>
        <TabsContent value="audit"><AuditTab /></TabsContent>
      </Tabs>
    </div>
  );
}

export default AgentResilience;
