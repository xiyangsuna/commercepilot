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
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  AssistantRuntimeProvider, ComposerPrimitive, ThreadPrimitive,
  WebSpeechDictationAdapter, useAui, useAuiState, useExternalStoreRuntime,
  type ThreadMessageLike } from '@assistant-ui/react';
import {
  ArrowDown, ArrowUp, Cpu, Loader2, Mic, MicOff, Square, } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import type { RunConnectionState } from '../../live';
import RunStatusLine from './RunStatusLine';
import { type RunViewState } from './runReducer';
import { isStagedStream, streamModeLabel } from '../streamMode';
import type { ComposerOptions } from './Composer';


import { AssistantMessageUI, RegisteredUIs, UserMessageUI } from './AssistantChatParts';
import { ChatCtx, type AssistantChatContextValue } from './assistantChatContext';
export type { AssistantChatContextValue } from './assistantChatContext';
// ---------------- 消息映射（薄适配：事件流 → ThreadMessageLike parts） ----------------

import { buildMessages } from './assistantChatModel';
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
              className="rounded-full border bg-card px-2.5 py-1 text-xs transition-colors hover:bg-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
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
        className="max-h-[180px] min-h-[56px] w-full resize-none rounded-t-[24px] bg-transparent px-4 pt-3.5 text-[15px] leading-6 outline-hidden placeholder:text-muted-foreground"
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
          className="flex h-8 items-center gap-1 rounded-full px-2 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
                  className="grid h-8 w-8 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  aria-label="语音输入"
                  title="语音输入（浏览器识别）"
                >
                  <Mic className="h-4 w-4" />
                </ComposerPrimitive.Dictate>
              )}
              {dictating && (
                <ComposerPrimitive.StopDictation
                  className="grid h-8 w-8 animate-pulse place-items-center rounded-full bg-red-50 text-red-600 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
              className="grid h-8 w-8 place-items-center rounded-full bg-destructive text-destructive-foreground transition-opacity hover:opacity-85 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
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
                'relative grid h-8 place-items-center rounded-full bg-foreground text-background transition-opacity hover:opacity-85 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-30',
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
        <RegisteredUIs />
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
                className="sticky bottom-3 left-1/2 z-10 mx-auto flex translate-x-0 items-center gap-1 rounded-full border bg-card px-3 py-1.5 text-xs shadow-md hover:bg-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
