// 工作台首页（阶段 A 新增入口）：打开运营端第一屏先看闭环待办——
// 待审批数（与导航角标同源，由 App 传入）、真实样本进度与 D+7/D+14 回填提醒。
// 样本数据走现有 api.realStoreDashboard（管理端接口）：运营端无权限/未接通时
// 明示占位，绝不展示模拟数字（口径与仓库「真实空状态」一致）。
import { useEffect, useState } from 'react';
import { CalendarClock, ClipboardCheck, Inbox, RotateCcw } from 'lucide-react';
import { api, type RealStoreDashboard } from '../api';
import type { RouteKey } from '../shells/navigation';
import { Button } from '@/components/ui/button';
import { MetricCard, SectionCard } from './shared';

function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? '样本不足' : `${Math.round(v * 100)}%`;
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
  /** 待审批售后工单数，与交易中心角标同源。 */
  pendingTickets: number;
  onNavigate: (key: RouteKey) => void;
}) {
  const [dash, setDash] = useState<RealStoreDashboard | null>(null);
  const [dashFailed, setDashFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void api.realStoreDashboard()
      .then((d) => { if (!cancelled) setDash(d); })
      .catch(() => { if (!cancelled) setDashFailed(true); });
    return () => { cancelled = true; };
  }, []);

  const protocol = dash?.protocol;
  const draftTarget = dash ? Number(dash.thresholds.draft_tasks_min ?? NaN) : NaN;

  return (
    <>
      <h1 className="mb-3 flex items-center gap-2 text-xl font-semibold"><ClipboardCheck className="h-5 w-5" /> 工作台首页</h1>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <MetricCard
          title="待我处理"
          value={actionCount + agentWaiting}
          icon={<Inbox className="h-4 w-4" />}
          hint="统一审批 + 历史待批准队列"
          onClick={() => onNavigate('agent-approvals')}
          actionLabel="去处理"
        />
        <MetricCard
          title="售后待处理"
          value={pendingTickets}
          icon={<RotateCcw className="h-4 w-4" />}
          hint="待审批售后工单"
          onClick={() => onNavigate('aftersale')}
          actionLabel="去处理"
        />
        <MetricCard
          title="真实样本进度"
          value={dash ? dash.draft_tasks : '—'}
          suffix={dash && Number.isFinite(draftTarget) ? `/ ${draftTarget}` : undefined}
          icon={<ClipboardCheck className="h-4 w-4" />}
          hint={dash ? `已批准 ${dash.approved_tasks} · 已使用 ${dash.used_tasks} · 已回填 ${dash.backfilled_tasks}` : undefined}
          noData={!dash}
          onClick={() => onNavigate('loop-center')}
          actionLabel="看闭环"
        />
        <MetricCard
          title="回填率"
          value={protocol ? pct(protocol.backfill_rate) : '—'}
          icon={<CalendarClock className="h-4 w-4" />}
          hint={protocol ? `跳过登记 ${protocol.skipped_tasks} · 严重逃逸 ${protocol.severe_escapes}` : undefined}
          noData={!protocol}
          onClick={() => onNavigate('loop-center')}
          actionLabel="看闭环"
        />
      </div>

      <div className="mt-4">
        <SectionCard
          title="D+7 / D+14 回填提醒"
          description="真实闭环观察窗（T0 为首个样本实际发布时间）"
          extra={<Button size="sm" variant="outline" onClick={() => onNavigate('loop-center')}>打开真实闭环 →</Button>}
        >
          {dashFailed ? (
            <p className="text-sm text-muted-foreground">
              真实闭环看板为管理端数据（admin-only 接口），当前账号未接通，未展示任何数字。
              样本登记、审批与回填请在管理后台的真实闭环看板查看；接通后此处自动呈现。
            </p>
          ) : !dash ? (
            <p className="text-sm text-muted-foreground">正在加载闭环看板…</p>
          ) : !protocol ? (
            <p className="text-sm text-muted-foreground">看板已接通，但未返回观察窗协议字段，回填提醒暂无数据。</p>
          ) : !protocol.window_started ? (
            <p className="text-sm text-muted-foreground">
              观察窗尚未开始：还没有首个真实样本的 T0。先在闭环中心完成首个草稿的登记 → 审批 → 人工发布，D+7 / D+14 到期日会随 T0 自动排定。
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-3 text-sm md:grid-cols-3">
              <div>T0（首个发布时间）<br /><strong>{fmtDay(protocol.t0)}</strong></div>
              <div>D+7 到期<br /><strong>{fmtDay(protocol.d7_due)}</strong> · {dueHint(protocol.d7_due)}</div>
              <div>D+14 到期<br /><strong>{fmtDay(protocol.d14_due)}</strong> · {dueHint(protocol.d14_due)}</div>
            </div>
          )}
        </SectionCard>
      </div>
    </>
  );
}
