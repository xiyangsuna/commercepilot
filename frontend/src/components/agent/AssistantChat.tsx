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
import { createContext, memo, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive,
  WebSpeechDictationAdapter, makeAssistantDataUI, makeAssistantToolUI,
  useAui, useAuiState, useExternalStoreRuntime,
  type ThreadMessageLike, type ToolCallMessagePartProps,
} from '@assistant-ui/react';
import {
  AlertTriangle, ArrowDown, ArrowUp, CheckCircle2, ChevronDown, ChevronRight,
  CircleHelp, Compass, Cpu, Database, FileText, Loader2, Mic, MicOff, RefreshCcw, RotateCcw, Route, Search, Send,
  ShieldAlert, Sparkles, Square, Wrench, XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import { formatIntentConfidence, type AgentEvidence, type AgentPlan } from '../../types';
import type { RunConnectionState } from '../../live';
import ActionApprovalCard from './ActionApprovalCard';
import ArtifactFileCard from './ArtifactFileCard';
import PlanView, { LivePlanView, PlanPreviewView, roleLabel } from './PlanView';
import { AnsweredQuestionCard, QuestionCard, scrollToQuestionCard } from './QuestionCard';
import { AssumedBanner } from './AssumedBanner';
import { EvidenceGapCard } from './EvidenceGapCard';
import RunStatusLine from './RunStatusLine';
import RunTimeline from './RunTimeline';
import SafeMarkdown from './SafeMarkdown';
import { isFastPathRun, isPlanFallbackRun, questionIdOfEvent, routeSwitchIdOfEvent, runStreamMode, stepProgress, streamMessageIdOfEvent, touchpointCount, type AssumedNotice, type ConclusionSection, type EvidenceGap, type RouteSwitch, type RunConclusion, type RunViewState, type StreamingMessage, type ToolCallState } from './runReducer';
import { useNow } from './useNow';
import { RunModelBadge, StreamModeBadge, stopReasonLabel } from './statusMeta';
import { isStagedStream, streamModeLabel } from '../streamMode';
import { humanDeciderLabel, humanRouteSwitchText, humanToolErrorLinkage, humanToolGroupLabel, humanToolResultLine, humanToolTitle, humanizePartialArgs, ERROR_KIND_HUMAN, TOOL_HUMAN_TITLES } from './toolHuman';
import { ClaimSectionView, ConfidenceBadge, EvidenceBadgeRow, GapListView, QualityBadge, ReceiptFourSections, RiskListView } from './ConclusionView';
import { splitStableTail, type GapItem } from './conclusionContract';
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

// 单时钟源见 useNow.ts（全工作台共享 1s tick）。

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
 * 视图 memo 化：call 对象引用不变（reducer 只为变化的调用建新对象）时整卡跳过重渲染，
 * 已终态条目不再随事件帧重排（item 原地更新，S7）。
 */
function ToolCard(props: ToolCallMessagePartProps) {
  const ctx = useChatCtx();
  const call = ctx.state.toolCalls[props.toolCallId];
  return (
    <ToolCardView
      toolCallId={props.toolCallId}
      toolName={props.toolName}
      argsText={props.argsText || ''}
      resultText={typeof props.result === 'string' ? props.result : ''}
      isError={Boolean(props.isError)}
      statusRunning={props.status.type === 'running'}
      call={call}
      onEvidenceClick={ctx.onEvidenceClick}
      onRetryStep={ctx.onRetryStep}
    />
  );
}

interface ToolCardViewProps {
  toolCallId: string;
  toolName: string;
  argsText: string;
  resultText: string;
  isError: boolean;
  statusRunning: boolean;
  call?: ToolCallState;
  onEvidenceClick?: (evidenceId: string) => void;
  onRetryStep?: (call: ToolCallState) => void;
}

const ToolCardView = memo(function ToolCardView(props: ToolCardViewProps) {
  const [open, setOpen] = useState(false);
  const call = props.call;
  const running = props.statusRunning || call?.status === 'running';
  const failed = props.isError || call?.status === 'failed';
  const unknown = call?.status === 'unknown';
  const title = humanToolTitle(props.toolName, call?.humanSummary);
  const resultLine = humanToolResultLine(call);
  const params = call?.paramsSummary || props.argsText || '';
  const rawSummary = call?.summary || props.resultText;
  const dur = durationText(call);
  const now = useNow(running);
  const localSec = running && call?.startedAt
    ? Math.max(0, Math.floor((now - new Date(call.startedAt).getTime()) / 1000))
    : null;
  // 后端 elapsed_s（2s 周期）与本地时钟取大：进度真实且秒数平滑。
  const runningSec = running
    ? Math.max(localSec ?? 0, call?.elapsedS != null ? Math.round(call.elapsedS) : 0) || localSec
    : null;
  const expandable = Boolean(params || rawSummary || call?.evidenceSummary || call?.partialArgsText || (call?.evidenceIds.length ?? 0) > 0 || (call?.framesCount ?? 0) > 0 || (call?.retryCount ?? 0) > 0);
  const deciderLabel = call ? humanDeciderLabel(call.deciderSource) : '';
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
        {deciderLabel && (
          <Badge
            variant={call?.deciderSource === 'model' ? 'info' : 'muted'}
            className="shrink-0 text-[11px]"
            title={call?.deciderSource === 'model' ? '由模型在执行循环中决定调用此工具并生成参数' : '非模型决定：回退/路线路径决定调用'}
          >
            {deciderLabel}
          </Badge>
        )}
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
        {(call?.retryCount ?? 0) > 0 && (
          <Badge variant="warning" className="shrink-0 text-[11px]" title={call?.lastRetryReason || undefined}>
            重试 {call!.retryCount}{call?.lastRetryReason ? ` · ${call.lastRetryReason}` : ''}
          </Badge>
        )}
        {call && humanToolErrorLinkage(call) && (
          <Badge
            variant={humanToolErrorLinkage(call)!.tone === 'sky' ? 'info' : 'warning'}
            className="max-w-56 shrink-0 truncate text-[11px]"
            title={humanToolErrorLinkage(call)!.label}
          >
            {humanToolErrorLinkage(call)!.label}
          </Badge>
        )}
        {running && runningSec != null && (
          <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{runningSec}s</span>
        )}
        {!running && dur && <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">耗时 {dur}</span>}
        {!running && (call?.evidenceIds.length ?? 0) > 0 && (
          <span
            role="button"
            tabIndex={0}
            className="shrink-0 text-[11px] text-primary underline-offset-2 hover:underline"
            onClick={(e) => { e.stopPropagation(); props.onEvidenceClick?.(call!.evidenceIds[0]); }}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.stopPropagation(); props.onEvidenceClick?.(call!.evidenceIds[0]); } }}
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
          {(call?.retryCount ?? 0) > 0 && (
            <p className="text-xs leading-5 text-amber-700">网关已重试 {call!.retryCount} 次{call?.lastRetryReason ? `，原因：${call.lastRetryReason}` : ''}。</p>
          )}
          {call?.errorKind && (
            <p className="text-xs leading-5 text-muted-foreground">
              失败分类：{ERROR_KIND_HUMAN[call.errorKind] ?? call.errorKind}
              {call.retryable != null ? (call.retryable ? ' · 可重试' : ' · 同参重试无意义') : ''}
              {call.fallbackTools.length > 0 && <> · 替代工具：{call.fallbackTools.map((t) => humanToolTitle(t)).join('、')}</>}
              {call.routeLinked && <> · 已与替代路线联动{call.routeLabel ? `（${call.routeLabel}）` : ''}</>}
            </p>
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
          {call?.partialArgsText && (
            <div>
              <p className="text-[11px] font-medium text-muted-foreground">参数流式原文（模型生成中逐字到达）</p>
              <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/60 p-2 font-mono text-xs leading-5">{call.partialArgsText}</pre>
            </div>
          )}
          <p className="font-mono text-[11px] text-muted-foreground">工具 {props.toolName}</p>
          {unknown && <p className="flex items-center gap-1 text-xs text-destructive"><AlertTriangle className="h-3.5 w-3.5" />已提交但未收到回执，系统不会自动重发，请等待核对。</p>}
          {failed && props.onRetryStep && call && (
            <Button size="sm" variant="outline" onClick={() => props.onRetryStep?.(call)}>
              <RotateCcw /> 让 Agent 重试这一步
            </Button>
          )}
        </div>
      )}
    </div>
  );
}, (prev, next) => prev.call === next.call
  && prev.toolCallId === next.toolCallId
  && prev.toolName === next.toolName
  && prev.argsText === next.argsText
  && prev.resultText === next.resultText
  && prev.isError === next.isError
  && prev.statusRunning === next.statusRunning);

/** 按工具名注册官方 Tool UI 渲染器（makeAssistantToolUI）；未注册工具在 GroupedParts 中走同一 ToolCard 兜底。 */
const RegisteredToolUIs = Object.keys(TOOL_HUMAN_TITLES).map((toolName) =>
  makeAssistantToolUI({ toolName, render: ToolCard }),
);

// ---------------- 思考段（GroupedParts 的 group-thought / group-reasoning / group-tool） ----------------

/** Critic 裁决词人话映射（后端 verdict token 不直出）。 */
const VERDICT_LABELS: Record<string, string> = {
  continue: '审查通过，继续执行', pass: '审查通过', passed: '审查通过',
  revise: '审查要求修正', reject: '审查未通过', blocked: '约束拦截，待处理',
  insufficient_evidence: '部分查证（降级结论）', partial: '部分查证（降级结论）',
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
  const ctx = useChatCtx();
  const staged = isStagedStream(runStreamMode(ctx.state));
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
        {streaming ? (staged ? '思考摘要生成中…' : '思考中…') : `思考 · ${summaryLine}`}
        {staged && <Badge variant="warning" className="text-[10px]">分阶段摘要</Badge>}
        <span className="ml-auto">{open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {open && staged && (
        <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-amber-200 bg-amber-50/60 px-2.5 py-1.5 text-xs leading-5 text-amber-800" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          当前模型不支持流式，分阶段呈现思考摘要（阶段完成时整段出现，非逐字输出）。
        </p>
      )}
      {open && (
        <div className="mt-1 leading-6">
          {/* 双区渲染：稳定前缀锁定（已闭合句子），尾部可变（未闭合片段），增量不跳变。 */}
          {(() => {
            const { stable, tail } = splitStableTail(text, !streaming);
            return (
              <>
                {stable && <SafeMarkdown text={stable} className="space-y-1.5 text-sm leading-6" />}
                {tail && (
                  <p className="whitespace-pre-wrap text-sm leading-6 text-muted-foreground">
                    {tail}
                    <span className="ml-0.5 inline-block h-3.5 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />
                  </p>
                )}
                {streaming && !tail && <span className="ml-0.5 inline-block h-3.5 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />}
              </>
            );
          })()}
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
      if (runningTool) {
        return runningTool.partialArgsText && !runningTool.progressLabel
          ? humanizePartialArgs(runningTool.tool, runningTool.partialArgsText, runningTool.humanSummary)
          : `正在${humanToolTitle(runningTool.tool, runningTool.humanSummary)}`;
      }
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
  const now = useNow(ctx.active);
  const since = ctx.state.modelWaitSince;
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
  const phaseLabel = ctx.state.latestPhase?.label || ctx.state.latestSignal?.label || '正在思考与执行';
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
      <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden />
      {phaseLabel} · 已等待 {seconds} 秒
    </p>
  );
}

// ---------------- data 渲染器（makeAssistantDataUI 注册） ----------------

/**
 * 意图识别卡（intent.identified 首事件）：对话流首条呈现——意图类别、
 * 置信度、理由一句话与走向（快速直答/完整分析）；source=rule 标注「规则识别」。
 * 快速通道同样显示本卡（走向标注快速直答），不套问题拆解卡。
 */
function IntentDataUI() {
  const ctx = useChatCtx();
  const info = ctx.state.intentInfo ?? ctx.state.snapshot?.intent_info ?? null;
  if (!info) return null;
  const fast = info.route === 'fast_path';
  const pct = info.confidence != null ? Math.round(info.confidence * 100) : null;
  return (
    <div className="rounded-xl border bg-card p-3.5" aria-label={`意图识别：${info.label}，${fast ? '快速直答' : '完整分析'}`}>
      <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
        <Compass className="h-4 w-4 text-primary" aria-hidden /> 意图识别
        <Badge variant="info" className="text-[11px]" title={`后端意图：${info.intent}`}>{info.label}</Badge>
        <Badge variant={fast ? 'success' : 'outline'} className="text-[11px]">
          {fast ? '快速直答' : '完整分析'}
        </Badge>
        {info.source === 'rule' && (
          <Badge variant="muted" className="text-[11px]" title="由确定性规则识别（非模型判断）">规则识别</Badge>
        )}
        {info.source === 'model' && (
          <Badge variant="outline" className="text-[11px]" title="由模型识别">模型识别</Badge>
        )}
        <span className="ml-auto text-xs tabular-nums text-muted-foreground">{formatIntentConfidence(info)}</span>
      </p>
      {pct != null && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={`意图置信度 ${pct}%`}>
          <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${pct}%` }} />
        </div>
      )}
      {info.rationale && (
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          <span className="font-medium text-foreground">识别理由：</span>{info.rationale}
        </p>
      )}
      <p className="mt-1.5 text-xs leading-5 text-muted-foreground">
        {fast
          ? '本轮走快速直答：直接回答，不套完整分析流程。'
          : '本轮走完整分析：下方先拆解子问题，再逐个取证处理。'}
      </p>
    </div>
  );
}

function PlanDataUI() {
  const ctx = useChatCtx();
  const plan = ctx.state.snapshot?.plan ?? null;
  // 快速通道（闲聊直答）不套闭环计划卡：思考与流式文本即全部呈现。
  if (isFastPathRun(ctx.state)) return null;
  // 模型驱动循环：计划只由 plan.updated 维护（无快照正式计划）时渲染模型计划清单。
  if (!plan && ctx.state.livePlanSteps.length > 0) {
    return (
      <LivePlanView
        liveSteps={ctx.state.livePlanSteps}
        liveVersion={ctx.state.livePlanVersion}
        changes={ctx.state.livePlanChanges}
        removed={ctx.state.livePlanRemoved}
        toolCalls={ctx.state.toolCalls}
        stepStates={ctx.state.steps}
      />
    );
  }
  // 正式计划未到：渲染草稿预览（plan.preview/step_added 增量），plan.created 后权威替换。
  if (!plan) {
    return ctx.state.planPreview ? <PlanPreviewView preview={ctx.state.planPreview} /> : null;
  }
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
      liveSteps={ctx.state.livePlanSteps}
      livePlanChanges={ctx.state.livePlanChanges}
      livePlanRemoved={ctx.state.livePlanRemoved}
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

/** 推理行证据角标：based_on_evidence_ids + tool_result_refs（点开即证据卡）。 */
function ReasoningEvidenceRefs({ basedOnEvidenceIds, toolResultRefs }: {
  basedOnEvidenceIds: string[];
  toolResultRefs: Record<string, string[]>;
}) {
  const ctx = useChatCtx();
  const refEntries = Object.entries(toolResultRefs).filter(([, ids]) => ids.length > 0);
  if (!basedOnEvidenceIds.length && !refEntries.length) return null;
  return (
    <div className="mt-1.5 space-y-1">
      {basedOnEvidenceIds.length > 0 && (
        <EvidenceBadgeRow ids={basedOnEvidenceIds} onEvidenceClick={ctx.onEvidenceClick} evidenceById={ctx.evidenceById} label="本轮依据" />
      )}
      {refEntries.map(([toolCallId, ids]) => {
        const call = ctx.state.toolCalls[toolCallId];
        return (
          <EvidenceBadgeRow
            key={toolCallId}
            ids={ids}
            onEvidenceClick={ctx.onEvidenceClick}
            evidenceById={ctx.evidenceById}
            label={call ? `${humanToolTitle(call.tool, call.humanSummary)}产出` : '工具产出'}
          />
        );
      })}
    </div>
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
      <ReasoningEvidenceRefs basedOnEvidenceIds={r.basedOnEvidenceIds} toolResultRefs={r.toolResultRefs} />
    </div>
  );
}

/** 规划轮次行（plan.round）：规划理由 + 结构化证据引用，思考链中途引用可见。 */
function PlanRoundDataUI({ data }: { data: { round: number } }) {
  const ctx = useChatCtx();
  const r = ctx.state.planRounds.find((x) => x.round === data.round);
  if (!r) return null;
  return (
    <div className="rounded-lg border bg-card px-3 py-2 text-sm" aria-label={`第 ${r.round} 轮规划`}>
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-muted-foreground">
        <Sparkles className="h-3.5 w-3.5" aria-hidden /> {r.label}
      </p>
      {r.detail && <p className="mt-1 leading-6">{r.detail}</p>}
      <ReasoningEvidenceRefs basedOnEvidenceIds={r.basedOnEvidenceIds} toolResultRefs={r.toolResultRefs} />
    </div>
  );
}

/** 流式推理条目（reasoning.delta/completed）：稳定前缀锁定 + 尾部可变双区渲染。 */
function ReasoningStreamDataUI({ data }: { data: { itemId: string } }) {
  const ctx = useChatCtx();
  const item = ctx.state.reasoningItems.find((x) => x.itemId === data.itemId);
  const [open, setOpen] = useState(true);
  useEffect(() => {
    if (!item?.done) return undefined;
    const timer = window.setTimeout(() => setOpen(false), 1500);
    return () => window.clearTimeout(timer);
  }, [item?.done]);
  if (!item?.text) return null;
  const staged = isStagedStream(runStreamMode(ctx.state));
  const isFirstReasoning = ctx.state.reasoningItems[0]?.itemId === item.itemId;
  const firstLine = item.text.split('\n').find((l) => l.trim())?.trim() ?? '';
  const summaryLine = firstLine.length > 60 ? `${firstLine.slice(0, 60)}…` : firstLine;
  return (
    <div className="rounded-lg border bg-muted/20 px-3 py-2 text-sm" aria-label={item.done ? '思考摘要' : '思考中'}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-busy={!item.done}
        className="flex w-full items-center gap-1.5 text-left text-[13px] font-medium text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Sparkles className={cn('h-3.5 w-3.5', !item.done && 'animate-pulse text-primary')} aria-hidden />
        {item.done ? `思考 · ${summaryLine}` : staged ? '思考摘要生成中…' : '思考中…'}
        {staged && <Badge variant="warning" className="text-[10px]">分阶段摘要</Badge>}
        <span className="ml-auto">{open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {open && staged && isFirstReasoning && (
        <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-amber-200 bg-amber-50/60 px-2.5 py-1.5 text-xs leading-5 text-amber-800" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          当前模型不支持流式，分阶段呈现思考摘要（阶段完成时整段出现，非逐字输出）。
        </p>
      )}
      {open && (
        <div className="mt-1 leading-6">
          {item.stableText && <SafeMarkdown text={item.stableText} className="space-y-1.5 text-sm leading-6" />}
          {item.tailText && (
            <p className="whitespace-pre-wrap text-sm leading-6 text-muted-foreground">
              {item.tailText}
              <span className="ml-0.5 inline-block h-3.5 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * 非流式阶段摘要（plan.phase 内容）：规划等待期呈现带真实状态内容的阶段序列
 * （阶段 + 已读证据/比对对象等确定性状态），不编造推理；正式计划到达后收起为一行。
 */
function StageSummaryDataUI() {
  const ctx = useChatCtx();
  const milestones = ctx.state.phaseMilestones;
  const staged = isStagedStream(runStreamMode(ctx.state));
  if (!milestones.length) return null;
  const planReady = Boolean(ctx.state.snapshot?.plan);
  const latest = milestones[milestones.length - 1];
  if (planReady) {
    return (
      <p className="flex items-center gap-1.5 px-1 text-xs leading-5 text-muted-foreground" role="status">
        <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden />
        规划阶段：{milestones.map((m) => m.label).join(' → ')}
        {staged && <span>（当前模型不支持流式，分阶段呈现思考摘要）</span>}
      </p>
    );
  }
  return (
    <div className="rounded-lg border bg-muted/20 px-3 py-2 text-sm" role="status" aria-label="规划阶段摘要">
      <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" aria-hidden /> 规划进展
        {staged && <Badge variant="warning" className="text-[10px]">分阶段摘要</Badge>}
      </p>
      {staged && (
        <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-amber-200 bg-amber-50/60 px-2.5 py-1.5 text-xs leading-5 text-amber-800" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          当前模型不支持流式，分阶段呈现思考摘要（阶段完成时整段出现，非逐字输出）。
        </p>
      )}
      <ul className="mt-1.5 space-y-1">
        {milestones.slice(-4).map((m, i, arr) => (
          <li key={`${m.seq}-${i}`} className={cn('flex items-start gap-1.5 text-xs leading-5', i === arr.length - 1 ? 'text-foreground' : 'text-muted-foreground')}>
            <span className={cn('mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full', i === arr.length - 1 ? 'live-breath bg-primary' : 'bg-muted-foreground/40')} aria-hidden />
            <span>{m.label}{m.detail ? ` · ${m.detail}` : ''}</span>
          </li>
        ))}
      </ul>
      {latest.detail && <p className="mt-1 text-xs text-muted-foreground">当前：{latest.label} · {latest.detail}</p>}
    </div>
  );
}

/** 单条路线尝试行（组内展开呈现）：明示换了什么、为什么、走通没有；任务继续而非中断。 */
const RouteSwitchRow = memo(function RouteSwitchRow({ sw }: { sw: RouteSwitch }) {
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
});

/**
 * 路线组聚合卡（S11）：同批 route.planned 的尝试聚合为一张可展开卡，
 * 默认折叠显示「已尝试 N 条路线 · 成功 M」，展开看逐条；避免同簇刷屏。
 */
function RouteGroupDataUI({ data }: { data: { groupId: string } }) {
  const ctx = useChatCtx();
  const [open, setOpen] = useState(false);
  const members = ctx.state.routeSwitches.filter((r) => r.groupId === data.groupId);
  if (!members.length) return null;
  const attempts = members.filter((r) => r.outcome !== 'planned');
  const succeeded = attempts.filter((r) => r.outcome === 'repaired' || r.outcome === 'evidence_added').length;
  const exhausted = members.some((r) => r.outcome === 'exhausted');
  const pending = attempts.some((r) => r.outcome === 'pending');
  const plannedCount = members.find((r) => r.eventType === 'route.planned')?.routeCount ?? 0;
  const headline = attempts.length
    ? `路线组 · 已尝试 ${attempts.length} 条路线 · 成功 ${succeeded}`
    : `路线组 · 已规划 ${plannedCount || members.length} 条替代路线`;
  return (
    <div
      className={cn('rounded-lg border px-3 py-2 text-sm', exhausted ? 'border-amber-300 bg-amber-50/70' : 'border-sky-200 bg-sky-50/60')}
      role="status"
      aria-label={headline}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center gap-1.5 text-left text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Route className={cn('h-3.5 w-3.5', exhausted ? 'text-amber-600' : 'text-sky-600')} aria-hidden />
        {headline}
        {pending && <Badge variant="info" className="text-[11px]">绕路中</Badge>}
        {succeeded > 0 && <Badge variant="success" className="text-[11px]">已走通</Badge>}
        {exhausted && <Badge variant="warning" className="text-[11px]">路线耗尽</Badge>}
        <span className="ml-auto flex items-center gap-1 text-muted-foreground">
          {open ? '收起' : '展开逐条'}
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        </span>
      </button>
      {open && (
        <div className="mt-2 space-y-1.5">
          {members.map((sw) => <RouteSwitchRow key={sw.switchId} sw={sw} />)}
        </div>
      )}
    </div>
  );
}

/** 轻量活动条目（decider/memory/工具修复/看门狗等）：思考组内一行呈现。 */
function NoteDataUI({ data }: { data: { noteId: string } }) {
  const ctx = useChatCtx();
  const note = ctx.state.activityNotes.find((n) => n.id === data.noteId);
  if (!note) return null;
  return (
    <p className="flex items-start gap-1.5 px-1 text-xs leading-5 text-muted-foreground" role="status">
      <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
      <span>{note.label}{note.detail ? ` · ${note.detail}` : ''}</span>
    </p>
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

const SECTION_KIND_LABELS: Record<string, string> = {
  claim: '', summary: '小结', risk: '风险', gap: '缺口', next_action: '下一步', caveat: '边界说明', evidence: '证据',
};

/** 缺口补齐入口：管理端路由直达配置页，其余以追问续跑（补完续跑入口）。 */
const GAP_ADMIN_ROUTES = new Set(['costs', 'shop-settings', 'gov-open', 'llm', 'platform', 'sources', 'channels']);
function gapEntryHandler(ctx: AssistantChatContextValue): (gap: GapItem) => void {
  return (gap) => {
    if (gap.entry && GAP_ADMIN_ROUTES.has(gap.entry)) {
      window.open(`admin.html#${gap.entry}`, '_blank', 'noopener');
      return;
    }
    ctx.onFollowup(`请补齐缺口「${gap.item}」后继续判断：先说明自动手段还能怎么补（已尝试：${gap.attemptedRoutes.join('、') || '见回执'}），补齐后更新结论与置信度。`);
  };
}

/**
 * 结论正文（降级呈现）：claim 节逐节渲染（等级徽标+假设明示+证据角标），
 * gap 节渲染缺口清单，risk 节渲染风险标注；conclusion.emitted 后为权威分节。
 * 无分节时回退整段文本。memo 化，节文本不变不重解析。
 */
const ConclusionBody = memo(function ConclusionBody({ conclusion, sections }: {
  conclusion: RunConclusion | null;
  sections: ConclusionSection[];
}) {
  const ctx = useChatCtx();
  if (sections.length > 0) {
    // 主张序号预计算（风险节 claim_index 定位锚点与 claims 顺序对应）。
    const claimOrdinalOf = new Map<number, number>();
    sections.filter((s) => s.kind !== 'gap' && s.kind !== 'risk')
      .forEach((s, i) => claimOrdinalOf.set(s.index, i));
    return (
      <div className="mt-1.5 space-y-3">
        {sections.map((s) => {
          if (s.kind === 'gap') {
            return (
              <div key={s.index} className="animate-in fade-in duration-500">
                <Badge variant="warning" className="mb-1.5 text-[11px]">缺口清单</Badge>
                <GapListView gaps={s.gaps} onGapEntry={gapEntryHandler(ctx)} />
              </div>
            );
          }
          if (s.kind === 'risk') {
            return (
              <div key={s.index} className="animate-in fade-in duration-500">
                <Badge variant="warning" className="mb-1.5 text-[11px]">风险提示</Badge>
                <RiskListView
                  risks={s.risks}
                  onClaimJump={(idx) => document.getElementById(`claim-${idx}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })}
                />
              </div>
            );
          }
          const ordinal = claimOrdinalOf.get(s.index) ?? 0;
          return (
            <div key={s.index}>
              {SECTION_KIND_LABELS[s.kind] && (
                <Badge variant="outline" className="mb-1 text-[11px]">{SECTION_KIND_LABELS[s.kind]}</Badge>
              )}
              <ClaimSectionView
                section={s}
                claimOrdinal={ordinal}
                onEvidenceClick={ctx.onEvidenceClick}
                evidenceById={ctx.evidenceById}
              />
            </div>
          );
        })}
      </div>
    );
  }
  if (!conclusion) return null;
  return (
    <>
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
      {conclusion.gaps.length > 0 && (
        <div className="mt-3">
          <Badge variant="warning" className="mb-1.5 text-[11px]">缺口清单</Badge>
          <GapListView gaps={conclusion.gaps} onGapEntry={gapEntryHandler(ctx)} />
        </div>
      )}
      {conclusion.risks.length > 0 && (
        <div className="mt-3">
          <Badge variant="warning" className="mb-1.5 text-[11px]">风险提示</Badge>
          <RiskListView risks={conclusion.risks} />
        </div>
      )}
    </>
  );
});

function ConclusionDataUI() {
  const ctx = useChatCtx();
  const conclusion = ctx.state.conclusion;
  const sections = ctx.state.conclusionSections;
  if (!conclusion && !sections.length) return null;
  const partial = conclusion?.quality === 'partial';
  return (
    <div
      className={cn(
        'rounded-xl border p-4 shadow-xs',
        partial ? 'border-amber-300 bg-amber-50/40' : 'border-primary/25 bg-primary/5',
      )}
      aria-label={partial ? '降级结论' : '结论'}
    >
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        <CheckCircle2 className={cn('h-4 w-4', partial ? 'text-amber-600' : 'text-primary')} aria-hidden />
        {partial ? '降级结论' : '结论'}
        {!conclusion && sections.length > 0 && <Badge variant="info" className="text-[11px]">生成中 · 已产出 {sections.length} 节</Badge>}
        <QualityBadge quality={conclusion?.quality ?? ''} />
        <ConfidenceBadge level={conclusion?.confidenceLevel ?? null} />
        {!conclusion?.confidenceLevel && conclusion?.confidence && (
          <Badge variant="outline" className="text-[11px]">置信度 {conclusion.confidence}</Badge>
        )}
        {conclusion?.status === 'awaiting_approval' && <Badge variant="warning" className="text-[11px]">待批准动作</Badge>}
        {isPlanFallbackRun(ctx.state) && <Badge variant="warning" className="text-[11px]">规划模式（回退）</Badge>}
        {ctx.ruleEngine && <Badge variant="info" className="text-[11px]">规则执行</Badge>}
      </p>
      {partial && (
        <p className="mt-1 text-xs leading-5 text-amber-800/80">
          部分证据未齐备，已按现有证据给出最佳结论；缺口与补齐入口见下方，补齐后置信度可提升。
        </p>
      )}
      {isPlanFallbackRun(ctx.state) && (
        <p className="mt-1 flex items-start gap-1.5 text-xs leading-5 text-amber-800" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          模型流式不可用，已走规划模式；结论口径不变。
        </p>
      )}
      <ConclusionBody conclusion={conclusion} sections={sections} />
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

/** 中途汇报（commentary 阶段）：弱化呈现，与定稿回答（正文突出）明确分层。 */
function CommentaryDataUI({ data }: { data: { messageId: string } }) {
  const ctx = useChatCtx();
  const m = ctx.state.streamingMessages.find((x) => x.messageId === data.messageId);
  if (!m?.text) return null;
  return (
    <p className="flex items-start gap-1.5 border-l-2 border-muted-foreground/25 pl-2.5 text-sm leading-6 text-muted-foreground" aria-label="中途汇报">
      <Sparkles className="mt-1 h-3.5 w-3.5 shrink-0" aria-hidden />
      <span>
        <span className="mr-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground/70">进展</span>
        {m.text}{!m.done && <span className="ml-0.5 inline-block h-3.5 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />}
      </span>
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

  // 负担原则（16:05 B）：触点分列（输入/审批/自动填充），回执四段内呈现。
  const tp = touchpointCount(ctx.state);
  const touchpointLine = (
    <p className="mt-1 text-xs text-muted-foreground">
      {tp.total === 0
        ? '本次全自动完成，你无需操作'
        : <>本次你只需点 {tp.total} 次（输入 {tp.questions} · 审批 {tp.approvals}）</>}
      {tp.autoFilled > 0 && <> · 自动填充 {tp.autoFilled} 次（可改）</>}
    </p>
  );

  // 降级结论（partial）：证据缺项进回执缺口段，不再有「证据不足」拒绝终态；
  // 旧快照 insufficient_evidence 按 partial 口径呈现（兼容存量运行）。
  const quality: 'verified' | 'partial' | '' = conclusion?.quality
    || (snapshot.result_quality === 'partial' || snapshot.result_quality === 'insufficient_evidence' ? 'partial'
      : snapshot.result_quality === 'verified' ? 'verified' : '');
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
    || '现有真实证据不足以支撑完整结论';
  // 回执缺口：后端回执/结论缺口优先，旧形态 missing_items 派生为结构化缺口（带已尝试路线）。
  const receiptGaps: GapItem[] = conclusion?.gaps.length
    ? conclusion.gaps
    : (ctx.state.receipt?.gaps.length
      ? ctx.state.receipt.gaps
      : missing.map((m) => ({ item: m, cause: whyText, attemptedRoutes: attemptsList, entry: '', entryLabel: '' })));
  const receiptRisks = conclusion?.risks.length ? conclusion.risks : (ctx.state.receipt?.risks ?? []);
  // 用户侧解锁行动卡：仅 action_required 缺口时与部分结论同屏（不单独成终态）。
  const derivedActionGap: EvidenceGap | null = mainGap?.status === 'action_required' ? mainGap : null;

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

  const fastPath = isFastPathRun(ctx.state);
  const planFallback = isPlanFallbackRun(ctx.state);
  const streamMode = runStreamMode(ctx.state);
  const staged = isStagedStream(streamMode);
  const runModel = ctx.state.runModel || ctx.state.snapshot?.config_snapshot?.model || ctx.state.snapshot?.model || null;
  const runProvider = ctx.state.runProvider || ctx.state.snapshot?.config_snapshot?.provider || ctx.state.snapshot?.provider || null;
  const hasClaimSections = ctx.state.conclusionSections.some((s) => s.kind === 'claim' && s.text);
  return (
    <div
      className={cn(
        'rounded-xl border p-4 shadow-xs',
        quality === 'partial' ? 'border-amber-300 bg-amber-50/40' : 'border-emerald-200 bg-emerald-50/50',
      )}
      role="status"
      aria-label="本轮回执"
    >
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        <CheckCircle2 className={cn('h-4 w-4', quality === 'partial' ? 'text-amber-600' : 'text-emerald-600')} aria-hidden /> 本轮回执
        {fastPath && <Badge variant="info" className="text-[11px]" title="闲聊/能力问答走模型直答快速通道，未套闭环全流程">快速通道 · 模型直答</Badge>}
        {planFallback && <Badge variant="warning" className="text-[11px]">规划模式（回退）</Badge>}
        <QualityBadge quality={quality} />
        <ConfidenceBadge level={conclusion?.confidenceLevel ?? ctx.state.receipt?.confidence.level ?? null} />
        {!conclusion?.confidenceLevel && conclusion?.confidence && (
          <Badge variant="outline" className="text-[11px]">置信度 {conclusion.confidence}</Badge>
        )}
        {ctx.ruleEngine && <Badge variant="info" className="text-[11px]">规则执行</Badge>}
        <RunModelBadge provider={runProvider} model={runModel} />
        <StreamModeBadge mode={streamMode} />
      </p>
      {planFallback && (
        <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-5 text-amber-800" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          模型流式不可用，已走规划模式完成本轮；结论与证据口径不变，思考过程以阶段摘要呈现。
        </p>
      )}
      {staged && !planFallback && (
        <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-5 text-amber-800" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          当前模型不支持流式，本轮思考以分阶段摘要呈现；结论与证据口径不变。可在管理端「模型选择」切换为真流式模型。
        </p>
      )}
      {fastPath && !hasClaimSections && !conclusion?.text ? (
        <p className="mt-1.5 text-sm leading-6 text-muted-foreground">
          已通过快速通道直接回答（回答见上方对话流），未调用工具、未生成闭环计划。
        </p>
      ) : (
      <div className="mt-2">
        <ReceiptFourSections
          sections={ctx.state.conclusionSections}
          quality={quality}
          confidenceLevel={conclusion?.confidenceLevel ?? ctx.state.receipt?.confidence.level ?? null}
          confidenceBasis={conclusion?.confidenceBasis.length ? conclusion.confidenceBasis : (ctx.state.receipt?.confidence.basis ?? [])}
          gaps={receiptGaps}
          risks={receiptRisks}
          touchpoints={{ input: tp.questions, approval: tp.approvals, autoFilled: tp.autoFilled }}
          onGapEntry={gapEntryHandler(ctx)}
          fallbackText={conclusion?.text}
          onEvidenceClick={ctx.onEvidenceClick}
          evidenceById={ctx.evidenceById}
        />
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
  makeAssistantDataUI({ name: 'intent', render: IntentDataUI }),
  makeAssistantDataUI({ name: 'plan', render: PlanDataUI }),
  makeAssistantDataUI({ name: 'assumed', render: AssumedDataUI }),
  makeAssistantDataUI({ name: 'evidence-gap', render: EvidenceGapDataUI }),
  makeAssistantDataUI({ name: 'activity', render: ActivityDataUI }),
  makeAssistantDataUI({ name: 'approval', render: ApprovalDataUI }),
  makeAssistantDataUI({ name: 'artifact', render: ArtifactDataUI }),
  makeAssistantDataUI({ name: 'question', render: QuestionDataUI }),
  makeAssistantDataUI({ name: 'evidence', render: EvidenceDataUI }),
  makeAssistantDataUI({ name: 'reflection', render: ReflectionDataUI }),
  makeAssistantDataUI({ name: 'plan-round', render: PlanRoundDataUI }),
  makeAssistantDataUI({ name: 'reasoning-stream', render: ReasoningStreamDataUI }),
  makeAssistantDataUI({ name: 'stage-summary', render: StageSummaryDataUI }),
  makeAssistantDataUI({ name: 'route-group', render: RouteGroupDataUI }),
  makeAssistantDataUI({ name: 'note', render: NoteDataUI }),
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
          // route-group 不进思考组：路线切换须在执行流中直接可见（用户指令「切换可见」），不随思考组折叠隐藏。
          // reasoning-stream（模型思考摘要）独立成可折叠「思考」区，不随思考组折叠隐藏，流式期间逐字可见。
          if (p.type === 'data' && (p.name === 'reflection' || p.name === 'critic' || p.name === 'evidence' || p.name === 'note' || p.name === 'plan-round')) return ['group-thought'];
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

/**
 * part 增量缓存（S7）：以 item 键（toolCallId/stepId/section/groupId/noteId…）
 * 缓存 part 对象，签名不变时复用同一对象引用，state 变化只重建变化的 part；
 * 未变化 part 在 assistant-ui 侧不触发重渲染。缓存跨帧保留、按 runId 分键。
 */
const partCache = new Map<string, { sig: string; part: Part }>();
function cachedPart(key: string, sig: string, make: () => Part): Part {
  const hit = partCache.get(key);
  if (hit && hit.sig === sig) return hit.part;
  const part = make();
  if (partCache.size > 4000) partCache.clear();
  partCache.set(key, { sig, part });
  return part;
}

/** 轻量活动条目 id（与 runReducer pushActivityNote 的 id 派生保持一致）。 */
function noteIdOfEvent(event: { event_id: string; seq: number; type: string }): string {
  if (event.event_id) return event.event_id;
  switch (event.type) {
    case 'tool.retry': return `tool-retry-${event.seq}`;
    case 'decider.decision': return `decider-${event.seq}`;
    case 'assumption.verified': return `assumption-${event.seq}`;
    case 'watchdog.triggered':
    case 'watchdog.recovered': return `watchdog-${event.seq}`;
    case 'plan.round': return `plan-round-${event.seq}`;
    case 'approval.timeout': return `approval-timeout-${event.seq}`;
    default: return `${event.type}-${event.seq}`;
  }
}

const NOTE_EVENT_TYPES = new Set([
  'decider.decision', 'memory.recalled', 'memory.conflict', 'memory.sedimented',
  'tool.routed', 'tool.args_repaired', 'tool.result_compressed',
  'tool.budget_allocated', 'tool.parallel_started', 'tool.retry',
  'assumption.verified', 'watchdog.triggered', 'watchdog.recovered',
  'approval.timeout',
]);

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
  const renderedRouteGroups = new Set<string>();
  const renderedCritics = new Set<string>();
  const renderedQuestions = new Set<string>();
  const renderedNotes = new Set<string>();

  const pushData = (name: string, data: Record<string, unknown>, keySuffix: string, sig = '1') => {
    parts.push(cachedPart(`${runId}|data:${name}:${keySuffix}`, sig, () => ({ type: 'data', name, data })));
  };
  const pushTool = (call: ToolCallState) => {
    const sig = [call.tool, call.paramsSummary, call.status, call.status === 'running' ? '' : call.summary].join('|');
    parts.push(cachedPart(`${runId}|tool:${call.toolCallId}`, sig, () => ({
      type: 'tool-call',
      toolCallId: call.toolCallId,
      toolName: call.tool,
      args: {},
      argsText: call.paramsSummary,
      result: call.status === 'running' ? undefined : (call.summary || ''),
      isError: call.status === 'failed',
    })));
  };
  const routeGroupSig = (groupId: string) => state.routeSwitches
    .filter((r) => r.groupId === groupId)
    .map((r) => `${r.switchId}:${r.outcome}:${r.evidenceCount}`)
    .join(',');
  const pushRouteGroup = (groupId: string) => {
    if (renderedRouteGroups.has(groupId)) return;
    renderedRouteGroups.add(groupId);
    pushData('route-group', { groupId }, groupId, routeGroupSig(groupId));
  };

  const fastPath = isFastPathRun(state);
  // 意图卡恒为对话流首条（intent.identified 是首事件）：快速通道同样呈现。
  let intentPushed = false;
  const pushIntent = () => {
    if (!intentPushed && (state.intentInfo || state.snapshot?.intent_info)) {
      intentPushed = true;
      const info = state.intentInfo ?? state.snapshot?.intent_info;
      pushData('intent', {}, 'intent', info ? `${info.intent}|${info.route}|${info.confidence ?? ''}|${info.source}` : '1');
    }
  };
  pushIntent();
  let planPushed = false;
  const pushPlan = () => {
    // 快速通道不套闭环计划卡；模型计划（plan.updated）与正式计划/草稿同卡位原地更新。
    if (!planPushed && !fastPath && (state.snapshot?.plan || state.planPreview || state.livePlanSteps.length > 0)) {
      planPushed = true;
      const liveSig = state.livePlanSteps.map((s) => `${s.stepId}:${s.status}`).join(',');
      pushData('plan', {}, 'plan', state.snapshot?.plan ? `plan-v${state.snapshot.plan.plan_version}|${liveSig}` : `live:${liveSig}`);
      // 计划期默认假设明示条紧跟计划卡（自动填充·可改）。
      for (const n of state.assumedNotices) {
        if (n.kind === 'plan-default' && !state.dismissedAssumedIds.includes(n.id)) {
          pushData('assumed', { noticeId: n.id }, n.id);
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
        pushData('assumed', { noticeId: n.id }, n.id);
      }
    }
  };
  let conclusionPushed = false;
  const pushConclusion = () => {
    // 终态时结论收编进完成回执卡，不再并列两张卡；分节增量期（delta 先到）即上屏。
    if (!conclusionPushed && (state.conclusion || state.conclusionSections.length > 0) && !terminal) {
      conclusionPushed = true;
      const sig = state.conclusion ? `emitted:${state.conclusion.text.length}` : `delta:${state.conclusionSections.length}`;
      pushData('conclusion', {}, 'conclusion', sig);
    }
  };
  const pushQuestion = (questionId: string) => {
    if (!renderedQuestions.has(questionId)) {
      renderedQuestions.add(questionId);
      pushData('question', { questionId }, questionId);
    }
  };
  const pushNote = (event: { event_id: string; seq: number; type: string }) => {
    const noteId = noteIdOfEvent(event);
    if (!renderedNotes.has(noteId)) {
      renderedNotes.add(noteId);
      pushData('note', { noteId }, noteId);
    }
  };
  // 流式文本交错定位：按首个 delta 的事件位置插入 part，思考→工具→汇报→回答保持真实顺序。
  const renderedMessages = new Set<string>();
  const pushStreamMessage = (m: StreamingMessage) => {
    if (renderedMessages.has(m.messageId)) return;
    renderedMessages.add(m.messageId);
    if (m.phase === 'reasoning') {
      parts.push(cachedPart(`${runId}|reasoning:${m.messageId}`, `${m.done ? 'done' : 'run'}|${m.text}`, () => ({
        type: 'reasoning', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' },
      })));
    } else if (m.phase === 'commentary') {
      pushData('commentary', { messageId: m.messageId }, m.messageId, `${m.done ? 'done' : 'run'}|${m.text.length}`);
    } else {
      // 定稿回答与结论卡去重：结论权威文本已覆盖回答时不再并列（双方非空才判重）。
      const conclText = state.conclusion?.text.trim() ?? '';
      const dupOfConclusion = Boolean(conclText && m.text.trim()
        && (conclText.includes(m.text.trim()) || m.text.trim().includes(conclText)));
      if (dupOfConclusion) return;
      parts.push(cachedPart(`${runId}|text:${m.messageId}`, `${m.done ? 'done' : 'run'}|${m.text}`, () => ({
        type: 'text', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' },
      })));
    }
  };

  let currentRouteGroupId = '';
  let evidencePartIndex = -1;
  let evidencePartCount = 0;
  const renderedPlanRounds = new Set<number>();
  const renderedReasoning = new Set<string>();
  let stageSummaryPushed = false;
  const pushStageSummary = () => {
    // 快速通道无规划阶段序列，不渲染阶段摘要卡。
    if (!stageSummaryPushed && !fastPath && state.phaseMilestones.length > 0) {
      stageSummaryPushed = true;
      pushData('stage-summary', {}, 'stage-summary', String(state.phaseMilestones.length));
    }
  };
  for (const event of state.events) {
    const p = event.payload ?? {};
    if (NOTE_EVENT_TYPES.has(event.type)) pushNote(event);
    switch (event.type) {
      case 'intent.identified':
        pushIntent();
        break;
      case 'plan.created':
      case 'plan.revised':
      case 'plan.updated':
      case 'plan.preview':
      case 'plan.step_added':
        pushStageSummary();
        pushPlan();
        break;
      case 'plan.phase':
        pushStageSummary();
        break;
      case 'plan.round': {
        const roundNum = typeof p.round === 'number' ? p.round : (state.planRounds.length ? state.planRounds[state.planRounds.length - 1].round : 1);
        if (!renderedPlanRounds.has(roundNum)) {
          renderedPlanRounds.add(roundNum);
          pushData('plan-round', { round: roundNum }, String(roundNum));
        }
        break;
      }
      case 'reasoning.delta':
      case 'reasoning.completed': {
        const itemId = str(p.item_id) || event.item_id || `reasoning-${event.seq || event.event_id}`;
        if (!renderedReasoning.has(itemId)) {
          renderedReasoning.add(itemId);
          pushData('reasoning-stream', { itemId }, itemId);
        }
        break;
      }
      case 'message.delta': {
        // 以 firstSeq 对齐 reducer 的消息拆分（commentary→answer 拆段），在事件位置插入。
        const started = state.streamingMessages.find((m) => m.firstSeq === event.seq && event.seq > 0)
          ?? state.streamingMessages.find((m) => m.messageId === streamMessageIdOfEvent(event));
        if (started) pushStreamMessage(started);
        break;
      }
      case 'tool.progress': {
        // 参数流占位卡先于 tool.started 时也在事件位置上屏。
        const callId = str(p.tool_call_id);
        const call = callId ? state.toolCalls[callId] : undefined;
        if (call && !renderedTools.has(callId)) {
          renderedTools.add(callId);
          pushTool(call);
        }
        break;
      }
      case 'tool.started': {
        const callId = str(p.tool_call_id) || event.event_id;
        const call = state.toolCalls[callId];
        if (call && !renderedTools.has(callId)) {
          renderedTools.add(callId);
          pushTool(call);
        }
        break;
      }
      case 'agent.completed': {
        const summary = str(p.summary);
        if (summary) {
          parts.push(cachedPart(`${runId}|agent-note:${event.seq || event.event_id}`, `${event.agent_role ?? ''}|${summary}`, () => ({
            type: 'data', name: 'agent-note', data: { role: event.agent_role ?? '', text: summary },
          })));
        }
        break;
      }
      case 'critic.completed': {
        const note = str(p.summary ?? p.verdict_label ?? p.verdict);
        if (note) parts.push(cachedPart(`${runId}|reasoning:critic-${event.seq || event.event_id}`, note, () => ({ type: 'reasoning', text: note })));
        break;
      }
      case 'reflection.round':
      case 'reflection.completed':
      case 'requery':
      case 'requery.started':
      case 'requery.requested':
      case 'requery.completed':
      case 'requery.failed': {
        const roundNum = typeof p.round === 'number' ? p.round : (state.reflections.length ? state.reflections[state.reflections.length - 1].round : 1);
        if (!renderedReflections.has(roundNum)) {
          renderedReflections.add(roundNum);
          pushData('reflection', { round: roundNum }, String(roundNum));
        }
        break;
      }
      case 'route.planned':
      case 'route.switched':
      case 'route.attempted':
      case 'route.exhausted': {
        if (event.type === 'route.planned') currentRouteGroupId = `rg-${event.seq || event.event_id}`;
        const switchId = routeSwitchIdOfEvent(event);
        const sw = state.routeSwitches.find((r) => r.switchId === switchId);
        const groupId = sw?.groupId || currentRouteGroupId || `rg-step-${event.step_id ?? 'main'}`;
        pushRouteGroup(groupId);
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
          pushData('critic', { challengeId: targetId }, targetId);
        }
        break;
      }
      case 'conclusion.delta':
      case 'conclusion.emitted':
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
          pushData('evidence-gap', { gapId }, gapId);
        }
        break;
      }
      case 'evidence.added': {
        const count = Array.isArray(p.evidence_ids) ? p.evidence_ids.length : 1;
        const lastIsEvidence = evidencePartIndex >= 0 && evidencePartIndex === parts.length - 1;
        if (lastIsEvidence) {
          evidencePartCount += count;
          parts[evidencePartIndex] = cachedPart(
            `${runId}|data:evidence:at-${evidencePartIndex}`, String(evidencePartCount),
            () => ({ type: 'data', name: 'evidence', data: { count: evidencePartCount } }),
          );
        } else {
          evidencePartCount = count;
          evidencePartIndex = parts.length;
          parts.push(cachedPart(
            `${runId}|data:evidence:at-${evidencePartIndex}`, String(evidencePartCount),
            () => ({ type: 'data', name: 'evidence', data: { count: evidencePartCount } }),
          ));
        }
        break;
      }
      case 'approval.required': {
        const approvalRaw = (p.approval && typeof p.approval === 'object' ? p.approval : p) as Record<string, unknown>;
        const approvalId = str(approvalRaw.approval_id ?? approvalRaw.id);
        if (approvalId && !renderedApprovals.has(approvalId)) {
          renderedApprovals.add(approvalId);
          pushData('approval', { approvalId }, approvalId);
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
          pushData('artifact', { artifactId, version }, artifactKey);
        }
        break;
      }
      default:
        break;
    }
  }
  pushIntent();
  pushPlan();
  for (const call of Object.values(state.toolCalls)) {
    if (!renderedTools.has(call.toolCallId)) pushTool(call);
  }
  // 流式文本已按事件顺序交错插入；此处只补事件未覆盖的消息（快照先行/回放窗口外）。
  for (const m of state.streamingMessages) pushStreamMessage(m);
  const coveredApprovals = new Set(parts.filter((p) => p.type === 'data' && p.name === 'approval').map((p) => (p as { data: { approvalId: string } }).data.approvalId));
  for (const approval of state.approvals) {
    if (!coveredApprovals.has(approval.approval_id)) pushData('approval', { approvalId: approval.approval_id }, approval.approval_id);
  }
  const coveredArtifacts = new Set(parts.filter((p) => p.type === 'data' && p.name === 'artifact').map((p) => `${(p as { data: { artifactId: string; version: number } }).data.artifactId}@${(p as { data: { version: number } }).data.version}`));
  for (const artifact of state.artifacts) {
    if (!coveredArtifacts.has(`${artifact.artifact_id}@${artifact.version}`)) {
      pushData('artifact', { artifactId: artifact.artifact_id, version: artifact.version }, `${artifact.artifact_id}@${artifact.version}`);
    }
  }
  for (const r of state.reflections) {
    if (!renderedReflections.has(r.round)) pushData('reflection', { round: r.round }, String(r.round));
  }
  for (const r of state.planRounds) {
    if (!renderedPlanRounds.has(r.round)) pushData('plan-round', { round: r.round }, String(r.round));
  }
  for (const item of state.reasoningItems) {
    if (!renderedReasoning.has(item.itemId)) pushData('reasoning-stream', { itemId: item.itemId }, item.itemId);
  }
  pushStageSummary();
  for (const sw of state.routeSwitches) pushRouteGroup(sw.groupId);
  for (const c of state.criticChallenges) {
    if (!renderedCritics.has(c.challengeId)) pushData('critic', { challengeId: c.challengeId }, c.challengeId);
  }
  for (const n of state.activityNotes) {
    if (!renderedNotes.has(n.id)) {
      renderedNotes.add(n.id);
      pushData('note', { noteId: n.id }, n.id);
    }
  }
  // 提问双通道：事件未覆盖时（快照先到/回放错过）由 pendingQuestion 兜底渲染；已回答条目同样必达。
  for (const a of state.answeredQuestions) pushQuestion(a.questionId);
  if (state.pendingQuestion) pushQuestion(state.pendingQuestion.questionId);
  pushAssumedTimeout(); // 快照 scope.assumed 兜底（事件错过时仍明示）
  for (const g of state.evidenceGaps) {
    if (!renderedGaps.has(g.gapId)) {
      renderedGaps.add(g.gapId);
      pushData('evidence-gap', { gapId: g.gapId }, g.gapId);
    }
  }
  pushConclusion();
  if (Object.keys(state.toolCalls).length > 0 || state.events.length > 0) {
    pushData('activity', {}, 'activity', String(state.events.length));
  }
  if (terminal) {
    pushData('completion', {}, 'completion', runStatus ?? '');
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
  mode, sending, modelLabel, modelStreamMode, options, onOptionsChange, onSend, onStop, stopping, placeholder,
  capabilities, onCapabilityPick,
}: {
  mode: ComposerMode;
  sending: boolean;
  modelLabel: string;
  /** 当前生效流式档位（本轮运行优先，健康检查兜底）；空表示未下发。 */
  modelStreamMode?: string;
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
          <SelectTrigger className="h-8 w-auto gap-1 rounded-full border-0 bg-muted/60 px-2.5 text-xs shadow-none" aria-label="模型选择" title="本任务的模型偏好（随任务发送）；全局与角色模型在管理端「模型选择」维护">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="auto">自动 · {modelLabel}{streamModeLabel(modelStreamMode ?? '') ? ` · ${streamModeLabel(modelStreamMode ?? '')}` : ''}</SelectItem>
            <SelectItem value="current">固定当前 · {modelLabel}</SelectItem>
          </SelectContent>
        </Select>
        <button
          type="button"
          onClick={() => window.open('admin.html#models', '_blank', 'noopener')}
          className="flex h-8 items-center gap-1 rounded-full px-2 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          title="在管理端选择全局默认与四角色模型（新开页面，保存后新任务生效）"
          aria-label="打开管理端模型选择"
        >
          <Cpu className="h-3.5 w-3.5" aria-hidden />模型设置
        </button>
        {isStagedStream(modelStreamMode ?? '') && (
          <span className="px-1 text-xs text-amber-700" title="当前模型不支持流式，思考将分阶段呈现">分阶段呈现</span>
        )}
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
              aria-label={stopping ? '中断中…' : '停止运行（Esc）'}
              title={stopping ? '中断中…' : '停止运行（Esc）'}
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
  modelStreamMode?: string;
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

/**
 * 消息重建签名（S7）：只纳入 buildMessages 真正消费的切片。
 * budget.updated / 心跳 / 阶段 / 工具进度等不改变 parts 的事件不触发重建
 * （工具卡进度由 ctx 直读更新）；签名变化时才按 item 键增量重建 parts。
 */
const NON_PART_EVENT_TYPES = new Set([
  'budget.updated', 'message.status', 'plan.phase', 'run.heartbeat',
  'tool.progress', 'tool.retry', 'tool.routed', 'tool.args_repaired',
  'tool.result_compressed', 'tool.budget_allocated', 'tool.parallel_started',
  'decider.decision', 'memory.recalled', 'memory.conflict', 'memory.sedimented', 'assumption.verified',
  'watchdog.triggered', 'watchdog.recovered', 'approval.timeout',
  'session_grant.created', 'session_grant.revoked', 'session_grant.used',
]);
function messagesSignature(state: RunViewState): string {
  const relevantSeqs = state.events.filter((e) => !NON_PART_EVENT_TYPES.has(e.type)).map((e) => e.seq).join(',');
  const tools = Object.values(state.toolCalls).map((c) => `${c.toolCallId}:${c.status}:${c.summary}:${c.paramsSummary}:${c.evidenceIds.join('/')}:${c.errorKind}:${c.routeLinked}:${c.deciderSource}`).join(';');
  return [
    state.snapshot?.run_status ?? '',
    state.snapshot?.result_quality ?? '',
    state.snapshot?.plan ? `plan${state.snapshot.plan.plan_version}:${state.snapshot.plan.steps.map((s) => s.step_id).join('/')}` : '',
    state.planPreview ? `preview:${state.planPreview.steps.map((s) => s.stepId).join('/')}` : '',
    state.livePlanSteps.map((s) => `${s.stepId}:${s.status}:${s.title}`).join(';'),
    Object.entries(state.livePlanChanges).map(([k, v]) => `${k}:${v}`).join(';'),
    state.livePlanRemoved.map((r) => r.stepId).join(';'),
    state.executionMode,
    state.streamMode,
    state.runModel,
    state.intentInfo ? `intent:${state.intentInfo.intent}|${state.intentInfo.route}|${state.intentInfo.confidence ?? ''}|${state.intentInfo.source}|${state.intentInfo.rationale}` : '',
    state.fastPath ? 'fast' : '',
    state.lastPlanDiff ? `diff:${state.lastPlanDiff.version}:${state.lastPlanDiff.humanSummary}` : '',
    relevantSeqs,
    tools,
    state.reflections.map((r) => `${r.round}:${r.requeryStatus}:${r.summary}:${r.decision}:${r.basedOnEvidenceIds.join('/')}`).join(';'),
    state.planRounds.map((r) => `${r.round}:${r.detail}:${r.basedOnEvidenceIds.join('/')}`).join(';'),
    state.reasoningItems.map((r) => `${r.itemId}:${r.done}:${r.text}`).join(';'),
    state.phaseMilestones.map((m) => `${m.phase}:${m.label}:${m.detail}`).join(';'),
    state.routeSwitches.map((r) => `${r.switchId}:${r.outcome}:${r.evidenceCount}`).join(';'),
    state.criticChallenges.map((c) => `${c.challengeId}:${c.status}:${c.revision}`).join(';'),
    state.conclusion ? `conclusion:${state.conclusion.text}:${state.conclusion.quality}:${state.conclusion.confidenceLevel ?? ''}` : '',
    state.receipt ? `receipt:${state.receipt.claims.length}:${state.receipt.gaps.length}:${state.receipt.confidence.level ?? ''}` : '',
    state.conclusionSections.map((s) => `${s.index}:${s.kind}:${s.text}:${s.level ?? ''}:${s.gaps.length}:${s.risks.length}`).join(';'),
    state.streamingMessages.map((m) => `${m.messageId}:${m.done}:${m.text}`).join(';'),
    state.pendingQuestion ? `q:${state.pendingQuestion.questionId}:${state.pendingQuestion.autoFilled}` : '',
    state.answeredQuestions.map((a) => `${a.questionId}:${a.answer}`).join(';'),
    state.evidenceGaps.map((g) => `${g.gapId}:${g.status}:${g.attempts.length}`).join(';'),
    state.assumedNotices.map((n) => n.id).join(';'),
    state.dismissedAssumedIds.join(';'),
    state.approvals.map((a) => `${a.approval_id}:${a.status}`).join(';'),
    state.artifacts.map((a) => `${a.artifact_id}@${a.version}`).join(';'),
    state.steers.map((s) => `${s.clientKey || s.steerId}:${s.status}:${s.text}`).join(';'),
    state.activityNotes.map((n) => n.id).join(';'),
    state.evidenceTotal,
  ].join('||');
}

export default function AssistantChat(props: AssistantChatProps) {
  const { ctxValue, goal, priorUserTurns, runId, loading, loadError } = props;
  const messagesSig = useMemo(() => (runId ? messagesSignature(ctxValue.state) : ''), [runId, ctxValue.state]);
  const messages = useMemo(
    () => (runId ? buildMessages({ state: ctxValue.state, goal, priorUserTurns, runId, active: ctxValue.active }) : []),
    // 签名收窄：仅相关切片变化时重建（budget.updated 等不重建）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [messagesSig, goal, priorUserTurns, runId, ctxValue.active],
  );
  // 滚动纪律（S13）：钉底（距底 ≤80px）才跟随；上翻 >80px 暂停跟随并显示
  // 「回到底部」悬浮按钮，点击平滑回底并恢复跟随。assistant-ui Viewport 的
  // autoScroll 内部控制器在用户上翻时亦暂停 followBottom，与本层 80px 钉底
  // 状态叠加：本层负责 80px 阈值语义与按钮，内部负责 run 启动/线程切换回底。
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const pinnedRef = useRef(true);
  const [pinned, setPinned] = useState(true);
  const seenSeqRef = useRef(0);
  const [hasNewDynamic, setHasNewDynamic] = useState(false);
  const lastSeq = ctxValue.state.lastSeq;
  useEffect(() => {
    pinnedRef.current = true;
    setPinned(true);
    seenSeqRef.current = 0;
    setHasNewDynamic(false);
  }, [runId]);
  useEffect(() => {
    if (lastSeq > seenSeqRef.current) {
      if (pinnedRef.current) seenSeqRef.current = lastSeq;
      else setHasNewDynamic(true);
    }
  }, [lastSeq]);
  const onViewportScroll = (e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    const isPinned = distance <= 80;
    pinnedRef.current = isPinned;
    setPinned(isPinned);
    if (isPinned) {
      seenSeqRef.current = lastSeq;
      setHasNewDynamic(false);
    }
  };
  // 钉底跟随：新内容到达且仍钉底时下一帧滚到底（与内部 autoScroll 叠加无害）。
  useEffect(() => {
    if (!pinnedRef.current) return undefined;
    const el = viewportRef.current;
    if (!el) return undefined;
    const raf = requestAnimationFrame(() => {
      el.scrollTo({ top: el.scrollHeight, behavior: 'auto' });
    });
    return () => cancelAnimationFrame(raf);
  }, [messages]);
  const scrollBackToBottom = () => {
    pinnedRef.current = true;
    setPinned(true);
    seenSeqRef.current = lastSeq;
    setHasNewDynamic(false);
    viewportRef.current?.scrollTo({ top: viewportRef.current.scrollHeight, behavior: 'smooth' });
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
            ref={viewportRef}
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
            {!pinned && runId && (
              <button
                type="button"
                onClick={scrollBackToBottom}
                className="sticky bottom-3 left-1/2 z-10 mx-auto flex -translate-x-0 items-center gap-1 rounded-full border bg-card px-3 py-1.5 text-xs shadow-md hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label="回到底部并恢复跟随"
              >
                <ArrowDown className="h-3.5 w-3.5" /> 回到底部
                {hasNewDynamic && <span className="rounded-full bg-primary px-1.5 py-0.5 text-[10px] font-medium leading-none text-primary-foreground">有新动态</span>}
              </button>
            )}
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
                modelStreamMode={props.modelStreamMode}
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
