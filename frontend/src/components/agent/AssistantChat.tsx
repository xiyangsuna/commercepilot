// assistant-ui 官方原语直接集成层（@assistant-ui/react@0.15.40，MIT；借用决策见 docs/borrow-list.md）：
// - 工具渲染：makeAssistantToolUI 按工具名注册官方 Tool UI 渲染器（ToolCallMessagePartProps），
//   未注册工具走同款 ToolCard 兜底；渲染器只做薄适配（人话标题/证据由 runReducer 状态派生）。
// - 分组：MessagePrimitive.GroupedParts 官方分组机制——reasoning + tool-call + 反思/Critic/证据
//   数据段归入 group-thought（ChainOfThought 语义），group-tool/group-reasoning 为子组；
//   组状态（running/counts/timing）由原语提供，段头文案由真实事件派生。
// - 数据段：makeAssistantDataUI 注册 plan/question/approval/artifact/reflection/critic/
//   conclusion/completion 等命名渲染器。
// - 等待指示：GroupedParts 的 indicator 槽（官方合成尾随槽）承接空消息等待文案。
// - Composer：ComposerPrimitive 原语 + 自有发送语义（后端 steer 为即时插话，与官方队列模型不同，
//   故 submitMode="none" 直达 onSend）；主按钮三态对齐官方 Stop/Send 状态机。
// - Markdown 仍走 SafeMarkdown（禁原始 HTML），不使用其默认 Markdown 渲染。
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive,
  WebSpeechDictationAdapter, makeAssistantDataUI, makeAssistantToolUI,
  useAui, useAuiState, useExternalStoreRuntime,
  type ThreadMessageLike, type ToolCallMessagePartProps,
} from '@assistant-ui/react';
import {
  AlertTriangle, ArrowDown, ArrowUp, CheckCircle2, ChevronDown, ChevronRight,
  CircleHelp, Database, FileText, Loader2, Mic, MicOff, RefreshCcw, RotateCcw, Route, Search, Send,
  ShieldAlert, Sparkles, Square, Wrench, XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import type { AgentEvidence, AgentPlan } from '../../types';
import type { RunConnectionState } from '../../live';
import ActionApprovalCard from './ActionApprovalCard';
import ArtifactFileCard from './ArtifactFileCard';
import PlanView, { roleLabel } from './PlanView';
import { AnsweredQuestionCard, QuestionCard, scrollToQuestionCard } from './QuestionCard';
import { AssumedBanner } from './AssumedBanner';
import { EvidenceGapCard } from './EvidenceGapCard';
import RunStatusLine from './RunStatusLine';
import RunTimeline from './RunTimeline';
import SafeMarkdown from './SafeMarkdown';
import { questionIdOfEvent, routeSwitchIdOfEvent, stepProgress, touchpointCount, type AssumedNotice, type EvidenceGap, type RunViewState, type ToolCallState } from './runReducer';
import { stopReasonLabel } from './statusMeta';
import { humanRouteSwitchText, humanToolGroupLabel, humanToolResultLine, humanToolTitle, TOOL_HUMAN_TITLES } from './toolHuman';
import type { ComposerOptions } from './Composer';

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));

export interface AssistantChatContextValue {
  state: RunViewState;
  active: boolean;
  planEditable: boolean;
  confirming: boolean;
  planConflict: string;
  onConfirmPlan: (plan: AgentPlan) => void;
  onRefresh: () => void;
  threadId?: string;
  onApprovalDecided: () => void;
  onEvidenceClick?: (evidenceId: string) => void;
  evidenceById: Map<string, AgentEvidence>;
  /** 规则引擎路径：计划卡与结论卡明示「规则执行」徽标。 */
  ruleEngine?: boolean;
  /** 回答待答问题（选项点击/自由输入统一通道）。 */
  onAnswerQuestion: (text: string) => void;
  answering?: boolean;
  /** 完成回执的下一步 chips / 失败恢复：以追问文本开启新一轮。 */
  onFollowup: (text: string) => void;
  /** 重新执行本轮（run retry 命令）。 */
  onRetryRun?: () => void;
  /** 工具失败步级恢复：让 Agent 重试该步。 */
  onRetryStep?: (call: ToolCallState) => void;
  /** 打开成果抽屉（完成回执的成果入口）。 */
  onOpenResults?: () => void;
  /** 自动填充提示条「改一下」：以 steer 形式修改默认假设。 */
  onModifyAssumption: (notice: AssumedNotice, value: string) => void;
  modifyingAssumptionId?: string | null;
  onDismissAssumption: (id: string) => void;
}

const ChatCtx = createContext<AssistantChatContextValue | null>(null);
function useChatCtx(): AssistantChatContextValue {
  const ctx = useContext(ChatCtx);
  if (!ctx) throw new Error('AssistantChat context missing');
  return ctx;
}

function useNowTick(active: boolean): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  return now;
}

// ---------------- 工具卡（官方 Tool UI 渲染器，薄适配） ----------------

function toolIcon(tool: string) {
  const t = tool.toLowerCase();
  if (/(search|query|price|hotspot|trend)/.test(t)) return <Search className="h-4 w-4" />;
  if (/(db|database|sql|order|inventory|stock|product|customer)/.test(t)) return <Database className="h-4 w-4" />;
  if (/(send|message|notify|mail)/.test(t)) return <Send className="h-4 w-4" />;
  if (/(doc|report|draft|listing|file|export)/.test(t)) return <FileText className="h-4 w-4" />;
  return <Wrench className="h-4 w-4" />;
}

function durationText(call?: ToolCallState): string {
  if (call?.durationMs != null) {
    const ms = call.durationMs;
    return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
  }
  if (!call?.startedAt || !call.finishedAt) return '';
  const ms = new Date(call.finishedAt).getTime() - new Date(call.startedAt).getTime();
  if (!Number.isFinite(ms) || ms < 0) return '';
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

function EvidenceChips({ ids }: { ids: string[] }) {
  const ctx = useChatCtx();
  if (!ids.length) return null;
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-muted-foreground">证据</span>
      {ids.map((id) => {
        const ev = ctx.evidenceById.get(id);
        return (
          <button
            key={id}
            type="button"
            onClick={() => ctx.onEvidenceClick?.(id)}
            className="rounded-full border bg-background px-2 py-0.5 text-[11px] transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            title={ev ? `${ev.source} · ${ev.summary}` : `查看证据 ${id}`}
          >
            {ev ? ev.source : id}
          </button>
        );
      })}
    </span>
  );
}

/**
 * 工具卡渲染器：接收官方 ToolCallMessagePartProps。
 * 折叠态只露人话标题 + 结果行 + 耗时/证据入口；原始参数与结构摘要只进展开详情（P0-3）。
 */
function ToolCard(props: ToolCallMessagePartProps) {
  const ctx = useChatCtx();
  const [open, setOpen] = useState(false);
  const call = ctx.state.toolCalls[props.toolCallId];
  const running = props.status.type === 'running' || call?.status === 'running';
  const failed = props.isError || call?.status === 'failed';
  const unknown = call?.status === 'unknown';
  const title = humanToolTitle(props.toolName, call?.humanSummary);
  const resultLine = humanToolResultLine(call);
  const params = call?.paramsSummary || props.argsText || '';
  const rawSummary = call?.summary || (typeof props.result === 'string' ? props.result : '');
  const dur = durationText(call);
  const now = useNowTick(running);
  const runningSec = running && call?.startedAt
    ? Math.max(0, Math.floor((now - new Date(call.startedAt).getTime()) / 1000))
    : null;
  const expandable = Boolean(params || rawSummary || call?.evidenceSummary || (call?.evidenceIds.length ?? 0) > 0 || (call?.framesCount ?? 0) > 0);
  return (
    <div
      id={`tool-${props.toolCallId}`}
      className={cn(
        'group/tool rounded-lg border bg-card shadow-xs transition-colors',
        failed && 'border-destructive/40 bg-destructive/5',
        unknown && 'border-amber-300 bg-amber-50/60',
      )}
    >
      <button
        type="button"
        onClick={() => expandable && setOpen((o) => !o)}
        aria-expanded={expandable ? open : undefined}
        aria-label={`${title}${running ? '，执行中' : failed ? '，失败' : '，已完成'}${expandable ? '，点击展开详情' : ''}`}
        className={cn('flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm', expandable && 'hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring')}
      >
        <span className="text-muted-foreground" aria-hidden>{toolIcon(props.toolName)}</span>
        <span className="font-medium">{title}</span>
        {running
          ? <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden />
          : failed
            ? <XCircle className="h-4 w-4 text-destructive" aria-hidden />
            : unknown
              ? <AlertTriangle className="h-4 w-4 text-amber-600" aria-hidden />
              : <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden />}
        <span className="min-w-0 flex-1 truncate text-muted-foreground">
          {running ? (resultLine || '执行中…') : resultLine}
        </span>
        {running && runningSec != null && (
          <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{runningSec}s</span>
        )}
        {!running && dur && <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">耗时 {dur}</span>}
        {!running && (call?.evidenceIds.length ?? 0) > 0 && (
          <span
            role="button"
            tabIndex={0}
            className="shrink-0 text-[11px] text-primary underline-offset-2 hover:underline"
            onClick={(e) => { e.stopPropagation(); ctx.onEvidenceClick?.(call!.evidenceIds[0]); }}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.stopPropagation(); ctx.onEvidenceClick?.(call!.evidenceIds[0]); } }}
          >
            查看证据
          </span>
        )}
        {expandable && (
          <span className="shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover/tool:opacity-100" aria-hidden>
            {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          </span>
        )}
      </button>
      {open && (
        <div className="space-y-2 border-t px-3 py-2">
          {(call?.evidenceIds.length ?? 0) > 0 && <EvidenceChips ids={call!.evidenceIds} />}
          {call?.evidenceSummary && (
            <p className="text-xs leading-5 text-muted-foreground"><span className="font-medium text-foreground">证据摘要</span> {call.evidenceSummary}</p>
          )}
          {(call?.framesCount ?? 0) > 0 && (
            <p className="text-xs leading-5 text-muted-foreground">浏览器帧证据 {call!.framesCount} 帧（帧序与哈希链见证据抽屉）。</p>
          )}
          {rawSummary && rawSummary !== resultLine && (
            <div>
              <p className="text-[11px] font-medium text-muted-foreground">结果结构摘要（后端原文）</p>
              <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/60 p-2 font-mono text-xs leading-5">{rawSummary}</pre>
            </div>
          )}
          {params && (
            <div>
              <p className="text-[11px] font-medium text-muted-foreground">调用参数（已脱敏摘要）</p>
              <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/60 p-2 font-mono text-xs leading-5">{params}</pre>
            </div>
          )}
          <p className="font-mono text-[11px] text-muted-foreground">工具 {props.toolName}</p>
          {unknown && <p className="flex items-center gap-1 text-xs text-destructive"><AlertTriangle className="h-3.5 w-3.5" />已提交但未收到回执，系统不会自动重发，请等待核对。</p>}
          {failed && ctx.onRetryStep && call && (
            <Button size="sm" variant="outline" onClick={() => ctx.onRetryStep?.(call)}>
              <RotateCcw /> 让 Agent 重试这一步
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/** 按工具名注册官方 Tool UI 渲染器（makeAssistantToolUI）；未注册工具在 GroupedParts 中走同一 ToolCard 兜底。 */
const RegisteredToolUIs = Object.keys(TOOL_HUMAN_TITLES).map((toolName) =>
  makeAssistantToolUI({ toolName, render: ToolCard }),
);

// ---------------- 思考段（GroupedParts 的 group-thought / group-reasoning / group-tool） ----------------

/** Critic 裁决词人话映射（后端 verdict token 不直出）。 */
const VERDICT_LABELS: Record<string, string> = {
  continue: '审查通过，继续执行', pass: '审查通过', passed: '审查通过',
  revise: '审查要求修正', reject: '审查未通过', blocked: '证据不足，暂缓结论',
  insufficient_evidence: '证据不足', partial: '部分查证',
};

export function humanReasoningText(text: string): string {
  const trimmed = text.trim();
  return VERDICT_LABELS[trimmed.toLowerCase()] ?? text;
}

/** 反思决定词人话映射（后端 decision token 不直出）。 */
const DECISION_LABELS: Record<string, string> = {
  continue: '继续执行', requery: '重新查询', retry: '重试', conclude: '收尾出结论',
  stop: '停止', escalate: '升级处理', revise_plan: '修正计划', ask_user: '向用户确认',
};
export function humanDecisionText(text: string): string {
  const trimmed = text.trim();
  return DECISION_LABELS[trimmed.toLowerCase()] ?? VERDICT_LABELS[trimmed.toLowerCase()] ?? text;
}

/** 思考摘要块（官方 Reasoning 元素语义：流式 active 态展开，完成后自动折叠为一行）。 */
function ReasoningBlock({ text: rawText, status }: { text: string; status?: { type: string } }) {
  const text = humanReasoningText(rawText);
  const streaming = status?.type === 'running';
  const [open, setOpen] = useState(streaming);
  const wasStreamingRef = useRef(streaming);
  useEffect(() => {
    if (streaming) { setOpen(true); wasStreamingRef.current = true; return undefined; }
    if (wasStreamingRef.current) {
      wasStreamingRef.current = false;
      const timer = window.setTimeout(() => setOpen(false), 1200);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [streaming]);
  if (!text) return null;
  const firstLine = text.split('\n').find((l) => l.trim())?.trim() ?? '';
  const summaryLine = firstLine.length > 60 ? `${firstLine.slice(0, 60)}…` : firstLine;
  return (
    <div className="rounded-lg border bg-muted/20 px-3 py-2 text-sm">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-busy={streaming}
        className="flex w-full items-center gap-1.5 text-left text-[13px] font-medium text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Sparkles className={cn('h-3.5 w-3.5', streaming && 'animate-pulse text-primary')} aria-hidden />
        {streaming ? '思考中…' : `思考 · ${summaryLine}`}
        <span className="ml-auto">{open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {open && (
        <div className="mt-1 leading-6">
          <SafeMarkdown text={text} className="space-y-1.5 text-sm leading-6" />
          {streaming && <span className="ml-0.5 inline-block h-3.5 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />}
        </div>
      )}
    </div>
  );
}

interface GroupPartLike {
  type: string;
  status: { type: string };
  counts: { running: number; complete: number; incomplete: number; requiresAction: number };
  indices: readonly number[];
  timing?: { startedAt?: number; completedAt?: number };
}

/** 思考与执行段壳：段头人话摘要由段内真实条目派生（工具计数/证据数/反思决定），禁止编造语义。 */
function ThoughtGroup({ part, children }: { part: GroupPartLike; children: ReactNode }) {
  const ctx = useChatCtx();
  const parts = useAuiState((s) => (s.message as { parts?: readonly unknown[] } | undefined)?.parts ?? []);
  const running = part.status.type === 'running';
  const [open, setOpen] = useState(running);
  const wasRunningRef = useRef(running);
  useEffect(() => {
    if (running) { setOpen(true); wasRunningRef.current = true; return undefined; }
    if (wasRunningRef.current) {
      wasRunningRef.current = false;
      const timer = window.setTimeout(() => setOpen(false), 1500);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [running]);

  const summary = useMemo(() => {
    const toolCalls: ToolCallState[] = [];
    let reasoningCount = 0;
    let reasoningLabel = '';
    let reflectionDecision = '';
    let evidenceDataCount = 0;
    let criticCount = 0;
    for (const idx of part.indices) {
      const p = parts[idx] as { type?: string; toolCallId?: string; name?: string; text?: string; data?: { round?: number; count?: number } } | undefined;
      if (!p) continue;
      if (p.type === 'tool-call' && p.toolCallId) {
        const call = ctx.state.toolCalls[p.toolCallId];
        if (call) toolCalls.push(call);
      } else if (p.type === 'reasoning') {
        reasoningCount += 1;
        if (!reasoningLabel && p.text) reasoningLabel = humanReasoningText(p.text).split('\n')[0].slice(0, 40);
      } else if (p.type === 'data' && p.name === 'reflection') {
        const r = ctx.state.reflections.find((x) => x.round === p.data?.round);
        if (r?.decision) reflectionDecision = humanDecisionText(r.decision);
      } else if (p.type === 'data' && p.name === 'evidence') {
        evidenceDataCount += p.data?.count ?? 0;
      } else if (p.type === 'data' && p.name === 'critic') {
        criticCount += 1;
      }
    }
    const evidenceCount = toolCalls.reduce((sum, c) => sum + (c.evidenceCount ?? c.evidenceIds.length), 0) + evidenceDataCount;
    const runningTool = toolCalls.find((c) => c.status === 'running');
    if (running) {
      if (runningTool) return `正在${humanToolTitle(runningTool.tool, runningTool.humanSummary)}`;
      return reasoningCount ? '思考中…' : '执行中…';
    }
    const bits: string[] = [];
    if (toolCalls.length) bits.push(humanToolGroupLabel(toolCalls));
    if (evidenceCount) bits.push(`证据 ${evidenceCount} 条`);
    if (criticCount) bits.push(`Critic 质疑 ${criticCount} 条`);
    if (reflectionDecision) bits.push(reflectionDecision);
    if (!bits.length && reasoningLabel) bits.push(reasoningLabel);
    if (!bits.length && reasoningCount) bits.push('思考摘要');
    return bits.join(' · ') || '执行记录';
  }, [part.indices, parts, ctx.state.toolCalls, ctx.state.reflections, running]);

  const durationSec = part.timing?.startedAt && part.timing?.completedAt
    ? Math.max(0, Math.round((part.timing.completedAt - part.timing.startedAt) / 1000))
    : null;

  return (
    <div className="rounded-xl border bg-muted/10">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-busy={running}
        className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-[13px] text-muted-foreground transition-colors hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {running
          ? <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" aria-hidden />
          : <Sparkles className="h-3.5 w-3.5" aria-hidden />}
        <span className="min-w-0 flex-1 truncate font-medium text-foreground/80">{summary}</span>
        {!running && durationSec != null && <span className="shrink-0 tabular-nums">{durationSec}s</span>}
        <span className="shrink-0">{open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {open && <div className="space-y-2 px-2.5 pb-2.5">{children}</div>}
    </div>
  );
}

/** 工具子组壳：多调用时一句话概括，单调用不加额外 chrome。 */
function ToolGroupShell({ part, children }: { part: GroupPartLike; children: ReactNode }) {
  const ctx = useChatCtx();
  const parts = useAuiState((s) => (s.message as { parts?: readonly unknown[] } | undefined)?.parts ?? []);
  const calls = useMemo(() => part.indices
    .map((idx) => parts[idx] as { toolCallId?: string } | undefined)
    .map((p) => (p?.toolCallId ? ctx.state.toolCalls[p.toolCallId] : undefined))
    .filter((c): c is ToolCallState => Boolean(c)), [part.indices, parts, ctx.state.toolCalls]);
  if (part.indices.length <= 1) return <>{children}</>;
  return (
    <div className="space-y-2">
      <p className="flex items-center gap-1.5 px-1 text-xs text-muted-foreground">
        <Wrench className="h-3.5 w-3.5" aria-hidden /> {humanToolGroupLabel(calls) || `${part.indices.length} 个工具调用`}
      </p>
      {children}
    </div>
  );
}

// ---------------- 文本 / 等待指示 ----------------

function TextUI({ text, status }: { text: string; status?: { type: string } }) {
  if (!text) return null;
  return (
    <div className="text-[15px] leading-7">
      <SafeMarkdown text={text} className="space-y-2 text-[15px] leading-7" />
      {status?.type === 'running' && <span className="ml-0.5 inline-block h-4 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />}
    </div>
  );
}

/**
 * 等待指示（GroupedParts 官方 indicator 槽）：消息尚无内容时承接等待文案；
 * waiting_input 时显示问题入口，绝不返回空白（治「无声卡住」）。
 */
function WaitingIndicator() {
  const ctx = useChatCtx();
  const [now, setNow] = useState(Date.now());
  const since = ctx.state.modelWaitSince;
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (!ctx.active) return null;
  const runStatus = ctx.state.snapshot?.run_status;
  if (runStatus === 'waiting_input') {
    return (
      <p className="flex flex-wrap items-center gap-2 text-sm text-amber-700" role="status">
        <CircleHelp className="h-4 w-4" aria-hidden /> 任务已暂停，等待你的回答。
        {ctx.state.pendingQuestion && (
          <button type="button" className="text-primary underline-offset-2 hover:underline" onClick={scrollToQuestionCard}>查看问题</button>
        )}
      </p>
    );
  }
  if (runStatus === 'waiting_approval') {
    return (
      <p className="flex items-center gap-2 text-sm text-amber-700" role="status">
        <ShieldAlert className="h-4 w-4" aria-hidden /> 任务已暂停，等待你批准上面的动作。
      </p>
    );
  }
  if (since == null) {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> 任务已受理，等待首个执行事件…
      </p>
    );
  }
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
      <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden />
      正在思考与执行 · 已等待 {seconds} 秒
    </p>
  );
}

// ---------------- data 渲染器（makeAssistantDataUI 注册） ----------------

function PlanDataUI() {
  const ctx = useChatCtx();
  const plan = ctx.state.snapshot?.plan ?? null;
  if (!plan) return null;
  return (
    <PlanView
      plan={plan}
      stepStates={ctx.state.steps}
      editable={ctx.planEditable}
      confirming={ctx.confirming}
      conflict={ctx.planConflict}
      onConfirm={ctx.onConfirmPlan}
      onRefresh={ctx.onRefresh}
      variant="checklist"
      rationale={ctx.state.planRationale}
      ruleEngine={ctx.ruleEngine}
      toolCalls={ctx.state.toolCalls}
      planChanges={ctx.state.planChanges}
      lastPlanDiff={ctx.state.lastPlanDiff}
      questionPending={Boolean(ctx.state.pendingQuestion)}
    />
  );
}

function ActivityDataUI() {
  const ctx = useChatCtx();
  const [showDetail, setShowDetail] = useState(false);
  if (!ctx.state.events.length) return null;
  return (
    <div className="rounded-lg border bg-muted/30 px-3 py-2">
      <button
        type="button"
        onClick={() => setShowDetail((s) => !s)}
        aria-expanded={showDetail}
        className="flex w-full items-center gap-2 text-left text-xs text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {showDetail ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        执行详情（事件时间线 · {ctx.state.events.length} 个事件）
        <span className="ml-auto">{showDetail ? '收起' : '展开'}</span>
      </button>
      {showDetail && (
        <div className="mt-2 border-t pt-2">
          <RunTimeline events={ctx.state.events} toolCalls={ctx.state.toolCalls} modelWaitSince={null} active={false} replanNotes={ctx.state.replanNotes} />
        </div>
      )}
    </div>
  );
}

function ApprovalDataUI({ data }: { data: { approvalId: string } }) {
  const ctx = useChatCtx();
  const approval = ctx.state.approvals.find((a) => a.approval_id === data.approvalId);
  const ref = useRef<HTMLDivElement>(null);
  const pending = approval?.status === 'pending';
  // 暂停点入镜：审批卡出现即滚入视野（与问题卡同级优先级）。
  useEffect(() => {
    if (pending) ref.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [pending]);
  if (!approval) return null;
  if (approval.status !== 'pending') {
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden />
        批准已处理：{approval.title}（{approval.status === 'approved' ? '已批准' : approval.status === 'rejected' ? '已驳回' : '已过期'}），回执见成果。
      </p>
    );
  }
  return (
    <div ref={ref} id="agent-approval-card">
      <ActionApprovalCard
        approval={approval}
        threadId={ctx.threadId}
        onDecided={() => ctx.onApprovalDecided()}
        onRefresh={ctx.onRefresh}
      />
    </div>
  );
}

function ArtifactDataUI({ data }: { data: { artifactId: string; version: number } }) {
  const ctx = useChatCtx();
  const artifact = ctx.state.artifacts.find((a) => a.artifact_id === data.artifactId && a.version === data.version);
  if (!artifact) return null;
  return (
    <ArtifactFileCard
      artifact={artifact}
      versions={ctx.state.artifacts.filter((a) => a.artifact_id === artifact.artifact_id)}
      evidenceById={ctx.evidenceById}
    />
  );
}

function QuestionDataUI({ data }: { data: { questionId: string } }) {
  const ctx = useChatCtx();
  const answered = ctx.state.answeredQuestions.find((a) => a.questionId === data.questionId)
    // 双通道合并后 ID 可能归一到事件 ID：快照占位 part 回退到唯一已回答条目，避免空卡。
    ?? (data.questionId === 'q-snapshot' && ctx.state.answeredQuestions.length === 1 ? ctx.state.answeredQuestions[0] : undefined);
  if (answered) return <AnsweredQuestionCard entry={answered} />;
  const pending = ctx.state.pendingQuestion;
  if (!pending || pending.questionId !== data.questionId) {
    // 问题已被快照通道更新/固化：不渲染空卡，状态行会指引。
    return null;
  }
  return <QuestionCard question={pending} answering={ctx.answering ?? false} onAnswer={ctx.onAnswerQuestion} />;
}

function EvidenceDataUI({ data }: { data: { count: number } }) {
  const ctx = useChatCtx();
  return (
    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <Search className="h-3.5 w-3.5" aria-hidden /> 新增证据 {data.count} 条，结论将按新证据核验
      <button type="button" className="text-primary underline-offset-2 hover:underline" onClick={() => ctx.onEvidenceClick?.('')}>查看证据</button>
    </p>
  );
}

function ReflectionDataUI({ data }: { data: { round: number } }) {
  const ctx = useChatCtx();
  const r = ctx.state.reflections.find((x) => x.round === data.round);
  if (!r) return null;
  return (
    <div className="rounded-lg border bg-card px-3 py-2 text-sm" aria-label={`第 ${r.round} 轮反思`}>
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-muted-foreground">
        <RefreshCcw className="h-3.5 w-3.5" aria-hidden /> 第 {r.round} 轮反思
        {r.requeryStatus === 'requested' && <Badge variant="info" className="text-[11px]">补查中</Badge>}
        {r.requeryStatus === 'completed' && <Badge variant="success" className="text-[11px]">补查完成</Badge>}
        {r.requeryStatus === 'failed' && <Badge variant="danger" className="text-[11px]">补查失败</Badge>}
      </p>
      {r.summary && <p className="mt-1 leading-6">{r.summary}</p>}
      {(r.decision || r.requeryQuery) && (
        <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
          {r.decision && <>决定：{humanDecisionText(r.decision)}</>}
          {r.requeryQuery && <> · 补查：{r.requeryQuery}</>}
        </p>
      )}
      {r.requerySummary && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">补查结果：{r.requerySummary}</p>}
    </div>
  );
}

/** 路线切换人话条目（v22 路线引擎）：单路阻断时明示换了什么、为什么、走通没有；任务继续而非中断。 */
function RouteSwitchDataUI({ data }: { data: { switchId: string } }) {
  const ctx = useChatCtx();
  const sw = ctx.state.routeSwitches.find((r) => r.switchId === data.switchId);
  if (!sw) return null;
  const { title, line } = humanRouteSwitchText({
    eventType: sw.eventType, kind: sw.kind, kindLabel: sw.kindLabel,
    title: sw.title, fromRoute: sw.fromRoute, toRoute: sw.toRoute,
    reason: sw.reason, humanSummary: sw.humanSummary, gainLabel: sw.gainLabel,
    outcome: sw.outcome, evidenceCount: sw.evidenceCount,
    routeCount: sw.routeCount, routesTried: sw.routesTried,
    attemptsTotal: sw.attemptsTotal,
  });
  const exhausted = sw.outcome === 'exhausted';
  return (
    <div
      className={cn('rounded-lg border px-3 py-2 text-sm', exhausted ? 'border-amber-300 bg-amber-50/70' : 'border-sky-200 bg-sky-50/60')}
      role="status"
      aria-label={`路线切换：${title}`}
    >
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium">
        <Route className={cn('h-3.5 w-3.5', exhausted ? 'text-amber-600' : 'text-sky-600')} aria-hidden />
        {title}
        {sw.outcome === 'repaired' && <Badge variant="success" className="text-[11px]">已走通</Badge>}
        {sw.outcome === 'pending' && <Badge variant="info" className="text-[11px]">绕路中</Badge>}
        {sw.outcome === 'evidence_added' && <Badge variant="info" className="text-[11px]">已补证据</Badge>}
        {exhausted && <Badge variant="warning" className="text-[11px]">路线耗尽</Badge>}
      </p>
      {line && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">{line}</p>}
    </div>
  );
}

function CriticDataUI({ data }: { data: { challengeId: string } }) {
  const ctx = useChatCtx();
  const c = ctx.state.criticChallenges.find((x) => x.challengeId === data.challengeId);
  if (!c) return null;
  const revised = c.status === 'revised';
  return (
    <div
      className={cn('rounded-lg border px-3 py-2 text-sm', revised ? 'border-emerald-200 bg-emerald-50/50' : 'border-amber-300 bg-amber-50/70')}
      role={revised ? 'status' : 'alert'}
      aria-label={revised ? 'Critic 质疑已修正' : 'Critic 质疑'}
    >
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium">
        <ShieldAlert className={cn('h-3.5 w-3.5', revised ? 'text-emerald-600' : 'text-amber-600')} aria-hidden />
        {revised ? 'Critic 质疑 · 已修正' : 'Critic 质疑'}
        {c.severity && <Badge variant="warning" className="text-[11px]">{c.severity}</Badge>}
      </p>
      {c.target && <p className="mt-1 text-xs leading-5 text-muted-foreground">针对：{c.target}</p>}
      {c.issue && <p className="mt-0.5 leading-6">{c.issue}</p>}
      {revised && c.revision && <p className="mt-0.5 text-xs leading-5 text-emerald-800">修正：{c.revision}</p>}
    </div>
  );
}

function ConclusionDataUI() {
  const ctx = useChatCtx();
  const conclusion = ctx.state.conclusion;
  if (!conclusion) return null;
  return (
    <div className="rounded-xl border border-primary/25 bg-primary/5 p-4 shadow-xs" aria-label="结论">
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        <CheckCircle2 className="h-4 w-4 text-primary" aria-hidden /> 结论
        {conclusion.confidence && <Badge variant="outline" className="text-[11px]">置信度 {conclusion.confidence}</Badge>}
        {ctx.ruleEngine && <Badge variant="info" className="text-[11px]">规则执行</Badge>}
      </p>
      <div className="mt-1.5 text-[15px] leading-7">
        <SafeMarkdown text={conclusion.text} className="space-y-2 text-[15px] leading-7" />
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-2">
        {conclusion.evidenceIds.length > 0 ? (
          <EvidenceChips ids={conclusion.evidenceIds} />
        ) : (
          <p className="text-xs text-amber-700">该结论未附证据引用，请结合上方工具证据核验后再使用。</p>
        )}
      </div>
    </div>
  );
}

function AgentNoteDataUI({ data }: { data: { role: string; text: string } }) {
  return (
    <div className="text-[15px] leading-7">
      {data.role && <p className="mb-0.5 flex items-center gap-1.5 text-xs text-muted-foreground"><Sparkles className="h-3.5 w-3.5" aria-hidden />{roleLabel(data.role)}</p>}
      <SafeMarkdown text={data.text} className="space-y-2 text-[15px] leading-7" />
    </div>
  );
}

function CommentaryDataUI({ data }: { data: { messageId: string } }) {
  const ctx = useChatCtx();
  const m = ctx.state.streamingMessages.find((x) => x.messageId === data.messageId);
  if (!m?.text) return null;
  return (
    <p className="flex items-start gap-1.5 text-sm leading-6 text-muted-foreground" aria-label="进展播报">
      <Sparkles className="mt-1 h-3.5 w-3.5 shrink-0" aria-hidden />
      <span>{m.text}{!m.done && <span className="ml-0.5 inline-block h-3.5 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />}</span>
    </p>
  );
}

/** 完成回执卡（P1-3）：结论 + 执行账本 + 缺失项 + 成果入口 + 下一步建议；失败/停止各有收尾。 */
function CompletionDataUI() {
  const ctx = useChatCtx();
  const snapshot = ctx.state.snapshot;
  if (!snapshot) return null;
  const runStatus = snapshot.run_status;
  const progress = stepProgress(ctx.state);
  const toolCount = Object.keys(ctx.state.toolCalls).length;
  const conclusion = ctx.state.conclusion;
  const missing = ctx.state.missingItems;
  const failedCall = Object.values(ctx.state.toolCalls).find((c) => c.status === 'failed');
  const failedStep = snapshot.plan?.steps.find((s) => ctx.state.steps[s.step_id]?.status === 'failed');

  const ledger = (
    <p className="mt-1 text-sm leading-6 text-muted-foreground">
      工具调用 {toolCount} 次 · 证据 {ctx.state.evidenceTotal} 条 · 成果 {ctx.state.artifacts.length} 份
      {ctx.state.reflections.length > 0 && <> · 反思 {ctx.state.reflections.length} 轮</>}
      {ctx.state.criticChallenges.length > 0 && <> · Critic 质疑 {ctx.state.criticChallenges.length} 条</>}
      {progress.total > 0 && <> · 计划 {progress.done}/{progress.total} 步</>}
      {snapshot.stop_reason ? ` · ${stopReasonLabel(snapshot.stop_reason)}` : ''}
    </p>
  );

  // 负担原则（16:05 B）：明示本次用户触点数（审批+选项，真实计数）。
  const tp = touchpointCount(ctx.state);
  const touchpointLine = (
    <p className="mt-1 text-xs text-muted-foreground">
      {tp.total === 0
        ? '本次全自动完成，你无需操作'
        : <>本次你只需点 {tp.total} 次{tp.approvals > 0 && <>（审批 {tp.approvals}</>}{tp.approvals > 0 && tp.questions > 0 && ' · '}{tp.questions > 0 && <>选项 {tp.questions}</>}{(tp.approvals > 0 || tp.questions > 0) && '）'}</>}
    </p>
  );

  // 证据不足终局卡（16:05 A）：缺什么 / 为什么 / 已尝试清单 / 下一步入口。
  const insufficient = snapshot.result_quality === 'insufficient_evidence'
    || (missing.length > 0 && !conclusion);
  const mainGap = ctx.state.evidenceGaps.find((g) => g.status === 'action_required')
    ?? ctx.state.evidenceGaps[ctx.state.evidenceGaps.length - 1];
  const attemptsList: string[] = [
    ...(mainGap?.attempts ?? []),
    ...Object.values(ctx.state.toolCalls)
      .filter((c) => c.status === 'succeeded' || c.status === 'failed')
      .map((c) => `${humanToolTitle(c.tool, c.humanSummary)}${c.status === 'failed' ? '（未成功）' : ''}`),
  ].filter((v, i, arr) => arr.indexOf(v) === i).slice(0, 8);
  const whyText = mainGap?.cause
    || (snapshot.stop_reason ? stopReasonLabel(snapshot.stop_reason) : '')
    || '现有真实证据不足以支撑确定结论';
  const derivedActionGap: EvidenceGap | null = insufficient && missing.length > 0
    ? (mainGap?.status === 'action_required' ? mainGap : {
      gapId: 'gap-final',
      status: 'action_required',
      missing,
      cause: whyText,
      repairAction: '',
      attempts: attemptsList,
      startedAt: snapshot.updated_at ?? '',
      repairedSource: '',
      actionKind: '',
      configTarget: mainGap?.configTarget ?? '',
      entryApp: mainGap?.entryApp ?? '',
      entryRoute: mainGap?.entryRoute ?? '',
      entryLabel: mainGap?.entryLabel ?? '',
      quickFill: mainGap?.quickFill ?? [],
      backendOptions: mainGap?.backendOptions ?? [],
    })
    : null;

  const nextSteps: { label: string; text: string }[] = [];
  if (missing.length) nextSteps.push({ label: '补齐缺失信息后继续判断', text: `上一轮还缺：${missing.join('；')}。请补齐这些信息后继续判断，并说明每项缺失如何补齐。` });
  if (ctx.state.artifacts.length) nextSteps.push({ label: '基于这份成果继续优化', text: '基于上一轮产出的成果继续优化，给出改进版并说明改了什么、为什么。' });
  nextSteps.push({ label: '换个角度再分析一次', text: '换个角度重新分析上一轮目标，重点核对结论的证据是否充分。' });

  if (runStatus === 'cancelled') {
    return (
      <div className="rounded-xl border bg-muted/40 p-4 shadow-xs" role="status" aria-label="已停止">
        <p className="flex items-center gap-2 text-sm font-medium"><Square className="h-4 w-4 text-muted-foreground" aria-hidden />已停止</p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">
          已完成 {progress.done}/{progress.total} 步 · 成果与证据保留，可继续追问恢复，或重新执行本轮。
        </p>
        {ledger}
        {touchpointLine}
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" onClick={() => document.getElementById('agent-composer-input')?.focus()}>继续追问</Button>
          {ctx.onRetryRun && <Button size="sm" variant="outline" onClick={ctx.onRetryRun}><RotateCcw /> 重新执行</Button>}
        </div>
      </div>
    );
  }

  if (runStatus === 'failed' || runStatus === 'interrupted') {
    return (
      <div className="rounded-xl border border-destructive/30 bg-destructive/5 p-4 shadow-xs" role="alert" aria-label="本轮失败">
        <p className="flex items-center gap-2 text-sm font-medium text-destructive"><XCircle className="h-4 w-4" aria-hidden />本轮{runStatus === 'failed' ? '失败' : '已中断'}</p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">
          {failedStep ? `失败在步骤「${failedStep.title || failedStep.step_id}」` : `停在已完成 ${progress.done}/${progress.total} 步`}
          {failedCall ? ` · ${humanToolTitle(failedCall.tool, failedCall.humanSummary)}未成功` : ''}。已完成的步骤与证据保留，不会重复执行。
        </p>
        {ledger}
        {touchpointLine}
        <div className="mt-3 flex flex-wrap gap-2">
          {ctx.onRetryRun && <Button size="sm" onClick={ctx.onRetryRun}><RotateCcw /> 重新执行</Button>}
          {failedCall && (
            <Button size="sm" variant="outline" onClick={() => document.getElementById(`tool-${failedCall.toolCallId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })}>
              定位失败的工具卡
            </Button>
          )}
          <Button size="sm" variant="outline" onClick={() => ctx.onFollowup('上一轮失败了，请调整计划避开失败原因后重跑，并先说明你打算怎么改。')}>改计划重跑</Button>
        </div>
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-xs" role="status" aria-label="本轮回执">
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden /> 本轮回执
        {conclusion?.confidence && <Badge variant="outline" className="text-[11px]">置信度 {conclusion.confidence}</Badge>}
        {ctx.ruleEngine && <Badge variant="info" className="text-[11px]">规则执行</Badge>}
      </p>
      {conclusion ? (
        <>
          <div className="mt-1.5 text-[15px] leading-7">
            <SafeMarkdown text={conclusion.text} className="space-y-2 text-[15px] leading-7" />
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {conclusion.evidenceIds.length > 0
              ? <EvidenceChips ids={conclusion.evidenceIds} />
              : <p className="text-xs text-amber-700">该结论未附证据引用，请结合上方工具证据核验后再使用。</p>}
          </div>
        </>
      ) : snapshot.result_quality === 'insufficient_evidence' ? (
        <p className="mt-1 text-sm leading-6 text-muted-foreground">
          证据不足，未能形成确定结论；已产出的部分成果见成果卡。补齐真实价格与成本依据后，可继续判断。
        </p>
      ) : (
        <p className="mt-1 text-sm leading-6 text-muted-foreground">本轮已完成，成果见下方成果卡与右侧抽屉。</p>
      )}
      {insufficient && missing.length > 0 ? (
        <div className="mt-2.5 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm leading-6 text-amber-900/90">
          <p className="font-medium">证据不足，未下确定结论</p>
          <p className="mt-1"><span className="font-medium">缺什么：</span>{missing.join('；')}</p>
          <p><span className="font-medium">为什么：</span>{whyText}</p>
          {attemptsList.length > 0 && (
            <>
              <p className="mt-1 font-medium">已尝试：</p>
              <ul className="mt-0.5 list-disc pl-5">
                {attemptsList.map((a, i) => <li key={i}>{a}</li>)}
              </ul>
            </>
          )}
        </div>
      ) : missing.length > 0 && (
        <div className="mt-2.5 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm leading-6 text-amber-900/90">
          <p className="font-medium">还缺以下信息，补齐前不下确定结论：</p>
          <ul className="mt-0.5 list-disc pl-5">
            {missing.map((m, i) => <li key={i}>{m}</li>)}
          </ul>
        </div>
      )}
      {derivedActionGap && (
        <EvidenceGapCard
          gap={derivedActionGap}
          onFillCost={(text) => ctx.onFollowup(`补充成本/售价参数：${text}。请按此继续判断，并说明结论如何变化。`)}
          onBoundedConclusion={() => ctx.onFollowup('按现有证据给有界结论：明确结论的适用边界、置信度与仍缺失项，不要用模拟数据补齐。')}
        />
      )}
      {ledger}
      {touchpointLine}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {ctx.state.artifacts.length > 0 && ctx.onOpenResults && (
          <Button size="sm" variant="outline" onClick={ctx.onOpenResults}><FileText /> 查看成果（{ctx.state.artifacts.length} 份）</Button>
        )}
        <span className="text-xs text-muted-foreground">下一步：</span>
        {nextSteps.map((s) => (
          <button
            key={s.label}
            type="button"
            onClick={() => ctx.onFollowup(s.text)}
            className="rounded-full border bg-background px-2.5 py-1 text-xs transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {s.label}
          </button>
        ))}
      </div>
    </div>
  );
}

function SteerBadgeDataUI({ data }: { data: { steerId: string } }) {
  const ctx = useChatCtx();
  const steer = ctx.state.steers.find((s) => (s.clientKey || s.steerId) === data.steerId);
  if (!steer) return null;
  const label = steer.status === 'applied'
    ? '插话 · 已生效'
    : steer.status === 'received'
      ? `插话 · 已接收 · 将在${steer.appliesAt || '当前步结束后'}生效`
      : steer.status === 'rejected'
        ? `插话 · 已被拒绝${steer.rejectReason ? `：${steer.rejectReason}` : ''}（可修改后重发）`
        : '插话 · 发送中…';
  return (
    <p className="mb-1">
      <Badge variant={steer.status === 'rejected' ? 'danger' : 'secondary'} className="text-[11px]">{label}</Badge>
    </p>
  );
}

function EvidenceGapDataUI({ data }: { data: { gapId: string } }) {
  const ctx = useChatCtx();
  const gap = ctx.state.evidenceGaps.find((g) => g.gapId === data.gapId);
  if (!gap) return null;
  // 终局行动卡由完成回执统一呈现，避免与流内卡重复。
  const terminal = ctx.state.snapshot && ['completed', 'failed', 'cancelled', 'interrupted'].includes(ctx.state.snapshot.run_status);
  if (terminal && gap.status === 'action_required') return null;
  return (
    <EvidenceGapCard
      gap={gap}
      onFillCost={(text) => ctx.onFollowup(`补充成本/售价参数：${text}。请按此继续判断，并说明结论如何变化。`)}
      onBoundedConclusion={() => ctx.onFollowup('按现有证据给有界结论：明确结论的适用边界、置信度与仍缺失项，不要用模拟数据补齐。')}
    />
  );
}

function AssumedDataUI({ data }: { data: { noticeId: string } }) {
  const ctx = useChatCtx();
  const notice = ctx.state.assumedNotices.find((n) => n.id === data.noticeId);
  if (!notice || ctx.state.dismissedAssumedIds.includes(notice.id)) return null;
  return (
    <AssumedBanner
      notice={notice}
      modifying={ctx.modifyingAssumptionId === notice.id}
      onModify={ctx.onModifyAssumption}
      onDismiss={ctx.onDismissAssumption}
    />
  );
}

const RegisteredDataUIs = [
  makeAssistantDataUI({ name: 'plan', render: PlanDataUI }),
  makeAssistantDataUI({ name: 'assumed', render: AssumedDataUI }),
  makeAssistantDataUI({ name: 'evidence-gap', render: EvidenceGapDataUI }),
  makeAssistantDataUI({ name: 'activity', render: ActivityDataUI }),
  makeAssistantDataUI({ name: 'approval', render: ApprovalDataUI }),
  makeAssistantDataUI({ name: 'artifact', render: ArtifactDataUI }),
  makeAssistantDataUI({ name: 'question', render: QuestionDataUI }),
  makeAssistantDataUI({ name: 'evidence', render: EvidenceDataUI }),
  makeAssistantDataUI({ name: 'reflection', render: ReflectionDataUI }),
  makeAssistantDataUI({ name: 'route-switch', render: RouteSwitchDataUI }),
  makeAssistantDataUI({ name: 'critic', render: CriticDataUI }),
  makeAssistantDataUI({ name: 'conclusion', render: ConclusionDataUI }),
  makeAssistantDataUI({ name: 'agent-note', render: AgentNoteDataUI }),
  makeAssistantDataUI({ name: 'commentary', render: CommentaryDataUI }),
  makeAssistantDataUI({ name: 'completion', render: CompletionDataUI }),
  makeAssistantDataUI({ name: 'steer', render: SteerBadgeDataUI }),
];

// ---------------- 消息组件（GroupedParts 官方分组渲染） ----------------

function UserMessageUI() {
  return (
    <MessagePrimitive.Root className="flex justify-end">
      <div className="max-w-[85%] rounded-2xl rounded-br-md bg-muted px-4 py-3 sm:max-w-[75%]">
        <MessagePrimitive.GroupedParts
          groupBy={() => null}
          indicator="never"
        >
          {({ part }) => {
            switch (part.type) {
              case 'text':
                return <p className="whitespace-pre-wrap text-[15px] leading-7">{(part as { text: string }).text}</p>;
              case 'data':
                return null; // 已注册的 data 渲染器（steer 回执徽标）
              default:
                return null;
            }
          }}
        </MessagePrimitive.GroupedParts>
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessageUI() {
  return (
    <MessagePrimitive.Root className="space-y-4">
      <MessagePrimitive.GroupedParts
        groupBy={(part) => {
          const p = part as { type: string; name?: string };
          if (p.type === 'reasoning') return ['group-thought', 'group-reasoning'];
          if (p.type === 'tool-call') return ['group-thought', 'group-tool'];
          // route-switch 不进思考组：路线切换须在执行流中直接可见（用户指令「切换可见」），不随思考组折叠隐藏。
          if (p.type === 'data' && (p.name === 'reflection' || p.name === 'critic' || p.name === 'evidence')) return ['group-thought'];
          return null;
        }}
        indicator="empty"
      >
        {({ part, children }) => {
          switch (part.type) {
            case 'group-thought':
              return <ThoughtGroup part={part as GroupPartLike}>{children}</ThoughtGroup>;
            case 'group-tool':
              return <ToolGroupShell part={part as GroupPartLike}>{children}</ToolGroupShell>;
            case 'group-reasoning':
              return <>{children}</>;
            case 'indicator':
              return <WaitingIndicator />;
            case 'text': {
              const p = part as { text: string; status?: { type: string } };
              return <TextUI text={p.text} status={p.status} />;
            }
            case 'reasoning': {
              const p = part as { text: string; status?: { type: string } };
              return <ReasoningBlock text={p.text} status={p.status} />;
            }
            case 'tool-call': {
              // 已注册 Tool UI（makeAssistantToolUI）时返回 null 由注册表渲染；未注册走同一 ToolCard 兜底。
              const p = part as ToolCallMessagePartProps & { toolUI?: ReactNode };
              return p.toolUI ? null : <ToolCard {...p} />;
            }
            case 'data':
              return null; // 已注册的 data 渲染器（makeAssistantDataUI）
            default:
              return null;
          }
        }}
      </MessagePrimitive.GroupedParts>
    </MessagePrimitive.Root>
  );
}

// ---------------- 消息映射（薄适配：事件流 → ThreadMessageLike parts） ----------------

type Part = Exclude<ThreadMessageLike['content'], string>[number];

function buildMessages(args: {
  state: RunViewState;
  goal: string;
  priorUserTurns: { text: string; at?: string | null }[];
  runId: string;
  active: boolean;
}): ThreadMessageLike[] {
  const { state, goal, priorUserTurns, runId, active } = args;
  const messages: ThreadMessageLike[] = [];
  priorUserTurns.forEach((t, i) => {
    messages.push({ id: `prior-${i}`, role: 'user', content: [{ type: 'text', text: t.text }], createdAt: t.at ? new Date(t.at) : undefined });
  });
  messages.push({ id: 'goal', role: 'user', content: [{ type: 'text', text: goal }] });

  const parts: Part[] = [];
  const runStatus = state.snapshot?.run_status;
  const terminal = Boolean(runStatus && ['completed', 'failed', 'cancelled', 'interrupted'].includes(runStatus));
  const renderedTools = new Set<string>();
  const renderedApprovals = new Set<string>();
  const renderedArtifacts = new Set<string>();
  const renderedReflections = new Set<number>();
  const renderedRouteSwitches = new Set<string>();
  const renderedCritics = new Set<string>();
  const renderedQuestions = new Set<string>();
  let planPushed = false;
  const pushPlan = () => {
    if (!planPushed && state.snapshot?.plan) {
      planPushed = true;
      parts.push({ type: 'data', name: 'plan', data: {} });
      // 计划期默认假设明示条紧跟计划卡（自动填充·可改）。
      for (const n of state.assumedNotices) {
        if (n.kind === 'plan-default' && !state.dismissedAssumedIds.includes(n.id)) {
          parts.push({ type: 'data', name: 'assumed', data: { noticeId: n.id } });
        }
      }
    }
  };
  const renderedAssumed = new Set<string>();
  const renderedGaps = new Set<string>();
  const pushAssumedTimeout = () => {
    for (const n of state.assumedNotices) {
      if ((n.kind === 'clarification-timeout' || n.kind === 'auto-filled') && !renderedAssumed.has(n.id) && !state.dismissedAssumedIds.includes(n.id)) {
        renderedAssumed.add(n.id);
        parts.push({ type: 'data', name: 'assumed', data: { noticeId: n.id } });
      }
    }
  };
  let conclusionPushed = false;
  const pushConclusion = () => {
    // 终态时结论收编进完成回执卡，不再并列两张卡。
    if (!conclusionPushed && state.conclusion && !terminal) {
      conclusionPushed = true;
      parts.push({ type: 'data', name: 'conclusion', data: {} });
    }
  };
  const pushQuestion = (questionId: string) => {
    if (!renderedQuestions.has(questionId)) {
      renderedQuestions.add(questionId);
      parts.push({ type: 'data', name: 'question', data: { questionId } });
    }
  };

  for (const event of state.events) {
    const p = event.payload ?? {};
    switch (event.type) {
      case 'plan.created':
      case 'plan.revised':
        pushPlan();
        break;
      case 'tool.started': {
        const callId = str(p.tool_call_id) || event.event_id;
        const call = state.toolCalls[callId];
        if (call && !renderedTools.has(callId)) {
          renderedTools.add(callId);
          parts.push({
            type: 'tool-call',
            toolCallId: callId,
            toolName: call.tool,
            args: {},
            argsText: call.paramsSummary,
            result: call.status === 'running' ? undefined : (call.summary || ''),
            isError: call.status === 'failed',
          });
        }
        break;
      }
      case 'agent.completed': {
        const summary = str(p.summary);
        if (summary) parts.push({ type: 'data', name: 'agent-note', data: { role: event.agent_role ?? '', text: summary } });
        break;
      }
      case 'critic.completed': {
        const note = str(p.summary ?? p.verdict_label ?? p.verdict);
        if (note) parts.push({ type: 'reasoning', text: note });
        break;
      }
      case 'reflection.round':
      case 'reflection.completed':
      case 'requery':
      case 'requery.requested':
      case 'requery.completed':
      case 'requery.failed': {
        const roundNum = typeof p.round === 'number' ? p.round : (state.reflections.length ? state.reflections[state.reflections.length - 1].round : 1);
        if (!renderedReflections.has(roundNum)) {
          renderedReflections.add(roundNum);
          parts.push({ type: 'data', name: 'reflection', data: { round: roundNum } });
        }
        break;
      }
      case 'route.planned':
      case 'route.switched':
      case 'route.attempted':
      case 'route.exhausted': {
        const switchId = routeSwitchIdOfEvent(event);
        if (!renderedRouteSwitches.has(switchId)) {
          renderedRouteSwitches.add(switchId);
          parts.push({ type: 'data', name: 'route-switch', data: { switchId } });
        }
        break;
      }
      case 'critic.challenge':
      case 'critic.revision':
      case 'critic.revised': {
        const challengeId = str(p.challenge_id ?? p.id) || event.event_id;
        const targetId = state.criticChallenges.some((c) => c.challengeId === challengeId)
          ? challengeId
          : (state.criticChallenges[state.criticChallenges.length - 1]?.challengeId ?? challengeId);
        if (targetId && !renderedCritics.has(targetId)) {
          renderedCritics.add(targetId);
          parts.push({ type: 'data', name: 'critic', data: { challengeId: targetId } });
        }
        break;
      }
      case 'conclusion.created':
      case 'conclusion.ready':
      case 'run.conclusion':
        pushConclusion();
        break;
      case 'run.completed':
        pushConclusion();
        break;
      case 'input.required':
        pushQuestion(questionIdOfEvent(event));
        break;
      case 'clarification.timeout':
      case 'input.auto_filled':
        pushAssumedTimeout();
        break;
      case 'evidence.gap_diagnosed':
      case 'evidence.repair_attempted':
      case 'evidence.repaired':
      case 'evidence.action_required': {
        const gapId = str(p.gap_id ?? p.id) || 'gap-main';
        if (!renderedGaps.has(gapId)) {
          renderedGaps.add(gapId);
          parts.push({ type: 'data', name: 'evidence-gap', data: { gapId } });
        }
        break;
      }
      case 'evidence.added': {
        const count = Array.isArray(p.evidence_ids) ? p.evidence_ids.length : 1;
        const last = parts[parts.length - 1];
        if (last?.type === 'data' && last.name === 'evidence') {
          (last as { data: { count: number } }).data.count += count;
        } else {
          parts.push({ type: 'data', name: 'evidence', data: { count } });
        }
        break;
      }
      case 'approval.required': {
        const approvalRaw = (p.approval && typeof p.approval === 'object' ? p.approval : p) as Record<string, unknown>;
        const approvalId = str(approvalRaw.approval_id ?? approvalRaw.id);
        if (approvalId && !renderedApprovals.has(approvalId)) {
          renderedApprovals.add(approvalId);
          parts.push({ type: 'data', name: 'approval', data: { approvalId } });
        }
        break;
      }
      case 'artifact.created':
      case 'artifact.revised': {
        const artifactRaw = (p.artifact && typeof p.artifact === 'object' ? p.artifact : p) as Record<string, unknown>;
        const artifactId = str(artifactRaw.artifact_id ?? artifactRaw.id);
        const version = typeof artifactRaw.version === 'number' ? artifactRaw.version : 1;
        const artifactKey = `${artifactId}@${version}`;
        if (artifactId && !renderedArtifacts.has(artifactKey)) {
          renderedArtifacts.add(artifactKey);
          parts.push({ type: 'data', name: 'artifact', data: { artifactId, version } });
        }
        break;
      }
      default:
        break;
    }
  }
  pushPlan();
  for (const call of Object.values(state.toolCalls)) {
    if (!renderedTools.has(call.toolCallId)) {
      parts.push({
        type: 'tool-call',
        toolCallId: call.toolCallId,
        toolName: call.tool,
        args: {},
        argsText: call.paramsSummary,
        result: call.status === 'running' ? undefined : (call.summary || ''),
        isError: call.status === 'failed',
      });
    }
  }
  // 流式文本按 phase 分层：reasoning 进思考段，commentary 为进展播报，final/无标记为正文。
  for (const m of state.streamingMessages) {
    if (m.phase === 'reasoning') {
      parts.push({ type: 'reasoning', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' } });
    } else if (m.phase === 'commentary') {
      parts.push({ type: 'data', name: 'commentary', data: { messageId: m.messageId } });
    } else {
      const dupOfConclusion = state.conclusion && (state.conclusion.text.includes(m.text.trim()) || m.text.includes(state.conclusion.text.trim()));
      if (!dupOfConclusion) {
        parts.push({ type: 'text', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' } });
      }
    }
  }
  const coveredApprovals = new Set(parts.filter((p) => p.type === 'data' && p.name === 'approval').map((p) => (p as { data: { approvalId: string } }).data.approvalId));
  for (const approval of state.approvals) {
    if (!coveredApprovals.has(approval.approval_id)) parts.push({ type: 'data', name: 'approval', data: { approvalId: approval.approval_id } });
  }
  const coveredArtifacts = new Set(parts.filter((p) => p.type === 'data' && p.name === 'artifact').map((p) => `${(p as { data: { artifactId: string; version: number } }).data.artifactId}@${(p as { data: { version: number } }).data.version}`));
  for (const artifact of state.artifacts) {
    if (!coveredArtifacts.has(`${artifact.artifact_id}@${artifact.version}`)) {
      parts.push({ type: 'data', name: 'artifact', data: { artifactId: artifact.artifact_id, version: artifact.version } });
    }
  }
  for (const r of state.reflections) {
    if (!renderedReflections.has(r.round)) parts.push({ type: 'data', name: 'reflection', data: { round: r.round } });
  }
  for (const sw of state.routeSwitches) {
    if (!renderedRouteSwitches.has(sw.switchId)) parts.push({ type: 'data', name: 'route-switch', data: { switchId: sw.switchId } });
  }
  for (const c of state.criticChallenges) {
    if (!renderedCritics.has(c.challengeId)) parts.push({ type: 'data', name: 'critic', data: { challengeId: c.challengeId } });
  }
  // 提问双通道：事件未覆盖时（快照先到/回放错过）由 pendingQuestion 兜底渲染；已回答条目同样必达。
  for (const a of state.answeredQuestions) pushQuestion(a.questionId);
  if (state.pendingQuestion) pushQuestion(state.pendingQuestion.questionId);
  pushAssumedTimeout(); // 快照 scope.assumed 兜底（事件错过时仍明示）
  for (const g of state.evidenceGaps) {
    if (!renderedGaps.has(g.gapId)) {
      renderedGaps.add(g.gapId);
      parts.push({ type: 'data', name: 'evidence-gap', data: { gapId: g.gapId } });
    }
  }
  pushConclusion();
  if (Object.keys(state.toolCalls).length > 0 || state.events.length > 0) {
    parts.push({ type: 'data', name: 'activity', data: {} });
  }
  if (terminal) {
    parts.push({ type: 'data', name: 'completion', data: {} });
  }

  const status = active
    ? { type: 'running' as const }
    : runStatus === 'failed'
      ? { type: 'incomplete' as const, reason: 'error' as const }
      : runStatus === 'cancelled'
        ? { type: 'incomplete' as const, reason: 'cancelled' as const }
        : { type: 'complete' as const, reason: 'stop' as const };
  messages.push({ id: `run-${runId || 'current'}`, role: 'assistant', content: parts, status });

  for (const s of state.steers) {
    messages.push({
      id: `steer-${s.clientKey || s.steerId}`,
      role: 'user',
      content: [
        { type: 'data', name: 'steer', data: { steerId: s.clientKey || s.steerId } },
        { type: 'text', text: s.text },
      ],
    });
  }
  return messages;
}

// ---------------- Composer（原语 + 三态主按钮） ----------------

const DOMAINS: { key: string; label: string }[] = [
  { key: 'general', label: '综合经营' },
  { key: 'orders', label: '订单' },
  { key: 'inventory', label: '库存' },
  { key: 'selection', label: '选品' },
  { key: 'products', label: '商品' },
  { key: 'support', label: '客服' },
  { key: 'marketing', label: '营销' },
  { key: 'review', label: '经营复盘' },
];
const BUDGETS: { key: string; label: string }[] = [
  { key: 'light', label: '轻量 · 8 步' },
  { key: 'standard', label: '标准 · 12 步' },
  { key: 'deep', label: '深入 · 24 步' },
];

export interface CapabilityChip {
  key: string;
  label: string;
  instruction: string;
}

export type ComposerMode = 'new' | 'steer' | 'followup' | 'answer';

function AssistantComposer({
  mode, sending, modelLabel, options, onOptionsChange, onSend, onStop, stopping, placeholder,
  capabilities, onCapabilityPick,
}: {
  mode: ComposerMode;
  sending: boolean;
  modelLabel: string;
  options: ComposerOptions;
  onOptionsChange: (next: ComposerOptions) => void;
  onSend: (text: string) => void;
  onStop?: () => void;
  stopping?: boolean;
  placeholder?: string;
  capabilities?: CapabilityChip[];
  onCapabilityPick?: (chip: CapabilityChip) => void;
}) {
  const aui = useAui();
  const text = useAuiState((s) => s.composer.text);
  const dictating = useAuiState((s) => s.composer.dictation != null);
  const dictationSupported = WebSpeechDictationAdapter.isSupported();
  const hasText = text.trim().length > 0;

  const submit = () => {
    const value = text.trim();
    if (!value || sending) return;
    aui.composer().setText('');
    onSend(value);
  };

  const defaultPlaceholder = mode === 'answer'
    ? '回答上面的问题，或直接点选项作答…'
    : mode === 'steer'
      ? '运行中插话：补充约束、纠正方向，Agent 会在下一步前吸收（Enter 发送）'
      : mode === 'followup'
        ? '继续追问或追加要求，开启新一轮执行…'
        : '把经营目标交给 Agent，例如：检查最近 7 天发货异常，给我可执行方案';

  // 主按钮三态（官方 Stop/Send 状态机）：运行中空输入=停止；运行中有输入=插话发送；提问态=回答。
  const showStop = mode === 'steer' && !hasText && Boolean(onStop);

  return (
    <div>
      {mode === 'new' && capabilities && capabilities.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1.5" aria-label="能力快捷入口">
          <span className="text-[11px] text-muted-foreground">快捷能力</span>
          {capabilities.map((chip) => (
            <button
              key={chip.key}
              type="button"
              disabled={sending}
              onClick={() => {
                aui.composer().setText(chip.instruction);
                onCapabilityPick?.(chip);
                document.getElementById('agent-composer-input')?.focus();
              }}
              className="rounded-full border bg-card px-2.5 py-1 text-xs transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
            >
              {chip.label}
            </button>
          ))}
        </div>
      )}
    <ComposerPrimitive.Root className="rounded-[24px] border bg-card shadow-sm transition-shadow focus-within:shadow-md focus-within:ring-2 focus-within:ring-ring/30">
      <ComposerPrimitive.Input
        id="agent-composer-input"
        submitMode="none"
        placeholder={placeholder ?? defaultPlaceholder}
        aria-label={mode === 'steer' ? '插话输入' : mode === 'answer' ? '回答输入' : '任务输入'}
        className="max-h-[180px] min-h-[56px] w-full resize-none rounded-t-[24px] bg-transparent px-4 pt-3.5 text-[15px] leading-6 outline-none placeholder:text-muted-foreground"
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            submit();
          }
          if (e.key === 'Escape' && mode === 'steer' && onStop) {
            e.preventDefault();
            onStop();
          }
        }}
      />
      <ComposerPrimitive.DictationTranscript className="px-4 text-xs text-red-600" />
      <div className="flex flex-wrap items-center gap-1.5 px-2.5 pb-2.5">
        <Select value={options.modelPreference} onValueChange={(v) => onOptionsChange({ ...options, modelPreference: v })}>
          <SelectTrigger className="h-8 w-auto gap-1 rounded-full border-0 bg-muted/60 px-2.5 text-xs shadow-none" aria-label="模型选择">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="auto">自动 · {modelLabel}</SelectItem>
            <SelectItem value="current">{modelLabel}</SelectItem>
          </SelectContent>
        </Select>
        {mode === 'new' && (
          <>
            <Select value={options.domain} onValueChange={(v) => onOptionsChange({ ...options, domain: v })}>
              <SelectTrigger className="h-8 w-auto gap-1 rounded-full border-0 bg-muted/60 px-2.5 text-xs shadow-none" aria-label="业务范围">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>{DOMAINS.map((d) => <SelectItem key={d.key} value={d.key}>{d.label}</SelectItem>)}</SelectContent>
            </Select>
            <Select value={options.budgetKey} onValueChange={(v) => onOptionsChange({ ...options, budgetKey: v })}>
              <SelectTrigger className="h-8 w-auto gap-1 rounded-full border-0 bg-muted/60 px-2.5 text-xs shadow-none" aria-label="预算档位">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>{BUDGETS.map((b) => <SelectItem key={b.key} value={b.key}>{b.label}</SelectItem>)}</SelectContent>
            </Select>
          </>
        )}
        {mode === 'steer' && <span className="px-1 text-xs text-muted-foreground">插话只影响后续步骤 · Esc 停止</span>}
        {mode === 'answer' && <span className="px-1 text-xs text-amber-700">正在等你回答 · 点选项或在此回复</span>}
        <span className="ml-auto flex items-center gap-1.5">
          {dictationSupported ? (
            <>
              {!dictating && (
                <ComposerPrimitive.Dictate
                  className="grid h-8 w-8 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  aria-label="语音输入"
                  title="语音输入（浏览器识别）"
                >
                  <Mic className="h-4 w-4" />
                </ComposerPrimitive.Dictate>
              )}
              {dictating && (
                <ComposerPrimitive.StopDictation
                  className="grid h-8 w-8 animate-pulse place-items-center rounded-full bg-red-50 text-red-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  aria-label="停止语音输入"
                  title="停止语音输入"
                >
                  <Square className="h-3.5 w-3.5" />
                </ComposerPrimitive.StopDictation>
              )}
            </>
          ) : (
            <button
              type="button"
              disabled
              className="grid h-8 w-8 place-items-center rounded-full text-muted-foreground opacity-50"
              title="当前浏览器不支持语音识别，请使用 Chrome / Edge 或键盘输入"
              aria-label="语音输入（当前浏览器不支持）"
            >
              <MicOff className="h-4 w-4" />
            </button>
          )}
          {showStop ? (
            <button
              type="button"
              disabled={stopping}
              onClick={onStop}
              aria-label="停止运行（Esc）"
              title="停止运行（Esc）"
              className="grid h-8 w-8 place-items-center rounded-full bg-destructive text-destructive-foreground transition-opacity hover:opacity-85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
            >
              {stopping ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-3.5 w-3.5" />}
            </button>
          ) : (
            <button
              type="button"
              disabled={!hasText || sending}
              onClick={submit}
              aria-label={mode === 'steer' ? '发送插话' : mode === 'answer' ? '发送回答' : '发送'}
              title={mode === 'steer' ? '发送插话' : mode === 'answer' ? '发送回答' : '发送'}
              className={cn(
                'relative grid h-8 place-items-center rounded-full bg-foreground text-background transition-opacity hover:opacity-85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-30',
                mode === 'answer' ? 'w-auto gap-1 px-3' : 'w-8',
              )}
            >
              {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
              {mode === 'answer' && <span className="text-xs font-medium">回答</span>}
              {mode === 'steer' && hasText && (
                <span className="absolute -right-1 -top-1 rounded-full bg-primary px-1 text-[9px] font-medium leading-3 text-primary-foreground">插话</span>
              )}
            </button>
          )}
        </span>
      </div>
    </ComposerPrimitive.Root>
    </div>
  );
}

// ---------------- 主组件 ----------------

export interface AssistantChatProps {
  ctxValue: AssistantChatContextValue;
  goal: string;
  priorUserTurns: { text: string; at?: string | null }[];
  runId: string;
  loading: boolean;
  loadError: string;
  onRetryLoad: () => void;
  composerMode: ComposerMode;
  sending: boolean;
  modelLabel: string;
  composerOptions: ComposerOptions;
  onComposerOptionsChange: (next: ComposerOptions) => void;
  onSend: (text: string) => void;
  onStop?: () => void;
  stopping?: boolean;
  composerPlaceholder?: string;
  connectionState: RunConnectionState;
  welcome?: ReactNode;
  capabilities?: CapabilityChip[];
  onCapabilityPick?: (chip: CapabilityChip) => void;
}

export default function AssistantChat(props: AssistantChatProps) {
  const { ctxValue, goal, priorUserTurns, runId, loading, loadError } = props;
  const messages = useMemo(
    () => (runId ? buildMessages({ state: ctxValue.state, goal, priorUserTurns, runId, active: ctxValue.active }) : []),
    [ctxValue.state, goal, priorUserTurns, runId, ctxValue.active],
  );
  // 新动态角标：用户上翻阅读时新事件不打断，回到底部按钮带「有新动态」提示。
  const seenSeqRef = useRef(0);
  const [hasNewDynamic, setHasNewDynamic] = useState(false);
  const lastSeq = ctxValue.state.lastSeq;
  useEffect(() => {
    if (lastSeq > seenSeqRef.current) setHasNewDynamic(true);
  }, [lastSeq]);
  const onViewportScroll = (e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    if (atBottom) {
      seenSeqRef.current = lastSeq;
      setHasNewDynamic(false);
    }
  };

  const dictation = useMemo(() => new WebSpeechDictationAdapter({ language: 'zh-CN', interimResults: true }), []);
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages,
    convertMessage: (m) => m,
    isRunning: ctxValue.active,
    isLoading: loading,
    onNew: async (message) => {
      const text = message.content
        .filter((p): p is { type: 'text'; text: string } => p.type === 'text')
        .map((p) => p.text)
        .join('')
        .trim();
      if (text) props.onSend(text);
    },
    onCancel: async () => { props.onStop?.(); },
    adapters: { dictation },
  });

  const hintText = props.composerMode === 'answer'
    ? '点选项直接作答 · Enter 发送回答 · Shift+Enter 换行'
    : props.composerMode === 'steer'
      ? 'Enter 发送插话 · Shift+Enter 换行 · Esc 停止运行'
      : 'Enter 发送 · Shift+Enter 换行 · ⌘K 新建任务';

  return (
    <ChatCtx.Provider value={ctxValue}>
      <AssistantRuntimeProvider runtime={runtime}>
        {RegisteredToolUIs.map((ToolUI, i) => <ToolUI key={i} />)}
        {RegisteredDataUIs.map((DataUI, i) => <DataUI key={i} />)}
        <ThreadPrimitive.Root className="flex h-full min-h-0 flex-col">
          <ThreadPrimitive.Viewport
            autoScroll={Boolean(runId)}
            scrollToBottomOnRunStart
            scrollToBottomOnThreadSwitch
            onScroll={onViewportScroll}
            className="relative min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-6"
            aria-label="对话流"
          >
            <div className="mx-auto w-full max-w-[820px] space-y-6">
              {loading && !ctxValue.state.snapshot ? (
                <div className="space-y-3" role="status" aria-label="正在恢复运行现场">
                  <Skeleton className="ml-auto h-10 w-2/3 rounded-2xl" />
                  <Skeleton className="h-24 w-full rounded-xl" />
                  <Skeleton className="h-10 w-1/2 rounded-lg" />
                  <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" /> 正在恢复运行现场…</p>
                </div>
              ) : loadError && !ctxValue.state.snapshot ? (
                <div className="rounded-xl border border-destructive/30 bg-destructive/5 p-4 text-sm" role="alert">
                  <p className="font-medium text-destructive">运行详情暂时不可用</p>
                  <p className="mt-1 text-muted-foreground">{loadError}。运行本身不会因页面刷新而重新执行；服务恢复后用同一链接即可回到现场。</p>
                  <Button size="sm" className="mt-2" onClick={props.onRetryLoad}>重试</Button>
                </div>
              ) : (
                <>
                  <ThreadPrimitive.Empty>{props.welcome}</ThreadPrimitive.Empty>
                  <ThreadPrimitive.Messages components={{ UserMessage: UserMessageUI, AssistantMessage: AssistantMessageUI }} />
                </>
              )}
            </div>
            <ThreadPrimitive.ScrollToBottom className="sticky bottom-3 left-1/2 z-10 mx-auto flex -translate-x-0 items-center gap-1 rounded-full border bg-card px-3 py-1.5 text-xs shadow-md hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <ArrowDown className="h-3.5 w-3.5" /> 回到底部
              {hasNewDynamic && <span className="rounded-full bg-primary px-1.5 py-0.5 text-[10px] font-medium leading-none text-primary-foreground">有新动态</span>}
            </ThreadPrimitive.ScrollToBottom>
          </ThreadPrimitive.Viewport>
          <div className="border-t px-4 py-3 sm:px-6">
            <div className="mx-auto w-full max-w-[820px] space-y-2">
              {runId && (
                <RunStatusLine
                  state={ctxValue.state}
                  connectionState={props.connectionState}
                  active={ctxValue.active}
                  onStop={props.onStop}
                  stopping={props.stopping}
                />
              )}
              <AssistantComposer
                mode={props.composerMode}
                sending={props.sending}
                modelLabel={props.modelLabel}
                options={props.composerOptions}
                onOptionsChange={props.onComposerOptionsChange}
                onSend={props.onSend}
                onStop={props.onStop}
                stopping={props.stopping}
                placeholder={props.composerPlaceholder}
                capabilities={props.capabilities}
                onCapabilityPick={props.onCapabilityPick}
              />
              <p className="text-center text-[11px] text-muted-foreground">{hintText}</p>
            </div>
          </div>
        </ThreadPrimitive.Root>
      </AssistantRuntimeProvider>
    </ChatCtx.Provider>
  );
}

export function ChatSkeleton() {
  return (
    <div className="space-y-3" aria-hidden>
      <Skeleton className="ml-auto h-10 w-2/3 rounded-2xl" />
      <Skeleton className="h-24 w-full rounded-xl" />
      <Skeleton className="h-10 w-1/2 rounded-lg" />
    </div>
  );
}
