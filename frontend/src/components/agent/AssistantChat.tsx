// assistant-ui 集成层（借用决策见汇报）：
// - 原语：Thread/Viewport/Messages/Message.Parts/Composer/Dictation（@assistant-ui/react，MIT）。
// - 薄适配：把既有事件流状态（runReducer：seq 保序、event_id 去重、message.delta、
//   steer、审批事件）映射为 ThreadMessageLike 的 text / tool-call / reasoning / data parts。
// - 发送语义：后端 steer 为即时插话，与 assistant-ui 队列「排队后 steer」模型不同，
//   故 Composer 用 submitMode="none" + 自有发送处理（Enter/按钮直达 onSend），
//   其余（自适应高度、听写、自动滚动、回到底部）全部用原语。
// - Markdown 仍走 SafeMarkdown（禁原始 HTML），不使用其默认 Markdown 渲染。
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive,
  WebSpeechDictationAdapter, useAui, useAuiState, useExternalStoreRuntime,
  type ThreadMessageLike,
} from '@assistant-ui/react';
import {
  AlertTriangle, ArrowDown, ArrowUp, CheckCircle2, ChevronDown, ChevronRight,
  CircleHelp, Database, FileText, Loader2, Mic, MicOff, RefreshCcw, Search, Send,
  ShieldAlert, Sparkles, Square, Wrench, XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import type { AgentEvidence, AgentPlan } from '../../types';
import ActionApprovalCard from './ActionApprovalCard';
import ArtifactFileCard from './ArtifactFileCard';
import PlanView, { roleLabel } from './PlanView';
import RunTimeline from './RunTimeline';
import SafeMarkdown from './SafeMarkdown';
import type { RunViewState, ToolCallState } from './runReducer';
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
}

const ChatCtx = createContext<AssistantChatContextValue | null>(null);
function useChatCtx(): AssistantChatContextValue {
  const ctx = useContext(ChatCtx);
  if (!ctx) throw new Error('AssistantChat context missing');
  return ctx;
}

// ---------------- 工具行（assistant-ui Tool UI 设计语言） ----------------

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

function ToolCallUI(props: {
  toolName: string;
  toolCallId: string;
  argsText?: string;
  result?: unknown;
  isError?: boolean;
  status: { type: string };
}) {
  const ctx = useChatCtx();
  const [open, setOpen] = useState(false);
  const call = ctx.state.toolCalls[props.toolCallId];
  const running = props.status.type === 'running' || call?.status === 'running';
  const failed = props.isError || call?.status === 'failed';
  const unknown = call?.status === 'unknown';
  const summary = call?.summary || (typeof props.result === 'string' ? props.result : '');
  const params = call?.paramsSummary || props.argsText || '';
  const dur = durationText(call);
  const expandable = Boolean(params || summary || (call?.evidenceIds.length ?? 0) > 0);
  return (
    <div className={cn(
      'group/tool rounded-lg border bg-card shadow-xs transition-colors',
      failed && 'border-destructive/40 bg-destructive/5',
      unknown && 'border-amber-300 bg-amber-50/60',
    )}>
      <button
        type="button"
        onClick={() => expandable && setOpen((o) => !o)}
        aria-expanded={expandable ? open : undefined}
        aria-label={`工具 ${props.toolName}${running ? '，执行中' : failed ? '，失败' : '，已完成'}${expandable ? '，点击展开详情' : ''}`}
        className={cn('flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm', expandable && 'hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring')}
      >
        <span className="text-muted-foreground" aria-hidden>{toolIcon(props.toolName)}</span>
        <span className="font-medium">{props.toolName}</span>
        {running
          ? <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden />
          : failed
            ? <XCircle className="h-4 w-4 text-destructive" aria-hidden />
            : unknown
              ? <AlertTriangle className="h-4 w-4 text-amber-600" aria-hidden />
              : <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden />}
        <span className="min-w-0 flex-1 truncate text-muted-foreground">{running ? (summary || '执行中…') : summary}</span>
        {dur && <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{dur}</span>}
        {expandable && (
          <span className="shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover/tool:opacity-100" aria-hidden>
            {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          </span>
        )}
      </button>
      {(params || call?.evidenceSummary || (call?.evidenceIds.length ?? 0) > 0) && (
        <div className="space-y-1.5 border-t px-3 py-2">
          {params && (
            <p className="truncate font-mono text-[11px] leading-4 text-muted-foreground" title={params}>
              <span className="font-sans font-medium">参数</span> {params}
            </p>
          )}
          {call?.evidenceSummary && (
            <p className="text-xs leading-5 text-muted-foreground"><span className="font-medium text-foreground">证据摘要</span> {call.evidenceSummary}</p>
          )}
          {(call?.evidenceIds.length ?? 0) > 0 && <EvidenceChips ids={call!.evidenceIds} />}
        </div>
      )}
      {open && (
        <div className="space-y-2 border-t px-3 py-2">
          {params && (
            <div>
              <p className="text-[11px] font-medium text-muted-foreground">参数摘要（全文）</p>
              <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/60 p-2 font-mono text-xs leading-5">{params}</pre>
            </div>
          )}
          {summary && <p className="text-sm leading-6">{summary}</p>}
          {unknown && <p className="flex items-center gap-1 text-xs text-destructive"><AlertTriangle className="h-3.5 w-3.5" />已提交但未收到回执，系统不会自动重发，请等待核对。</p>}
        </div>
      )}
    </div>
  );
}

function ToolGroupUI({ startIndex, endIndex, children }: { startIndex: number; endIndex: number; children?: ReactNode }) {
  const ctx = useChatCtx();
  const count = endIndex - startIndex + 1;
  const anyRunning = Object.values(ctx.state.toolCalls).some((c) => c.status === 'running');
  const [open, setOpen] = useState(true);
  const expanded = anyRunning || open;
  if (count <= 1) return <>{children}</>;
  return (
    <div className="rounded-lg border bg-muted/20">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={expanded}
        className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-muted-foreground hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {anyRunning ? <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" /> : <Wrench className="h-3.5 w-3.5" />}
        {anyRunning ? `正在运行工具（共 ${count} 个调用）` : `已运行 ${count} 个工具调用`}
        <span className="ml-auto">{expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}</span>
      </button>
      {expanded && <div className="space-y-2 px-2 pb-2">{children}</div>}
    </div>
  );
}

// ---------------- 文本 / 思考 / 空状态 part ----------------

function TextUI({ text, status }: { text: string; status?: { type: string } }) {
  if (!text) return null;
  return (
    <div className="text-[15px] leading-7">
      <SafeMarkdown text={text} className="space-y-2 text-[15px] leading-7" />
      {status?.type === 'running' && <span className="ml-0.5 inline-block h-4 w-2 animate-pulse bg-primary/60 align-middle" aria-hidden />}
    </div>
  );
}

function ReasoningUI({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50/60 px-3 py-2 text-sm">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-1.5 text-left font-medium text-amber-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ShieldAlert className="h-4 w-4" /> 审查质疑
        <span className="ml-auto">{open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}</span>
      </button>
      {open && <p className="mt-1 leading-6 text-amber-900/80">{text}</p>}
    </div>
  );
}

function EmptyUI() {
  const ctx = useChatCtx();
  const [now, setNow] = useState(Date.now());
  const since = ctx.state.modelWaitSince;
  useEffect(() => {
    if (since == null) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [since]);
  if (!ctx.active) return null;
  // 已有执行事件时不再显示「等待首个执行事件」（等待审批等暂停态由
  // 对话内审批卡与状态徽标表达，避免误导性转圈）。
  if (since == null && ctx.state.events.length > 0) return null;
  if (since == null) {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="h-4 w-4 animate-spin" /> 任务已受理，等待首个执行事件…
      </p>
    );
  }
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
      <Loader2 className="h-4 w-4 animate-spin text-primary" />
      正在思考与执行 · 已等待 {seconds} 秒
      <span className="text-xs">（无流式输出时按真实等待计时）</span>
    </p>
  );
}

// ---------------- data parts ----------------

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
    />
  );
}

function ActivityDataUI() {
  const ctx = useChatCtx();
  const [showDetail, setShowDetail] = useState(false);
  const toolList = Object.values(ctx.state.toolCalls);
  const done = toolList.filter((t) => t.status === 'succeeded').length;
  const failed = toolList.filter((t) => t.status === 'failed').length;
  if (!toolList.length && !ctx.state.events.length) return null;
  return (
    <div className="rounded-lg border bg-muted/30 px-3 py-2">
      <button
        type="button"
        onClick={() => setShowDetail((s) => !s)}
        aria-expanded={showDetail}
        className="flex w-full items-center gap-2 text-left text-xs text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {showDetail ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        活动摘要：{toolList.length} 个工具调用（完成 {done}{failed ? ` · 失败 ${failed}` : ''}）· 证据 {ctx.state.evidenceTotal} 条 · {ctx.state.events.length} 个事件
        <span className="ml-auto">{showDetail ? '收起详情' : '展开执行详情'}</span>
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
  if (!approval) return null;
  if (approval.status !== 'pending') {
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <CheckCircle2 className="h-3.5 w-3.5" />
        批准已处理：{approval.title}（{approval.status === 'approved' ? '已批准' : approval.status === 'rejected' ? '已驳回' : '已过期'}），回执见成果。
      </p>
    );
  }
  return (
    <ActionApprovalCard
      approval={approval}
      threadId={ctx.threadId}
      onDecided={() => ctx.onApprovalDecided()}
      onRefresh={ctx.onRefresh}
    />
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

function ClarificationDataUI({ data }: { data: { question: string } }) {
  return (
    <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 shadow-xs" role="alert">
      <p className="flex items-center gap-1.5 text-sm font-medium text-amber-900"><CircleHelp className="h-4 w-4" />需要你补充</p>
      <p className="mt-1 text-[15px] leading-6 text-amber-900/90">{data.question}</p>
      <p className="mt-1 text-xs text-amber-800/80">在下方输入框回复即可，补充只影响后续步骤。</p>
    </div>
  );
}

function EvidenceDataUI({ data }: { data: { count: number } }) {
  const ctx = useChatCtx();
  return (
    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <Search className="h-3.5 w-3.5" /> 新增证据 {data.count} 条，结论将按新证据核验
      <button type="button" className="text-primary underline-offset-2 hover:underline" onClick={() => ctx.onEvidenceClick?.('')}>查看证据</button>
    </p>
  );
}

function ReflectionDataUI({ data }: { data: { round: number } }) {
  const ctx = useChatCtx();
  const r = ctx.state.reflections.find((x) => x.round === data.round);
  if (!r) return null;
  return (
    <div className="rounded-lg border bg-muted/30 px-3 py-2 text-sm" aria-label={`第 ${r.round} 轮反思`}>
      <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-muted-foreground">
        <RefreshCcw className="h-3.5 w-3.5" aria-hidden /> 第 {r.round} 轮反思
        {r.requeryStatus === 'requested' && <Badge variant="info" className="text-[11px]">补查中</Badge>}
        {r.requeryStatus === 'completed' && <Badge variant="success" className="text-[11px]">补查完成</Badge>}
        {r.requeryStatus === 'failed' && <Badge variant="danger" className="text-[11px]">补查失败</Badge>}
      </p>
      {r.summary && <p className="mt-1 leading-6">{r.summary}</p>}
      {(r.decision || r.requeryQuery) && (
        <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
          {r.decision && <>决定：{r.decision}</>}
          {r.requeryQuery && <> · 补查：{r.requeryQuery}</>}
        </p>
      )}
      {r.requerySummary && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">补查结果：{r.requerySummary}</p>}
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
        <ShieldAlert className={cn('h-3.5 w-3.5', revised ? 'text-emerald-600' : 'text-amber-600')} />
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
        <CheckCircle2 className="h-4 w-4 text-primary" /> 结论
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
      {data.role && <p className="mb-0.5 flex items-center gap-1.5 text-xs text-muted-foreground"><Sparkles className="h-3.5 w-3.5" />{roleLabel(data.role)}</p>}
      <SafeMarkdown text={data.text} className="space-y-2 text-[15px] leading-7" />
    </div>
  );
}

function TerminalDataUI() {
  const ctx = useChatCtx();
  const snapshot = ctx.state.snapshot;
  if (!snapshot) return null;
  const toolCount = Object.keys(ctx.state.toolCalls).length;
  const completed = snapshot.run_status === 'completed';
  return (
    <div className={cn('rounded-xl border p-4 shadow-xs', completed ? 'border-emerald-200 bg-emerald-50/50' : 'border-destructive/30 bg-destructive/5')} role="status">
      <p className="flex items-center gap-2 text-sm font-medium">
        {completed
          ? <><CheckCircle2 className="h-4 w-4 text-emerald-600" />本轮已完成</>
          : <><XCircle className="h-4 w-4 text-destructive" />{snapshot.run_status === 'cancelled' ? '本轮已取消' : '本轮失败'}</>}
      </p>
      <p className="mt-1 text-sm leading-6 text-muted-foreground">
        工具调用 {toolCount} 次 · 证据 {ctx.state.evidenceTotal} 条 · 成果 {ctx.state.artifacts.length} 份
        {ctx.state.reflections.length > 0 && <> · 反思 {ctx.state.reflections.length} 轮</>}
        {ctx.state.criticChallenges.length > 0 && <> · Critic 质疑 {ctx.state.criticChallenges.length} 条</>}
        {snapshot.stop_reason ? ` · ${snapshot.stop_reason}` : ''}
        {completed ? '。可在下方继续追问，开启新一轮。' : '。可在上方查看失败原因，或继续追问重试。'}
      </p>
    </div>
  );
}

function SteerBadgeDataUI({ data }: { data: { status: string } }) {
  return (
    <p className="mb-1">
      <Badge variant="secondary" className="text-[11px]">
        {data.status === 'applied' ? '插话 · 已生效' : data.status === 'received' ? '插话 · 已接收' : '插话 · 发送中'}
      </Badge>
    </p>
  );
}

// ---------------- 消息组件 ----------------

function UserMessageUI() {
  return (
    <MessagePrimitive.Root className="flex justify-end">
      <div className="max-w-[85%] rounded-2xl rounded-br-md bg-muted px-4 py-3 sm:max-w-[75%]">
        <MessagePrimitive.Parts
          components={{
            Text: ({ text }) => <p className="whitespace-pre-wrap text-[15px] leading-7">{text}</p>,
            data: { by_name: { steer: SteerBadgeDataUI } },
          }}
        />
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessageUI() {
  return (
    <MessagePrimitive.Root className="space-y-4">
      <MessagePrimitive.Parts
        components={{
          Text: TextUI,
          Reasoning: ReasoningUI,
          Empty: EmptyUI,
          tools: { Fallback: ToolCallUI },
          ToolGroup: ToolGroupUI,
          data: {
            by_name: {
              plan: PlanDataUI,
              activity: ActivityDataUI,
              approval: ApprovalDataUI,
              artifact: ArtifactDataUI,
              clarification: ClarificationDataUI,
              evidence: EvidenceDataUI,
              reflection: ReflectionDataUI,
              critic: CriticDataUI,
              conclusion: ConclusionDataUI,
              'agent-note': AgentNoteDataUI,
              terminal: TerminalDataUI,
            },
          },
        }}
      />
    </MessagePrimitive.Root>
  );
}

// ---------------- 消息映射（薄适配） ----------------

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
  parts.push({ type: 'data', name: 'activity', data: {} });
  const renderedTools = new Set<string>();
  const renderedApprovals = new Set<string>();
  const renderedArtifacts = new Set<string>();
  const renderedReflections = new Set<number>();
  const renderedCritics = new Set<string>();
  let conclusionPushed = false;
  const pushConclusion = () => {
    if (!conclusionPushed && state.conclusion) {
      conclusionPushed = true;
      parts.push({ type: 'data', name: 'conclusion', data: {} });
    }
  };
  let planPushed = false;
  const pushPlan = () => {
    if (!planPushed && state.snapshot?.plan) {
      planPushed = true;
      parts.push({ type: 'data', name: 'plan', data: {} });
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
      case 'critic.challenge':
      case 'critic.revision':
      case 'critic.revised': {
        const challengeId = str(p.challenge_id ?? p.id) || event.event_id;
        // revision 事件可能不带 id：落到最近一条质疑卡（状态由 reducer 更新，卡片原地刷新）。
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
        parts.push({ type: 'data', name: 'clarification', data: { question: str(p.question ?? p.prompt ?? p.summary) || state.clarificationQuestion || '需要你补充信息后才能继续' } });
        break;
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
  for (const m of state.streamingMessages) {
    parts.push({ type: 'text', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' } });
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
  for (const c of state.criticChallenges) {
    if (!renderedCritics.has(c.challengeId)) parts.push({ type: 'data', name: 'critic', data: { challengeId: c.challengeId } });
  }
  pushConclusion();
  const runStatus = state.snapshot?.run_status;
  if (runStatus && ['completed', 'failed', 'cancelled'].includes(runStatus)) {
    parts.push({ type: 'data', name: 'terminal', data: {} });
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
        { type: 'data', name: 'steer', data: { status: s.status } },
        { type: 'text', text: s.text },
      ],
    });
  }
  return messages;
}

// ---------------- Composer（原语 + 自有发送语义） ----------------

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

function AssistantComposer({
  mode, sending, modelLabel, options, onOptionsChange, onSend, onStop, stopping, placeholder,
  capabilities, onCapabilityPick,
}: {
  mode: 'new' | 'steer' | 'followup';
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

  const submit = () => {
    const value = text.trim();
    if (!value || sending) return;
    aui.composer().setText('');
    onSend(value);
  };

  const defaultPlaceholder = mode === 'steer'
    ? '运行中插话：补充约束、纠正方向，Agent 会在下一步前吸收（Enter 发送）'
    : mode === 'followup'
      ? '继续追问或追加要求，开启新一轮执行…'
      : '把经营目标交给 Agent，例如：检查最近 7 天发货异常，给我可执行方案';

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
        aria-label={mode === 'steer' ? '插话输入' : '任务输入'}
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
          {mode === 'steer' && onStop && (
            <Button type="button" variant="outline" size="sm" className="h-8 rounded-full px-3" disabled={stopping} onClick={onStop} aria-label="停止运行（Esc）">
              {stopping ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-3.5 w-3.5" />} 停止
            </Button>
          )}
          <button
            type="button"
            disabled={!text.trim() || sending}
            onClick={submit}
            aria-label={mode === 'steer' ? '发送插话' : '发送'}
            className="grid h-8 w-8 place-items-center rounded-full bg-foreground text-background transition-opacity hover:opacity-85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-30"
          >
            {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
          </button>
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
  composerMode: 'new' | 'steer' | 'followup';
  sending: boolean;
  modelLabel: string;
  composerOptions: ComposerOptions;
  onComposerOptionsChange: (next: ComposerOptions) => void;
  onSend: (text: string) => void;
  onStop?: () => void;
  stopping?: boolean;
  composerPlaceholder?: string;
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

  return (
    <ChatCtx.Provider value={ctxValue}>
      <AssistantRuntimeProvider runtime={runtime}>
        <ThreadPrimitive.Root className="flex h-full min-h-0 flex-col">
          <ThreadPrimitive.Viewport autoScroll={Boolean(runId)} className="relative min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-6" aria-label="对话流">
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
            </ThreadPrimitive.ScrollToBottom>
          </ThreadPrimitive.Viewport>
          <div className="border-t px-4 py-4 sm:px-6">
            <div className="mx-auto w-full max-w-[820px]">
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
              <p className="mt-2 text-center text-[11px] text-muted-foreground">
                {props.composerMode === 'steer' ? 'Enter 发送插话 · Shift+Enter 换行 · Esc 停止运行' : 'Enter 发送 · Shift+Enter 换行 · ⌘K 新建任务'}
              </p>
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

