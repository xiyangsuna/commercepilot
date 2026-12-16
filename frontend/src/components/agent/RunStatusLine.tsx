// 单行状态呼吸行（P0-2）：等待永远有名字——在做什么、等了多久、计划几分之几、按什么键能停。
// 结构移植自 openai/codex 的 StatusIndicatorWidget（Apache-2.0，codex-rs/tui/src/status_indicator_widget.rs，
// 核对提交 1d81b7db0f9f5e63556f922043a321676a1ae1a7，2026-12-16）：
// 单行 = 活动标题 + 已耗时 + 中断提示 + 内联上下文；任一时刻恰好一个进度信号（本行），
// 流内不再另放转圈行。耗时格式 fmt_elapsed_compact 同源（0s / 1m 00s / 1h 00m 00s）。
// 文案全部由真实事件/快照派生，无事件新鲜度时明示「正在确认运行状态」，禁止假进度。
import { useEffect, useMemo, useState } from 'react';
import { CircleHelp, ShieldAlert } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import type { RunConnectionState } from '../../live';
import { stepProgress, type RunViewState } from './runReducer';
import { executionModeLabel } from './statusMeta';
import { humanToolTitle } from './toolHuman';
import { scrollToQuestionCard } from './QuestionCard';

// 移植自 Codex fmt_elapsed_compact（status_indicator_widget.rs，Apache-2.0）：
// 0s / 59s / 1m 00s / 59m 59s / 1h 00m 00s / 25h 02m 03s。
function fmtElapsed(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m ${String(s % 60).padStart(2, '0')}s`;
}

function useNow(active: boolean): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  return now;
}

export default function RunStatusLine({ state, connectionState, active, onStop, stopping }: {
  state: RunViewState;
  connectionState: RunConnectionState;
  active: boolean;
  onStop?: () => void;
  stopping?: boolean;
}) {
  const snapshot = state.snapshot;
  const runStatus = snapshot?.run_status;
  const progress = useMemo(() => stepProgress(state), [state]);
  const now = useNow(active || connectionState !== 'connected');

  // 断线计时：连接态离开 connected 的时刻起算（真实计时）。
  const [disconnectedSince, setDisconnectedSince] = useState<number | null>(null);
  useEffect(() => {
    if (connectionState !== 'connected') setDisconnectedSince((prev) => prev ?? Date.now());
    else setDisconnectedSince(null);
  }, [connectionState]);

  const planSteps = snapshot?.plan?.steps ?? [];
  const currentStepId = snapshot?.current_step
    ?? planSteps.find((s) => ['running', 'waiting'].includes(state.steps[s.step_id]?.status ?? ''))?.step_id
    ?? null;
  const currentStep = planSteps.find((s) => s.step_id === currentStepId) ?? null;
  const runningTools = Object.values(state.toolCalls).filter((c) => c.status === 'running');
  const runningTool = runningTools.length
    ? runningTools.reduce((a, b) => ((a.startedAt ?? '') > (b.startedAt ?? '') ? a : b))
    : null;
  const pendingApproval = state.approvals.find((a) => a.status === 'pending');

  const runStartMs = useMemo(() => {
    const raw = state.firstEventAt ?? snapshot?.created_at;
    const ms = raw ? new Date(raw).getTime() : NaN;
    return Number.isFinite(ms) ? ms : null;
  }, [state.firstEventAt, snapshot?.created_at]);
  const elapsedSec = runStartMs != null ? (now - runStartMs) / 1000 : null;
  const sinceEventSec = state.lastEventAtMs != null ? (now - state.lastEventAtMs) / 1000 : null;
  const stale = active && connectionState === 'connected' && sinceEventSec != null && sinceEventSec > 15;

  let dotClass = 'bg-muted-foreground/50';
  let text = '';
  let action: { label: string; onClick: () => void } | null = null;

  if (!snapshot) {
    text = '正在恢复运行现场…';
    dotClass = 'live-breath bg-primary';
  } else if (connectionState !== 'connected' && active) {
    const downSec = disconnectedSince != null ? (now - disconnectedSince) / 1000 : 0;
    text = `连接中断，正在重连 · 已断 ${fmtElapsed(downSec)} · 任务仍在后台执行`;
    dotClass = 'live-breath bg-amber-500';
  } else {
    switch (runStatus) {
      case 'queued':
        text = `任务已受理，等待开始执行${elapsedSec != null ? ` · 已等待 ${fmtElapsed(elapsedSec)}` : ''}`;
        dotClass = 'live-breath bg-primary';
        break;
      case 'planning':
        text = `正在理解目标并拆解计划${elapsedSec != null ? ` · 已等待 ${fmtElapsed(elapsedSec)}` : ''}`;
        dotClass = 'live-breath bg-primary';
        break;
      case 'running': {
        if (runningTool) {
          const toolSec = runningTool.startedAt ? (now - new Date(runningTool.startedAt).getTime()) / 1000 : null;
          text = `正在${humanToolTitle(runningTool.tool, runningTool.humanSummary)}${runningTool.progressLabel ? ` · ${runningTool.progressLabel}` : ''}${toolSec != null && Number.isFinite(toolSec) ? ` · 已运行 ${fmtElapsed(toolSec)}` : ''}`;
        } else if (currentStep) {
          text = `正在执行：${currentStep.title || currentStep.step_id}${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        } else if (!state.events.length) {
          text = `任务已受理，等待首个执行事件${elapsedSec != null ? ` · 已等待 ${fmtElapsed(elapsedSec)}` : ''}`;
        } else {
          text = `正在思考与执行${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        }
        if (stale) text += ' · 正在确认运行状态…';
        dotClass = 'live-breath bg-primary';
        break;
      }
      case 'waiting_input':
        text = `等你回答上面的问题${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        dotClass = 'live-breath bg-amber-500';
        if (state.pendingQuestion) action = { label: '去回答', onClick: scrollToQuestionCard };
        break;
      case 'waiting_approval':
        text = `等你批准${pendingApproval ? `：${pendingApproval.title}` : ''}${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        dotClass = 'live-breath bg-amber-500';
        action = {
          label: '去批准',
          onClick: () => document.getElementById('agent-approval-card')?.scrollIntoView({ behavior: 'smooth', block: 'center' }),
        };
        break;
      case 'pausing':
        text = '正在安全边界停下…';
        dotClass = 'live-breath bg-amber-500';
        break;
      case 'paused':
        text = `已暂停 · 已完成 ${progress.done}/${progress.total} 步，可继续执行`;
        break;
      case 'cancelling':
        text = '正在停止，后续动作不会再执行…';
        dotClass = 'live-breath bg-amber-500';
        break;
      case 'cancelled':
        text = `已停止 · 已完成 ${progress.done}/${progress.total} 步 · 成果保留，可继续追问恢复`;
        break;
      case 'completed':
        text = `本轮已完成${elapsedSec != null ? ` · 共用时 ${fmtElapsed(elapsedSec)}` : ''}`;
        dotClass = 'bg-emerald-500';
        break;
      case 'failed':
        text = `本轮失败 · 停在已完成 ${progress.done}/${progress.total} 步，可查看失败原因后重试`;
        dotClass = 'bg-destructive';
        break;
      case 'interrupted':
        text = '本轮已中断 · 已完成部分保留，可继续追问恢复';
        dotClass = 'bg-destructive';
        break;
      default:
        text = '运行状态确认中…';
        dotClass = 'live-breath bg-primary';
    }
  }

  const mode = snapshot?.config_snapshot?.execution_mode ?? null;
  const model = snapshot?.config_snapshot?.model ?? null;

  return (
    <div
      className="flex min-h-9 flex-wrap items-center gap-x-2.5 gap-y-1 rounded-lg border bg-muted/40 px-3 py-1.5 text-[13px]"
      role="status"
      aria-live="polite"
      aria-label={`运行状态：${text}`}
    >
      <span className={cn('h-2 w-2 shrink-0 rounded-full', dotClass)} aria-hidden />
      <span className="min-w-0 flex-1 truncate font-medium">{text}</span>
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="flex shrink-0 items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800 transition-colors hover:bg-amber-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {runStatus === 'waiting_input' ? <CircleHelp className="h-3.5 w-3.5" /> : <ShieldAlert className="h-3.5 w-3.5" />}
          {action.label}
        </button>
      )}
      {progress.total > 0 && (
        <span className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground" aria-label={`计划进度 ${progress.done}/${progress.total}`}>
          <span className="hidden sm:inline">计划 {progress.done}/{progress.total}</span>
          <span className="h-1.5 w-16 overflow-hidden rounded-full bg-muted" aria-hidden>
            <span
              className="block h-full rounded-full bg-primary transition-[width] duration-500"
              style={{ width: `${Math.round((progress.done / progress.total) * 100)}%` }}
            />
          </span>
          {currentStep && active && <span className="hidden max-w-40 truncate md:inline">当前：{currentStep.title || currentStep.step_id}</span>}
        </span>
      )}
      {mode && (
        <Badge variant="outline" className="shrink-0 text-[11px]" title={model ? `模型：${model}` : undefined}>
          {executionModeLabel(mode)}{model ? ` · ${model}` : ''}
        </Badge>
      )}
      {active && onStop && (
        <button
          type="button"
          onClick={onStop}
          disabled={stopping}
          className="shrink-0 text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
          aria-label="停止运行（Esc）"
        >
          {stopping ? '停止中…' : 'Esc 停止'}
        </button>
      )}
    </div>
  );
}
