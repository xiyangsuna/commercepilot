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
import { runStreamMode, stepProgress, type RunViewState } from './runReducer';
import { RunModelBadge, StreamModeBadge, executionModeLabel } from './statusMeta';
import { humanToolTitle } from './toolHuman';
import { scrollToQuestionCard } from './QuestionCard';
import { useNow } from './useNow';

// 移植自 Codex fmt_elapsed_compact（status_indicator_widget.rs，Apache-2.0）：
// 0s / 59s / 1m 00s / 59m 59s / 1h 00m 00s / 25h 02m 03s。
function fmtElapsed(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m ${String(s % 60).padStart(2, '0')}s`;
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
  // 模型计划（plan.updated）当前步：无快照计划时状态行同样能报当前步。
  const liveCurrentStep = !currentStep
    ? state.livePlanSteps.find((s) => s.status === 'running' || s.status === 'waiting') ?? null
    : null;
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
  // 心跳 4s 周期到达即刷新 lastEventAtMs；stale 阈值 12s 与心跳解耦（S3），
  // 只有真实静默 >12s 才提示确认状态，正常规划等待不再误报。
  const stale = active && connectionState === 'connected' && sinceEventSec != null && sinceEventSec > 12;
  // 阶段文案：latestPhase（心跳/里程碑）与 latestSignal（反思/Critic/路线/结论）取较新者；
  // 已等待秒数由单时钟在后端 elapsed_s 基础上递增，不只靠事件驱动。
  const phase = state.latestPhase;
  const phaseElapsedSec = phase
    ? (phase.elapsedS ?? 0) + Math.max(0, (now - phase.atMs) / 1000)
    : null;
  const signal = state.latestSignal;
  const signalIsNewer = Boolean(signal && (!phase || signal.atMs >= phase.atMs));
  const stageLabel = signalIsNewer && signal?.kind !== 'phase'
    ? signal!.label
    : (phase?.label || '');
  const evidenceSuffix = state.evidenceTotal > 0 ? ` · 已收集证据 ${state.evidenceTotal} 条` : '';

  let dotClass = 'bg-muted-foreground/50';
  let text = '';
  let action: { label: string; onClick: () => void } | null = null;

  if (!snapshot) {
    text = '正在恢复运行现场…';
    dotClass = 'live-breath bg-primary';
  } else if (connectionState !== 'connected' && active) {
    const downSec = disconnectedSince != null ? (now - disconnectedSince) / 1000 : 0;
    text = `连接中断，正在重连 · 已断 ${fmtElapsed(downSec)} · 任务仍在后台执行`;
    dotClass = 'live-breath bg-warning';
  } else {
    switch (runStatus) {
      case 'queued':
        text = `${stageLabel || '任务已受理，等待开始执行'}${phaseElapsedSec != null ? ` · 已等待 ${fmtElapsed(phaseElapsedSec)}` : elapsedSec != null ? ` · 已等待 ${fmtElapsed(elapsedSec)}` : ''}${evidenceSuffix}`;
        dotClass = 'live-breath bg-primary';
        break;
      case 'planning':
        // 规划期里程碑文案（plan.phase/message.status 真实阶段），秒数单时钟递增。
        text = `${stageLabel || '正在理解目标并拆解计划'}${phaseElapsedSec != null ? ` · 已等待 ${fmtElapsed(phaseElapsedSec)}` : elapsedSec != null ? ` · 已等待 ${fmtElapsed(elapsedSec)}` : ''}${evidenceSuffix}`;
        dotClass = 'live-breath bg-primary';
        break;
      case 'running': {
        if (runningTool) {
          const toolSec = runningTool.startedAt ? (now - new Date(runningTool.startedAt).getTime()) / 1000 : null;
          const retrySuffix = runningTool.retryCount > 0 ? ` · 已重试 ${runningTool.retryCount} 次` : '';
          text = `正在${humanToolTitle(runningTool.tool, runningTool.humanSummary)}${runningTool.progressLabel ? ` · ${runningTool.progressLabel}` : ''}${toolSec != null && Number.isFinite(toolSec) ? ` · 已运行 ${fmtElapsed(toolSec)}` : ''}${retrySuffix}`;
        } else if (stageLabel) {
          // 反思/Critic/路线/结论/看门狗阶段文案（最新信号派生），不再回落泛化「思考与执行」。
          text = `${stageLabel}${phaseElapsedSec != null && signal?.kind === 'phase' ? ` · 已等待 ${fmtElapsed(phaseElapsedSec)}` : sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        } else if (currentStep) {
          text = `正在执行：${currentStep.title || currentStep.step_id}${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        } else if (!state.events.length) {
          text = `任务已受理，等待首个执行事件${elapsedSec != null ? ` · 已等待 ${fmtElapsed(elapsedSec)}` : ''}`;
        } else {
          text = `正在思考与执行${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        }
        text += evidenceSuffix;
        if (state.watchdogStatus === 'triggered') text += ' · 看门狗恢复中';
        if (stale) text += ' · 正在确认运行状态…';
        dotClass = 'live-breath bg-primary';
        break;
      }
      case 'waiting_input':
        text = `等你回答上面的问题${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        dotClass = 'live-breath bg-warning';
        if (state.pendingQuestion) action = { label: '去回答', onClick: scrollToQuestionCard };
        break;
      case 'waiting_approval':
        text = `等你批准${pendingApproval ? `：${pendingApproval.title}` : ''}${sinceEventSec != null ? ` · 已等待 ${fmtElapsed(sinceEventSec)}` : ''}`;
        dotClass = 'live-breath bg-warning';
        action = {
          label: '去批准',
          onClick: () => document.getElementById('agent-approval-card')?.scrollIntoView({ behavior: 'smooth', block: 'center' }),
        };
        break;
      case 'pausing':
        text = '正在安全边界停下…';
        dotClass = 'live-breath bg-warning';
        break;
      case 'paused':
        text = `已暂停 · 已完成 ${progress.done}/${progress.total} 步，可继续执行`;
        break;
      case 'cancelling':
        text = '正在停止，后续动作不会再执行…';
        dotClass = 'live-breath bg-warning';
        break;
      case 'cancelled':
        text = `已停止 · 已完成 ${progress.done}/${progress.total} 步 · 成果保留，可继续追问恢复`;
        break;
      case 'completed':
        text = `本轮已完成${elapsedSec != null ? ` · 共用时 ${fmtElapsed(elapsedSec)}` : ''}`;
        dotClass = 'bg-success';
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

  // 执行模式：事件通道（run.started 等）优先，快照 config 兜底——回退/快速通道即时可见。
  const mode = state.executionMode || snapshot?.config_snapshot?.execution_mode || null;
  // 本轮模型与流式档位：事件（run.started）/快照双通道，缺失时不渲染徽标。
  const model = state.runModel || snapshot?.config_snapshot?.model || snapshot?.model || null;
  const provider = state.runProvider || snapshot?.config_snapshot?.provider || snapshot?.provider || null;
  const streamMode = runStreamMode(state);
  const intent = state.intentInfo ?? snapshot?.intent_info ?? null;

  return (
    <div
      className="flex min-h-10 flex-wrap items-center gap-x-2.5 gap-y-1 rounded-xl border bg-muted/40 px-4 py-2 text-[13px]"
      role="status"
      aria-live="polite"
      aria-label={`运行状态：${text}`}
    >
      <span className={cn('h-2 w-2 shrink-0 rounded-full', dotClass)} aria-hidden />
      <span
        className="min-w-0 flex-1 truncate font-medium"
        title={state.phaseMilestones.length ? `规划里程碑：${state.phaseMilestones.map((m) => m.label).join(' → ')}` : undefined}
      >{text}</span>
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="flex shrink-0 items-center gap-1 rounded-full border border-warning-border bg-warning-subtle px-2 py-0.5 text-xs font-medium text-warning-foreground-deep transition-colors hover:bg-warning-subtle focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
          {liveCurrentStep && active && <span className="hidden max-w-40 truncate md:inline">当前：{liveCurrentStep.title || liveCurrentStep.stepId}</span>}
        </span>
      )}
      {intent && (
        <Badge
          variant="info"
          className="shrink-0 text-[11px]"
          title={`意图识别：${intent.label}${intent.rationale ? ` · ${intent.rationale}` : ''}${intent.source === 'rule' ? ' · 规则识别' : ''}`}
        >
          意图 · {intent.label} · {intent.route === 'fast_path' ? '快速直答' : '完整分析'}
        </Badge>
      )}
      {mode && (
        <Badge variant="outline" className="shrink-0 text-[11px]">
          {executionModeLabel(mode)}
        </Badge>
      )}
      <RunModelBadge provider={provider} model={model} className="shrink-0" />
      <StreamModeBadge mode={streamMode} className="shrink-0" />
      {active && onStop && (
        <button
          type="button"
          onClick={onStop}
          disabled={stopping}
          className="shrink-0 text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
          aria-label="停止运行（Esc）"
        >
          {stopping ? '中断中…' : 'Esc 停止'}
        </button>
      )}
    </div>
  );
}
