// deep2-dynamic（R 线）：单例 SSE 客户端。
// - 指数退避重连（1s→2s→4s…上限 15s），状态经订阅广播，文案中文友好。
// - 事件合并节流：100ms 窗口内同类型事件只派发最新一条，渲染合并。
// - 不触碰 api.ts 的 GET 缓存逻辑；本层只新增订阅接口。
import { API_BASE, getApiBase } from '../api';
import { normalizeRunEvent, type RunEvent } from '../types';
import type { LiveEvent, LiveEventType, LiveSnapshot, LiveStatus } from './types';

type Listener = (event: LiveEvent) => void;
type StatusListener = (status: LiveStatus) => void;

const EVENT_TYPES: LiveEventType[] = [
  'snapshot', 'approvals.count_changed', 'tasks.changed',
  'agent.progress', 'loop.round', 'alerts.changed', 'hotspots.changed',
];

class LiveClient {
  private source: EventSource | null = null;
  private listeners = new Map<LiveEventType | '*', Set<Listener>>();
  private statusListeners = new Set<StatusListener>();
  private status: LiveStatus = 'closed';
  private retry = 0;
  private retryTimer: number | null = null;
  private pending = new Map<LiveEventType, LiveEvent>();
  private flushTimer: number | null = null;
  private started = false;
  snapshot: LiveSnapshot | null = null;

  start() {
    if (this.started) return;
    this.started = true;
    // 首屏护栏：延迟 800ms 再建 SSE 连接，不与首屏数据请求抢带宽/连接。
    window.setTimeout(() => { if (this.started) this.connect(); }, 800);
  }

  stop() {
    this.started = false;
    if (this.retryTimer) window.clearTimeout(this.retryTimer);
    this.source?.close();
    this.source = null;
    this.setStatus('closed');
  }

  private setStatus(status: LiveStatus) {
    this.status = status;
    for (const fn of this.statusListeners) fn(status);
  }

  getStatus(): LiveStatus { return this.status; }

  onStatus(fn: StatusListener): () => void {
    this.statusListeners.add(fn);
    fn(this.status);
    return () => { this.statusListeners.delete(fn); };
  }

  subscribe(type: LiveEventType | '*', fn: Listener): () => void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(fn);
    this.start();
    return () => { this.listeners.get(type)?.delete(fn); };
  }

  private hasSession(): boolean {
    try { return Boolean(localStorage.getItem('cp_session')); } catch { return false; }
  }

  private connect() {
    // 未登录不建 SSE 连接，避免登录页 401 重连风暴；登录后自动恢复。
    if (!this.hasSession()) {
      this.setStatus('closed');
      this.retryTimer = window.setTimeout(() => { if (this.started) this.connect(); }, 3000);
      return;
    }
    this.setStatus(this.retry === 0 ? 'connecting' : 'reconnecting');
    try {
      this.source = new EventSource(`${API_BASE}/api/live/events`, { withCredentials: true });
    } catch {
      this.scheduleRetry();
      return;
    }
    this.source.addEventListener('open', () => {
      this.retry = 0;
      this.setStatus('open');
    });
    for (const type of EVENT_TYPES) {
      this.source.addEventListener(type, (message) => {
        try {
          const data = JSON.parse((message as MessageEvent).data as string) as LiveEvent;
          if (data.type === 'snapshot' && data.snapshot) this.snapshot = data.snapshot;
          this.enqueue(data);
        } catch {
          // 单条坏事件忽略，不中断流。
        }
      });
    }
    this.source.addEventListener('error', () => {
      this.source?.close();
      this.source = null;
      if (!this.hasSession()) { this.setStatus('closed'); this.retryTimer = window.setTimeout(() => { if (this.started) this.connect(); }, 3000); return; }
      if (this.started) this.scheduleRetry();
    });
  }

  private scheduleRetry() {
    this.retry += 1;
    this.setStatus('reconnecting');
    const delay = Math.min(15000, 1000 * 2 ** Math.min(this.retry - 1, 4));
    this.retryTimer = window.setTimeout(() => { if (this.started) this.connect(); }, delay);
  }

  private enqueue(event: LiveEvent) {
    // 合并节流：同类型只保留最新，100ms 窗口统一派发，避免渲染风暴。
    this.pending.set(event.type, event);
    if (this.flushTimer) return;
    this.flushTimer = window.setTimeout(() => {
      this.flushTimer = null;
      const batch = [...this.pending.values()];
      this.pending.clear();
      for (const ev of batch) {
        for (const fn of this.listeners.get(ev.type) ?? []) fn(ev);
        for (const fn of this.listeners.get('*') ?? []) fn(ev);
      }
    }, 100);
  }
}

export const liveClient = new LiveClient();

// ============================================================
// 单运行事件订阅（方案 §9.4）：与全局通知通道分离。
// - 同 run 多组件订阅复用一条 EventSource（引用计数）。
// - event_id 去重、按 seq 保序派发（乱序缓冲，缺口超时触发快照补齐）。
// - 断线指数退避重连，携带 after_seq 游标（服务端同时支持 Last-Event-ID）。
// - 服务端重置事件（stream.reset / snapshot.required）或 seq 回退
//   视为游标过期，触发 onSnapshotNeeded 由调用方重拉快照。
// - 连接状态显式暴露：connected / reconnecting / disconnected。
//   断线不代表任务停止，UI 必须明示。
// ============================================================

export type RunConnectionState = 'connected' | 'reconnecting' | 'disconnected';

export const RUN_CONNECTION_TEXT: Record<RunConnectionState, string> = {
  connected: '实时事件已连接',
  reconnecting: '事件连接已断开，正在重连（任务仍在后台执行）',
  disconnected: '事件连接已断开（任务状态以刷新快照为准）',
};

export interface RunSubscriptionHandlers {
  afterSeq?: number;
  onEvent: (event: RunEvent) => void;
  onSnapshotNeeded: (reason: 'cursor_expired' | 'gap' | 'reset') => void;
  onConnectionState?: (state: RunConnectionState) => void;
}

interface RunChannel {
  runId: string;
  source: EventSource | null;
  subscribers: Set<RunSubscriptionHandlers>;
  seenEventIds: Set<string>;
  seenOrder: string[];
  /** 下一个期望派发的 seq；0 表示尚未建立基线（等首个事件定基线）。 */
  expectedSeq: number;
  lastDeliveredSeq: number;
  buffer: Map<number, RunEvent>;
  gapTimer: number | null;
  retry: number;
  retryTimer: number | null;
  state: RunConnectionState;
  closed: boolean;
  snapshotSignaledForSeq: number;
}

const RUN_EVENT_TYPES = [
  'run.queued', 'run.started', 'run.completed', 'run.failed',
  'run.paused', 'run.cancelled', 'run.interrupted', 'run.degraded',
  'input.required', 'input.received', 'input.auto_filled', 'clarification.timeout', 'step.blocked', 'step.skipped',
  'plan.created', 'plan.confirmed', 'plan.revised',
  'agent.delegated', 'agent.started', 'agent.completed', 'agent.handoff',
  'tool.started', 'tool.progress', 'tool.completed', 'tool.failed', 'tool.outcome_unknown', 'tool.cancelled',
  'evidence.added', 'evidence.gap_diagnosed', 'evidence.repair_attempted', 'evidence.repaired', 'evidence.action_required', 'critic.completed',
  // 真实链路事件（后端线补齐中）：反思轮次 / 补查 / Critic 质疑与修正 / 结论。
  'reflection.round', 'reflection.completed',
  'requery', 'requery.requested', 'requery.completed', 'requery.failed',
  'critic.challenge', 'critic.revision', 'critic.revised',
  'conclusion.created', 'conclusion.ready', 'run.conclusion',
  'approval.required', 'approval.decided', 'approval.expired',
  'artifact.created', 'artifact.revised', 'action.receipt',
  'budget.updated',
  // Codex 式工作台新增事件（后端线契约）：流式文本 / steer / 会话授权。
  'message.delta', 'message.completed', 'message.final',
  'steer.received', 'steer.applied', 'steer.rejected',
  'session_grant.created', 'session_grant.revoked', 'session_grant.used',
  // 执行韧性路线引擎事件（v22）：SSE 命名事件必须在此登记才会被接收。
  'route.planned', 'route.switched', 'route.attempted', 'route.exhausted',
];

const runChannels = new Map<string, RunChannel>();
const GAP_TIMEOUT_MS = 3000;
const MAX_SEEN_IDS = 2000;

function setChannelState(channel: RunChannel, state: RunConnectionState) {
  if (channel.state === state) return;
  channel.state = state;
  for (const sub of channel.subscribers) {
    try { sub.onConnectionState?.(state); } catch { /* 订阅方异常不中断通道 */ }
  }
}

function signalSnapshotNeeded(channel: RunChannel, reason: 'cursor_expired' | 'gap' | 'reset') {
  // 同一基线只信号一次，避免快照风暴；基线推进后可再次信号。
  if (channel.snapshotSignaledForSeq === channel.expectedSeq && reason === 'gap') return;
  channel.snapshotSignaledForSeq = channel.expectedSeq;
  for (const sub of channel.subscribers) {
    try { sub.onSnapshotNeeded(reason); } catch { /* 忽略订阅方异常 */ }
  }
}

function rememberEventId(channel: RunChannel, eventId: string) {
  if (!eventId) return;
  channel.seenEventIds.add(eventId);
  channel.seenOrder.push(eventId);
  if (channel.seenOrder.length > MAX_SEEN_IDS) {
    const drop = channel.seenOrder.splice(0, channel.seenOrder.length - MAX_SEEN_IDS);
    for (const id of drop) channel.seenEventIds.delete(id);
  }
}

function deliver(channel: RunChannel, event: RunEvent) {
  channel.lastDeliveredSeq = Math.max(channel.lastDeliveredSeq, event.seq);
  for (const sub of channel.subscribers) {
    if (event.seq > 0 && event.seq <= (sub.afterSeq ?? 0)) continue;
    try { sub.onEvent(event); } catch { /* 订阅方异常不中断通道 */ }
  }
}

function flushBuffer(channel: RunChannel) {
  // 按 seq 连续派发；缺口保留缓冲并启动缺口计时。
  for (;;) {
    const next = channel.buffer.get(channel.expectedSeq);
    if (!next) break;
    channel.buffer.delete(channel.expectedSeq);
    channel.expectedSeq += 1;
    deliver(channel, next);
  }
  if (channel.buffer.size > 0) {
    if (!channel.gapTimer) {
      channel.gapTimer = window.setTimeout(() => {
        channel.gapTimer = null;
        if (channel.closed || channel.buffer.size === 0) return;
        // 缺口超时：请调用方拉快照补齐，随后跳过缺口继续派发已缓冲事件
        // （reducer 按 seq 单调应用，快照会覆盖缺口区间的状态）。
        signalSnapshotNeeded(channel, 'gap');
        const smallest = Math.min(...channel.buffer.keys());
        if (smallest > channel.expectedSeq) channel.expectedSeq = smallest;
        flushBuffer(channel);
      }, GAP_TIMEOUT_MS);
    }
  } else if (channel.gapTimer) {
    window.clearTimeout(channel.gapTimer);
    channel.gapTimer = null;
  }
}

function ingest(channel: RunChannel, event: RunEvent) {
  if (event.event_id && channel.seenEventIds.has(event.event_id)) return;
  rememberEventId(channel, event.event_id);
  // 无 seq 的高频增量（如 message.delta 未分配序号时）直接派发，
  // 不进保序缓冲，避免被 seq 基线逻辑误吞；去重仍由 event_id 保证。
  if (event.seq <= 0) {
    deliver(channel, event);
    return;
  }
  if (channel.expectedSeq === 0) {
    // 首个事件定基线：游标之后的第一条即期望 seq。
    channel.expectedSeq = event.seq;
  }
  if (event.seq < channel.expectedSeq) {
    // seq 回退且非重复事件：服务端游标已重置，快照补齐后以新基线继续。
    if (event.seq <= channel.lastDeliveredSeq && channel.lastDeliveredSeq > 0) {
      signalSnapshotNeeded(channel, 'cursor_expired');
      channel.expectedSeq = event.seq;
      channel.buffer.clear();
    } else {
      return;
    }
  }
  if (channel.buffer.has(event.seq)) return;
  channel.buffer.set(event.seq, event);
  flushBuffer(channel);
}

function parseRunMessage(channel: RunChannel, message: MessageEvent) {
  try {
    const data = JSON.parse(String(message.data)) as Record<string, unknown>;
    const type = typeof data.type === 'string' ? data.type : '';
    if (type === 'stream.reset' || type === 'snapshot.required' || data.reset === true) {
      signalSnapshotNeeded(channel, 'reset');
      channel.expectedSeq = 0;
      channel.buffer.clear();
      return;
    }
    const event = normalizeRunEvent(data);
    if (event) ingest(channel, event);
  } catch {
    // 单条坏事件忽略，不中断流。
  }
}

function connectRunChannel(channel: RunChannel) {
  if (channel.closed) return;
  const afterSeq = Math.max(channel.lastDeliveredSeq, ...[...channel.subscribers].map((s) => s.afterSeq ?? 0), 0);
  const url = `${getApiBase()}/api/agent/runs/${encodeURIComponent(channel.runId)}/events?after_seq=${afterSeq}`;
  let source: EventSource;
  try {
    source = new EventSource(url, { withCredentials: true });
  } catch {
    scheduleRunRetry(channel);
    return;
  }
  channel.source = source;
  source.addEventListener('open', () => {
    channel.retry = 0;
    setChannelState(channel, 'connected');
  });
  source.addEventListener('message', (message) => parseRunMessage(channel, message as MessageEvent));
  for (const type of RUN_EVENT_TYPES) {
    source.addEventListener(type, (message) => parseRunMessage(channel, message as MessageEvent));
  }
  source.addEventListener('stream.reset', () => {
    signalSnapshotNeeded(channel, 'reset');
    channel.expectedSeq = 0;
    channel.buffer.clear();
  });
  source.addEventListener('snapshot.required', () => {
    signalSnapshotNeeded(channel, 'cursor_expired');
  });
  source.addEventListener('error', () => {
    source.close();
    if (channel.source === source) channel.source = null;
    if (!channel.closed) scheduleRunRetry(channel);
  });
}

function scheduleRunRetry(channel: RunChannel) {
  channel.retry += 1;
  setChannelState(channel, channel.retry > 6 ? 'disconnected' : 'reconnecting');
  const delay = Math.min(15000, 1000 * 2 ** Math.min(channel.retry - 1, 4));
  channel.retryTimer = window.setTimeout(() => { if (!channel.closed) connectRunChannel(channel); }, delay);
}

export function subscribeRun(runId: string, handlers: RunSubscriptionHandlers): () => void {
  let channel = runChannels.get(runId);
  if (!channel) {
    channel = {
      runId,
      source: null,
      subscribers: new Set(),
      seenEventIds: new Set(),
      seenOrder: [],
      expectedSeq: 0,
      lastDeliveredSeq: 0,
      buffer: new Map(),
      gapTimer: null,
      retry: 0,
      retryTimer: null,
      state: 'disconnected',
      closed: false,
      snapshotSignaledForSeq: -1,
    };
    runChannels.set(runId, channel);
    channel.subscribers.add(handlers);
    handlers.onConnectionState?.(channel.state);
    connectRunChannel(channel);
  } else {
    channel.subscribers.add(handlers);
    handlers.onConnectionState?.(channel.state);
  }
  const ch = channel;
  return () => {
    ch.subscribers.delete(handlers);
    if (ch.subscribers.size > 0) return;
    ch.closed = true;
    if (ch.retryTimer) window.clearTimeout(ch.retryTimer);
    if (ch.gapTimer) window.clearTimeout(ch.gapTimer);
    ch.source?.close();
    ch.source = null;
    runChannels.delete(runId);
  };
}

export function getRunConnectionState(runId: string): RunConnectionState {
  return runChannels.get(runId)?.state ?? 'disconnected';
}
