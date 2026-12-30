// 工作台首页（批 1 按设计稿 ① 重做，openspec 2026-12-30-frontend-design-refactor-b12）：
// 登录默认落点。第一屏先看闭环待办——待我处理（与导航角标同源，由 App 传入）、
// 售后待处理、真实样本进度（带进度条）、回填率，其次 D+7/D+14 回填提醒、
// 今日待办清单、待审批预览（走既有 getWorkspace 的 waiting_approval，真实数据）。
// 样本数据走现有 api.realStoreDashboard（管理端接口）：运营端无权限/未接通时
// 明示占位，绝不展示模拟数字。状态词只进 pill，不占数据位；数字 tabular-nums。
import { useEffect, useState, type ReactNode } from 'react';
import { CalendarClock, ClipboardCheck, Inbox, RotateCcw } from 'lucide-react';
import { api, getWorkspace, type RealStoreDashboard } from '../api';
import type { AgentRunListItem } from '../types';
import type { RouteKey } from '../shells/navigation';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { Skeleton } from '@/components/ui/skeleton';
import { SectionCard } from './shared';

function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`;
}

/** 到期日相对今天的人话（由 due 日期与当前时间推导，仅呈现不改数据）。 */
function dueHint(iso?: string | null): string {
  if (!iso) return '未排定';
  const due = new Date(iso);
  if (Number.isNaN(due.getTime())) return iso;
  const days = Math.ceil((due.getTime() - Date.now()) / 86400000);
  if (days > 0) return `还剩 ${days} 天`;
  if (days === 0) return '今日到期';
  return `已过 ${-days} 天`;
}

function fmtDay(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
}

function fmtTimeShort(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

/** KPI 卡（本页专用排版）：标题+状态 pill / 大数字（tabular-nums）/ 副行 / 动作。 */
function KpiCard({
  title, value, suffix, pill, hint, onClick, actionLabel, children,
}: {
  title: string;
  value: ReactNode;
  suffix?: string;
  pill?: ReactNode;
  hint?: ReactNode;
  onClick: () => void;
  actionLabel: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col rounded-lg border bg-card p-3 shadow-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] text-muted-foreground">{title}</span>
        {pill}
      </div>
      <div className="tnum mt-1.5 text-2xl font-bold leading-none">
        {value}
        {suffix && <span className="ml-1 text-sm font-medium text-muted-foreground">{suffix}</span>}
      </div>
      {children}
      <div className="mt-auto flex items-end justify-between gap-2 pt-2">
        <span className="min-w-0 text-xs leading-5 text-muted-foreground">{hint}</span>
        <Button size="sm" variant="ghost" className="shrink-0 px-1.5 text-primary" onClick={onClick}>{actionLabel} →</Button>
      </div>
    </div>
  );
}

export default function WorkbenchHome({
  actionCount,
  agentWaiting,
  pendingTickets,
  onNavigate,
}: {
  /** 历史队列待处理数（工单/提案/连接器/旧运行），与 App 导航角标同源。 */
  actionCount: number;
  /** 统一 Agent 等待数（等待补充 + 等待批准），与 App 导航角标同源。 */
  agentWaiting: number;
  /** 待审批售后工单数，与导航角标同源。 */
  pendingTickets: number;
  onNavigate: (key: RouteKey) => void;
}) {
  const [dash, setDash] = useState<RealStoreDashboard | null>(null);
  const [dashFailed, setDashFailed] = useState(false);
  const [preview, setPreview] = useState<AgentRunListItem[] | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);
  // 骨架延迟 300ms 出现防闪烁（设计稿动效规范）；数据先到则永不显示。
  const [showSkeleton, setShowSkeleton] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => setShowSkeleton(true), 300);
    return () => window.clearTimeout(t);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void api.realStoreDashboard()
      .then((d) => { if (!cancelled) setDash(d); })
      .catch(() => { if (!cancelled) setDashFailed(true); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void getWorkspace()
      .then((ws) => { if (!cancelled) setPreview(ws.waiting_approval.slice(0, 3)); })
      .catch(() => { if (!cancelled) setPreviewFailed(true); });
    return () => { cancelled = true; };
  }, []);

  const total = actionCount + agentWaiting;
  const protocol = dash?.protocol;
  const draftTarget = dash ? Number(dash.thresholds.draft_tasks_min ?? NaN) : NaN;
  const draftPct = dash && Number.isFinite(draftTarget) && draftTarget > 0
    ? Math.min(100, Math.round((dash.draft_tasks / draftTarget) * 100))
    : 0;
  const dashLoading = !dash && !dashFailed;

  return (
    <>
      <h1 className="mb-1 flex items-center gap-2 text-xl font-semibold"><ClipboardCheck className="h-5 w-5" /> 工作台首页</h1>
      <p className="mb-4 text-[13px] text-muted-foreground">先清待审批，再看闭环走到哪——本页数字与导航角标同源，样本数据来自真实闭环看板。</p>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <KpiCard
          title="待我处理"
          value={<span className="tnum">{total}</span>}
          pill={total > 0 ? <Badge variant="danger">待处理</Badge> : <Badge variant="success">今日已清空</Badge>}
          hint={`统一审批 ${agentWaiting} · 历史队列 ${actionCount}`}
          onClick={() => onNavigate('agent-approvals')}
          actionLabel="去审批"
        />
        <KpiCard
          title="售后待处理"
          value={<span className="tnum">{pendingTickets}</span>}
          pill={pendingTickets > 0 ? <Badge variant="danger">待处理</Badge> : <Badge variant="success">无积压</Badge>}
          hint="待审批售后工单"
          onClick={() => onNavigate('aftersale')}
          actionLabel="去处理"
        />
        {dashLoading && showSkeleton ? (
          <div className="rounded-lg border bg-card p-3 shadow-xs">
            <Skeleton className="h-3.5 w-20" />
            <Skeleton className="mt-2.5 h-6 w-16" />
            <Skeleton className="mt-3 h-2 w-full" />
            <Skeleton className="mt-3 h-3 w-3/4" />
          </div>
        ) : (
          <KpiCard
            title="真实样本进度"
            value={dash ? <span className="tnum">{dash.draft_tasks}</span> : '—'}
            suffix={dash && Number.isFinite(draftTarget) ? `/ ${draftTarget}` : undefined}
            pill={dashFailed
              ? <Badge variant="muted">未接通</Badge>
              : dash && dash.draft_tasks === 0
                ? <Badge variant="warning">未开始</Badge>
                : undefined}
            hint={dash
              ? `已批准 ${dash.approved_tasks} · 已使用 ${dash.used_tasks} · 已回填 ${dash.backfilled_tasks}`
              : dashFailed ? '管理端数据未接通' : '正在加载…'}
            onClick={() => onNavigate('loop-center')}
            actionLabel="看闭环"
          >
            {dash && Number.isFinite(draftTarget) && (
              <Progress value={draftPct} className="mt-2.5 h-1.5" aria-label={`样本进度 ${dash.draft_tasks}/${draftTarget}`} />
            )}
          </KpiCard>
        )}
        {dashLoading && showSkeleton ? (
          <div className="rounded-lg border bg-card p-3 shadow-xs">
            <Skeleton className="h-3.5 w-14" />
            <Skeleton className="mt-2.5 h-6 w-12" />
            <Skeleton className="mt-3 h-3 w-2/3" />
          </div>
        ) : (
          <KpiCard
            title="回填率"
            value={protocol ? pct(protocol.backfill_rate) : '—'}
            pill={protocol && protocol.backfill_rate === null
              ? <Badge variant="muted">样本不足</Badge>
              : undefined}
            hint={protocol
              ? `跳过登记 ${protocol.skipped_tasks} · 严重逃逸 ${protocol.severe_escapes}`
              : dashFailed ? '管理端数据未接通' : '正在加载…'}
            onClick={() => onNavigate('loop-center')}
            actionLabel="看闭环"
          />
        )}
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <SectionCard
          title="D+7 / D+14 回填提醒"
          description="真实闭环观察窗（T0 为首个样本实际发布时间）"
          extra={<Button size="sm" variant="outline" onClick={() => onNavigate('loop-center')}>打开闭环中心 →</Button>}
        >
          {dashFailed ? (
            <p className="text-sm leading-6 text-muted-foreground">
              真实闭环看板为管理端数据（admin-only 接口），当前账号未接通，未展示任何数字。
              样本登记、审批与回填请在管理后台的真实闭环看板查看；接通后此处自动呈现。
            </p>
          ) : !dash ? (
            showSkeleton ? <Skeleton className="h-4 w-2/3" /> : <p className="text-sm text-muted-foreground">正在加载闭环看板…</p>
          ) : !protocol ? (
            <p className="text-sm leading-6 text-muted-foreground">看板已接通，但未返回观察窗协议字段，回填提醒暂无数据。</p>
          ) : !protocol.window_started ? (
            <p className="text-sm leading-6 text-muted-foreground">
              观察窗尚未开始：还没有首个真实样本的 T0。先在闭环中心完成首个草稿的
              登记 → 审批 → 人工发布，D+7 / D+14 到期日会随 T0 自动排定并出现在这里。
            </p>
          ) : (
            <div className="grid grid-cols-3 gap-3 text-sm">
              <div>T0（首个发布时间）<br /><strong className="tnum">{fmtDay(protocol.t0)}</strong></div>
              <div>D+7 到期<br /><strong className="tnum">{fmtDay(protocol.d7_due)}</strong> · {dueHint(protocol.d7_due)}</div>
              <div>D+14 到期<br /><strong className="tnum">{fmtDay(protocol.d14_due)}</strong> · {dueHint(protocol.d14_due)}</div>
            </div>
          )}
        </SectionCard>

        <SectionCard title="今日待办" description="按积压顺序排列，点条目直达处理页">
          {total === 0 && pendingTickets === 0 ? (
            <div className="rounded-lg border border-dashed p-4 text-sm">
              <p className="font-medium">今天没有待处理事项</p>
              <p className="mt-1 leading-6 text-muted-foreground">新草稿提交审批后会出现在这里。先去登记首个真实样本，把闭环跑起来。</p>
              <div className="mt-3 flex gap-2">
                <Button size="sm" onClick={() => onNavigate('loop-center')}>去登记样本</Button>
                <Button size="sm" variant="outline" onClick={() => onNavigate('selection')}>打开生产工坊</Button>
              </div>
            </div>
          ) : (
            <ul className="divide-y">
              {total > 0 && (
                <li>
                  <button type="button" className="flex w-full items-center gap-3 py-2.5 text-left" onClick={() => onNavigate('agent-approvals')}>
                    <Inbox className="h-4 w-4 shrink-0 text-muted-foreground" />
                    <span className="flex-1 text-sm">审批待处理事项</span>
                    <Badge variant="danger" className="tnum">{total} 项</Badge>
                  </button>
                </li>
              )}
              {pendingTickets > 0 && (
                <li>
                  <button type="button" className="flex w-full items-center gap-3 py-2.5 text-left" onClick={() => onNavigate('aftersale')}>
                    <RotateCcw className="h-4 w-4 shrink-0 text-muted-foreground" />
                    <span className="flex-1 text-sm">核对售后工单</span>
                    <Badge variant="danger" className="tnum">{pendingTickets} 项</Badge>
                  </button>
                </li>
              )}
              <li>
                <button type="button" className="flex w-full items-center gap-3 py-2.5 text-left" onClick={() => onNavigate('loop-center')}>
                  <CalendarClock className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="flex-1 text-sm">{dash && dash.draft_tasks > 0 ? '查看闭环进度与回填' : '登记首个真实样本'}</span>
                  <span className="text-xs text-muted-foreground">闭环第一步</span>
                </button>
              </li>
            </ul>
          )}
        </SectionCard>
      </div>

      <div className="mt-4">
        <SectionCard
          title="待审批预览"
          description="统一审批队列最新 3 条（真实数据），逐项处理在审批中心"
          extra={<Button size="sm" variant="outline" onClick={() => onNavigate('agent-approvals')}>进入审批中心</Button>}
        >
          {previewFailed ? (
            <p className="text-sm leading-6 text-muted-foreground">
              统一审批队列暂时没拉到（服务未接通或无权限），预览不可用；待审批总数以上方角标同源计数为准，可点「进入审批中心」重试。
            </p>
          ) : preview === null ? (
            showSkeleton ? (
              <div className="space-y-2.5">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-4 w-full" />)}</div>
            ) : <p className="text-sm text-muted-foreground">正在加载待审批队列…</p>
          ) : preview.length === 0 ? (
            <p className="text-sm leading-6 text-muted-foreground">暂无等待批准的运行。Agent 产出草稿后会先进入审批中心等你逐项批准，不会直接对外执行。</p>
          ) : (
            <ul className="divide-y">
              {preview.map((run) => (
                <li key={run.run_id} className="flex items-center gap-3 py-2.5 text-sm">
                  <span className="min-w-0 flex-1 truncate font-medium">{run.goal || run.task_id}</span>
                  {run.domain && <Badge variant="secondary">{run.domain}</Badge>}
                  <span className="tnum shrink-0 text-xs text-muted-foreground">{fmtTimeShort(run.created_at)}</span>
                  <Badge variant="warning">待审批</Badge>
                  <Button size="sm" variant="ghost" className="shrink-0 px-1.5 text-primary" onClick={() => onNavigate('agent-approvals')}>审批 →</Button>
                </li>
              ))}
            </ul>
          )}
        </SectionCard>
      </div>
    </>
  );
}
