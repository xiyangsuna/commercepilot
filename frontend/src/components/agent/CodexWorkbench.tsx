// Agent 工作台（去拥挤改造）：默认两栏——统一边栏（线程筛选 + 业务数据分组）+ 对话流；
// 成果/证据/授权默认收起为右侧抽屉，待批与成果同时以对话内卡片呈现，可手动展开并记忆状态。
// 状态真源：运行快照 + 单运行 SSE 事件流（seq 保序、event_id 去重、断线重连补发）。
// 线程接口未就绪时回退到既有运行列表的真实数据并明示，不造假数据。
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BarChart3, Bot, Coins, FileOutput, FileText, Flame, Headphones, Loader2, PanelLeft, PanelRight, Pause, Play, RefreshCw,
  ShieldAlert, ShoppingBag, Square, X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/utils';
import {
  api, confirmPlan, createAgentTask, friendlyError, getRun, getTaskDetail,
  healthInfo, isVersionConflict, listArtifacts, listEvidence, listRuns,
  newIdempotencyKey, sendCommand, sendTaskMessage,
} from '../../api';
import { RUN_CONNECTION_TEXT, useLiveEvent, useRunSubscription } from '../../live';
import {
  executorInfoOf, normalizeSourceHealth,
  type AgentPlan, type AgentTaskDetail, type RunCommand,
} from '../../types';
import ActionApprovalCard from './ActionApprovalCard';
import ArtifactFileCard from './ArtifactFileCard';
import AssistantChat, { type CapabilityChip } from './AssistantChat';
import ApprovalsQueue from '../ApprovalsQueue';
import type { ComposerOptions } from './Composer';
import EvidencePanel from './EvidencePanel';
import GrantsPanel from './GrantsPanel';
import MemoryPanel from './MemoryPanel';
import ThreadSidebar, { type SidebarNavGroup, type ThreadFilter } from './ThreadSidebar';
import { initialRunState, runReducer, type AssumedNotice } from './runReducer';
import { useNow } from './useNow';
import { FourStatusBadges, domainLabel, executionModeLabel } from './statusMeta';
import { streamModeLabel } from '../streamMode';
import {
  createThread, getThread, isThreadApiUnavailable, listThreads, postTurn, steerRun,
  type AgentThread, type ThreadTurn,
} from '../../api';
import { toast } from '../shared';
import {
  HANDOFF_PRESETS, THREAD_ID_STORAGE_KEY, WORKBENCH_FILTER_DOMAIN_STORAGE_KEY,
  WORKBENCH_FILTER_STORAGE_KEY, runMatchesDomain,
} from '../agentHandoff';

function stashThread(threadId: string) {
  try {
    if (threadId) sessionStorage.setItem(THREAD_ID_STORAGE_KEY, threadId);
    else sessionStorage.removeItem(THREAD_ID_STORAGE_KEY);
  } catch { /* 存储不可用时仅靠 hash */ }
}

const TERMINAL = ['completed', 'failed', 'cancelled'];
const EMPTY_THREADS: AgentThread[] = [];
const BUDGET_PRESETS: Record<string, { max_steps: number; max_credits: number; max_wall_seconds: number }> = {
  light: { max_steps: 8, max_credits: 1, max_wall_seconds: 180 },
  standard: { max_steps: 12, max_credits: 3, max_wall_seconds: 300 },
  deep: { max_steps: 24, max_credits: 8, max_wall_seconds: 900 },
};
/** 五大闭环能力卡：指令与产物口径复用 agentHandoff 模板库（HANDOFF_PRESETS），不在此另造文案。 */
interface CapabilityDef {
  key: string;
  title: string;
  description: string;
  domain: string;
  icon: typeof ShoppingBag;
}

const CAPABILITY_DEFS: CapabilityDef[] = [
  { key: 'selection', title: '选品决策', description: '用真实价格与成本证据判断入场机会', domain: 'selection', icon: ShoppingBag },
  { key: 'listing', title: '上架物料', description: '生成标题、卖点与详情草稿，批准后才上架', domain: 'listing', icon: FileText },
  { key: 'support', title: '客服处理', description: '按紧急程度梳理工单并生成回复草稿', domain: 'support', icon: Headphones },
  { key: 'hotspots', title: '热点日报', description: '汇总热点并筛出与品类相关的机会', domain: 'market', icon: Flame },
  { key: 'review', title: '经营复盘', description: '指出异常与机会，给出下周动作清单', domain: 'review', icon: BarChart3 },
];

interface CapabilityCard extends CapabilityDef {
  instruction: string;
  artifacts: string[];
}

const CAPABILITIES: CapabilityCard[] = CAPABILITY_DEFS.flatMap((def) => {
  const preset = HANDOFF_PRESETS[def.key]?.[0];
  return preset ? [{ ...def, instruction: preset.instruction, artifacts: preset.artifacts }] : [];
});

const CAPABILITY_CHIPS: CapabilityChip[] = CAPABILITIES.map((c) => ({ key: c.key, label: c.title, instruction: c.instruction }));

const RESULTS_OPEN_STORAGE_KEY = 'cp:workbench-results-open';

function storedResultsOpen(): boolean {
  try { return localStorage.getItem(RESULTS_OPEN_STORAGE_KEY) === '1'; } catch { return false; }
}

const RUNNING_STATUSES = ['running', 'planning', 'queued'];
const APPROVAL_STATUSES = ['waiting_approval', 'waiting_input', 'paused', 'pausing'];
const DONE_STATUSES = ['completed', 'failed', 'cancelled', 'interrupted'];

/**
 * 深链筛选落地（与 App 定版重定向同契约）：hash ?filter= 为真源，
 * sessionStorage stash 兜底（App stashFilterFromHash 写入）。
 * 融合线筛选词：waiting→待批准、delivered→已完成、running→运行中、all→全部。
 */
function readStashedFilter(): { filter: ThreadFilter; domain: string } | null {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const qIndex = raw.indexOf('?');
  const params = new URLSearchParams(qIndex >= 0 ? raw.slice(qIndex + 1) : '');
  let f = params.get('filter') ?? '';
  let domain = params.get('domain') ?? '';
  if (!f) {
    try {
      f = sessionStorage.getItem(WORKBENCH_FILTER_STORAGE_KEY) ?? '';
      if (!domain) domain = sessionStorage.getItem(WORKBENCH_FILTER_DOMAIN_STORAGE_KEY) ?? '';
    } catch { /* 存储不可用时仅靠 hash */ }
  }
  if (!f) return null;
  const map: Record<string, ThreadFilter> = {
    all: 'all', running: 'running', waiting: 'approval', approval: 'approval',
    delivered: 'done', done: 'done', completed: 'done',
  };
  return { filter: map[f] ?? 'all', domain };
}

function actionAllowed(allowed: string[], keys: string[], fallback: boolean): boolean {
  if (!allowed.length) return fallback;
  return keys.some((k) => allowed.includes(k));
}

export default function CodexWorkbench({
  initialRunId, initialThreadId, onOpenRun, onNewTask, onOpenAdmin, userLabel, refreshKey,
  initialFilter, filterNonce, initialDomainFilter, businessNavGroups, activeRoute, onNavigateRoute,
}: {
  initialRunId?: string;
  initialThreadId?: string;
  onOpenRun: (runId: string) => void;
  onNewTask?: () => void;
  onOpenAdmin?: () => void;
  userLabel?: string;
  refreshKey?: number;
  /** 深链预置筛选：#agent-results→done、#agent-approvals→approval。 */
  initialFilter?: ThreadFilter;
  /** 导航重复点击时重应用 initialFilter 的计数器。 */
  filterNonce?: number;
  /** #agent-approvals?domain=xxx 的域过滤（与历史待批准队列同口径）。 */
  initialDomainFilter?: string;
  businessNavGroups?: SidebarNavGroup[];
  activeRoute?: string;
  onNavigateRoute?: (key: string) => void;
}) {
  // 批 6：线程列表拉取改 react-query（见下方 threadsQuery；状态由 query 派生）。
  const [activeThreadId, setActiveThreadId] = useState('');
  const [activeRunId, setActiveRunId] = useState(initialRunId ?? '');
  const [turns, setTurns] = useState<ThreadTurn[]>([]);
  const [task, setTask] = useState<AgentTaskDetail | null>(null);
  const [state, dispatch] = useReducer(runReducer, initialRunState);
  const [runLoading, setRunLoading] = useState(false);
  const [runError, setRunError] = useState('');
  const [sending, setSending] = useState(false);
  const [busyCommand, setBusyCommand] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [planConflict, setPlanConflict] = useState('');
  const [stopConfirmOpen, setStopConfirmOpen] = useState(false);
  const [mobileThreadsOpen, setMobileThreadsOpen] = useState(false);
  const [legacyApprovalsOpen, setLegacyApprovalsOpen] = useState(false);
  const [threadFilter, setThreadFilter] = useState<ThreadFilter>(() => initialFilter ?? readStashedFilter()?.filter ?? 'all');
  const [domainFilter, setDomainFilter] = useState(() => initialDomainFilter ?? readStashedFilter()?.domain ?? '');
  const [rightTab, setRightTab] = useState<'results' | 'evidence' | 'grants' | 'memory'>('results');
  // 成果抽屉默认收起（默认视图只有边栏+对话两栏）；手动展开状态记忆在 localStorage。
  const [resultsOpen, setResultsOpenState] = useState<boolean>(storedResultsOpen);
  const setResultsOpen = useCallback((open: boolean) => {
    setResultsOpenState(open);
    try { localStorage.setItem(RESULTS_OPEN_STORAGE_KEY, open ? '1' : '0'); } catch { /* 存储不可用时仅会话内生效 */ }
  }, []);
  const [highlightEvidence, setHighlightEvidence] = useState('');
  const [grantsKey, setGrantsKey] = useState(0);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [composerOptions, setComposerOptions] = useState<ComposerOptions>({ domain: 'general', budgetKey: 'standard', modelPreference: 'auto' });
  const [draftArtifacts, setDraftArtifacts] = useState<string[]>(['anomaly_report', 'disposition_plan']);
  const [draftDays, setDraftDays] = useState('7');
  const [noSend, setNoSend] = useState(true);
  const [noPurchase, setNoPurchase] = useState(true);
  const [noListing, setNoListing] = useState(true);
  const [sourceNote, setSourceNote] = useState('');
  const evidenceOffsetRef = useRef(0);
  const snapshotSeqRef = useRef(0);
  const initialHandledRef = useRef('');
  // 证据拉取防抖（S7）：evidence.added 高频到达时 300ms trailing 合并为一次批拉。
  const evidenceTimerRef = useRef<number | null>(null);
  // 事件批量派发：client rAF 合并后在本层微任务收拢为一次 dispatch（帧内一次渲染）。
  const eventQueueRef = useRef<import('../../types').RunEvent[]>([]);
  const eventFlushScheduledRef = useRef(false);
  // 静默对账（断点加固）：快照加载时刻与上次对账时刻，>20s 无事件自动拉快照校准。
  const snapshotLoadedAtRef = useRef(0);
  const lastReconcileAtRef = useRef(0);

  // 批 6：线程列表改 useQuery（key 带 refreshKey，外部刷新信号变化即重拉）。
  // 原 fallback 语义整体进 queryFn：线程接口未就绪时回退运行列表真实数据并明示 derived，
  // 回退再失败/其他失败走友好错误且列表清空（派生层按 error 清空，与原 setThreads([]) 一致）。
  const queryClient = useQueryClient();
  const threadsQuery = useQuery({
    queryKey: ['agent', 'threads', refreshKey],
    queryFn: async (): Promise<{ items: AgentThread[]; derived: boolean }> => {
      try {
        const items = await listThreads({ limit: 100 });
        return { items, derived: false };
      } catch (err) {
        if (!isThreadApiUnavailable(err)) throw err;
        const runs = await listRuns({ limit: 100 });
        return {
          derived: true,
          items: runs.items.map((r) => ({
            threadId: r.task_id || r.run_id,
            title: r.goal,
            status: r.run_status,
            activeRunId: r.run_id,
            runIds: [r.run_id],
            domain: r.domain ?? '',
            turnCount: 1,
            createdAt: r.created_at,
            updatedAt: r.updated_at ?? r.created_at,
            derivedFromRun: true,
          })),
        };
      }
    },
  });
  const threads: AgentThread[] = threadsQuery.error ? EMPTY_THREADS : (threadsQuery.data?.items ?? EMPTY_THREADS);
  const derivedNote = threadsQuery.error ? false : (threadsQuery.data?.derived ?? false);
  const threadsLoading = threadsQuery.isPending;
  const threadsError = threadsQuery.error ? friendlyError(threadsQuery.error, '任务列表加载失败') : '';

  const loadThreads = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ['agent', 'threads'] });
  }, [queryClient]);

  useLiveEvent('agent.progress', () => { void loadThreads(); });
  useLiveEvent('tasks.changed', () => { void loadThreads(); });

  const snapshot = state.snapshot;
  const runStatus = snapshot?.run_status ?? 'queued';
  const active = Boolean(activeRunId) && !TERMINAL.includes(runStatus);
  const taskId = snapshot?.task_id || task?.task_id || '';
  const executor = executorInfoOf(healthInfo);
  const modelLabel = executor?.model ?? (healthInfo?.engine_mode === 'llm-assisted' ? 'LLM 规划' : healthInfo ? '规则执行' : '模型未知');
  const waitingCount = threads.filter((t) => t.status === 'waiting_input' || t.status === 'waiting_approval').length;

  // 深链/导航重应用筛选（#agent-results、#agent-approvals 与边栏待我处理同入口）。
  useEffect(() => {
    if (initialFilter) setThreadFilter(initialFilter);
    if (initialDomainFilter !== undefined) setDomainFilter(initialDomainFilter);
    // filterNonce 变化即重应用（重复点击导航时 initialFilter 可能不变）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialFilter, initialDomainFilter, filterNonce]);

  // hash ?filter= 变化（旧页重定向、待我处理页「去工作台处理」等）时跟随应用筛选。
  useEffect(() => {
    const onHash = () => {
      const stashed = readStashedFilter();
      if (!stashed) return;
      setThreadFilter(stashed.filter);
      setDomainFilter(stashed.domain);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const filterCounts = useMemo(() => ({
    all: threads.length,
    running: threads.filter((t) => RUNNING_STATUSES.includes(t.status)).length,
    approval: threads.filter((t) => APPROVAL_STATUSES.includes(t.status)).length,
    done: threads.filter((t) => DONE_STATUSES.includes(t.status)).length,
  }), [threads]);

  const visibleThreads = useMemo(() => {
    let items = threads;
    if (threadFilter === 'running') items = items.filter((t) => RUNNING_STATUSES.includes(t.status));
    else if (threadFilter === 'approval') items = items.filter((t) => APPROVAL_STATUSES.includes(t.status));
    else if (threadFilter === 'done') items = items.filter((t) => DONE_STATUSES.includes(t.status));
    if (domainFilter) items = items.filter((t) => runMatchesDomain(t.domain, domainFilter));
    return items;
  }, [threads, threadFilter, domainFilter]);


  // 批 6：数据源状态改 useQuery；文案口径（已连接计数/失败友好提示）经 effect 同步进 sourceNote。
  const sourcesQuery = useQuery({ queryKey: ['agent', 'sources'], queryFn: () => api.sources() });
  useEffect(() => {
    if (!sourcesQuery.data) return;
    const r = sourcesQuery.data;
    const connected = r.items.filter((i) => normalizeSourceHealth(i) === 'connected').length;
    setSourceNote(`数据源 ${connected}/${r.items.length} 已连接${connected < r.items.length ? '；未连接的来源会在任务中明确标为缺失条件，不会用模拟数据补齐' : ''}`);
  }, [sourcesQuery.data]);
  useEffect(() => {
    if (sourcesQuery.error) setSourceNote('数据源状态暂时不可用，任务执行时会按真实可用性标注缺失条件');
  }, [sourcesQuery.error]);

  const loadSnapshot = useCallback(async (runId: string) => {
    const snap = await getRun(runId);
    snapshotSeqRef.current = snap.last_event_seq;
    snapshotLoadedAtRef.current = Date.now();
    dispatch({ type: 'snapshot', snapshot: snap });
    return snap;
  }, []);

  const loadEvidence = useCallback(async (runId: string, reset = false) => {
    setEvidenceLoading(true);
    try {
      const offset = reset ? 0 : evidenceOffsetRef.current;
      const result = await listEvidence(runId, { limit: 50, offset });
      evidenceOffsetRef.current = offset + result.items.length;
      dispatch({ type: 'evidence', items: result.items, total: result.total });
    } catch {
      // 证据加载失败不阻塞对话流。
    } finally {
      setEvidenceLoading(false);
    }
  }, []);

  /** evidence.added 触发的拉取走 300ms trailing 防抖：突发证据只批拉一次。 */
  const scheduleEvidenceLoad = useCallback((runId: string) => {
    if (evidenceTimerRef.current) window.clearTimeout(evidenceTimerRef.current);
    evidenceTimerRef.current = window.setTimeout(() => {
      evidenceTimerRef.current = null;
      void loadEvidence(runId, true);
    }, 300);
  }, [loadEvidence]);

  useEffect(() => () => {
    if (evidenceTimerRef.current) window.clearTimeout(evidenceTimerRef.current);
  }, []);

  const loadArtifacts = useCallback(async (runId: string) => {
    try {
      const result = await listArtifacts(runId);
      dispatch({ type: 'artifacts', items: result.items });
    } catch {
      // 保留快照中的产物摘要。
    }
  }, []);

  const openRun = useCallback(async (runId: string, threadIdHint = '') => {
    if (!runId) return;
    setActiveRunId(runId);
    dispatch({ type: 'reset' });
    evidenceOffsetRef.current = 0;
    snapshotSeqRef.current = 0;
    snapshotLoadedAtRef.current = 0;
    lastReconcileAtRef.current = 0;
    eventQueueRef.current = [];
    if (evidenceTimerRef.current) { window.clearTimeout(evidenceTimerRef.current); evidenceTimerRef.current = null; }
    setRunLoading(true);
    setRunError('');
    setPlanConflict('');
    try {
      const snap = await loadSnapshot(runId);
      const tid = threadIdHint || snap.task_id;
      if (tid) setActiveThreadId(tid);
      if (snap.task_id) getTaskDetail(snap.task_id).then(setTask).catch(() => setTask(null));
      void loadEvidence(runId, true);
      void loadArtifacts(runId);
    } catch (err) {
      setRunError(friendlyError(err, '运行详情加载失败'));
    } finally {
      setRunLoading(false);
    }
  }, [loadSnapshot, loadEvidence, loadArtifacts]);

  const selectThread = useCallback(async (thread: AgentThread) => {
    setMobileThreadsOpen(false);
    setActiveThreadId(thread.threadId);
    stashThread(thread.threadId);
    setTurns([]);
    let runId = thread.activeRunId;
    if (!thread.derivedFromRun) {
      try {
        const detail = await getThread(thread.threadId);
        setTurns(detail.turns);
        const lastRun = [...detail.turns].reverse().find((t) => t.runId)?.runId;
        runId = detail.thread.activeRunId || lastRun || runId;
      } catch (err) {
        console.warn('[workbench] thread detail failed:', err);
      }
    }
    if (runId) {
      onOpenRun(runId);
      await openRun(runId, thread.threadId);
      // 成果中心职责 = 已完成筛选 + 成果抽屉：已完成筛选下点选任务自动展开抽屉。
      if (threadFilter === 'done') {
        setRightTab('results');
        setResultsOpen(true);
      }
    }
  }, [openRun, onOpenRun, threadFilter, setResultsOpen]);

  // 初始深链：run 优先，其次 thread。
  useEffect(() => {
    const key = `${initialRunId ?? ''}|${initialThreadId ?? ''}`;
    if (initialHandledRef.current === key) return;
    initialHandledRef.current = key;
    if (initialRunId) {
      void openRun(initialRunId);
    } else if (initialThreadId) {
      setActiveThreadId(initialThreadId);
      void getThread(initialThreadId)
        .then((detail) => {
          setTurns(detail.turns);
          const runId = detail.thread.activeRunId || [...detail.turns].reverse().find((t) => t.runId)?.runId || '';
          if (runId) void openRun(runId, initialThreadId);
        })
        .catch(() => undefined);
    }
  }, [initialRunId, initialThreadId, openRun]);

  // 外部 goRun（业务页/AgentEntry）切换运行：initialRunId 变化时跟随。
  useEffect(() => {
    if (initialRunId && initialRunId !== activeRunId) void openRun(initialRunId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialRunId]);

  const runTerminal = snapshot ? TERMINAL.includes(snapshot.run_status) : false;
  // 全程可见：从 seq 0 订阅回放完整链路（计划/工具/反思/Critic/结论/路线切换），
  // 已结束运行回放追平快照游标后自动退订，避免无谓重连。
  // 注意：state.lastSeq 会被快照游标直接抬到 last_event_seq，不能用它判回放完成
  // （否则首个事件到达即误判追平并退订，历史事件只剩前几条）；改用实际收到的
  // 最大事件 seq（seq<=0 的本地合成事件不计入，取全量 max）。
  const replayedSeq = state.events.reduce((m, e) => Math.max(m, e.seq), 0);
  // 终态必达：终态快照到达后给事件尾 3s 宽限补放，宽限后即退订收尾，
  // 避免终态事件在断连期丢失时订阅悬空、界面不收尾。
  const terminalSinceRef = useRef<number | null>(null);
  const graceNow = useNow(runTerminal);
  useEffect(() => {
    if (runTerminal && terminalSinceRef.current == null) terminalSinceRef.current = Date.now();
    if (!runTerminal) terminalSinceRef.current = null;
  }, [runTerminal, activeRunId]);
  const replayGraceDone = runTerminal && terminalSinceRef.current != null
    && graceNow - terminalSinceRef.current >= 3000;
  const replayCaughtUp = runTerminal && snapshot != null
    && (replayedSeq >= snapshot.last_event_seq || replayGraceDone);
  // 快照先行游标：本地事件已追平快照游标时才以 snapshotSeq 为重连补放起点，
  // 保证刷新/重连完整重建（含工具卡与结论节），不因快照游标跳过未回放历史。
  const snapshotSeq = snapshot && replayedSeq >= snapshot.last_event_seq ? snapshot.last_event_seq : 0;

  const flushEventQueue = useCallback(() => {
    eventFlushScheduledRef.current = false;
    const batch = eventQueueRef.current;
    if (!batch.length) return;
    eventQueueRef.current = [];
    dispatch({ type: 'events', events: batch });
    for (const event of batch) {
      if (event.type === 'evidence.added' && activeRunId) scheduleEvidenceLoad(activeRunId);
      if ((event.type === 'artifact.created' || event.type === 'artifact.revised' || event.type === 'action.receipt') && activeRunId) void loadArtifacts(activeRunId);
      if (event.type.startsWith('session_grant.')) setGrantsKey((k) => k + 1);
      if ((event.type === 'approval.required' || event.type === 'plan.revised' || event.type === 'run.completed' || event.type === 'run.failed' || event.type === 'run.cancelled' || event.type === 'input.required' || event.type === 'input.received') && activeRunId) {
        void loadSnapshot(activeRunId).catch(() => undefined);
        void loadThreads();
      }
    }
  }, [activeRunId, loadArtifacts, loadSnapshot, loadThreads, scheduleEvidenceLoad]);

  const connectionState = useRunSubscription(activeRunId && !replayCaughtUp ? activeRunId : null, {
    afterSeq: 0,
    snapshotSeq,
    onEvent: (event) => {
      // 微任务收拢：client 已按帧批量派发，此处再收拢为一次 dispatch。
      eventQueueRef.current.push(event);
      if (!eventFlushScheduledRef.current) {
        eventFlushScheduledRef.current = true;
        queueMicrotask(flushEventQueue);
      }
    },
    onSnapshotNeeded: () => {
      if (!activeRunId) return;
      void loadSnapshot(activeRunId).then(() => { void loadEvidence(activeRunId, true); void loadArtifacts(activeRunId); }).catch(() => undefined);
    },
  });

  // 静默对账（断点加固）：距上一事件 >20s 且 run 非终态时主动拉快照校准；
  // 对账后若 run 已终态，快照终态直接驱动收尾呈现。20s 内不重复对账。
  useEffect(() => {
    if (!activeRunId || runTerminal) return undefined;
    const timer = window.setInterval(() => {
      const now = Date.now();
      const lastActivity = state.lastEventAtMs ?? snapshotLoadedAtRef.current;
      if (!lastActivity) return;
      if (now - lastActivity > 20000 && now - lastReconcileAtRef.current > 20000) {
        lastReconcileAtRef.current = now;
        void loadSnapshot(activeRunId)
          .then(() => { void loadEvidence(activeRunId, true); void loadArtifacts(activeRunId); })
          .catch(() => undefined);
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [activeRunId, runTerminal, state.lastEventAtMs, loadSnapshot, loadEvidence, loadArtifacts]);

  const startNew = useCallback(() => {
    stashThread('');
    setThreadFilter('all');
    setDomainFilter('');
    setActiveThreadId('');
    setActiveRunId('');
    setTurns([]);
    setTask(null);
    dispatch({ type: 'reset' });
    setRunError('');
    setMobileThreadsOpen(false);
    onNewTask?.();
    window.setTimeout(() => document.getElementById('agent-composer-input')?.focus(), 60);
  }, [onNewTask]);

  // Cmd/Ctrl+K：新建任务并聚焦输入框。
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        startNew();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [startNew]);

  const pendingApprovals = state.approvals.filter((a) => a.status === 'pending');
  const evidenceById = useMemo(() => new Map(state.evidence.map((e) => [e.evidence_id, e])), [state.evidence]);
  const goal = task?.goal || snapshot?.goal || snapshot?.plan?.goal || threads.find((t) => t.threadId === activeThreadId)?.title || '经营任务';
  const allowed = snapshot?.allowed_actions ?? [];
  const canPause = actionAllowed(allowed, ['pause'], runStatus === 'running' || runStatus === 'planning');
  const canResume = actionAllowed(allowed, ['resume'], runStatus === 'paused');
  const canRetry = actionAllowed(allowed, ['retry'], ['failed', 'interrupted', 'cancelled'].includes(runStatus));
  const planEditable = actionAllowed(allowed, ['confirm_plan', 'plan.confirm', 'plan_confirm'], runStatus === 'planning' || runStatus === 'waiting_input') && !state.planConfirmed;

  const commitInFlight = useMemo(() => {
    const planSteps = new Map((snapshot?.plan?.steps ?? []).map((s) => [s.step_id, s]));
    return Object.values(state.toolCalls).some((c) => c.status === 'running' && (c.sideEffect === 'commit' || (c.stepId ? planSteps.get(c.stepId)?.side_effect === 'commit' : false)));
  }, [state.toolCalls, snapshot?.plan]);

  const runCommand = async (command: RunCommand) => {
    if (!activeRunId) return;
    setBusyCommand(command);
    // 乐观反馈：点击中断即置 cancelling（状态行「正在停止…」+ 按钮「中断中…」），
    // 300ms 内可见；后端快照/事件到达后对齐，失败时拉快照恢复真实状态。
    if (command === 'cancel') dispatch({ type: 'localCancel' });
    try {
      const snap = await sendCommand(activeRunId, command, { expected_version: snapshot?.version });
      dispatch({ type: 'snapshot', snapshot: snap });
      toast.success(command === 'pause' ? '已请求暂停，将在安全边界停下' : command === 'resume' ? '已继续执行' : command === 'cancel' ? '已请求停止，后续动作不会再执行' : '已请求重新执行');
      void loadThreads();
    } catch (err) {
      if (isVersionConflict(err)) {
        toast.error('状态已变化，已刷新到最新状态，请重新确认操作');
        void loadSnapshot(activeRunId).catch(() => undefined);
      } else {
        toast.error(friendlyError(err, '操作失败，请稍后重试'));
        if (command === 'cancel') void loadSnapshot(activeRunId).catch(() => undefined);
      }
    } finally {
      setBusyCommand('');
    }
  };

  const requestStop = useCallback(() => {
    if (!activeRunId || !active) return;
    if (commitInFlight) setStopConfirmOpen(true);
    else void runCommand('cancel');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRunId, active, commitInFlight, snapshot?.version]);

  // 全局 Esc 中断（焦点不在编辑控件时；输入框内 Esc 由 Composer 处理）。
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !active) return;
      const el = document.activeElement as HTMLElement | null;
      const tag = el?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el?.isContentEditable) return;
      if (stopConfirmOpen) { setStopConfirmOpen(false); return; }
      requestStop();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [active, requestStop, stopConfirmOpen]);

  const handleConfirmPlan = async (plan: AgentPlan) => {
    if (!snapshot || !activeRunId) return;
    setConfirming(true);
    setPlanConflict('');
    try {
      const snap = await confirmPlan(activeRunId, { expected_version: snapshot.version, plan });
      dispatch({ type: 'snapshot', snapshot: snap });
      toast.success('计划已确认，开始执行');
    } catch (err) {
      if (isVersionConflict(err)) {
        setPlanConflict('计划或运行状态已被更新（版本冲突），你的修改没有生效。请刷新查看最新计划后重新确认。');
        void loadSnapshot(activeRunId).catch(() => undefined);
      } else {
        toast.error(friendlyError(err, '计划确认失败，请稍后重试'));
      }
    } finally {
      setConfirming(false);
    }
  };

  const refreshAll = useCallback(() => {
    if (!activeRunId) { void loadThreads(); return; }
    void loadSnapshot(activeRunId).then(() => { void loadEvidence(activeRunId, true); void loadArtifacts(activeRunId); }).catch((err) => {
      toast.error(friendlyError(err, '刷新失败'));
    });
    void loadThreads();
  }, [activeRunId, loadSnapshot, loadEvidence, loadArtifacts, loadThreads]);

  const createFromDraft = async (text: string) => {
    const preset = BUDGET_PRESETS[composerOptions.budgetKey] ?? BUDGET_PRESETS.standard;
    const daysNum = Number(draftDays);
    const context = {
      domain: composerOptions.domain,
      resource_ids: [] as string[],
      time_range: Number.isFinite(daysNum) && daysNum > 0 ? { kind: 'last_days', days: daysNum } : null,
    };
    const constraints = {
      allow_external_send: !noSend,
      allow_purchase: !noPurchase,
      allow_listing: !noListing,
      forbidden_actions: [...(noSend ? ['external_send'] : []), ...(noPurchase ? ['purchase'] : []), ...(noListing ? ['listing_publish'] : [])],
    };
    const budget = { ...preset, max_tool_calls: 40 };
    const idempotencyKey = newIdempotencyKey();
    try {
      const created = await createThread({
        instruction: text,
        context,
        constraints,
        budget,
        expected_artifacts: draftArtifacts,
        idempotency_key: idempotencyKey,
      });
      let runId = created.runId;
      if (!runId && created.thread.threadId) {
        const turn = await postTurn(created.thread.threadId, { message: text, idempotency_key: newIdempotencyKey(), model_preference: composerOptions.modelPreference });
        runId = turn.runId;
      }
      if (!runId) throw new Error('任务受理回执缺少运行编号');
      toast.success('任务已受理，正在进入运行现场');
      setActiveThreadId(created.thread.threadId);
      onOpenRun(runId);
      await openRun(runId, created.thread.threadId);
      void loadThreads();
    } catch (err) {
      if (!isThreadApiUnavailable(err)) throw err;
      const created = await createAgentTask({
        instruction: text,
        context,
        constraints,
        budget,
        expected_artifacts: draftArtifacts,
      });
      if (!created.run_id) throw new Error('任务受理回执缺少运行编号');
      toast.success('任务已受理，正在进入运行现场');
      onOpenRun(created.run_id);
      await openRun(created.run_id, created.task_id);
      void loadThreads();
    }
  };

  const sendSteer = async (text: string) => {
    const clientKey = newIdempotencyKey();
    dispatch({ type: 'localSteer', text, clientKey });
    try {
      await steerRun(activeRunId, { message: text, idempotency_key: clientKey });
      dispatch({
        type: 'event',
        event: {
          schema_version: 1, event_id: `local-steer-${clientKey}`, seq: 0,
          task_id: taskId, run_id: activeRunId, attempt_id: '', step_id: null, agent_role: null,
          type: 'steer.received', occurred_at: new Date().toISOString(), item_id: null,
          payload: { message: text, idempotency_key: clientKey },
        },
      });
    } catch (err) {
      if (isThreadApiUnavailable(err) && taskId) {
        await sendTaskMessage(taskId, { text });
        dispatch({
          type: 'event',
          event: {
            schema_version: 1, event_id: `local-steer-${clientKey}`, seq: 0,
            task_id: taskId, run_id: activeRunId, attempt_id: '', step_id: null, agent_role: null,
            type: 'steer.received', occurred_at: new Date().toISOString(), item_id: null,
            payload: { message: text, idempotency_key: clientKey },
          },
        });
        toast.success('插话接口尚未就绪，已按补充消息发送，只影响后续步骤');
        void loadSnapshot(activeRunId).catch(() => undefined);
        return;
      }
      throw err;
    }
  };

  const sendFollowup = async (text: string) => {
    const isRealThread = Boolean(activeThreadId) && !derivedNote;
    if (isRealThread) {
      try {
        const turn = await postTurn(activeThreadId, { message: text, idempotency_key: newIdempotencyKey(), model_preference: composerOptions.modelPreference });
        if (turn.runId) {
          toast.success('已开启新一轮执行');
          onOpenRun(turn.runId);
          await openRun(turn.runId, activeThreadId);
          void loadThreads();
          return;
        }
      } catch (err) {
        if (!isThreadApiUnavailable(err)) throw err;
      }
    }
    const created = await createAgentTask({
      instruction: `基于上一轮任务「${goal}」继续：${text}`,
      context: { domain: composerOptions.domain, resource_ids: [], time_range: { kind: 'last_days', days: 7 } },
      constraints: { allow_external_send: false, allow_purchase: false, allow_listing: false, forbidden_actions: ['external_send', 'purchase', 'listing_publish'] },
      budget: { ...BUDGET_PRESETS.standard, max_tool_calls: 40 },
      expected_artifacts: [],
    });
    if (!created.run_id) throw new Error('任务受理回执缺少运行编号');
    toast.success('已基于上一轮上下文开启新一轮任务');
    onOpenRun(created.run_id);
    await openRun(created.run_id, created.task_id);
    void loadThreads();
  };

  const handleSend = async (text: string) => {
    setSending(true);
    try {
      if (!activeRunId) {
        await createFromDraft(text);
      } else if (runStatus === 'waiting_input') {
        if (!taskId) throw new Error('任务编号尚未就绪，请刷新后重试');
        // 乐观固化问题卡为已回答条目；input.received 到达后由 reducer 确认。
        dispatch({ type: 'localAnswer', text });
        const result = await sendTaskMessage(taskId, { text });
        toast.success(result.message_version ? `已发送补充（消息版本 v${result.message_version}）` : '已发送补充，只影响后续步骤');
        void loadSnapshot(activeRunId).catch(() => undefined);
      } else if (active) {
        // 自动填充卡改选：乐观固化为已回答（改选），steer 影响后续步骤。
        if (state.pendingQuestion) dispatch({ type: 'localAnswer', text });
        await sendSteer(text);
      } else {
        await sendFollowup(text);
      }
    } catch (err) {
      toast.error(friendlyError(err, '发送失败，请稍后重试'));
      if (activeRunId) void loadSnapshot(activeRunId).catch(() => undefined);
    } finally {
      setSending(false);
    }
  };

  const composerMode: 'new' | 'steer' | 'followup' | 'answer' = !activeRunId
    ? 'new'
    : runStatus === 'waiting_input' && state.pendingQuestion && !state.pendingQuestion.autoFilled
      ? 'answer'
      : active ? 'steer' : 'followup';

  // 自动填充卡到 deadline 收起：固化为已按推荐值继续（明示条保留可改）。
  useEffect(() => {
    const q = state.pendingQuestion;
    if (!q?.autoFilled || !q.deadlineAt) return undefined;
    const remainMs = new Date(q.deadlineAt).getTime() - Date.now();
    if (remainMs <= 0) {
      dispatch({ type: 'expireQuestion' });
      return undefined;
    }
    const t = window.setTimeout(() => dispatch({ type: 'expireQuestion' }), remainMs + 500);
    return () => window.clearTimeout(t);
  }, [state.pendingQuestion]);

  /** 工具失败步级恢复：运行中走 steer 插话，已结束走新一轮追问（均引用失败步上下文）。 */
  const handleRetryStep = useCallback((call: { tool: string; summary: string; stepId: string | null }) => {
    const stepTitle = snapshot?.plan?.steps.find((s) => s.step_id === call.stepId)?.title ?? '';
    const reason = (call.summary || '').split('\n')[0].slice(0, 120);
    const text = `请重试刚才失败的步骤${stepTitle ? `「${stepTitle}」` : ''}（工具 ${call.tool}${reason ? `，失败原因：${reason}` : ''}），先说明失败原因再重试，不要重复已成功的部分。`;
    void handleSend(text);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [snapshot?.plan, activeRunId, runStatus, active, taskId]);

  /** 自动填充「改一下」：以 steer（运行中）/追问（已结束）形式修改默认假设，影响后续步骤。 */
  const [modifyingAssumptionId, setModifyingAssumptionId] = useState<string | null>(null);
  const handleModifyAssumption = useCallback((notice: AssumedNotice, value: string) => {
    setModifyingAssumptionId(notice.id);
    const text = `修改默认假设「${notice.label}」：改为 ${value}，后续步骤按新值执行，已完成步骤不重跑；如果新值影响已完成结论，请在收尾时明示。`;
    void handleSend(text).finally(() => setModifyingAssumptionId(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRunId, runStatus, active, taskId]);

  const onEvidenceClick = (evidenceId: string) => {
    setRightTab('evidence');
    setResultsOpen(true);
    if (evidenceId) {
      setHighlightEvidence(evidenceId);
      window.setTimeout(() => document.getElementById(`evidence-${evidenceId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
    }
  };

  const priorUserTurns = useMemo(() => {
    const fromTurns = turns.filter((t) => t.role === 'user' && t.text && t.runId !== activeRunId).map((t) => ({ text: t.text, at: t.createdAt }));
    if (fromTurns.length) return fromTurns;
    return (task?.messages ?? []).filter((m) => m.role === 'user').slice(0, -1).map((m) => ({ text: m.text, at: m.created_at }));
  }, [turns, task, activeRunId]);

  const sidebar = (
    <ThreadSidebar
      threads={visibleThreads}
      activeThreadId={activeThreadId}
      loading={threadsLoading}
      error={threadsError}
      derivedNote={derivedNote}
      filter={threadFilter}
      filterCounts={filterCounts}
      onFilterChange={(f) => { setThreadFilter(f); if (f !== 'approval') setDomainFilter(''); }}
      domainFilterLabel={domainFilter ? domainLabel(domainFilter) : undefined}
      onClearDomainFilter={() => setDomainFilter('')}
      businessNavGroups={businessNavGroups}
      activeRoute={activeRoute}
      onNavigateRoute={onNavigateRoute}
      onOpenLegacyApprovals={() => setLegacyApprovalsOpen(true)}
      userLabel={userLabel ?? ''}
      modelLabel={modelLabel}
      connectionLabel={activeRunId ? (runTerminal ? '本轮已结束' : RUN_CONNECTION_TEXT[connectionState].split('（')[0]) : '实时数据'}
      onSelect={(t) => void selectThread(t)}
      onNew={startNew}
      onRetry={() => void loadThreads()}
      onOpenAdmin={onOpenAdmin}
    />
  );

  const resultsBadgeCount = state.artifacts.length + pendingApprovals.length;

  const rightRail = (
    <Tabs value={rightTab} onValueChange={(v) => setRightTab(v as typeof rightTab)} className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 px-3 pt-3">
        <p className="flex items-center gap-1.5 text-sm font-semibold"><FileOutput className="h-4 w-4" /> 成果与证据</p>
        <Button variant="ghost" size="icon" className="ml-auto h-8 w-8" onClick={() => setResultsOpen(false)} aria-label="收起成果抽屉">
          <X className="h-4 w-4" />
        </Button>
      </div>
      <TabsList className="mx-3 mt-2 w-auto" aria-label="成果与证据分区">
        <TabsTrigger value="results" className="flex-1">成果{pendingApprovals.length ? ` · 待批 ${pendingApprovals.length}` : ''}</TabsTrigger>
        <TabsTrigger value="evidence" className="flex-1">证据{state.evidenceTotal ? ` ${state.evidenceTotal}` : ''}</TabsTrigger>
        <TabsTrigger value="grants" className="flex-1">授权</TabsTrigger>
        <TabsTrigger value="memory" className="flex-1">记忆</TabsTrigger>
      </TabsList>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
        <TabsContent value="results" className="mt-0 space-y-3">
          {pendingApprovals.length > 0 && (
            <div className="space-y-3">
              <p className="flex items-center gap-2 text-sm font-medium"><ShieldAlert className="h-4 w-4 text-amber-600" />待批准动作 {pendingApprovals.length}</p>
              {pendingApprovals.map((approval) => (
                <ActionApprovalCard key={approval.approval_id} approval={approval} threadId={activeThreadId || undefined} onDecided={() => refreshAll()} onRefresh={refreshAll} />
              ))}
            </div>
          )}
          {state.artifacts.length ? (
            state.artifacts.map((artifact) => (
              <ArtifactFileCard
                key={`${artifact.artifact_id}@${artifact.version}`}
                artifact={artifact}
                versions={state.artifacts.filter((a) => a.artifact_id === artifact.artifact_id)}
                evidenceById={evidenceById}
                onOpenRun={onOpenRun}
              />
            ))
          ) : (
            <EmptyState title="暂无成果" description="成果生成后以文件卡出现在这里，可预览、对比版本并下载；未批准的草稿不会对外执行。" compact />
          )}
          {state.criticNotes.length > 0 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-sm">
              <p className="flex items-center gap-1.5 font-medium text-amber-800"><ShieldAlert className="h-4 w-4" />审查质疑</p>
              <ul className="mt-1 list-disc space-y-1 pl-5 text-amber-900/80">
                {state.criticNotes.map((n, i) => <li key={i}>{n}</li>)}
              </ul>
            </div>
          )}
        </TabsContent>
        <TabsContent value="evidence" className="mt-0">
          <EvidencePanel
            evidence={state.evidence}
            total={state.evidenceTotal}
            loading={evidenceLoading}
            highlightId={highlightEvidence}
            onLoadMore={() => activeRunId && void loadEvidence(activeRunId, false)}
            onRefresh={() => activeRunId && void loadEvidence(activeRunId, true)}
          />
        </TabsContent>
        <TabsContent value="grants" className="mt-0">
          <GrantsPanel threadId={activeThreadId || snapshot?.task_id || ""} refreshKey={grantsKey} />
        </TabsContent>
        <TabsContent value="memory" className="mt-0">
          <MemoryPanel runId={activeRunId || undefined} />
        </TabsContent>
      </div>
    </Tabs>
  );

  const welcome = (
    <div className="mx-auto flex w-full max-w-[820px] flex-col items-center gap-5 px-1 py-8 text-center">
      <span className="grid h-12 w-12 place-items-center rounded-2xl bg-primary/10 text-primary" aria-hidden><Bot className="h-6 w-6" /></span>
      <div>
        <p className="text-xl font-semibold">把事情交给 Agent</p>
        <p className="mx-auto mt-1.5 max-w-xl text-sm leading-6 text-muted-foreground">
          用一句话交代经营目标，Agent 会先理解与规划，再取证执行；批准前不会对外发送、采购或上架。
          执行模式：{executionModeLabel(healthInfo ? healthInfo.engine_mode : null)}{executor?.model ? ` · 模型 ${executor.model}` : ''}{executor?.streamMode ? ` · ${streamModeLabel(executor.streamMode)}` : ''}。模型可在管理端「模型选择」切换（保存后新任务生效）。
        </p>
        {sourceNote && <p className="mt-1 text-xs text-muted-foreground">{sourceNote}</p>}
      </div>
      <div className="grid w-full gap-2.5 text-left sm:grid-cols-2 lg:grid-cols-3" aria-label="五大闭环能力建议">
        {CAPABILITIES.map((cap) => {
          const Icon = cap.icon;
          return (
            <button
              key={cap.key}
              type="button"
              disabled={sending}
              onClick={() => {
                setComposerOptions({ ...composerOptions, domain: cap.domain });
                setDraftArtifacts(cap.artifacts);
                void handleSend(cap.instruction);
              }}
              className="rounded-xl border bg-card p-4 shadow-xs transition-colors hover:bg-muted/50 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
            >
              <span className="flex items-center gap-1.5 text-sm font-semibold"><Icon className="h-4 w-4 text-primary" />{cap.title}</span>
              <span className="mt-1 block text-xs leading-5 text-muted-foreground">{cap.description}</span>
              <span className="mt-2 line-clamp-2 block rounded-md bg-muted/60 px-2 py-1.5 text-xs leading-5 text-muted-foreground">{cap.instruction}</span>
            </button>
          );
        })}
      </div>
      <div className="flex flex-wrap items-center justify-center gap-2 text-xs text-muted-foreground">
        <label className="flex items-center gap-1.5">
          时间窗
          <Input type="number" min={1} max={365} value={draftDays} onChange={(e) => setDraftDays(e.target.value)} className="h-7 w-20 text-xs" aria-label="时间窗天数" />
          天
        </label>
        {([
          ['不发消息', noSend, setNoSend],
          ['不采购', noPurchase, setNoPurchase],
          ['不上架', noListing, setNoListing],
        ] as const).map(([label, value, setter]) => (
          <button
            key={label}
            type="button"
            aria-pressed={value}
            onClick={() => setter(!value)}
            className={cn('rounded-full border px-2.5 py-1 transition-colors', value ? 'border-primary/40 bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted')}
          >
            {label}
          </button>
        ))}
        <span className="flex items-center gap-1"><Coins className="h-3.5 w-3.5" /> 超出预算会停在已完成部分并说明</span>
      </div>
      {waitingCount > 0 && (
        <p className="text-sm text-muted-foreground">
          有 {waitingCount} 项等待你处理，
          <Button variant="link" size="sm" className="px-0" onClick={() => setThreadFilter('approval')}>在左侧「待批准」中集中处理</Button>
        </p>
      )}
    </div>
  );

  const chatArea = (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-wrap items-center gap-2 border-b px-4 py-2.5">
        <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setMobileThreadsOpen(true)} aria-label="打开任务列表">
          <PanelLeft />
        </Button>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[15px] font-semibold">{activeRunId ? goal : '新建任务'}</p>
          {activeRunId && (
            <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              {snapshot?.domain && <span>{domainLabel(snapshot.domain)}</span>}
              {healthInfo?.engine_mode === 'rules' && (
                <span className="rounded-full border border-sky-200 bg-sky-50 px-1.5 py-0.5 text-[11px] font-medium text-sky-800" title="当前为规则引擎执行，步骤与证据均来自真实事件">规则执行</span>
              )}
              <span>运行状态见下方状态行</span>
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {snapshot && activeRunId && (
            <FourStatusBadges runStatus={snapshot.run_status} resultQuality={snapshot.result_quality} approvalStatus={snapshot.approval_status} executionStatus={snapshot.execution_status} />
          )}
          {canPause && <Button size="sm" variant="outline" disabled={busyCommand === 'pause'} onClick={() => void runCommand('pause')}><Pause /> 暂停</Button>}
          {canResume && <Button size="sm" disabled={busyCommand === 'resume'} onClick={() => void runCommand('resume')}><Play /> 继续</Button>}
          {canRetry && <Button size="sm" disabled={busyCommand === 'retry'} onClick={() => void runCommand('retry')}><RefreshCw /> 重新执行</Button>}
          {activeRunId && <Button size="sm" variant="ghost" onClick={refreshAll} aria-label="刷新运行状态"><RefreshCw /> 刷新</Button>}
          <Button
            size="sm"
            variant={resultsOpen ? 'secondary' : 'ghost'}
            onClick={() => setResultsOpen(!resultsOpen)}
            aria-pressed={resultsOpen}
            aria-label={resultsOpen ? '收起成果抽屉' : '展开成果抽屉'}
          >
            <PanelRight /> 成果
            {resultsBadgeCount > 0 && (
              <span className={cn('rounded-full px-1.5 py-0.5 text-[11px] font-semibold leading-none', pendingApprovals.length ? 'bg-amber-500 text-white' : 'bg-primary text-primary-foreground')}>
                {resultsBadgeCount}
              </span>
            )}
          </Button>
        </div>
      </header>
      <div className="min-h-0 flex-1">
        <AssistantChat
          ctxValue={{
            state,
            active,
            planEditable,
            confirming,
            planConflict,
            onConfirmPlan: (plan) => void handleConfirmPlan(plan),
            onRefresh: refreshAll,
            threadId: activeThreadId || snapshot?.task_id || undefined,
            onApprovalDecided: () => { refreshAll(); setGrantsKey((k) => k + 1); },
            onEvidenceClick,
            evidenceById,
            ruleEngine: healthInfo?.engine_mode === 'rules',
            onAnswerQuestion: (text) => void handleSend(text),
            answering: sending,
            onFollowup: (text) => void handleSend(text),
            onRetryRun: canRetry ? () => void runCommand('retry') : undefined,
            onRetryStep: handleRetryStep,
            onOpenResults: () => { setRightTab('results'); setResultsOpen(true); },
            onModifyAssumption: handleModifyAssumption,
            modifyingAssumptionId,
            onDismissAssumption: (id) => dispatch({ type: 'dismissAssumed', id }),
          }}
          goal={goal}
          priorUserTurns={priorUserTurns}
          runId={activeRunId}
          loading={runLoading}
          loadError={runError}
          onRetryLoad={() => activeRunId && void openRun(activeRunId, activeThreadId)}
          composerMode={composerMode}
          sending={sending}
          modelLabel={modelLabel}
          modelStreamMode={state.streamMode || executor?.streamMode || ''}
          composerOptions={composerOptions}
          onComposerOptionsChange={setComposerOptions}
          onSend={(text) => void handleSend(text)}
          onStop={active ? requestStop : undefined}
          stopping={busyCommand === 'cancel'}
          connectionState={runTerminal ? 'connected' : connectionState}
          composerPlaceholder={state.pendingQuestion && !state.pendingQuestion.autoFilled ? '回复上面的问题，或直接点选项作答…' : undefined}
          welcome={welcome}
          capabilities={CAPABILITY_CHIPS}
          onCapabilityPick={(chip) => {
            const cap = CAPABILITIES.find((c) => c.key === chip.key);
            if (!cap) return;
            setComposerOptions({ ...composerOptions, domain: cap.domain });
            setDraftArtifacts(cap.artifacts);
          }}
        />
      </div>
    </div>
  );

  return (
    <div className="flex h-full min-h-0 overflow-hidden bg-card">
      {/* 桌面统一边栏：线程筛选 + 业务数据分组 + 用户区（默认两栏之一） */}
      <aside className="hidden w-[288px] shrink-0 border-r lg:block" aria-label="任务线程与业务导航">
        {sidebar}
      </aside>

      {/* 对话区（默认两栏之二；成果/证据走右侧抽屉，不占常驻栏位） */}
      <section className="flex min-w-0 flex-1 flex-col" aria-label="对话">
        {chatArea}
      </section>

      <Sheet open={mobileThreadsOpen} onOpenChange={setMobileThreadsOpen}>
        <SheetContent side="left" className="w-[300px] p-0">
          <SheetHeader className="sr-only"><SheetTitle>任务线程与业务导航</SheetTitle></SheetHeader>
          {sidebar}
        </SheetContent>
      </Sheet>
      {/* 成果抽屉：桌面与移动端统一，默认收起，展开状态记忆 */}
      <Sheet open={resultsOpen} onOpenChange={setResultsOpen}>
        <SheetContent side="right" className="flex w-full flex-col p-0 sm:max-w-[420px]">
          <SheetHeader className="sr-only"><SheetTitle>成果与证据</SheetTitle></SheetHeader>
          {rightRail}
        </SheetContent>
      </Sheet>
      {/* 历史待批准队列：旧队列保留在抽屉中，不再单独一级页 */}
      <Sheet open={legacyApprovalsOpen} onOpenChange={setLegacyApprovalsOpen}>
        <SheetContent side="right" className="w-full overflow-y-auto p-4 sm:max-w-xl">
          <SheetHeader className="mb-3">
            <SheetTitle>历史待批准队列</SheetTitle>
          </SheetHeader>
          <ApprovalsQueue onOpenRun={(runId) => { setLegacyApprovalsOpen(false); onOpenRun(runId); void openRun(runId); }} />
        </SheetContent>
      </Sheet>

      {stopConfirmOpen && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4" role="presentation" onClick={() => setStopConfirmOpen(false)}>
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="stop-confirm-title"
            aria-describedby="stop-confirm-desc"
            className="w-full max-w-md rounded-xl border bg-card p-5 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <p id="stop-confirm-title" className="flex items-center gap-2 font-semibold"><Square className="h-4 w-4 text-destructive" />有写入动作正在执行，确认停止？</p>
            <p id="stop-confirm-desc" className="mt-2 text-sm leading-6 text-muted-foreground">
              当前有写入类工具在途。停止会在安全边界取消后续动作；已提交的写入可能已经完成，系统会按回执核对结果，不会重复执行。停止后可查看回执再决定下一步。
            </p>
            <div className="mt-4 flex flex-wrap justify-end gap-2">
              <Button variant="outline" onClick={() => setStopConfirmOpen(false)}>继续运行</Button>
              <Button
                variant="destructive"
                disabled={busyCommand === 'cancel'}
                onClick={() => { setStopConfirmOpen(false); void runCommand('cancel'); }}
              >
                {busyCommand === 'cancel' ? <Loader2 className="animate-spin" /> : <Square />} 确认停止
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
