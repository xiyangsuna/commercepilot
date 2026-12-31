import { useChatCtx, type AssistantChatContextValue } from './assistantChatContext';
// 批 4 巨型文件拆分：AssistantChat 的上下文、工具卡、思考段与全部 DataUI 渲染器迁入本文件，
// AssistantChat.tsx 只留消息映射、Composer 与顶层组装，行为与口径不变。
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
import { memo, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  MessagePrimitive, makeAssistantDataUI, makeAssistantToolUI,
  useAuiState, type ToolCallMessagePartProps,
} from '@assistant-ui/react';
import {
  AlertTriangle, CheckCircle2, ChevronDown, ChevronRight,
  CircleHelp, Compass, Database, FileText, Loader2, RefreshCcw, RotateCcw, Route, Search, Send,
  ShieldAlert, Sparkles, Square, Wrench, XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { formatIntentConfidence } from '../../types';
import ActionApprovalCard from './ActionApprovalCard';
import ArtifactFileCard from './ArtifactFileCard';
import PlanView, { LivePlanView, PlanPreviewView, roleLabel } from './PlanView';
import { AnsweredQuestionCard, QuestionCard, scrollToQuestionCard } from './QuestionCard';
import { AssumedBanner } from './AssumedBanner';
import { EvidenceGapCard } from './EvidenceGapCard';
import RunTimeline from './RunTimeline';
import SafeMarkdown from './SafeMarkdown';
import { isFastPathRun, isPlanFallbackRun, runStreamMode, stepProgress, touchpointCount, type ConclusionSection, type EvidenceGap, type RouteSwitch, type RunConclusion, type ToolCallState } from './runReducer';
import { useNow } from './useNow';
import { RunModelBadge, StreamModeBadge, stopReasonLabel } from './statusMeta';
import { isStagedStream } from '../streamMode';
import { humanDeciderLabel, humanRouteSwitchText, humanToolErrorLinkage, humanToolGroupLabel, humanToolResultLine, humanToolTitle, humanizePartialArgs, ERROR_KIND_HUMAN, TOOL_HUMAN_TITLES } from './toolHuman';
import { ClaimSectionView, ConfidenceBadge, EvidenceBadgeRow, GapListView, QualityBadge, ReceiptFourSections, RiskListView } from './ConclusionView';
import { splitStableTail, type GapItem } from './conclusionContract';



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
            className="rounded-full border bg-background px-2 py-0.5 text-[11px] transition-colors hover:bg-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
        'group/tool bx-card transition-colors',
        failed && 'border-destructive/40 bg-destructive/5',
        unknown && 'border-warning-border bg-warning-subtle/60',
      )}
    >
      <button
        type="button"
        onClick={() => expandable && setOpen((o) => !o)}
        aria-expanded={expandable ? open : undefined}
        aria-label={`${title}${running ? '，执行中' : failed ? '，失败' : '，已完成'}${expandable ? '，点击展开详情' : ''}`}
        className={cn('flex w-full items-center gap-2 rounded-2xl px-4 py-3 text-left text-sm', expandable && 'hover:bg-muted/50 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring')}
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
              ? <AlertTriangle className="h-4 w-4 text-warning" aria-hidden />
              : <CheckCircle2 className="h-4 w-4 text-success" aria-hidden />}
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
            <p className="text-xs leading-5 text-warning-foreground-deep">网关已重试 {call!.retryCount} 次{call?.lastRetryReason ? `，原因：${call.lastRetryReason}` : ''}。</p>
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

function humanReasoningText(text: string): string {
  const trimmed = text.trim();
  return VERDICT_LABELS[trimmed.toLowerCase()] ?? text;
}

/** 反思决定词人话映射（后端 decision token 不直出）。 */
const DECISION_LABELS: Record<string, string> = {
  continue: '继续执行', requery: '重新查询', retry: '重试', conclude: '收尾出结论',
  stop: '停止', escalate: '升级处理', revise_plan: '修正计划', ask_user: '向用户确认',
};
function humanDecisionText(text: string): string {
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
    <div className="rounded-xl border bg-muted/20 px-4 py-3 text-sm">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-busy={streaming}
        className="flex w-full items-center gap-1.5 text-left text-[13px] font-medium text-muted-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Sparkles className={cn('h-3.5 w-3.5', streaming && 'animate-pulse text-primary')} aria-hidden />
        {streaming ? (staged ? '思考摘要生成中…' : '思考中…') : `思考 · ${summaryLine}`}
        {staged && <Badge variant="warning" className="text-[10px]">分阶段摘要</Badge>}
        <span className="ml-auto">{open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {open && staged && (
        <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-warning-border bg-warning-subtle/60 px-2.5 py-1.5 text-xs leading-5 text-warning-foreground-deep" role="note">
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
    <div className="rounded-2xl border bg-muted/10">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-busy={running}
        className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-[13px] text-muted-foreground transition-colors hover:bg-muted/30 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
      <p className="flex flex-wrap items-center gap-2 text-sm text-warning-foreground-deep" role="status">
        <CircleHelp className="h-4 w-4" aria-hidden /> 任务已暂停，等待你的回答。
        {ctx.state.pendingQuestion && (
          <button type="button" className="text-primary underline-offset-2 hover:underline" onClick={scrollToQuestionCard}>查看问题</button>
        )}
      </p>
    );
  }
  if (runStatus === 'waiting_approval') {
    return (
      <p className="flex items-center gap-2 text-sm text-warning-foreground-deep" role="status">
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
    <div className="bx-card p-5" aria-label={`意图识别：${info.label}，${fast ? '快速直答' : '完整分析'}`}>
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
    <div className="rounded-xl border bg-muted/30 px-4 py-3">
      <button
        type="button"
        onClick={() => setShowDetail((s) => !s)}
        aria-expanded={showDetail}
        className="flex w-full items-center gap-2 text-left text-xs text-muted-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
    <div className="bx-card px-4 py-3 text-sm" aria-label={`第 ${r.round} 轮反思`}>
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
    <div className="bx-card px-4 py-3 text-sm" aria-label={`第 ${r.round} 轮规划`}>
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
        className="flex w-full items-center gap-1.5 text-left text-[13px] font-medium text-muted-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Sparkles className={cn('h-3.5 w-3.5', !item.done && 'animate-pulse text-primary')} aria-hidden />
        {item.done ? `思考 · ${summaryLine}` : staged ? '思考摘要生成中…' : '思考中…'}
        {staged && <Badge variant="warning" className="text-[10px]">分阶段摘要</Badge>}
        <span className="ml-auto">{open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {open && staged && isFirstReasoning && (
        <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-warning-border bg-warning-subtle/60 px-2.5 py-1.5 text-xs leading-5 text-warning-foreground-deep" role="note">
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
        <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-warning-border bg-warning-subtle/60 px-2.5 py-1.5 text-xs leading-5 text-warning-foreground-deep" role="note">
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
      className={cn('rounded-xl border px-4 py-3 text-sm', exhausted ? 'border-warning-border bg-warning-subtle/70' : 'border-info-border bg-info-subtle/60')}
      role="status"
      aria-label={`路线切换：${title}`}
    >
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium">
        <Route className={cn('h-3.5 w-3.5', exhausted ? 'text-warning' : 'text-accent-foreground')} aria-hidden />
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
      className={cn('rounded-xl border px-4 py-3 text-sm', exhausted ? 'border-warning-border bg-warning-subtle/70' : 'border-info-border bg-info-subtle/60')}
      role="status"
      aria-label={headline}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center gap-1.5 text-left text-xs font-medium focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Route className={cn('h-3.5 w-3.5', exhausted ? 'text-warning' : 'text-accent-foreground')} aria-hidden />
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
      className={cn('rounded-xl border px-4 py-3 text-sm', revised ? 'border-success-border bg-success-subtle/50' : 'border-warning-border bg-warning-subtle/70')}
      role={revised ? 'status' : 'alert'}
      aria-label={revised ? 'Critic 质疑已修正' : 'Critic 质疑'}
    >
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium">
        <ShieldAlert className={cn('h-3.5 w-3.5', revised ? 'text-success' : 'text-warning')} aria-hidden />
        {revised ? 'Critic 质疑 · 已修正' : 'Critic 质疑'}
        {c.severity && <Badge variant="warning" className="text-[11px]">{c.severity}</Badge>}
      </p>
      {c.target && <p className="mt-1 text-xs leading-5 text-muted-foreground">针对：{c.target}</p>}
      {c.issue && <p className="mt-0.5 leading-6">{c.issue}</p>}
      {revised && c.revision && <p className="mt-0.5 text-xs leading-5 text-success">修正：{c.revision}</p>}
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
          <p className="text-xs text-warning-foreground-deep">该结论未附证据引用，请结合上方工具证据核验后再使用。</p>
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
        'p-6',
        partial ? 'rounded-2xl border border-warning-border bg-warning-subtle/40 shadow-xs' : 'bx-card-feature',
      )}
      aria-label={partial ? '降级结论' : '结论'}
    >
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        <CheckCircle2 className={cn('h-4 w-4', partial ? 'text-warning' : 'text-primary')} aria-hidden />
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
        <p className="mt-1 text-xs leading-5 text-warning-foreground-deep/80">
          部分证据未齐备，已按现有证据给出最佳结论；缺口与补齐入口见下方，补齐后置信度可提升。
        </p>
      )}
      {isPlanFallbackRun(ctx.state) && (
        <p className="mt-1 flex items-start gap-1.5 text-xs leading-5 text-warning-foreground-deep" role="note">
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
        'rounded-2xl border p-6 shadow-xs',
        quality === 'partial' ? 'border-warning-border bg-warning-subtle/40' : 'border-success-border bg-success-subtle/50',
      )}
      role="status"
      aria-label="本轮回执"
    >
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        <CheckCircle2 className={cn('h-4 w-4', quality === 'partial' ? 'text-warning' : 'text-success')} aria-hidden /> 本轮回执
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
        <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-5 text-warning-foreground-deep" role="note">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          模型流式不可用，已走规划模式完成本轮；结论与证据口径不变，思考过程以阶段摘要呈现。
        </p>
      )}
      {staged && !planFallback && (
        <p className="mt-1.5 flex items-start gap-1.5 text-xs leading-5 text-warning-foreground-deep" role="note">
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
            className="rounded-full border bg-background px-2.5 py-1 text-xs transition-colors hover:bg-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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

/** 注册 UI 组装（官方 Tool/Data UI 渲染器集合）：以组件形态导出，避免常量导出警告。 */
export function RegisteredUIs() {
  return (
    <>
      {RegisteredToolUIs.map((ToolUI, i) => <ToolUI key={i} />)}
      {RegisteredDataUIs.map((DataUI, i) => <DataUI key={i} />)}
    </>
  );
}

// ---------------- 消息组件（GroupedParts 官方分组渲染） ----------------

export function UserMessageUI() {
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

export function AssistantMessageUI() {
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

