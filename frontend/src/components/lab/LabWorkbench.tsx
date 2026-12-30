// LabWorkbench（批 4 并入管理端 Lab）：Codex 形态三栏运行控制台，唯一实现。
// 双模式：live（P1a 事件流 SSE + seq 游标）/ replay（P0 真跑录制回放，真实时间戳倍速）。
// 模式自动探测：P1a 健康端点可达 → live；否则 replay 并明示。?cwmode= 可覆盖。
// 截图定格参数：?cwview=main|expanded|approval|drawer|model|queue&cwseek=<seq>&cwcase=selection
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  AssistantRuntimeProvider,
  MessagePrimitive,
  ThreadPrimitive,
  fromThreadMessageLike,
  useExternalStoreRuntime,
  type AppendMessage,
  type ThreadMessageLike,
} from '@assistant-ui/react';
import './styles.css';
import type { Block, PgEvent, RunState, ThreadInfo } from './types';
import { applyEvent, applyInterrupt, applySteerInjection, applyUserMessage, createRunState } from './item-to-parts';
import { ReplayPlayer, latencyProbe } from './replay-player';
import { normalizeLiveEvent } from './pg-event';
import { subscribeRawRunEvents, type RawRunSubscription } from '../../live';
import {
  FriendlyError,
  createCodexTask,
  decideCodexApproval,
  fetchRunOutcomes,
  interruptCodexRun,
  listCodexThreads,
  probeCodexKernel,
  steerCodexRun,
  fetchApprovalMode,
  saveApprovalMode,
  type ApprovalDecision,
  type ApprovalMode,
} from './api-client';
import { openAdmin } from '../../auth';
import AskAgentDrawer from '../AskAgentDrawer';
import { REPLAY_FIXTURES, fixtureByCase } from './replay-fixtures';
import ThreadList, { type ModuleNavGroup } from './components/ThreadList';
import ReasoningBlock from './components/ReasoningBlock';
import ToolCard from './components/ToolCard';
import DelegateCard from './components/DelegateCard';
import ApprovalCard from './components/ApprovalCard';
import PlanPanel from './components/PlanPanel';
import ModelSelector, { type ModelChoice } from './components/ModelSelector';
import ArtifactDrawer from './components/ArtifactDrawer';
import HeartbeatStatus from './components/HeartbeatStatus';
import ContextRing from './components/ContextRing';
import SteerQueue, { type QueuedMessage } from './components/SteerQueue';
import Markdown from './components/Markdown';

const params = new URLSearchParams(window.location.search);
const hashParams = new URLSearchParams(window.location.hash.split('?')[1] ?? '');
const qp = (k: string) => params.get(k) ?? hashParams.get(k);
const VIEW = qp('cwview') ?? 'main';
const FORCE_EXPANDED = VIEW === 'expanded';

interface CwContextValue {
  run: RunState | null;
  onDecide: (approvalId: string, decision: ApprovalDecision) => Promise<void>;
  elicitationNote?: string;
}
const CwContext = createContext<CwContextValue>({ run: null, onDecide: async () => {} });

/* ---------- assistant-ui parts ---------- */
function ReasoningPart({ text }: { text: string }) {
  const { run } = useContext(CwContext);
  const block = run?.blocks.find((b): b is Extract<Block, { kind: 'reasoning' }> => b.kind === 'reasoning' && b.text === text)
    ?? run?.blocks.find((b): b is Extract<Block, { kind: 'reasoning' }> => b.kind === 'reasoning');
  if (!block) return <div className="cw-reasoning-body">{text}</div>;
  return <ReasoningBlock block={block} forceOpen={FORCE_EXPANDED} />;
}

function DelegateToolPart(props: { toolCallId: string }) {
  const { run, elicitationNote } = useContext(CwContext);
  const block = run?.blocks.find((b): b is Extract<Block, { kind: 'tool' }> => b.kind === 'tool' && b.id === `tool-${props.toolCallId}`);
  if (!block) return null;
  return <DelegateCard block={block} elicitationNote={elicitationNote} defaultOpen={FORCE_EXPANDED} />;
}

function GenericToolPart(props: { toolCallId: string }) {
  const { run } = useContext(CwContext);
  const block = run?.blocks.find((b): b is Extract<Block, { kind: 'tool' }> => b.kind === 'tool' && b.id === `tool-${props.toolCallId}`);
  if (!block) return null;
  return <ToolCard block={block} defaultOpen={FORCE_EXPANDED} />;
}

const TextPart = ({ text }: { text: string }) => <Markdown text={text} />;
const UserTextPart = ({ text }: { text: string }) => <>{text}</>;
const userParts = { Text: UserTextPart };
const assistantParts = {
  Text: TextPart,
  Reasoning: ReasoningPart,
  tools: { by_name: { delegate_qoder: DelegateToolPart }, Fallback: GenericToolPart },
};

function UserMessage() {
  return (
    <MessagePrimitive.Root className="cw-msg cw-user">
      <div className="cw-user-bubble">
        <MessagePrimitive.Parts components={userParts} />
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="cw-msg cw-assistant">
      <MessagePrimitive.Parts components={assistantParts} />
    </MessagePrimitive.Root>
  );
}

/** 流尾附加区：通知/审批卡/轮次汇总只渲染一次（在消息流末尾，避免逐消息重复）。 */
function RunExtras() {
  const { run, onDecide } = useContext(CwContext);
  if (!run) return null;
  // live 审批卡：草稿/写提案 + MCP elicitation 放行（P1a kind=mcp_elicitation，须用户决定）；
  // 回放 delegate_allow 为 P0 宿主已放行记录，只在 DelegateCard 内注记，不重复出卡。
  const approvals = run.blocks.filter((b): b is Extract<Block, { kind: 'approval' }> => b.kind === 'approval' && b.approvalKind !== 'delegate_allow');
  const notices = run.blocks.filter((b): b is Extract<Block, { kind: 'notice' }> => b.kind === 'notice');
  if (!approvals.length && !notices.length && (run.status === 'running' || run.status === 'idle')) return null;
  return (
    <div className="cw-msg cw-assistant">
      {notices.map((n) => (
        <div key={n.id} className={`cw-notice cw-${n.tone}`} data-testid="notice">{n.text}</div>
      ))}
      {approvals.map((a) => (
        <ApprovalCard
          key={a.id}
          block={a}
          artifact={run.artifacts.find((x) => x.id === a.artifactId)}
          credits={run.credits}
          onDecide={onDecide}
        />
      ))}
      {run.status !== 'running' && run.status !== 'idle' && <TurnSummary run={run} />}
    </div>
  );
}

function TurnSummary({ run }: { run: RunState }) {
  const m = run.metrics;
  const totalS = m.endedOffsetMs !== undefined && m.startedOffsetMs !== undefined ? ((m.endedOffsetMs - m.startedOffsetMs) / 1000).toFixed(1) : '—';
  return (
    <div className="cw-turn-summary" data-testid="turn-summary">
      <span>本轮 {totalS}s</span><span className="cw-sep">·</span>
      <span>首内容 {m.firstContentOffsetMs !== undefined ? `${(m.firstContentOffsetMs / 1000).toFixed(3)}s` : '—'}</span><span className="cw-sep">·</span>
      <span>最大静默 {(m.maxSilenceMs / 1000).toFixed(2)}s（心跳 {m.heartbeatCount} 次）</span><span className="cw-sep">·</span>
      <span>事件 {m.eventCount} 条</span><span className="cw-sep">·</span>
      <span>草稿 {run.artifacts.length} · 证据 {run.evidence.length}</span>
    </div>
  );
}

const threadComponents = { UserMessage, AssistantMessage };

/** RunState.blocks → assistant-ui messages（user 块切分，assistant 块聚合为一条流式消息）。 */
function toMessages(run: RunState | null): ThreadMessageLike[] {
  if (!run) return [];
  const messages: ThreadMessageLike[] = [];
  type LikePart = Exclude<ThreadMessageLike['content'], string>[number];
  let assistantPartsAcc: LikePart[] = [];
  let assistantSeq = 0;
  const flushAssistant = () => {
    if (assistantPartsAcc.length) {
      messages.push({
        id: `${run.runId}-assistant-${assistantSeq}`,
        role: 'assistant',
        content: assistantPartsAcc,
        status: run.status === 'running' ? { type: 'running' } : { type: 'complete', reason: 'stop' },
      });
      assistantPartsAcc = [];
      assistantSeq += 1;
    }
  };
  for (const b of run.blocks) {
    if (b.kind === 'user') {
      flushAssistant();
      messages.push({ id: b.id, role: 'user', content: [{ type: 'text', text: b.text }] });
    } else if (b.kind === 'reasoning') {
      assistantPartsAcc = [...assistantPartsAcc, { type: 'reasoning', text: b.text }];
    } else if (b.kind === 'tool') {
      assistantPartsAcc = [...assistantPartsAcc, {
        type: 'tool-call',
        toolCallId: b.id.replace(/^tool-/, ''),
        toolName: b.toolName,
        args: JSON.parse(JSON.stringify(b.args)) as Record<string, never>,
        result: b.status === 'running' ? undefined : b.resultText,
      }];
    } else if (b.kind === 'text') {
      assistantPartsAcc = [...assistantPartsAcc, { type: 'text', text: b.text }];
    }
  }
  flushAssistant();
  return messages;
}

/* ---------- main ---------- */
export default function CodexWorkbench({ userName, modules, renderModule, headerExtra, variant = 'console' }: {
  userName: string;
  modules?: ModuleNavGroup[];
  renderModule?: (key: string) => ReactNode;
  /** 顶栏全局槽位（批 1：通知铃铛等全局能力挂这里，不占一级导航）。 */
  headerExtra?: ReactNode;
  /**
   * operator（运营端壳）：对话只以「问 Agent」侧抽屉形态出现（批 1 定版，
   * openspec 2026-12-30-frontend-design-refactor-b12）——线程列表与运行深链
   * 都转去管理端 Lab，不再把整页对话当一级同达入口。
   * console（管理端 Lab）：完整 Run 控制台本体，行为与既往一致。
   */
  variant?: 'operator' | 'console';
}) {
  const [mode, setMode] = useState<'replay' | 'live'>((qp('cwmode') as 'replay' | 'live') || 'replay');
  const [modeProbed, setModeProbed] = useState(Boolean(qp('cwmode')));
  const [threads, setThreads] = useState<ThreadInfo[]>([]);
  const [runs, setRuns] = useState<Record<string, RunState>>({});
  const [activeKey, setActiveKey] = useState<string>('');
  const [query, setQuery] = useState('');
  const [drawerOpen, setDrawerOpen] = useState(VIEW === 'drawer' || VIEW === 'main');
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [theme, setTheme] = useState<'dark' | 'light'>(() => (localStorage.getItem('cw-theme') as 'dark' | 'light') || 'light');
  const [model, setModel] = useState<ModelChoice>({ model: 'Qoder 挂靠', effort: 'High' });
  const [modelOpenSignal, setModelOpenSignal] = useState(VIEW === 'model' ? 1 : 0);
  const [queues, setQueues] = useState<Record<string, QueuedMessage[]>>({});
  const [connState, setConnState] = useState<string>('connected');
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [replaying, setReplaying] = useState(false);
  const [slashMenu, setSlashMenu] = useState<string | null>(null);
  const moduleLabelOf = useCallback((key: string | null) => {
    if (!key) return null;
    for (const g of modules ?? []) {
      const it = g.items.find((x) => x.key === key);
      if (it) return { group: g.label, label: it.label };
    }
    return null;
  }, [modules]);
  const askTemplate = useCallback((key: string) => {
    const m = moduleLabelOf(key);
    const where = m ? `【${m.group}·${m.label}】` : '当前模块';
    return `基于${where}当前页面数据，帮我分析现状并给出可执行的下一步建议；需要真实数据时请先检索证据再下结论。`;
  }, [moduleLabelOf]);
  // P1e：模块态（主区打开旧业务模块页）与会话态二态切换；cwmodule/cwask 为截图定格参数。
  // 批 1（openspec 2026-12-30-frontend-design-refactor-b12）：默认落点改为工作台首页——
  // 无深链/无暂存模块/无截图参数时首帧打开 home 模块；运行深链（cw-open-run 暂存）
  // 与 cwview/cwcase/cwseek 截图定格仍直达对话，对话经顶栏「问 Agent」全局可达。
  const [activeModule, setActiveModule] = useState<string | null>(() => {
    if (qp('cwask')) return variant === 'operator' ? (qp('cwmodule') ?? 'home') : null;
    if (qp('cwmodule')) return qp('cwmodule');
    try {
      const m = sessionStorage.getItem('cw-module');
      if (m) {
        sessionStorage.removeItem('cw-module');
        return m;
      }
      if (sessionStorage.getItem('cw-open-run')) return null;
    } catch { return null; }
    if (qp('cwview') || qp('cwcase') || qp('cwseek')) return null;
    return 'home';
  });
  const [composerText, setComposerText] = useState(() => {
    const m = qp('cwmodule');
    return qp('cwask') && m ? askTemplate(m) : '';
  });
  const [triggerMenu, setTriggerMenu] = useState<'$' | '@' | null>(null);
  // 审批模式三档：逐项（默认）/本会话免审批（sessionStorage）/完全免审批（后端持久化）
  const [approvalMode, setApprovalMode] = useState<ApprovalMode>(() => {
    try { return sessionStorage.getItem('cw-approval-mode') === 'session' ? 'session' : 'per_item'; }
    catch { return 'per_item'; }
  });
  useEffect(() => {
    void fetchApprovalMode().then((m) => {
      if (m === 'off') setApprovalMode('off');
    });
  }, []);
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const playersRef = useRef<Map<string, ReplayPlayer>>(new Map());
  const streamsRef = useRef<Map<string, RawRunSubscription>>(new Map());
  const firstTsRef = useRef<Map<string, number>>(new Map());
  const searchRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const steerSeqRef = useRef(0);

  const activeRun = activeKey ? runs[activeKey] ?? null : null;
  const activeThread = threads.find((t) => t.key === activeKey);
  const isRunning = activeRun?.status === 'running';

  const showNotice = useCallback((text: string) => {
    setNotice(text);
    window.setTimeout(() => setNotice(null), 4200);
  }, []);

  const changeApprovalMode = useCallback(async (next: ApprovalMode) => {
    if (next === 'off' && approvalMode !== 'off') {
      const ok = window.confirm('完全免审批：之后所有写操作将直接执行（含客服回复发送、上架物料发布），不再逐项等你批准。审计日志仍会记录每次自动批准。确定开启吗？');
      if (!ok) return;
    }
    try {
      if (next === 'session') {
        sessionStorage.setItem('cw-approval-mode', 'session');
        await saveApprovalMode('per_item');
      } else {
        sessionStorage.removeItem('cw-approval-mode');
        await saveApprovalMode(next);
      }
      setApprovalMode(next);
      showNotice(next === 'off' ? '已开启完全免审批：写操作将直接执行' : next === 'session' ? '本会话免审批已开启（关页面失效）' : '已恢复逐项审批');
    } catch (e) {
      console.error('[lab] 审批模式切换失败', e);
      showNotice('审批模式切换失败，请稍后重试');
    }
  }, [approvalMode, showNotice]);


  const updateRun = useCallback((key: string, fn: (r: RunState) => RunState) => {
    setRuns((prev) => {
      const cur = prev[key];
      if (!cur) return prev;
      const next = fn(cur);
      if (next === cur) return prev;
      return { ...prev, [key]: next };
    });
  }, []);

  const syncThreadStatus = useCallback((key: string, run: RunState) => {
    setThreads((prev) => prev.map((t) => (t.key === key ? { ...t, status: run.status, credits: run.credits ?? t.credits } : t)));
  }, []);

  const handleEvent = useCallback((key: string, ev: PgEvent) => {
    setRuns((prev) => {
      const cur = prev[key];
      if (!cur) return prev;
      const next = applyEvent(cur, ev);
      if (next !== cur) syncThreadStatus(key, next);
      return { ...prev, [key]: next };
    });
    // live：委托完成/轮次结束/审批到达/结论落库时拉取成果（草稿+证据+credits）填充抽屉；
    // 草稿审批在 turn_completed 之后创建，approval_requested 必须触发刷新防竞态漏拉。
    if (modeRef.current === 'live' && (ev.type === 'delegate_completed' || ev.type === 'turn_completed' || ev.type === 'approval_requested' || ev.type === 'conclusion.emitted' || ev.type === 'approval_decided' || ev.type === 'run.completed')) {
      const runId = ev.run_id;
      window.setTimeout(() => {
        void fetchRunOutcomes(runId).then((out) => {
          if (out.artifacts.length || out.evidence.length || out.credits !== undefined) {
            updateRun(key, (r) => ({ ...r, artifacts: out.artifacts.length ? out.artifacts : r.artifacts, evidence: out.evidence.length ? out.evidence : r.evidence, credits: out.credits ?? r.credits }));
          }
        });
      }, 400);
    }
  }, [syncThreadStatus, updateRun]);

  /* ----- replay setup ----- */
  const startReplay = useCallback((key: string, seekTo?: number, autoplay = true) => {
    const fixture = fixtureByCase(key);
    if (!fixture) return;
    let player = playersRef.current.get(key);
    if (!player) {
      player = new ReplayPlayer(fixture, (ev) => handleEvent(key, ev), Number(qp('cwspeed') || 30));
      playersRef.current.set(key, player);
    }
    player.onBoundary = () => {
      // steer 队列在 turn 边界注入（回放模式的真实前端行为）
      setQueues((prev) => {
        const q = prev[key] ?? [];
        const head = q[0];
        if (!head) return prev;
        steerSeqRef.current += 1;
        updateRun(key, (r) => applySteerInjection(r, head.text, steerSeqRef.current));
        return { ...prev, [key]: q.slice(1) };
      });
    };
    if (seekTo !== undefined) {
      player.seek(seekTo);
      setReplaying(false);
      return;
    }
    if (autoplay) {
      setReplaying(true);
      player.play();
      const check = window.setInterval(() => {
        if (player!.done) {
          window.clearInterval(check);
          setReplaying(false);
        }
      }, 400);
    }
  }, [handleEvent, updateRun]);

  const initReplayThreads = useCallback(() => {
    const list: ThreadInfo[] = REPLAY_FIXTURES.map((f) => ({
      key: f.case,
      runId: f.run_id,
      title: f.title,
      domain: f.domain,
      status: 'idle',
      credits: f.credits,
      durationS: f.total_s,
      pinned: f.case === 'selection',
      source: 'replay',
      caseId: f.case,
    }));
    setThreads(list);
    const initialRuns: Record<string, RunState> = {};
    for (const f of REPLAY_FIXTURES) {
      const base = createRunState(f.run_id, f.case);
      base.artifacts = f.drafts;
      base.evidence = f.evidence;
      initialRuns[f.case] = base;
    }
    setRuns(initialRuns);
    const initialCase = qp('cwcase') || 'selection';
    setActiveKey(initialCase);
    const seek = qp('cwseek');
    window.setTimeout(() => {
      if (seek) startReplay(initialCase, Number(seek), false);
      else if (VIEW === 'queue') {
        startReplay(initialCase, 60, false);
        setQueues({ [initialCase]: [{ id: 'q-demo', text: '补充：目标平台为淘宝，再按同规格复算', state: 'queued' }] });
        if (!qp('cwpause')) startReplay(initialCase, undefined, true);
      } else startReplay(initialCase, undefined, true);
    }, 60);
  }, [startReplay]);

  /* ----- live setup ----- */
  const initLiveThreads = useCallback(async () => {
    const live = await listCodexThreads();
    const list: ThreadInfo[] = live.map((t) => ({
      key: t.run_id,
      runId: t.run_id,
      title: t.title,
      domain: t.domain ?? null,
      status: (t.status as ThreadInfo['status']) || 'idle',
      credits: t.credits,
      source: 'live',
    }));
    setThreads(list);
    if (list.length) {
      setActiveKey(list[0].key);
      setRuns((prev) => ({ ...prev, [list[0].key]: createRunState(list[0].runId, list[0].key) }));
      attachStream(list[0].key, list[0].runId, 0);
    }
  }, []);

  const attachStream = useCallback((key: string, runId: string, afterSeq: number) => {
    streamsRef.current.get(key)?.close();
    // 批 4 实时合一：连接/重连/续传/去重全部走 live/ 原始 Run 事件频道单点；
    // 本处只做帧归一化（normalizeLiveEvent）与延迟探针标记。
    const stream = subscribeRawRunEvents(runId, {
      onEvent: (raw) => {
        const occurred = typeof raw.occurred_at === 'string' ? Date.parse(raw.occurred_at) : NaN;
        if (!firstTsRef.current.get(key) && Number.isFinite(occurred)) firstTsRef.current.set(key, occurred);
        const data = normalizeLiveEvent(raw, firstTsRef.current.get(key) ?? 0);
        if (!data) return; // 被忽略类型游标已由 live/ 频道推进
        latencyProbe.markEmit();
        handleEvent(key, data);
      },
      onState: (s) => setConnState(s),
    }, afterSeq);
    streamsRef.current.set(key, stream);
  }, [handleEvent]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      let useLive = mode === 'live';
      if (!modeProbed) {
        useLive = await probeCodexKernel();
        if (!cancelled) {
          setMode(useLive ? 'live' : 'replay');
          setModeProbed(true);
        }
      }
      if (cancelled) return;
      if (useLive) await initLiveThreads();
      else initReplayThreads();
    })();
    return () => {
      cancelled = true;
      playersRef.current.forEach((p) => p.pause());
      streamsRef.current.forEach((s) => s.close());
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ----- latency probe render hook ----- */
  useEffect(() => {
    requestAnimationFrame(() => latencyProbe.markRendered());
  }, [activeRun?.metrics.eventCount]);

  useEffect(() => {
    (window as unknown as { __cwLatency?: typeof latencyProbe }).__cwLatency = latencyProbe;
  }, []);

  /* ----- actions ----- */
  const selectThread = useCallback((key: string) => {
    setActiveModule(null);
    setActiveKey(key);
    if (mode === 'replay') {
      const player = playersRef.current.get(key);
      if (player && !player.done && !player.playing) startReplay(key, undefined, true);
      else if (!player) startReplay(key, undefined, true);
    } else {
      const t = threads.find((x) => x.key === key);
      if (t && !streamsRef.current.has(key)) {
        setRuns((prev) => (prev[key] ? prev : { ...prev, [key]: createRunState(t.runId, key) }));
        attachStream(key, t.runId, runs[key]?.lastSeq ?? 0);
      }
    }
  }, [mode, startReplay, threads, attachStream, runs]);

  const newChat = useCallback(() => {
    setActiveModule(null);
    const key = `local-${Date.now()}`;
    setThreads((prev) => [{ key, runId: key, title: '新对话', domain: null, status: 'idle', source: 'local' }, ...prev]);
    setRuns((prev) => ({ ...prev, [key]: createRunState(key, key) }));
    setActiveKey(key);
    window.setTimeout(() => composerRef.current?.focus(), 50);
  }, []);

  // 「问 Agent」抽屉状态（operator 变体专用）：顶栏与模块上下文条共用。
  // cwask 深链参数在 operator 变体下首帧即开抽屉并预填模板（不再整页切对话），
  // 用惰性初始化承接，避免 effect 内 setState。
  const [askOpen, setAskOpen] = useState(() => variant === 'operator' && Boolean(qp('cwask')));
  const [askPrefill, setAskPrefill] = useState(() => (variant === 'operator' && qp('cwask') ? askTemplate(qp('cwmodule') ?? '') : ''));
  const openAskDrawer = useCallback((prefill = '') => {
    setAskPrefill(prefill);
    setAskOpen(true);
  }, []);

  const askWithContext = useCallback((moduleKey: string) => {
    if (variant === 'operator') {
      openAskDrawer(askTemplate(moduleKey));
      return;
    }
    newChat();
    setComposerText(askTemplate(moduleKey));
    window.setTimeout(() => composerRef.current?.focus(), 80);
  }, [newChat, askTemplate, variant, openAskDrawer]);

  const enqueueSteer = useCallback((key: string, text: string) => {
    setQueues((prev) => ({ ...prev, [key]: [...(prev[key] ?? []), { id: `q-${Date.now()}`, text, state: 'queued' }] }));
  }, []);

  const sendNow = useCallback(async (key: string, id: string) => {
    const q = queues[key] ?? [];
    const item = q.find((x) => x.id === id);
    if (!item) return;
    setQueues((prev) => ({ ...prev, [key]: (prev[key] ?? []).map((x) => (x.id === id ? { ...x, state: 'injecting' } : x)) }));
    if (mode === 'live') {
      const run = runs[key];
      try {
        await steerCodexRun(run.runId, item.text);
        steerSeqRef.current += 1;
        updateRun(key, (r) => applySteerInjection(r, item.text, steerSeqRef.current));
        setQueues((prev) => ({ ...prev, [key]: (prev[key] ?? []).filter((x) => x.id !== id) }));
      } catch (e) {
        console.error('[lab] steer 注入失败', e);
        showNotice(e instanceof FriendlyError ? e.message : '注入失败，请稍后重试');
        setQueues((prev) => ({ ...prev, [key]: (prev[key] ?? []).map((x) => (x.id === id ? { ...x, state: 'queued' } : x)) }));
      }
    } else {
      // 回放：等下一个 turn 边界注入（player.onBoundary 消费队首）；无边界时 1.2s 后直接注入
      window.setTimeout(() => {
        setQueues((prev) => {
          const cur = (prev[key] ?? []).find((x) => x.id === id);
          if (!cur) return prev;
          steerSeqRef.current += 1;
          updateRun(key, (r) => applySteerInjection(r, cur.text, steerSeqRef.current));
          return { ...prev, [key]: (prev[key] ?? []).filter((x) => x.id !== id) };
        });
      }, 1200);
    }
  }, [queues, mode, runs, updateRun, showNotice]);

  const handleSend = useCallback(async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    if (trimmed.startsWith('/')) {
      handleSlash(trimmed);
      return;
    }
    const key = activeKey;
    if (!key) return;
    if (isRunning) {
      enqueueSteer(key, trimmed);
      showNotice('已加入队列，运行到下一轮次时注入；也可点 Send now 立即注入');
      return;
    }
    if (mode === 'live') {
      updateRun(key, (r) => applyUserMessage(r, trimmed));
      try {
        const res = await createCodexTask({ text: trimmed, model: model.model, effort: model.effort, approvalMode });
        setRuns((prev) => {
          const cur = prev[key];
          if (!cur) return prev;
          return { ...prev, [key]: { ...cur, runId: res.run_id } };
        });
        setThreads((prev) => prev.map((t) => (t.key === key ? { ...t, runId: res.run_id, title: t.title === '新对话' ? trimmed.slice(0, 24) : t.title, status: 'running' } : t)));
        attachStream(key, res.run_id, 0);
      } catch (e) {
        console.error('[lab] 发问失败', e);
        showNotice(e instanceof FriendlyError ? e.message : '发送失败，请稍后重试');
        updateRun(key, (r) => ({ ...r, status: 'failed' }));
      }
      return;
    }
    // replay：匹配录制问题则播放对应录制；否则诚实说明回放边界
    const fixture = REPLAY_FIXTURES.find((f) => f.user_text === trimmed);
    if (fixture) {
      selectThread(fixture.case);
      const player = playersRef.current.get(fixture.case);
      if (player?.done) {
        playersRef.current.delete(fixture.case);
        setRuns((prev) => ({ ...prev, [fixture.case]: { ...createRunState(fixture.run_id, fixture.case), artifacts: fixture.drafts, evidence: fixture.evidence } }));
        window.setTimeout(() => startReplay(fixture.case, undefined, true), 60);
      }
      return;
    }
    updateRun(key, (r) => ({
      ...applyUserMessage(r, trimmed),
      status: 'completed',
      blocks: [
        ...applyUserMessage(r, trimmed).blocks,
        { kind: 'notice', id: `replay-boundary-${Date.now()}`, tone: 'info', text: '当前为 P0 回放模式：该问题没有录制事件。P1a 接入后可在此直接提问；现在可从左侧选择录制线程查看完整链路。' },
      ],
    }));
    }, [activeKey, isRunning, mode, model, approvalMode, enqueueSteer, showNotice, updateRun, attachStream, selectThread, startReplay]);

  const handleSlash = useCallback((text: string) => {
    const cmd = text.split(/\s+/)[0];
    if (cmd === '/new') newChat();
    else if (cmd === '/model') setModelOpenSignal((n) => n + 1);
    else if (cmd === '/drawer' || cmd === '/review') setDrawerOpen(true);
    else if (cmd === '/theme') toggleTheme();
    else if (cmd === '/replay' && mode === 'replay') {
      const fixture = fixtureByCase(activeKey);
      if (fixture) {
        playersRef.current.delete(activeKey);
        setRuns((prev) => ({ ...prev, [activeKey]: { ...createRunState(fixture.run_id, fixture.case), artifacts: fixture.drafts, evidence: fixture.evidence } }));
        window.setTimeout(() => startReplay(activeKey, undefined, true), 60);
      }
    } else showNotice(`未知命令 ${cmd}，输入 / 查看可用命令`);
    setSlashMenu(null);
  }, [newChat, mode, activeKey, startReplay, showNotice]);

  const toggleTheme = useCallback(() => {
    setTheme((t) => {
      const next = t === 'dark' ? 'light' : 'dark';
      localStorage.setItem('cw-theme', next);
      return next;
    });
  }, []);

  const handleInterrupt = useCallback(async () => {
    if (!activeKey) return;
    if (mode === 'live') {
      try {
        await interruptCodexRun(runs[activeKey].runId);
      } catch (e) {
        console.error('[lab] interrupt 失败', e);
        showNotice(e instanceof FriendlyError ? e.message : '中断失败，请稍后重试');
        return;
      }
    } else {
      playersRef.current.get(activeKey)?.pause();
      setReplaying(false);
    }
    updateRun(activeKey, (r) => applyInterrupt(r));
    setThreads((prev) => prev.map((t) => (t.key === activeKey ? { ...t, status: 'interrupted' } : t)));
  }, [activeKey, mode, runs, updateRun, showNotice]);

  const handleDecide = useCallback(async (approvalId: string, decision: ApprovalDecision) => {
    if (!activeKey) return;
    if (mode === 'live') {
      await decideCodexApproval(runs[activeKey].runId, approvalId, decision);
      // 终态以 approval_decided 事件回显；接口成功先本地落终态防重复点击
    }
    // live 终态以 approval_decided / run.completed 事件回显为准；本地先落决定防重复点击。
    // 草稿/写提案决定后后端推进终态 → 本地 completed；elicitation 放行后 turn 继续 → running。
    const block = runs[activeKey]?.blocks.find((b) => b.kind === 'approval' && b.approvalId === approvalId);
    const isElicitation = block?.kind === 'approval' && block.approvalKind === 'mcp_elicitation';
    const artifactId = block?.kind === 'approval' ? block.artifactId : undefined;
    const nextStatus = mode === 'live' && isElicitation ? 'running' : 'completed';
    updateRun(activeKey, (r) => ({
      ...r,
      status: nextStatus,
      blocks: r.blocks.map((b) => (b.kind === 'approval' && b.approvalId === approvalId ? { ...b, decision } : b)),
      artifacts: r.artifacts.map((a) => (a.id === artifactId || a.id === approvalId.replace(/^draft-/, '') ? { ...a, status: decision === 'decline' ? 'rejected' : 'approved' } : a)),
    }));
    setThreads((prev) => prev.map((t) => (t.key === activeKey ? { ...t, status: nextStatus } : t)));
    showNotice(mode === 'replay' ? '决定已记录（回放模式，未真实发送/上架）' : '决定已提交');
  }, [activeKey, mode, runs, updateRun, showNotice]);

  const forceReconnect = useCallback(() => {
    if (mode === 'live') {
      streamsRef.current.get(activeKey)?.forceReconnect();
      showNotice('正在断线重连，事件将按 seq 补齐');
    } else {
      // 回放模拟断线：暂停 1.5s 后 seek 补齐到断点后事件
      const player = playersRef.current.get(activeKey);
      if (!player) return;
      const pos = player.position;
      player.pause();
      showNotice('模拟断线：1.5s 后重连并按 seq 补齐');
      window.setTimeout(() => {
        player.seek(Math.min(player.total, pos + 12));
        if (!player.done) player.play();
      }, 1500);
    }
  }, [mode, activeKey, showNotice]);

  /* ----- keyboard shortcuts ----- */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === 'k') { e.preventDefault(); setPaletteOpen((v) => !v); }
      else if (mod && e.key.toLowerCase() === 'g') { e.preventDefault(); searchRef.current?.focus(); }
      else if (mod && e.key.toLowerCase() === 'b') { e.preventDefault(); setSidebarOpen((v) => !v); }
      else if (mod && e.key.toLowerCase() === 'j') { e.preventDefault(); setDrawerOpen((v) => !v); }
      else if (mod && e.key.toLowerCase() === 'n') { e.preventDefault(); if (variant === 'operator') openAskDrawer(); else newChat(); }
      else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 'm') { e.preventDefault(); setModelOpenSignal((n) => n + 1); }
      else if (e.key === 'Escape') setPaletteOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [newChat, variant, openAskDrawer]);

  /* ----- P1e 外部打开模块/会话（旧深链与模块页跳转） ----- */
  useEffect(() => {
    const onModule = (e: Event) => {
      const detail = (e as CustomEvent<string | null>).detail;
      try { sessionStorage.removeItem('cw-module'); } catch { /* 忽略 */ }
      setActiveModule(detail ?? null);
    };
    const onRun = (e: Event) => {
      const runId = (e as CustomEvent<string>).detail;
      if (!runId) return;
      if (variant === 'operator') {
        // 运营端不留整页运行控制台：runId 已由 App 暂存 sessionStorage，
        // 管理端 Lab 打开时按同一暂存消费并定位到该运行。
        openAdmin('lab');
        return;
      }
      try { sessionStorage.removeItem('cw-open-run'); } catch { /* 忽略 */ }
      setActiveModule(null);
      setThreads((prev) => (prev.some((t) => t.runId === runId)
        ? prev
        : [{ key: runId, runId, title: '任务会话', domain: null, status: 'idle', source: 'live' }, ...prev]));
      setRuns((prev) => (prev[runId] ? prev : { ...prev, [runId]: createRunState(runId, runId) }));
      setActiveKey(runId);
      attachStream(runId, runId, 0);
    };
    window.addEventListener('cw-open-module', onModule);
    window.addEventListener('cw-open-run', onRun);
    // 首帧暂存的运行深链
    try {
      const stashed = sessionStorage.getItem('cw-open-run');
      if (stashed) window.setTimeout(() => onRun(new CustomEvent('cw-open-run', { detail: stashed })), 300);
    } catch { /* 忽略 */ }
    return () => {
      window.removeEventListener('cw-open-module', onModule);
      window.removeEventListener('cw-open-run', onRun);
    };
  }, [attachStream, variant]);

  /* ----- assistant-ui runtime ----- */
  const messages = useMemo(() => toMessages(activeRun), [activeRun]);
  const runtime = useExternalStoreRuntime({
    messages: messages.map((m, i) => fromThreadMessageLike(m, m.id ?? `cw-msg-${i}`, m.status ?? { type: 'complete', reason: 'stop' })),
    isRunning,
    onNew: async (message: AppendMessage) => {
      // 输入层自有实现时 onNew 不再触发；保留兜底（附件/语音等通道）
      const text = message.content.map((c) => (c.type === 'text' ? c.text : '')).join('');
      await handleSend(text);
    },
    onCancel: async () => {
      await handleInterrupt();
    },
  });

  const elicitation = activeRun?.blocks.find((b): b is Extract<Block, { kind: 'approval' }> => b.kind === 'approval' && (b.approvalKind === 'delegate_allow' || b.approvalKind === 'mcp_elicitation'));
  const elicitationNote = elicitation
    ? `${elicitation.message ?? '允许本次委托执行'} —— 决定：${elicitation.decision ? 'accept（宿主已放行本次委托）' : '待决定'}`
    : undefined;

  const delegatePlan = activeRun?.blocks.find((b): b is Extract<Block, { kind: 'tool' }> => b.kind === 'tool' && Boolean(b.delegate))?.delegate?.plan ?? [];
  const composerPlan = delegatePlan.length ? delegatePlan : activeRun?.plan?.steps ?? [];
  const composerPlanLabel = delegatePlan.length ? '计划（执行层）' : '计划（内核）';

  const paletteActions = [
    variant === 'operator'
      ? { label: '问 Agent（侧抽屉）', hint: '⌘N', run: () => openAskDrawer() }
      : { label: '新建对话', hint: '⌘N', run: newChat },
    { label: '打开成果抽屉', hint: '⌘J', run: () => setDrawerOpen(true) },
    { label: '切换深浅主题', hint: '', run: toggleTheme },
    { label: '模型选择器', hint: 'Ctrl+Shift+M', run: () => setModelOpenSignal((n) => n + 1) },
    { label: '断线重连（seq 补齐）', hint: '', run: forceReconnect },
  ];

  return (
    <CwContext.Provider value={{ run: activeRun, onDecide: handleDecide, elicitationNote }}>
      <AssistantRuntimeProvider runtime={runtime}>
        <div className="cw-root" data-theme={theme}>
          <div className="cw-app">
            {sidebarOpen && (
              <ThreadList
                ref={searchRef}
                threads={threads}
                activeKey={activeKey}
                query={query}
                onQuery={setQuery}
                onSelect={variant === 'operator' ? () => openAdmin('lab') : selectThread}
                onNew={variant === 'operator' ? () => openAskDrawer() : newChat}
                onTogglePin={(key) => setThreads((prev) => prev.map((t) => (t.key === key ? { ...t, pinned: !t.pinned } : t)))}
                userName={userName}
                modeLabel={mode === 'live' ? 'Codex 内核 · 实时' : 'P0 回放模式（P1a 待接入）'}
                onOpenPalette={() => setPaletteOpen(true)}
                moduleGroups={modules}
                activeModule={activeModule}
                onSelectModule={setActiveModule}
              />
            )}
            <main className="cw-main">
              <header className="cw-topbar">
                <button className="cw-icon-btn" onClick={() => setSidebarOpen(!sidebarOpen)} title="侧栏（⌘B）">☰</button>
                <div className="cw-topbar-title">
                  {activeModule ? (moduleLabelOf(activeModule)?.label ?? '业务模块') : (activeThread?.title ?? 'CommercePilot')}
                  {activeThread?.domain && <span className="cw-domain-tag">{activeThread.domain}</span>}
                  <span className={`cw-mode-badge cw-${mode}`}>{mode === 'live' ? '实时' : '回放'}</span>
                </div>
                <span className="cw-spacer" />
                {variant === 'operator' ? (
                  <button className="cw-ask-btn" onClick={() => openAskDrawer()} data-testid="ask-agent" title="问 Agent（侧抽屉）">
                    ✎ 问 Agent
                  </button>
                ) : activeModule && (
                  <button className="cw-ask-btn" onClick={() => setActiveModule(null)} data-testid="ask-agent" title="打开 Agent 对话">
                    ✎ 问 Agent
                  </button>
                )}
                {headerExtra}
                <ContextRing run={activeRun} />
                <button className="cw-icon-btn" onClick={toggleTheme} title="切换主题">{theme === 'dark' ? '☀' : '☾'}</button>
                <button className="cw-icon-btn" onClick={forceReconnect} title="断线重连（seq 补齐）">⟳</button>
                <button className={`cw-icon-btn${drawerOpen ? ' cw-on' : ''}`} onClick={() => setDrawerOpen(!drawerOpen)} title="任务侧栏（⌘J）">▦</button>
              </header>
              {activeModule && renderModule ? (
                <div className="cw-module-pane" data-testid="module-pane">
                  <div className="cw-module-contextbar">
                    <span className="cw-module-context-label">
                      {moduleLabelOf(activeModule)?.group} · {moduleLabelOf(activeModule)?.label}
                    </span>
                    <span className="cw-spacer" />
                    <button className="cw-ask-btn" onClick={() => askWithContext(activeModule)} data-testid="ask-with-context">
                      ✎ 让 Agent 处理本页
                    </button>
                    <button className="cw-icon-btn" onClick={() => setActiveModule(null)} title="回到会话">✕</button>
                  </div>
                  <div className="cw-module-body">{renderModule(activeModule)}</div>
                </div>
              ) : (
              <ThreadPrimitive.Root className="cw-thread">
                <ThreadPrimitive.Viewport className="cw-viewport">
                  {messages.length === 0 && (
                    <div className="cw-empty">
                      <div className="cw-empty-title">今天想处理什么？</div>
                      <div className="cw-empty-sub">选品决策、客服草稿、热点日报——结论只来自真实证据，写动作先落草稿待你批准。</div>
                      <div className="cw-empty-chips">
                        {REPLAY_FIXTURES.map((f) => (
                          <button key={f.case} className="cw-chip" onClick={() => selectThread(f.case)}>{f.title}</button>
                        ))}
                      </div>
                    </div>
                  )}
                  <ThreadPrimitive.Messages components={threadComponents} />
                  <RunExtras />
                  <HeartbeatStatus run={activeRun} connState={connState} />
                </ThreadPrimitive.Viewport>
                <div className="cw-composer-wrap">
                  <PlanPanel steps={composerPlan} label={composerPlanLabel} />
                  <SteerQueue
                    queue={queues[activeKey] ?? []}
                    onSendNow={(id) => void sendNow(activeKey, id)}
                    onEdit={(id, text) => setQueues((prev) => ({ ...prev, [activeKey]: (prev[activeKey] ?? []).map((x) => (x.id === id ? { ...x, text } : x)) }))}
                    onCancel={(id) => setQueues((prev) => ({ ...prev, [activeKey]: (prev[activeKey] ?? []).filter((x) => x.id !== id) }))}
                  />
                  {slashMenu !== null && (
                    <div className="cw-slash-menu" data-testid="slash-menu">
                      {['/new 新建对话', '/model 模型选择', '/drawer 成果抽屉', '/replay 重播回放', '/theme 切换主题'].map((c) => (
                        <button key={c} className="cw-slash-item" onClick={() => handleSlash(c.split(' ')[0])}>{c}</button>
                      ))}
                    </div>
                  )}
                  {triggerMenu && (
                    <div className="cw-slash-menu" data-testid="trigger-menu">
                      {(triggerMenu === '$'
                        ? ['$选品分析', '$利润测算', '$客服草稿', '$热点简报', '$经营复盘']
                        : ['@选品', '@客服', '@热点', '@上架', '@复盘']
                      ).map((c) => (
                        <button
                          key={c}
                          className="cw-slash-item"
                          onClick={() => {
                            setComposerText((t) => t.replace(/[$@][^\s]*$/, `${c} `));
                            setTriggerMenu(null);
                            composerRef.current?.focus();
                          }}
                        >{c}</button>
                      ))}
                    </div>
                  )}
                  {/* Composer 输入层自有实现（视觉/交互与 Codex 胶囊一致）：运行中发送须进 steer 队列，
                      assistant-ui 外部存储在 running 时会拦截 onNew，故输入层不走 ComposerPrimitive.Send。 */}
                  <div className="cw-composer">
                    <textarea
                      ref={composerRef}
                      className="cw-composer-input"
                      placeholder="给 CommercePilot 发消息…（/ 命令 · $ 技能 · @ 提及）"
                      rows={2}
                      value={composerText}
                      onChange={(e) => {
                        const v = e.target.value;
                        setComposerText(v);
                        setSlashMenu(v.startsWith('/') ? v : null);
                        const m = v.match(/(^|\s)([$@])[^\s]*$/);
                        setTriggerMenu(m ? (m[2] as '$' | '@') : null);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                          e.preventDefault();
                          const text = composerText;
                          setComposerText('');
                          setSlashMenu(null);
                          void handleSend(text);
                        }
                      }}
                    />
                    <div className="cw-composer-bar">
                      <button className="cw-icon-btn" title="附件（待接入）" onClick={() => showNotice('附件功能待接入，先用文字描述需求')}>＋</button>
                      <label className={`cw-approval-mode${approvalMode === 'off' ? ' cw-off' : ''}`} data-testid="approval-mode">
                        审批
                        <select
                          value={approvalMode}
                          onChange={(e) => void changeApprovalMode(e.target.value as ApprovalMode)}
                          aria-label="审批模式"
                        >
                          <option value="per_item">逐项审批</option>
                          <option value="session">本会话免审批</option>
                          <option value="off">完全免审批</option>
                        </select>
                      </label>
                      <span className="cw-spacer" />
                      <ModelSelector value={model} onChange={setModel} openSignal={modelOpenSignal} />
                      {isRunning && (
                        <button className="cw-send-btn cw-stop" onClick={() => void handleInterrupt()} title="中断（interrupt）" data-testid="interrupt-btn">■</button>
                      )}
                      <button
                        className="cw-send-btn"
                        title={isRunning ? '加入 steer 队列' : '发送'}
                        onClick={() => {
                          const text = composerText;
                          setComposerText('');
                          setSlashMenu(null);
                          void handleSend(text);
                        }}
                      >↑</button>
                    </div>
                  </div>
                  <div className="cw-composer-hint">
                    Enter 发送 · Shift+Enter 换行 · 运行中发送进入 steer 队列 · ⌘K 命令面板
                    {mode === 'replay' && <> · 回放数据为 P0 真跑录制{replaying ? '（播放中）' : ''}</>}
                  </div>
                </div>
              </ThreadPrimitive.Root>
              )}
            </main>
            <ArtifactDrawer run={activeRun} open={drawerOpen} onClose={() => setDrawerOpen(false)} />
          </div>
          {notice && <div className="cw-toast" role="status">{notice}</div>}
          {variant === 'operator' && (
            <AskAgentDrawer
              open={askOpen}
              onOpenChange={setAskOpen}
              contextLabel={activeModule ? (moduleLabelOf(activeModule) ? `${moduleLabelOf(activeModule)!.group} · ${moduleLabelOf(activeModule)!.label}` : null) : '工作台首页'}
              prefill={askPrefill}
              onGoApprovals={() => { setAskOpen(false); setActiveModule('agent-approvals'); }}
            />
          )}
          {paletteOpen && (
            <div className="cw-palette-backdrop" onClick={() => setPaletteOpen(false)}>
              <div className="cw-palette" onClick={(e) => e.stopPropagation()} data-testid="palette">
                <div className="cw-palette-t">命令面板</div>
                {paletteActions.map((a) => (
                  <button key={a.label} className="cw-palette-item" onClick={() => { a.run(); setPaletteOpen(false); }}>
                    <span>{a.label}</span>
                    {a.hint && <kbd>{a.hint}</kbd>}
                  </button>
                ))}
                <div className="cw-palette-keys">
                  快捷键：⌘K 面板 · ⌘G 搜索 · ⌘B 侧栏 · ⌘J 抽屉 · ⌘N 新建 · Ctrl+Shift+M 模型 · 审批卡 Enter 批准 / Esc 拒绝
                </div>
              </div>
            </div>
          )}
        </div>
      </AssistantRuntimeProvider>
    </CwContext.Provider>
  );
}
