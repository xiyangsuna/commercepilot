import { useCallback, useEffect, useState } from 'react';
import { Bot, CircleAlert, ListChecks, Loader2, RefreshCw, Users } from 'lucide-react';
import { fmtElapsed } from '../api-rc';
import { API_BASE, friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import AnimatedNumber from './AnimatedNumber';
import { useLiveEvent } from '../live/hooks';

// ============================================================
// 今日运营驾驶舱顶部团队状态条（domain-team-center-ui）
// 展示在岗 Agent 数 / 今日完成 / 待批准（数据 GET /api/team/overview
// 汇总），点击跳转团队中心。接口未就绪时显示「团队状态暂不可用」
// 并保留跳转入口，不阻塞驾驶舱其余内容。错误经 friendlyError。
//
// 用法（协调者接线）：
//   <TeamStatusBar onNavigate={(route) => navigate(route as RouteKey)} />
//   放在 Overview 的 PageShell children 顶部（KPI 区之前）。
// ============================================================

export interface TeamStatusBarProps {
  /** 跳转团队中心：route 恒为 'team'。 */
  onNavigate: (route: string) => void;
  className?: string;
}

interface RunningLine {
  agent: string;
  currentTool: string;
  task: string;
  elapsedSeconds: number | null;
}

interface StatusSummary {
  onlineAgents: number | null;
  totalAgents: number | null;
  todayCompleted: number | null;
  pendingApprovals: number | null;
  pendingBreakdown: string;
  running: RunningLine[];
  asOf: string;
}

type Raw = Record<string, unknown>;
const asRaw = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {});
const asStr = (v: unknown, d = ''): string => (typeof v === 'string' ? v : v == null ? d : String(v));
const firstNum = (...vs: unknown[]): number | null => { for (const v of vs) { if (typeof v === 'number' && Number.isFinite(v)) return v; } return null; };

function normalizeSummary(rawIn: unknown): StatusSummary {
  const raw = asRaw(rawIn);
  const summary = asRaw(raw.summary ?? raw.totals ?? raw.stats);
  const agents = Array.isArray(raw.agents) ? (raw.agents as Raw[]) : Array.isArray(raw.items) ? (raw.items as Raw[]) : [];
  // 后端 agent.status 为对象 {state,...}，取 state 判断在岗。
  const agentState = (a: Raw) => asStr(asRaw(a.status).state, asStr(a.status ?? a.state ?? ''));
  const onlineFromAgents = agents.length
    ? agents.filter((a) => ['running', 'busy', 'working', 'online', 'active', 'awaiting_approval'].includes(agentState(a))).length
    : null;
  const pendingFromAgents = agents.length && agents.every((a) => firstNum(a.pending_approvals, a.pending_count) != null)
    ? agents.reduce((sum, a) => sum + (firstNum(a.pending_approvals, a.pending_count) ?? 0), 0)
    : null;
  const running = (Array.isArray(raw.running) ? (raw.running as Raw[]) : []).map((r) => ({
    agent: asStr(r.agent, 'Agent'),
    currentTool: asStr(r.current_tool, '执行中'),
    task: asStr(r.task),
    elapsedSeconds: typeof r.elapsed_seconds === 'number' ? r.elapsed_seconds : null,
  }));
  return {
    // 后端 summary 键名：on_duty / today_completed_runs / pending_total。
    onlineAgents: firstNum(summary.on_duty, summary.online_agents, summary.active_agents, summary.online, raw.online_agents) ?? onlineFromAgents,
    totalAgents: firstNum(summary.total_agents, summary.agent_count) ?? (agents.length ? agents.length : null),
    todayCompleted: firstNum(summary.today_completed_runs, summary.today_completed, summary.completed_today, summary.completed, raw.today_completed),
    pendingApprovals: firstNum(summary.pending_total, summary.pending_approvals, summary.pending_approval_count, summary.awaiting_approval, raw.pending_approvals) ?? pendingFromAgents,
    pendingBreakdown: (() => { const labels: Record<string, string> = { Support: '客服草稿', Selector: '调价提议', Listing: '流水线审批门', Supervisor: '团队运行' }; const parts = agents.map((a) => { const n = firstNum(a.pending_approvals, a.pending_count) ?? 0; return n > 0 ? `${labels[asStr(a.id)] ?? asStr(a.id)} ${n}` : ''; }).filter(Boolean); return parts.length ? `（${parts.join(' · ')}）` : ''; })(),
    running,
    asOf: asStr(raw.generated_at),
  };
}

class StatusFetchError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = 'StatusFetchError';
    this.status = status;
  }
}

export default function TeamStatusBar({ onNavigate, className }: TeamStatusBarProps) {
  const [summary, setSummary] = useState<StatusSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notReady, setNotReady] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    setNotReady(false);
    try {
      let resp: Response;
      try {
        resp = await fetch(`${API_BASE}/api/team/overview`, { credentials: 'include' });
      } catch (networkError) {
        console.warn('[team-status] network error:', networkError);
        throw new StatusFetchError('网络连接不稳定');
      }
      if (!resp.ok) {
        console.warn('[team-status] request failed:', resp.status);
        throw new StatusFetchError('团队状态加载失败', resp.status);
      }
      setSummary(normalizeSummary(await resp.json()));
    } catch (err) {
      if (err instanceof StatusFetchError && err.status === 404) setNotReady(true);
      else setError(friendlyError(err, '团队状态暂时不可用'));
      setSummary(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useLiveEvent('approvals.count_changed', () => { void load(); });
  useEffect(() => {
    const onPending = () => { void load(); };
    window.addEventListener('cp:pending-changed', onPending);
    return () => window.removeEventListener('cp:pending-changed', onPending);
  }, [load]);
  useLiveEvent('agent.progress', () => { void load(); });

  const goTeam = () => onNavigate('team');

  return (
    <Card className={cn('border-blue-100 bg-blue-50/40', className)}>
      <CardContent className="flex flex-wrap items-center gap-x-5 gap-y-2 p-3.5">
        <span className="inline-flex items-center gap-2 text-sm font-semibold">
          <span className="relative grid h-8 w-8 place-items-center rounded-lg bg-blue-100 text-blue-700"><Bot className="h-4 w-4" />{summary && summary.running.length > 0 && <span className="live-breath absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-emerald-500" />}</span>
          Agent 团队
        </span>

        {loading ? (
          <span className="inline-flex items-center gap-3" role="status" aria-label="正在汇总团队状态">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-4 w-20" />
          </span>
        ) : notReady || error ? (
          <span className="text-sm text-muted-foreground">
            {notReady ? '团队状态暂时不可用，恢复后这里会显示在岗与待批准汇总。' : `${error}，不影响今日行动的其余数据。`}
          </span>
        ) : summary ? (
          <>
            <span className="inline-flex items-center gap-1.5 text-sm">
              <Users className="h-4 w-4 text-muted-foreground" />
              在岗 <strong className="tabular-nums">{summary.onlineAgents != null ? <AnimatedNumber value={summary.onlineAgents} /> : '—'}</strong>
              {summary.totalAgents != null && <span className="text-muted-foreground">/ {summary.totalAgents}</span>}
            </span>
            <span className="inline-flex items-center gap-1.5 text-sm">
              <ListChecks className="h-4 w-4 text-emerald-600" />
              今日完成 <strong className="tabular-nums">{summary.todayCompleted != null ? <AnimatedNumber value={summary.todayCompleted} /> : '—'}</strong>
            </span>
            <span className="inline-flex items-center gap-1.5 text-sm">
              <CircleAlert className={cn('h-4 w-4', summary.pendingApprovals ? 'text-amber-600' : 'text-muted-foreground')} />
              待批准 <strong className={cn('tabular-nums', summary.pendingApprovals ? 'text-amber-600' : undefined)}>{summary.pendingApprovals != null ? <AnimatedNumber value={summary.pendingApprovals} /> : '—'}</strong>
              {summary.pendingApprovals != null && summary.pendingApprovals > 0 && <Badge variant="warning">需处理</Badge>}
              {summary.pendingBreakdown && <span className="text-xs text-muted-foreground">{summary.pendingBreakdown}</span>}
            </span>
            <span className="text-[11px] text-muted-foreground">
              口径：今日（上海时区业务日）团队运行/分析链/选品链汇总 · 来源：团队运行汇总{summary.asOf ? ` · 截至 ${summary.asOf.slice(0, 19).replace('T', ' ')}` : ''}
            </span>
          </>
        ) : null}

        {summary && summary.running.length > 0 && (
          <span className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 text-xs text-blue-800">
            {summary.running.slice(0, 3).map((task, i) => (
              <span key={`${task.agent}-${i}`} className="inline-flex min-w-0 items-center gap-1.5">
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
                进行中：<strong>{task.agent}</strong>
                <span className="truncate">{task.currentTool}{task.task ? ` · ${task.task}` : ''}</span>
                <span className="shrink-0 text-muted-foreground">{task.elapsedSeconds == null ? '耗时未知' : `已耗时 ${fmtElapsed(task.elapsedSeconds)}`}</span>
              </span>
            ))}
            {summary.running.length > 3 && <span className="text-muted-foreground">另有 {summary.running.length - 3} 个运行中任务</span>}
          </span>
        )}

        <span className="ml-auto inline-flex items-center gap-2">
          {(notReady || error) && (
            <Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 重试</Button>
          )}
          <Button size="sm" onClick={goTeam}>进入团队中心 →</Button>
        </span>
      </CardContent>
    </Card>
  );
}
