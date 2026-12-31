// M2 决策与记忆治理页（管理后台）：决策记录可查（出处/置信度/有效期/
// 预期 vs 实际）可删可纠正，商家记忆可查可删可纠正，全部审计留痕。
// 呈现口径：友好中文、零裸 JSON——结构化字段逐项标注渲染。
import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Brain, CalendarClock, CheckCircle2, History, Loader2, Pencil,
  RefreshCw, Scale, Sparkles, Trash2, TriangleAlert, Users, XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { friendlyError } from '../../api';
import { decisionMemoryFetch } from '../../api';
import { MetricCard, PageShell, toast } from '../shared';

interface Decision {
  decision_id: string; owner_id: string; run_id?: string | null;
  artifact_id?: string | null; approval_id?: string | null;
  scene: string; scene_label: string; title: string; product?: string | null;
  evidence_ids: string[]; hypothesis: string; action_summary: string;
  approval: { decision?: string; decided_by?: string; mode?: string;
    mode_label?: string; decided_at?: string; execution_status?: string };
  expected_metrics: Record<string, number>;
  observation_window_days?: number; observe_until?: string;
  actual_result?: {
    data_status?: string; note?: string; units?: number; revenue?: number;
    margin_rate?: number; profit?: number; return_rate?: number;
    matched_records?: number; checked_at?: string;
    checks?: { metric: string; expected: number; actual: number;
      passed: boolean; basis: string }[];
  } | null;
  attribution_confidence?: number | null; lesson: string;
  valid_from?: string; valid_until?: string; superseded_by?: string | null;
  status: string; status_label: string; created_at: string;
}

interface Stats {
  approved_approvals: number; registered_decisions: number;
  registration_failures: number; registration_rate: number | null;
  by_status: Record<string, number>; note: string;
}

interface Memory {
  id: string; category: string; category_label: string; content: string;
  source_kind?: string; source_run_id?: string | null;
  confidence?: number | null; basis?: string; status: string;
  created_at: string;
}

interface InjectionItem {
  decision_id: string; title: string; scene_label: string;
  status_label: string; attribution_confidence?: number | null;
  valid_until?: string; flags: string[];
  provenance: { run_id?: string | null; created_at?: string };
}
interface Injection {
  injection_id: string; run_id?: string | null; goal_excerpt: string;
  count: number; items: InjectionItem[]; created_at: string;
}
interface OwnerMigrationReport {
  dry_run: boolean; batch_id?: string | null;
  default_merchant_id?: string | null; total_to_rewrite: number;
  rewritten?: number;
  tables: { table: string; scanned: number; to_rewrite: number;
    unmapped: { owner: string; rows: number }[] }[];
  dual_read_check?: { status: string; note: string };
  note: string;
}
interface AuditItem {
  id: string; decision_id?: string | null; action: string; actor: string;
  created_at: string;
}


const EMPTY_DECISIONS: Decision[] = [];
const EMPTY_MEMORIES: Memory[] = [];
const EMPTY_AUDIT: AuditItem[] = [];
const EMPTY_INJECTIONS: Injection[] = [];

const STATUS_VARIANT: Record<string, 'success' | 'warning' | 'destructive' | 'muted'> = {
  verified: 'success', pending_observation: 'warning',
  falsified: 'destructive', expired: 'muted',
};
const METRIC_LABELS: Record<string, string> = {
  expected_units: '预期销量（件）', expected_margin_rate: '预期毛利率',
  expected_revenue: '预期营收（元）', expected_profit: '预期利润（元）',
  expected_return_rate_max: '预期退货率上限',
};
const AUDIT_LABELS: Record<string, string> = {
  registered: '决策登记', outcome_backfilled: '结果回填',
  corrected: '人工纠正', deleted: '删除', expired: '过期失效',
  legacy_backfill: '存量链接回填', injected: '经验注入',
};

function fmtDate(v?: string | null): string {
  if (!v) return '—';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? v : d.toLocaleString('zh-CN', { hour12: false });
}
function fmtMetric(key: string, v: number): string {
  return key.includes('rate') ? `${(v * 100).toFixed(1)}%` : String(v);
}
function shortId(v?: string | null): string {
  if (!v) return '—';
  return v.length > 18 ? `${v.slice(0, 18)}…` : v;
}

export default function DecisionMemoryAdmin() {
  const [tab, setTab] = useState<'decisions' | 'memories' | 'injections' | 'owner' | 'audit'>('decisions');
  const [ownerReport, setOwnerReport] = useState<OwnerMigrationReport | null>(null);
  const [statusFilter, setStatusFilter] = useState('');
  const [busy, setBusy] = useState('');
  const [editing, setEditing] = useState('');
  const [editLesson, setEditLesson] = useState('');
  const [editHypothesis, setEditHypothesis] = useState('');
  const [editingMemory, setEditingMemory] = useState('');
  const [editMemoryText, setEditMemoryText] = useState('');
  const [confirmDelete, setConfirmDelete] = useState('');

  // 批 6：拉取改 react-query（四路拉取合并一条 queryFn，key 带状态筛选参数；
  // queryFn 只调 api.ts 门面既有 decisionMemoryFetch，不新写 fetch）。
  const queryClient = useQueryClient();
  const dmQuery = useQuery({
    queryKey: ['admin', 'decision-memory', statusFilter],
    queryFn: async () => {
      const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : '';
      const [dec, mem, aud, inj] = await Promise.all([
        decisionMemoryFetch<{ decisions: Decision[]; stats: Stats }>(`/api/admin/decisions${qs}`),
        decisionMemoryFetch<{ memories: Memory[] }>('/api/admin/agent/memories'),
        decisionMemoryFetch<{ audit: AuditItem[] }>('/api/admin/decisions/audit?limit=50'),
        decisionMemoryFetch<{ injections: Injection[] }>('/api/admin/decisions/injections?limit=50'),
      ]);
      return { dec, mem, aud, inj };
    },
  });
  const decisions: Decision[] = dmQuery.data?.dec.decisions ?? EMPTY_DECISIONS;
  const stats: Stats | null = dmQuery.data?.dec.stats ?? null;
  const memories: Memory[] = dmQuery.data?.mem.memories ?? EMPTY_MEMORIES;
  const audit: AuditItem[] = dmQuery.data?.aud.audit ?? EMPTY_AUDIT;
  const injections: Injection[] = dmQuery.data?.inj.injections ?? EMPTY_INJECTIONS;
  const loading = dmQuery.isPending;
  const error = dmQuery.error ? friendlyError(dmQuery.error, '决策与记忆数据加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['admin', 'decision-memory'] }),
    [queryClient],
  );

  const act = async (id: string, fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(id);
    try {
      await fn();
      toast.success(okMsg);
      setEditing(''); setEditingMemory(''); setConfirmDelete('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '操作失败，请稍后重试'));
    } finally {
      setBusy('');
    }
  };

  const sweep = () => act('sweep', async () => {
    const r = await decisionMemoryFetch<{ checked: number; verified: number;
      falsified: number; data_not_connected: number }>(
      '/api/admin/decisions/backfill-sweep', { method: 'POST' });
    toast.success(`到期回填完成：检查 ${r.checked} 条，验证 ${r.verified}、`
      + `证伪 ${r.falsified}、数据未连接 ${r.data_not_connected}（诚实保持待观察）`);
  }, '到期回填已完成');

  const legacy = () => act('legacy', async () => {
    const r = await decisionMemoryFetch<{ summary: { total_rows: number;
      linked_run_rows: number; link_rate: number | null } }>(
      '/api/admin/decisions/backfill-legacy', { method: 'POST' });
    toast.success(`存量链接回填：共 ${r.summary.total_rows} 行，已链来源运行 `
      + `${r.summary.linked_run_rows} 行（${r.summary.link_rate != null
        ? `${Math.round(r.summary.link_rate * 100)}%` : '—'}），歧义未猜测`);
  }, '存量回填已完成');

  const ownerMigration = (dryRun: boolean) => act(
    dryRun ? 'owner-dry' : 'owner-run', async () => {
      const r = await decisionMemoryFetch<OwnerMigrationReport>(
        '/api/admin/decisions/owner-migration',
        { method: 'POST', body: JSON.stringify({ dry_run: dryRun }) });
      setOwnerReport(r);
    }, dryRun ? 'owner 迁移预览已生成（未落库）' : 'owner 键迁移已执行，双读校验见报告');

  return (
    <PageShell kicker="DECISION MEMORY" subtitle="决策记忆闭环治理：审批通过的写决策全登记，观察窗口到期按经营数据回填验证；已验证且未过期的经验才供后续任务反哺，证伪与过期经验零注入。记忆为上下文非证据。"
      title="决策与记忆"
      description="决策记忆闭环治理：审批通过的写决策全登记，观察窗口到期按经营数据回填验证；已验证且未过期的经验才供后续任务反哺，证伪与过期经验零注入。记忆为上下文非证据。"
      breadcrumb={['管理后台', 'AI 管理', '决策与记忆']}
      workflow="决策登记 → 结果回填 → 经验验证 → 反哺"
      extra={(
        <>
          <Button variant="outline" size="sm" onClick={() => void sweep()} disabled={busy === 'sweep'}>
            {busy === 'sweep' ? <Loader2 className="h-4 w-4 animate-spin" /> : <Scale className="h-4 w-4" />}
            到期结果回填
          </Button>
          <Button variant="outline" size="sm" onClick={() => void legacy()} disabled={busy === 'legacy'}>
            {busy === 'legacy' ? <Loader2 className="h-4 w-4 animate-spin" /> : <History className="h-4 w-4" />}
            存量链接回填
          </Button>
          <Button variant="ghost" size="icon" onClick={() => void load()} aria-label="刷新">
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
          </Button>
        </>
      )}
    >
      {error && (
        <Card className="border-destructive/40">
          <CardContent className="flex items-center gap-2 py-4 text-sm text-destructive">
            <TriangleAlert className="h-4 w-4" /> {error}
          </CardContent>
        </Card>
      )}

      {stats && (
        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
          <MetricCard title="决策登记率" value={stats.registration_rate != null
            ? `${Math.round(stats.registration_rate * 100)}%` : '暂无批准'}
            hint={`已登记 ${stats.registered_decisions} / 已批准审批 ${stats.approved_approvals}`} />
          <MetricCard title="登记失败" value={String(stats.registration_failures)}
            hint="失败隔离计数，不阻塞审批执行" />
          <MetricCard title="已验证经验" value={String(stats.by_status['已验证'] ?? 0)}
            hint="未过期者供后续反哺（带出处）" />
          <MetricCard title="待观察" value={String(stats.by_status['待观察'] ?? 0)}
            hint="观察窗口到期自动回填对账" />
        </div>
      )}
      {stats && <p className="text-xs text-muted-foreground">{stats.note}</p>}
      {stats && (
        <div className="flex flex-wrap items-center gap-2 bx-card px-4 py-2.5 text-sm">
          <span className="font-medium">决策状态分布</span>
          {(['待观察', '已验证', '已证伪', '已过期'] as const).map((label) => (
            <Badge key={label} variant={label === '已验证' ? 'success'
              : label === '已证伪' ? 'destructive'
              : label === '待观察' ? 'warning' : 'muted'}>
              {label} {stats.by_status[label] ?? 0}
            </Badge>
          ))}
          <span className="text-muted-foreground">
            仅已验证且未过期经验反哺注入，证伪/过期零注入；本页已注入 {injections.length} 轮
          </span>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {([['decisions', '决策记录'], ['memories', '商家记忆'], ['injections', '注入记录'], ['owner', 'owner 键统一'], ['audit', '审计留痕']] as const)
          .map(([key, label]) => (
            <Button key={key} size="sm" variant={tab === key ? 'default' : 'outline'}
              onClick={() => setTab(key)}>
              {key === 'memories' && <Brain className="h-4 w-4" />}
              {key === 'injections' && <Sparkles className="h-4 w-4" />}
              {key === 'owner' && <Users className="h-4 w-4" />}
              {label}
            </Button>
          ))}
        {tab === 'decisions' && (
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}
            className="h-9 rounded-md border bg-background px-2 text-sm" aria-label="按状态筛选">
            <option value="">全部状态</option>
            <option value="pending_observation">待观察</option>
            <option value="verified">已验证</option>
            <option value="falsified">已证伪</option>
            <option value="expired">已过期</option>
          </select>
        )}
      </div>

      {tab === 'decisions' && (
        decisions.length === 0 && !loading ? (
          <EmptyState title="暂无决策记录"
            description="审批通过的写决策（选品/上架/客服等，含免审批自动批准）会自动登记到这里，并跟踪实际结果验证经验。" />
        ) : (
          <div className="space-y-3">
            {decisions.map((d) => (
              <Card key={d.decision_id}>
                <CardHeader className="pb-2">
                  <CardTitle className="flex flex-wrap items-center gap-2 text-base">
                    {d.title}
                    <Badge variant="info">{d.scene_label}</Badge>
                    <Badge variant={STATUS_VARIANT[d.status] ?? 'muted'}>{d.status_label}</Badge>
                    {d.approval.mode === 'auto' && <Badge variant="warning">免审批自动批准</Badge>}
                    {d.superseded_by && <Badge variant="muted">已被新决策取代</Badge>}
                  </CardTitle>
                  <CardDescription>
                    出处：运行 {shortId(d.run_id)} · 草稿 {shortId(d.artifact_id)} · 审批 {shortId(d.approval_id)}
                    {d.evidence_ids.length > 0 && ` · 证据 ${d.evidence_ids.length} 条`}
                    {' · '}批准人 {d.approval.decided_by || '—'}（{d.approval.mode_label || '人工批准'}）
                    {' · '}登记于 {fmtDate(d.created_at)}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-2 text-sm">
                  {d.hypothesis && <p><span className="text-muted-foreground">假设：</span>{d.hypothesis}</p>}
                  {d.action_summary && <p><span className="text-muted-foreground">动作：</span>{d.action_summary}</p>}
                  <div className="flex flex-wrap gap-x-6 gap-y-1">
                    {Object.entries(d.expected_metrics).map(([k, v]) => (
                      <span key={k}>{METRIC_LABELS[k] ?? k}：<strong>{fmtMetric(k, v)}</strong></span>
                    ))}
                    {Object.keys(d.expected_metrics).length === 0 && (
                      <span className="text-muted-foreground">未登记预期指标（草稿未给出，回填时无法判定验证/证伪）</span>
                    )}
                  </div>
                  <p className="flex flex-wrap items-center gap-x-4 text-muted-foreground">
                    <span className="inline-flex items-center gap-1">
                      <CalendarClock className="h-4 w-4" />
                      观察窗口 {d.observation_window_days ?? '—'} 天（至 {fmtDate(d.observe_until)}）
                    </span>
                    <span>经验有效期至 {fmtDate(d.valid_until)}</span>
                    {d.attribution_confidence != null && (
                      <span>归因置信度 {Math.round(d.attribution_confidence * 100)}%</span>
                    )}
                  </p>
                  {d.actual_result && (
                    <div className="bx-card p-5">
                      <p className="font-medium">实际结果
                        {d.actual_result.data_status === 'connected' && '（销售记录聚合）'}
                        {d.actual_result.data_status === 'manual' && '（人工录入）'}
                        {(d.actual_result.data_status === 'not_connected'
                          || d.actual_result.data_status === 'no_data') && '（数据未连接）'}
                      </p>
                      {d.actual_result.note && (
                        <p className="text-muted-foreground">{d.actual_result.note}</p>
                      )}
                      <div className="mt-1 flex flex-wrap gap-x-6 gap-y-1">
                        {d.actual_result.units != null && <span>实际销量：<strong>{d.actual_result.units} 件</strong></span>}
                        {d.actual_result.revenue != null && <span>实际营收：<strong>{d.actual_result.revenue} 元</strong></span>}
                        {d.actual_result.margin_rate != null && (
                          <span>实际毛利率：<strong>{(d.actual_result.margin_rate * 100).toFixed(1)}%</strong></span>
                        )}
                        {d.actual_result.profit != null && <span>实际利润：<strong>{d.actual_result.profit} 元</strong></span>}
                        {d.actual_result.matched_records != null && (
                          <span className="text-muted-foreground">销售记录 {d.actual_result.matched_records} 条</span>
                        )}
                      </div>
                      {(d.actual_result.checks ?? []).map((ch) => (
                        <p key={ch.metric} className="mt-1 flex items-center gap-1.5">
                          {ch.passed
                            ? <CheckCircle2 className="h-4 w-4 text-success" />
                            : <XCircle className="h-4 w-4 text-destructive" />}
                          {ch.metric}对账：预期 {ch.expected}，实际 {ch.actual}
                          （{ch.basis}）→ {ch.passed ? '达标' : '未达标'}
                        </p>
                      ))}
                    </div>
                  )}
                  {d.lesson && <p><span className="text-muted-foreground">经验教训：</span>{d.lesson}</p>}

                  {editing === d.decision_id ? (
                    <div className="space-y-2 bx-card p-5">
                      <label className="block text-xs text-muted-foreground">假设（纠正）
                        <Input value={editHypothesis} onChange={(e) => setEditHypothesis(e.target.value)} />
                      </label>
                      <label className="block text-xs text-muted-foreground">经验教训（纠正）
                        <Input value={editLesson} onChange={(e) => setEditLesson(e.target.value)}
                          placeholder="如：夏季上架饮水机销量达预期，可复用" />
                      </label>
                      <div className="flex gap-2">
                        <Button size="sm" disabled={busy === d.decision_id}
                          onClick={() => void act(d.decision_id, () => decisionMemoryFetch(
                            `/api/admin/decisions/${d.decision_id}`,
                            { method: 'PUT', body: JSON.stringify({
                              hypothesis: editHypothesis, lesson: editLesson }) }),
                            '决策已纠正，审计已留痕')}>
                          保存纠正
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => setEditing('')}>取消</Button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-2 pt-1">
                      <Button size="sm" variant="outline" disabled={busy === d.decision_id}
                        onClick={() => void act(d.decision_id, () => decisionMemoryFetch(
                          `/api/admin/decisions/${d.decision_id}/backfill`,
                          { method: 'POST', body: JSON.stringify({}) }),
                          '结果回填已完成（数据未连接时诚实保持待观察）')}>
                        <Scale className="h-4 w-4" /> 回填实际结果
                      </Button>
                      <Button size="sm" variant="outline"
                        onClick={() => {
                          setEditing(d.decision_id);
                          setEditLesson(d.lesson); setEditHypothesis(d.hypothesis);
                        }}>
                        <Pencil className="h-4 w-4" /> 纠正
                      </Button>
                      {confirmDelete === d.decision_id ? (
                        <>
                          <Button size="sm" variant="destructive" disabled={busy === d.decision_id}
                            onClick={() => void act(d.decision_id, () => decisionMemoryFetch(
                              `/api/admin/decisions/${d.decision_id}`,
                              { method: 'DELETE' }), '决策已删除（软删，审计保留）')}>
                            确认删除
                          </Button>
                          <Button size="sm" variant="outline"
                            onClick={() => setConfirmDelete('')}>取消</Button>
                        </>
                      ) : (
                        <Button size="sm" variant="ghost"
                          onClick={() => setConfirmDelete(d.decision_id)}>
                          <Trash2 className="h-4 w-4" /> 删除
                        </Button>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
        )
      )}

      {tab === 'memories' && (
        memories.length === 0 && !loading ? (
          <EmptyState title="暂无商家记忆"
            description="任务终结沉淀与商家录入的类目/成本/偏好/决策/否决/结论记忆会出现在这里，可纠正或删除。" />
        ) : (
          <div className="space-y-3">
            {memories.map((m) => (
              <Card key={m.id}>
                <CardContent className="space-y-2 py-4 text-sm">
                  <p className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">{m.category_label}</Badge>
                    <Badge variant={m.status === 'active' ? 'success' : 'muted'}>
                      {m.status === 'active' ? '生效中' : m.status === 'disabled' ? '已停用' : m.status}
                    </Badge>
                    <span className="font-medium">{m.content}</span>
                  </p>
                  <p className="text-muted-foreground">
                    出处：{m.source_run_id ? `来源运行 ${shortId(m.source_run_id)}` : '商家录入/纠正'}
                    {m.confidence != null && ` · 置信度 ${Math.round(m.confidence * 100)}%`}
                    {m.basis && ` · 依据：${m.basis}`}
                    {' · '}{fmtDate(m.created_at)}
                  </p>
                  {editingMemory === m.id ? (
                    <div className="flex gap-2">
                      <Input value={editMemoryText} className="flex-1"
                        onChange={(e) => setEditMemoryText(e.target.value)} />
                      <Button size="sm" disabled={busy === m.id}
                        onClick={() => void act(m.id, () => decisionMemoryFetch(
                          `/api/admin/agent/memories/${m.id}`,
                          { method: 'PUT', body: JSON.stringify({
                            content: editMemoryText }) }),
                          '记忆已纠正，审计已留痕')}>
                        保存
                      </Button>
                      <Button size="sm" variant="outline"
                        onClick={() => setEditingMemory('')}>取消</Button>
                    </div>
                  ) : (
                    <div className="flex gap-2">
                      <Button size="sm" variant="outline"
                        onClick={() => {
                          setEditingMemory(m.id); setEditMemoryText(m.content);
                        }}>
                        <Pencil className="h-4 w-4" /> 纠正
                      </Button>
                      {confirmDelete === m.id ? (
                        <>
                          <Button size="sm" variant="destructive" disabled={busy === m.id}
                            onClick={() => void act(m.id, () => decisionMemoryFetch(
                              `/api/admin/agent/memories/${m.id}`,
                              { method: 'DELETE' }), '记忆已删除，审计已留痕')}>
                            确认删除
                          </Button>
                          <Button size="sm" variant="outline"
                            onClick={() => setConfirmDelete('')}>取消</Button>
                        </>
                      ) : (
                        <Button size="sm" variant="ghost"
                          onClick={() => setConfirmDelete(m.id)}>
                          <Trash2 className="h-4 w-4" /> 删除
                        </Button>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
        )
      )}

      {tab === 'injections' && (
        injections.length === 0 && !loading ? (
          <EmptyState title="暂无注入记录"
            description="新任务开始时，已验证且未过期的历史决策经验会作为「历史决策参考（非证据）」注入上下文，每轮注入在此留痕可追溯。" />
        ) : (
          <div className="space-y-3">
            {injections.map((inj) => (
              <Card key={inj.injection_id} className="bg-card">
                <CardContent className="space-y-2 py-4 text-sm">
                  <p className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">注入 {inj.count} 条经验</Badge>
                    <span className="font-medium">{inj.goal_excerpt || '（无目标摘录）'}</span>
                  </p>
                  <p className="text-muted-foreground">
                    运行 {shortId(inj.run_id)} · {fmtDate(inj.created_at)}
                    {' · '}历史决策参考（非证据），结论仍须真实数据源取证
                  </p>
                  {inj.items.map((it) => (
                    <p key={it.decision_id} className="flex flex-wrap items-center gap-2">
                      <Badge variant="success">{it.scene_label}·{it.status_label}</Badge>
                      <span>{it.title}</span>
                      {it.attribution_confidence != null && (
                        <span className="text-muted-foreground">
                          置信度 {Math.round(it.attribution_confidence * 100)}%
                        </span>
                      )}
                      <span className="text-muted-foreground">
                        有效期至 {fmtDate(it.valid_until)}
                      </span>
                      {it.flags.map((f) => (
                        <Badge key={f} variant="warning">{f}</Badge>
                      ))}
                      <span className="text-muted-foreground">
                        出处决策 {shortId(it.decision_id)}
                        {it.provenance.run_id && ` · 来源运行 ${shortId(it.provenance.run_id)}`}
                      </span>
                    </p>
                  ))}
                </CardContent>
              </Card>
            ))}
          </div>
        )
      )}

      {tab === 'owner' && (
        <Card className="bg-card">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">owner 键统一（users.id）</CardTitle>
            <CardDescription>
              记忆/决策 owner 三口径（users.id / username / operator 缺省）统一为
              users.id：username 映射、operator 归默认商家、未知文本保留原值防串户；
              成本配置/打法/案例补 owner_id，存量归默认商家。先预览再执行，
              执行逐行快照可按批次回滚，双读校验计数一致才算通过。
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={busy === 'owner-dry'}
                onClick={() => void ownerMigration(true)}>
                {busy === 'owner-dry' && <Loader2 className="h-4 w-4 animate-spin" />}
                预览迁移（不落库）
              </Button>
              <Button size="sm" disabled={busy === 'owner-run'}
                onClick={() => void ownerMigration(false)}>
                {busy === 'owner-run' && <Loader2 className="h-4 w-4 animate-spin" />}
                执行迁移
              </Button>
            </div>
            {ownerReport && (
              <div className="space-y-2 bx-card p-5">
                <p>
                  {ownerReport.dry_run ? '预览' : '已执行'}：待改写/已改写{' '}
                  <strong>{ownerReport.rewritten ?? ownerReport.total_to_rewrite}</strong> 行
                  {ownerReport.default_merchant_id
                    && ` · 默认商家 users.id=${ownerReport.default_merchant_id}`}
                  {ownerReport.batch_id && ` · 批次 ${ownerReport.batch_id}（可回滚）`}
                </p>
                {ownerReport.tables.map((t) => (
                  <p key={t.table} className="text-muted-foreground">
                    {t.table}：扫描 {t.scanned} 行，改写 {t.to_rewrite} 行
                    {t.unmapped.length > 0
                      && `，未映射 ${t.unmapped.map((u) => `${u.owner}×${u.rows}`).join('、')}（保留原值防串户）`}
                  </p>
                ))}
                {ownerReport.dual_read_check && (
                  <p>双读校验：{ownerReport.dual_read_check.status === 'pass'
                    ? '通过（迁移前后每商家行数一致）'
                    : ownerReport.dual_read_check.note}</p>
                )}
                <p className="text-muted-foreground">{ownerReport.note}</p>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {tab === 'audit' && (
        audit.length === 0 && !loading ? (
          <EmptyState title="暂无审计记录"
            description="决策登记、结果回填、纠正、删除、过期失效与存量回填都会在这里留痕。" />
        ) : (
          <Card>
            <CardContent className="space-y-2 py-4 text-sm">
              {audit.map((a) => (
                <p key={a.id} className="flex flex-wrap items-center gap-2">
                  <Badge variant="muted">{AUDIT_LABELS[a.action] ?? a.action}</Badge>
                  <span>操作者 {a.actor || '系统'}</span>
                  {a.decision_id && (
                    <span className="text-muted-foreground">决策 {shortId(a.decision_id)}</span>
                  )}
                  <span className="text-muted-foreground">{fmtDate(a.created_at)}</span>
                </p>
              ))}
            </CardContent>
          </Card>
        )
      )}
    </PageShell>
  );
}
