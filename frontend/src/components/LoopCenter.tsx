// 真实闭环中心（批 2 按设计稿 ③ 升级，openspec 2026-12-30-frontend-design-refactor-b12）：
// 真实店铺最小闭环的运营端只读一级页。叙事顺序：KPI（进度图形化）→ 时间线
// （T0 → D+7 → D+14，我在哪一步）→ 退出检查（差什么，状态色三态）→ 样本任务。
// 数据走现有 api.realStoreDashboard / realStoreTasks（管理端接口，与管理后台
// RealStoreLoopAdmin 同源）；登记/审批/使用/回填等写操作仍在管理端完成，
// 本页不新增任何写路径。接口未接通（无权限/离线）时明示空状态，不展示模拟数据。
// 状态词只进 pill、不占数据位；缺失值用灰色虚线占位，与真实数值明确区分。
// 注：LoopRoundsView 是自主循环单次运行的轮次视图（由 AnalysisStudio 以
// LoopRunData 挂载），没有独立页面的数据入口，故本页不强行挂载它。
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpenCheck, CalendarClock, ChevronDown, Coins, ExternalLink } from 'lucide-react';
import { api } from '../api';
import { openAdmin } from '../auth';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { Skeleton } from '@/components/ui/skeleton';
import { EmptyState, SectionCard, fmtTime } from './shared';
import { cn } from '@/lib/utils';

const GRADE_LABEL: Record<string, string> = {
  direct: '直接通过', minor: '小改', major: '大改', rejected: '否决',
};
const STATUS_LABEL: Record<string, string> = {
  draft: '待审批', approved: '已批准未使用', used: '已实际使用',
  backfilled: '已回填', rejected: '已否决', skipped: '已跳过(登记原因)',
};

function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`;
}

function fmtDay(iso?: string | null): string {
  if (!iso) return '随 T0 排定';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
}

/** 退出检查状态 pill：达标/未达标/样本不足三态，状态词只出现在这里。 */
function CheckPill({ pass }: { pass: boolean | null }) {
  if (pass === null) return <Badge variant="muted">样本不足</Badge>;
  return pass ? <Badge variant="success">达标</Badge> : <Badge variant="danger">未达标</Badge>;
}

/** 数值/门槛列：缺失值灰色虚线占位，与真实值同位不同貌。 */
function CheckValue({ value, threshold }: { value: number | null; threshold: number }) {
  return (
    <span className="tnum whitespace-nowrap text-[13px]">
      {value === null
        ? <span className="text-muted-foreground/50">———</span>
        : <span className="font-medium">{Number.isInteger(value) ? value : Math.round(value * 100) / 100}</span>}
      <span className="text-muted-foreground"> / {threshold}</span>
    </span>
  );
}

export default function LoopCenter() {
  // 批 6：拉取改 react-query；dashboard 与工作台首页共享 ['real-store','dashboard'] 缓存（数字同源）。
  const dashQuery = useQuery({
    queryKey: ['real-store', 'dashboard'],
    queryFn: () => api.realStoreDashboard(),
  });
  const tasksQuery = useQuery({
    queryKey: ['real-store', 'tasks'],
    queryFn: () => api.realStoreTasks(),
  });
  const dash = dashQuery.data ?? null;
  const tasks = tasksQuery.data?.tasks ?? [];
  const failed = dashQuery.isError || tasksQuery.isError;
  const loaded = !dashQuery.isPending && !tasksQuery.isPending;
  const load = () => { void dashQuery.refetch(); void tasksQuery.refetch(); };
  const [showSkeleton, setShowSkeleton] = useState(false);
  const [definitionOpen, setDefinitionOpen] = useState(false);
  const [ledgerView, setLedgerView] = useState<'evidence' | 'cost' | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => setShowSkeleton(true), 300);
    return () => window.clearTimeout(t);
  }, []);

  const protocol = dash?.protocol;
  const th = dash?.thresholds;
  const num = (v: number | string | undefined) => (typeof v === 'number' ? v : Number(v));
  const draftTarget = th ? num(th.draft_tasks_min) : NaN;
  const usedTarget = th ? num(th.used_min) : NaN;
  const checks = protocol?.exit_checks ?? [];
  const failCount = checks.filter((c) => c.pass === false).length;
  const naCount = checks.filter((c) => c.pass === null).length;

  return (
    <>
      <p className="bx-kicker">Loop Center</p>
      <div className="mb-1 mt-2 flex flex-wrap items-center gap-2">
        <h1 className="flex items-center gap-2 text-display font-bold"><CalendarClock className="h-6 w-6 text-primary" /> 闭环中心</h1>
        <Badge variant="secondary">运营端只读视图</Badge>
        {protocol && (protocol.exit_ready
          ? <Badge variant="success">退出判定：全部达标</Badge>
          : <Badge variant="danger">退出判定：未达标</Badge>)}
      </div>
      <p className="mb-8 flex flex-wrap items-center gap-x-3 gap-y-1 text-body text-muted-foreground">
        <span>草稿登记 → 逐项审批 → 人工发布后使用登记 → D+7 / D+14 回填。登记与回填在管理后台完成。</span>
        <Button size="sm" onClick={() => openAdmin('overview')}>去管理后台登记样本 <ExternalLink className="h-3.5 w-3.5" /></Button>
        <Button size="sm" variant={ledgerView === 'evidence' ? 'default' : 'outline'} onClick={() => setLedgerView((v) => (v === 'evidence' ? null : 'evidence'))}><BookOpenCheck className="h-3.5 w-3.5" /> 证据账本</Button>
        <Button size="sm" variant={ledgerView === 'cost' ? 'default' : 'outline'} onClick={() => setLedgerView((v) => (v === 'cost' ? null : 'cost'))}><Coins className="h-3.5 w-3.5" /> 成本账本</Button>
      </p>

      {!loaded ? (
        showSkeleton ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="bx-card p-5"><Skeleton className="h-3.5 w-16" /><Skeleton className="mt-2.5 h-6 w-14" /><Skeleton className="mt-3 h-2 w-full" /></div>
              ))}
            </div>
            <Skeleton className="h-28 w-full" />
          </div>
        ) : <p className="text-sm text-muted-foreground">正在加载闭环看板…</p>
      ) : failed || !dash ? (
        <EmptyState
          title="闭环看板未接通"
          description="真实闭环看板为管理端数据（admin-only 接口），当前账号无权限或后端未连接，未展示任何模拟数字。接通后此处自动呈现真实样本数据。"
          action={<Button size="sm" variant="outline" onClick={() => load()}>重试</Button>}
        />
      ) : (
        <div className="space-y-8">
          {ledgerView && (
            <SectionCard
              title={ledgerView === 'evidence' ? '证据账本（闭环中心二级）' : '成本账本（闭环中心二级）'}
              description={ledgerView === 'evidence'
                ? '证据完整度与样本状态在本页内查看；逐条证据明细与登记在管理端决策记忆中维护。'
                : '成本口径与样本任务同源（credits）；逐条成本明细在管理端总览中维护。'}
              extra={<Button size="sm" variant="outline" onClick={() => openAdmin(ledgerView === 'evidence' ? 'decision-memory' : 'overview')}>管理端完整账本 <ExternalLink className="h-3.5 w-3.5" /></Button>}
            >
              {ledgerView === 'evidence' ? (
                <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
                  <div><p className="text-[13px] text-muted-foreground">证据完整的使用记录</p><p className="tnum mt-2 text-kpi font-extrabold">{protocol ? protocol.used_with_evidence : '—'}<span className="ml-1 text-sm font-medium text-muted-foreground">/ 使用 {dash.used_tasks}</span></p></div>
                  <div><p className="text-[13px] text-muted-foreground">已回填样本</p><p className="tnum mt-2 text-kpi font-extrabold">{dash.backfilled_tasks}</p></div>
                  <div><p className="text-[13px] text-muted-foreground">回填率</p><p className="tnum mt-2 text-kpi font-extrabold">{pct(protocol?.backfill_rate)}</p></div>
                  <div><p className="text-[13px] text-muted-foreground">严重逃逸</p><p className="tnum mt-2 text-kpi font-extrabold">{protocol?.severe_escapes ?? '—'}</p></div>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
                  <div><p className="text-[13px] text-muted-foreground">单次成本中位（credits）</p><p className="tnum mt-2 text-kpi font-extrabold">{dash.credits_median ?? '—'}</p></div>
                  <div><p className="text-[13px] text-muted-foreground">单次成本 P90（credits）</p><p className="tnum mt-2 text-kpi font-extrabold">{dash.credits_p90 ?? '—'}</p></div>
                  <div><p className="text-[13px] text-muted-foreground">批次总成本（credits）</p><p className="tnum mt-2 text-kpi font-extrabold">{dash.credits_total}</p></div>
                  <div><p className="text-[13px] text-muted-foreground">节省时间中位（分钟）</p><p className="tnum mt-2 text-kpi font-extrabold">{dash.saved_minutes_median ?? '—'}</p></div>
                </div>
              )}
            </SectionCard>
          )}

          <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
            <div className="bx-card-feature p-5">
              <p className="text-[13px] text-muted-foreground">草稿任务</p>
              <p className="tnum mt-2 text-kpi font-extrabold leading-none">{dash.draft_tasks}<span className="ml-1 text-sm font-medium text-muted-foreground">/ {Number.isFinite(draftTarget) ? draftTarget : '—'}</span></p>
              {Number.isFinite(draftTarget) && draftTarget > 0 && (
                <Progress value={Math.min(100, (dash.draft_tasks / draftTarget) * 100)} className="mt-2.5 h-1.5" aria-label="草稿样本量进度" />
              )}
              <p className="mt-2 text-xs text-muted-foreground">退出门：{Number.isFinite(draftTarget) ? draftTarget : '—'} 个连续合格草稿</p>
            </div>
            <div className="bx-card p-5">
              <p className="text-[13px] text-muted-foreground">实际使用</p>
              <p className="tnum mt-2 text-kpi font-extrabold leading-none">{dash.used_tasks}<span className="ml-1 text-sm font-medium text-muted-foreground">/ {Number.isFinite(usedTarget) ? usedTarget : '—'}</span></p>
              {Number.isFinite(usedTarget) && usedTarget > 0 && (
                <Progress value={Math.min(100, (dash.used_tasks / usedTarget) * 100)} className="mt-2.5 h-1.5" aria-label="实际使用进度" />
              )}
              <p className="mt-2 text-xs text-muted-foreground">证据完整的使用记录 {protocol ? protocol.used_with_evidence : '—'} 条</p>
            </div>
            <div className="bx-card p-5">
              <p className="text-[13px] text-muted-foreground">直接+小改率</p>
              <p className="tnum mt-2 text-kpi font-extrabold leading-none">{pct(dash.direct_minor_rate)}</p>
              <p className="mt-2 text-xs text-muted-foreground">已批准 {dash.approved_tasks} · 中位修改占比 {dash.median_diff_ratio === null ? '—' : pct(dash.median_diff_ratio)}</p>
            </div>
            <div className="bx-card p-5">
              <div className="flex items-center justify-between gap-2">
                <p className="text-[13px] text-muted-foreground">回填率</p>
                {protocol && protocol.backfill_rate === null && <Badge variant="muted">样本不足</Badge>}
              </div>
              <p className="tnum mt-2 text-kpi font-extrabold leading-none">{pct(protocol?.backfill_rate)}</p>
              <p className="mt-2 text-xs text-muted-foreground">已回填 {dash.backfilled_tasks} · 跳过 {protocol?.skipped_tasks ?? '—'} · 严重逃逸 {protocol?.severe_escapes ?? '—'}</p>
            </div>
          </div>

          {protocol && (
            <SectionCard title="闭环时间线" description="观察窗自首个样本实际发布（T0）起算">
              <ol className="flex flex-col gap-4 md:flex-row md:gap-0">
                {[
                  { label: 'T0 · 首个样本发布', date: protocol.t0, state: protocol.window_started ? 'done' as const : 'todo' as const, hint: protocol.window_started ? fmtTime(protocol.t0) : '在审批中心批准首个草稿并人工发布后自动落点' },
                  { label: 'D+7 · 第一次回填', date: protocol.d7_due, state: protocol.window_started ? 'next' as const : 'todo' as const, hint: protocol.window_started ? `${fmtDay(protocol.d7_due)} 到期，到期前 1 天在工作台首页提醒` : '随 T0 自动排定日期' },
                  { label: 'D+14 · 第二次回填 + 分层结论', date: protocol.d14_due, state: protocol.window_started ? 'next' as const : 'todo' as const, hint: protocol.window_started ? `${fmtDay(protocol.d14_due)} 到期；回填率须 100% 才出结论，无外部证据时结论只到「流程可用」` : '随 T0 自动排定日期' },
                ].map((node, i) => (
                  <li key={node.label} className="relative flex-1 md:pr-6">
                    {i < 2 && <span className="absolute left-[7px] top-5 h-[calc(100%-12px)] w-px bg-border md:left-4 md:top-[7px] md:h-px md:w-[calc(100%-16px)]" aria-hidden />}
                    <div className="relative flex gap-3 md:block">
                      <span className={cn('mt-0.5 h-[15px] w-[15px] shrink-0 rounded-full border-2 md:mb-2',
                        node.state === 'done' ? 'border-success bg-success' : node.state === 'next' ? 'border-warning bg-warning/20' : 'border-muted-foreground/40 bg-background')} />
                      <div>
                        <p className="text-sm font-medium">{node.label}</p>
                        <p className="mt-0.5 text-xs leading-5 text-muted-foreground">{node.hint}</p>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </SectionCard>
          )}

          {checks.length > 0 && (
            <SectionCard
              title={`退出检查 · ${checks.length} 项`}
              description={`阈值口径：${String(th?.label ?? '默认·待确认')}`}
              extra={(
                <span className="flex gap-1.5">
                  {failCount > 0 && <Badge variant="danger" className="tnum">{failCount} 项未达标</Badge>}
                  {naCount > 0 && <Badge variant="muted" className="tnum">{naCount} 项样本不足</Badge>}
                  {failCount === 0 && naCount === 0 && <Badge variant="success">全部达标</Badge>}
                </span>
              )}
            >
              <div className="overflow-hidden rounded-lg border">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-muted/50 text-left text-xs text-muted-foreground">
                      <th className="px-3 py-2 font-medium">检查项</th>
                      <th className="hidden px-3 py-2 font-medium md:table-cell">进度</th>
                      <th className="px-3 py-2 text-right font-medium">当前 / 门槛</th>
                      <th className="px-3 py-2 text-right font-medium">状态</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {checks.map((c) => (
                      <tr key={c.key} className="h-9">
                        <td className="px-3 py-1.5">{c.label}</td>
                        <td className="hidden px-3 py-1.5 md:table-cell">
                          {c.value !== null && c.threshold > 0
                            ? <Progress value={Math.min(100, (c.value / c.threshold) * 100)} className="h-1.5 w-28" indicatorClassName={c.pass ? 'bg-success' : 'bg-destructive'} />
                            : <span className="text-muted-foreground/50">———</span>}
                        </td>
                        <td className="px-3 py-1.5 text-right"><CheckValue value={c.value} threshold={c.threshold} /></td>
                        <td className="px-3 py-1.5 text-right"><CheckPill pass={c.pass} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {protocol && (
                <div className="mt-3 text-[13px] leading-6 text-muted-foreground">
                  <p className={definitionOpen ? undefined : 'line-clamp-1'}>{protocol.sample_definition}；跳过 {protocol.skipped_tasks} · 严重逃逸 {protocol.severe_escapes} · 证据完整使用 {protocol.used_with_evidence}。登记口径：全部真实草稿入账，跳过/否决登记原因并披露，不只挑成功样本。</p>
                  <button type="button" className="mt-1 inline-flex items-center gap-1 text-primary" onClick={() => setDefinitionOpen((v) => !v)} aria-expanded={definitionOpen}>
                    {definitionOpen ? '收起' : '展开全文'} <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', definitionOpen && 'rotate-180')} />
                  </button>
                </div>
              )}
            </SectionCard>
          )}

          <SectionCard title={`样本任务（${tasks.length}）`}>
            {tasks.length === 0 ? (
              <div className="rounded-lg border border-dashed p-4 text-sm">
                <p className="font-medium">暂无登记的样本任务</p>
                <p className="mt-1 leading-6 text-muted-foreground">首个样本从管理后台真实闭环看板登记开始，登记后这里会出现进度与回填状态。</p>
                <Button size="sm" className="mt-3" onClick={() => openAdmin('overview')}>去登记首个样本</Button>
              </div>
            ) : (
              <ul className="divide-y">
                {tasks.map((t) => (
                  <li key={t.task_id} className="py-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{t.title || t.product || t.task_id}</span>
                      <Badge variant="secondary">{STATUS_LABEL[t.status] ?? t.status}</Badge>
                      {t.grade && <Badge variant="outline">{GRADE_LABEL[t.grade] ?? t.grade}</Badge>}
                      <span className="text-muted-foreground">{t.surface} · {t.task_type}</span>
                      {t.credits !== null && <span className="tnum text-muted-foreground">{t.credits} credits</span>}
                    </div>
                    <div className="mt-1 text-muted-foreground">
                      登记 {fmtTime(t.created_at)}
                      {t.used_at && <> · 使用 {fmtTime(t.used_at)}{t.used_location ? ` @ ${t.used_location}` : ''}</>}
                      {t.outcome_note && <> · 结果：{t.outcome_note}</>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </SectionCard>
        </div>
      )}
    </>
  );
}
