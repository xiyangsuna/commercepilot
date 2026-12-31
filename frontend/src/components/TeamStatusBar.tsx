// 团队状态条（Agent-first 升级）：状态来自统一运行列表，
// 「正在执行 / 等待人工 / 今日活动」分开标注，不把今日活动标成正在工作。
// 统一服务不可用时回退旧团队汇总接口，保持真实数据口径。
import { useCallback, useEffect, useState } from 'react';
import { Bot, CircleAlert, History, Loader2, RefreshCw } from 'lucide-react';
import { friendlyError, listRuns } from '../api';
import { teamOverviewResponse } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import AnimatedNumber from './AnimatedNumber';
import { useLiveEvent } from '../live/hooks';
import { ACTIVE_RUN_STATUSES, WAITING_RUN_STATUSES } from './agent/RunList';
import { isToday } from './agent/statusMeta';
import { roleLabel } from './agent/PlanView';

export interface TeamStatusBarProps {
  /** 跳转：route 为 'agent'（Agent 工作台）。 */
  onNavigate: (route: string) => void;
  className?: string;
}

interface StatusSummary {
  running: { goal: string; role: string; step: string }[];
  waitingCount: number;
  todayActivity: number;
  source: 'runs' | 'legacy';
  legacyOnline?: number | null;
  legacyPending?: number | null;
}

type Raw = Record<string, unknown>;
const asRaw = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {});
const firstNum = (...vs: unknown[]): number | null => { for (const v of vs) { if (typeof v === 'number' && Number.isFinite(v)) return v; } return null; };

async function loadLegacySummary(): Promise<StatusSummary> {
  const resp = await teamOverviewResponse();
  if (!resp.ok) throw new Error('legacy overview unavailable');
  const raw = asRaw(await resp.json());
  const summary = asRaw(raw.summary ?? raw.totals ?? raw.stats);
  const running = (Array.isArray(raw.running) ? (raw.running as Raw[]) : []).map((r) => ({
    goal: typeof r.task === 'string' ? r.task : '',
    role: typeof r.agent === 'string' ? r.agent : 'Agent',
    step: typeof r.current_tool === 'string' ? r.current_tool : '',
  }));
  return {
    running,
    waitingCount: firstNum(summary.pending_total, summary.pending_approvals) ?? 0,
    todayActivity: firstNum(summary.today_completed_runs, summary.today_completed) ?? 0,
    source: 'legacy',
    legacyOnline: firstNum(summary.on_duty, summary.online_agents),
    legacyPending: firstNum(summary.pending_total, summary.pending_approvals),
  };
}

export default function TeamStatusBar({ onNavigate, className }: TeamStatusBarProps) {
  const [summary, setSummary] = useState<StatusSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const { items } = await listRuns({ limit: 50 });
      if (!items.length) {
        // 统一运行暂无记录（过渡期）：回退旧汇总，避免把旧活动误报为零。
        try {
          const legacy = await loadLegacySummary();
          if (legacy.running.length || legacy.waitingCount || legacy.todayActivity) {
            setSummary(legacy);
            return;
          }
        } catch { /* 旧汇总也不可用时按统一口径展示零 */ }
      }
      setSummary({
        running: items
          .filter((i) => ACTIVE_RUN_STATUSES.includes(i.run_status))
          .map((i) => ({ goal: i.goal, role: i.current_role ?? '', step: i.current_step ?? '' })),
        waitingCount: items.filter((i) => WAITING_RUN_STATUSES.includes(i.run_status)).length,
        todayActivity: items.filter((i) => isToday(i.updated_at ?? i.created_at)).length,
        source: 'runs',
      });
    } catch {
      try {
        setSummary(await loadLegacySummary());
      } catch (err) {
        setError(friendlyError(err, '团队状态暂时不可用'));
        setSummary(null);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useLiveEvent('approvals.count_changed', () => { void load(); });
  useLiveEvent('agent.progress', () => { void load(); });
  useEffect(() => {
    const onPending = () => { void load(); };
    window.addEventListener('cp:pending-changed', onPending);
    return () => window.removeEventListener('cp:pending-changed', onPending);
  }, [load]);

  return (
    <Card className={cn('border-info-border bg-info-subtle', className)}>
      <CardContent className="flex flex-wrap items-center gap-x-5 gap-y-2 p-3.5">
        <span className="inline-flex items-center gap-2 text-sm font-semibold">
          <span className="relative grid h-8 w-8 place-items-center rounded-lg bg-info-subtle text-accent-foreground">
            <Bot className="h-4 w-4" />
            {summary && summary.running.length > 0 && <span className="live-breath absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-success" />}
          </span>
          Agent 团队
        </span>

        {loading && !summary ? (
          <span className="inline-flex items-center gap-3" role="status" aria-label="正在汇总团队状态">
            <Skeleton className="h-4 w-24" /><Skeleton className="h-4 w-24" /><Skeleton className="h-4 w-20" />
          </span>
        ) : error && !summary ? (
          <span className="text-sm text-muted-foreground">{error}，不影响今日行动的其余数据。</span>
        ) : summary ? (
          <>
            <span className="inline-flex items-center gap-1.5 text-sm">
              <Loader2 className={cn('h-4 w-4', summary.running.length ? 'animate-spin text-primary' : 'text-muted-foreground')} />
              正在执行 <strong className="tabular-nums"><AnimatedNumber value={summary.running.length} /></strong>
            </span>
            <span className="inline-flex items-center gap-1.5 text-sm">
              <CircleAlert className={cn('h-4 w-4', summary.waitingCount ? 'text-warning' : 'text-muted-foreground')} />
              等待人工 <strong className={cn('tabular-nums', summary.waitingCount ? 'text-warning' : undefined)}><AnimatedNumber value={summary.waitingCount} /></strong>
              {summary.waitingCount > 0 && <Badge variant="warning">需处理</Badge>}
            </span>
            <span className="inline-flex items-center gap-1.5 text-sm">
              <History className="h-4 w-4 text-muted-foreground" />
              今日活动 <strong className="tabular-nums"><AnimatedNumber value={summary.todayActivity} /></strong>
              <span className="text-[11px] text-muted-foreground">（含已完成，不等于正在工作）</span>
            </span>
            {summary.source === 'legacy' && (
              <span className="text-[11px] text-muted-foreground">口径：旧团队汇总（统一运行服务恢复后自动切换）</span>
            )}
          </>
        ) : null}

        {summary && summary.running.length > 0 && (
          <span className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 text-xs text-accent-foreground">
            {summary.running.slice(0, 3).map((task, i) => (
              <span key={`${task.role}-${i}`} className="inline-flex min-w-0 items-center gap-1.5">
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                进行中：<strong>{roleLabel(task.role)}</strong>
                <span className="truncate">{task.step ? `${task.step} · ` : ''}{task.goal}</span>
              </span>
            ))}
            {summary.running.length > 3 && <span className="text-muted-foreground">另有 {summary.running.length - 3} 个运行中任务</span>}
          </span>
        )}

        <span className="ml-auto inline-flex items-center gap-2">
          {error && <Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 重试</Button>}
          <Button size="sm" onClick={() => onNavigate('agent')}>进入 Agent 工作台 →</Button>
        </span>
      </CardContent>
    </Card>
  );
}
