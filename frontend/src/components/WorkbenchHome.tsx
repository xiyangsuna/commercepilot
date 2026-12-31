// 工作台首页（批 1 按设计稿 ① 重做，openspec 2026-12-30-frontend-design-refactor-b12）：
// 登录默认落点。第一屏先看闭环待办——待我处理（与导航角标同源，由 App 传入）、
// 售后待处理、真实样本进度（带进度条）、回填率，其次 D+7/D+14 回填提醒、
// 今日待办清单、待审批预览（走既有 getWorkspace 的 waiting_approval，真实数据）。
// 样本数据走现有 api.realStoreDashboard（管理端接口）：运营端无权限/未接通时
// 明示占位，绝不展示模拟数字。状态词只进 pill，不占数据位；数字 tabular-nums。
import { useEffect, useState, type ComponentType, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CalendarClock, ClipboardCheck, FlaskConical, Inbox, Percent, RotateCcw } from 'lucide-react';
import { api, getWorkspace } from '../api';
import type { RouteKey } from '../shells/navigation';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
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

/** KPI 卡（本页专用排版）：标题+状态 pill / 大数字（tabular-nums）/ 副行 / 动作。
 *  换肤试点（规范 4.3）：普通卡 rounded-xl + accent 图标托；首位重点卡 rounded-2xl +
 *  紫边 + shadow-feature 紫影 + primary 实底图标托，数字走 text-kpi。 */
function KpiCard({
  title, value, suffix, pill, hint, onClick, actionLabel, children, icon: Icon, featured = false,
}: {
  title: string;
  value: ReactNode;
  suffix?: string;
  pill?: ReactNode;
  hint?: ReactNode;
  onClick: () => void;
  actionLabel: string;
  children?: ReactNode;
  icon?: ComponentType<{ className?: string }>;
  featured?: boolean;
}) {
  return (
    <div className={cn(
      'flex flex-col p-5 transition-all duration-200 hover:-translate-y-0.5',
      featured ? 'bx-card-feature' : 'bx-card',
    )}>
      <div className="flex items-center justify-between gap-2">
        {Icon && (
          <span className={cn(
            'h-9 w-9',
            featured
              ? 'grid shrink-0 place-items-center rounded-xl bg-primary text-primary-foreground'
              : 'bx-icon-tile',
          )}>
            <Icon className="h-5 w-5" />
          </span>
        )}
        {pill && <span className="shrink-0">{pill}</span>}
      </div>
      {/* 卡名整行独占（窄卡下与图标/状态 pill 同行必截断，改上下两行：图标+pill 行 → 卡名行 → 大数字） */}
      <p className="mt-3 truncate text-sm font-medium text-muted-foreground">{title}</p>
      <div className={cn('tnum mt-1.5 leading-none', featured ? 'text-kpi font-extrabold' : 'text-kpi font-bold')}>
        {value}
        {suffix && <span className="ml-1 text-sm font-medium text-muted-foreground">{suffix}</span>}
      </div>
      {children}
      <div className="mt-auto border-t pt-3">
        <p className="text-xs leading-5 text-muted-foreground">{hint}</p>
        <div className="mt-1 flex justify-end">
          <Button size="sm" variant="ghost" className="shrink-0 whitespace-nowrap px-1.5 text-primary" onClick={onClick}>{actionLabel} →</Button>
        </div>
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
  // 批 6：聚合拉取改 react-query（与闭环中心共享 ['real-store','dashboard'] 缓存，数字同源）。
  const dashQuery = useQuery({
    queryKey: ['real-store', 'dashboard'],
    queryFn: () => api.realStoreDashboard(),
  });
  const dash = dashQuery.data ?? null;
  const dashFailed = dashQuery.isError;
  const previewQuery = useQuery({
    queryKey: ['agent', 'workspace'],
    queryFn: () => getWorkspace(),
  });
  const preview = previewQuery.data ? previewQuery.data.waiting_approval.slice(0, 3) : null;
  const previewFailed = previewQuery.isError;
  // 骨架延迟 300ms 出现防闪烁（设计稿动效规范）；数据先到则永不显示。
  const [showSkeleton, setShowSkeleton] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => setShowSkeleton(true), 300);
    return () => window.clearTimeout(t);
  }, []);

  const total = actionCount + agentWaiting;
  const protocol = dash?.protocol;
  const draftTarget = dash ? Number(dash.thresholds.draft_tasks_min ?? NaN) : NaN;
  const draftPct = dash && Number.isFinite(draftTarget) && draftTarget > 0
    ? Math.min(100, Math.round((dash.draft_tasks / draftTarget) * 100))
    : 0;
  const dashLoading = !dash && !dashFailed;

  return (
    <div className="space-y-8">
      {/* 页头（banxian 口径）：英文 kicker + text-display-lg H1，渐变字仅此一处 */}
      <div>
        <p className="bx-kicker">Workbench</p>
        <h1 className="mt-2 flex items-center gap-2 text-display-lg font-bold"><ClipboardCheck className="h-7 w-7 text-primary" /> 工作台<span className="gradient-text">首页</span></h1>
        <p className="mt-2 text-body text-muted-foreground">先清待审批，再看闭环走到哪——本页数字与导航角标同源，样本数据来自真实闭环看板。</p>
      </div>

      <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
        <KpiCard
          featured
          icon={ClipboardCheck}
          title="待我处理"
          value={<span className="tnum">{total}</span>}
          pill={total > 0 ? <Badge variant="danger">待处理</Badge> : <Badge variant="success">今日已清空</Badge>}
          hint={`统一审批 ${agentWaiting} · 历史队列 ${actionCount}`}
          onClick={() => onNavigate('agent-approvals')}
          actionLabel="去审批"
        />
        <KpiCard
          icon={RotateCcw}
          title="售后待处理"
          value={<span className="tnum">{pendingTickets}</span>}
          pill={pendingTickets > 0 ? <Badge variant="danger">待处理</Badge> : <Badge variant="success">无积压</Badge>}
          hint="待审批售后工单"
          onClick={() => onNavigate('aftersale')}
          actionLabel="去处理"
        />
        {dashLoading && showSkeleton ? (
          <div className="bx-card p-6">
            <Skeleton className="h-3.5 w-20" />
            <Skeleton className="mt-2.5 h-6 w-16" />
            <Skeleton className="mt-3 h-2 w-full" />
            <Skeleton className="mt-3 h-3 w-3/4" />
          </div>
        ) : (
          <KpiCard
            icon={FlaskConical}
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
          <div className="bx-card p-6">
            <Skeleton className="h-3.5 w-14" />
            <Skeleton className="mt-2.5 h-6 w-12" />
            <Skeleton className="mt-3 h-3 w-2/3" />
          </div>
        ) : (
          <KpiCard
            icon={Percent}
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

      <div className="grid gap-6 xl:grid-cols-2">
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
            <div className="rounded-2xl border border-dashed p-6 text-sm">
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

      <div>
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
    </div>
  );
}
