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
  /**
   * 快照先行游标：调用方已有快照时传其 last_event_seq。
   * connect 时 afterSeq = max(snapshotSeq, lastDelivered, afterSeq)，
   * 重连/重订阅只补放快照 seq 之后的事件；快照状态由调用方先行渲染。
   */
  snapshotSeq?: number;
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
  /** rAF 帧合并队列：ingest 定序后累积，下一动画帧批量按序派发（一帧一次渲染）。 */
  pendingDeliver: RunEvent[];
  frameHandle: number | null;
  frameIsRaf: boolean;
}

// 丝滑度契约（S1 根治）：SSE 改无名帧（只有 id+data，type 在 JSON 内），
// 前端单 'message' 监听全量接收——逐类型注册表漏登记从结构上消失。
// 未知 type 仍 ingest 推进 seq 基线（reducer 忽略内容但 seq 必须推进），
// 不再有事件被 EventSource 吞掉后 seq 缺口惩罚后续事件的问题。

const runChannels = new Map<string, RunChannel>();
const GAP_TIMEOUT_MS = 1500;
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

function deliverNow(channel: RunChannel, event: RunEvent) {
  for (const sub of channel.subscribers) {
    if (event.seq > 0 && event.seq <= (sub.afterSeq ?? 0)) continue;
    try { sub.onEvent(event); } catch { /* 订阅方异常不中断通道 */ }
  }
}

function flushPendingDeliver(channel: RunChannel) {
  channel.frameHandle = null;
  if (channel.closed) { channel.pendingDeliver = []; return; }
  const batch = channel.pendingDeliver;
  channel.pendingDeliver = [];
  // 队列内已由 flushBuffer 按 seq 定序（seq<=0 的无序增量保持到达序）；
  // 批量派发在同一帧内完成，订阅方一帧只渲染一次。
  for (const event of batch) deliverNow(channel, event);
}

function scheduleFrameFlush(channel: RunChannel) {
  if (channel.frameHandle != null) return;
  if (typeof requestAnimationFrame === 'function') {
    channel.frameIsRaf = true;
    channel.frameHandle = requestAnimationFrame(() => flushPendingDeliver(channel));
  } else {
    // 无 rAF 环境（测试/SSR）回退 16ms 定时器，语义同帧合并。
    channel.frameIsRaf = false;
    channel.frameHandle = window.setTimeout(() => flushPendingDeliver(channel), 16);
  }
}

function cancelFrameFlush(channel: RunChannel) {
  if (channel.frameHandle == null) return;
  if (channel.frameIsRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(channel.frameHandle);
  else window.clearTimeout(channel.frameHandle);
  channel.frameHandle = null;
}

/**
 * 定序提交点：lastDeliveredSeq 在入队时推进（与旧同步派发语义一致，
 * 重连游标不回退）；真正通知订阅方延迟到下一动画帧批量进行。
 * 断线重连时服务端按 lastDeliveredSeq 补发，队列中事件已记 seenEventIds，
 * 补发副本会被去重丢弃、队列原件照常派发，不丢不重。
 */
function deliver(channel: RunChannel, event: RunEvent) {
  channel.lastDeliveredSeq = Math.max(channel.lastDeliveredSeq, event.seq);
  channel.pendingDeliver.push(event);
  scheduleFrameFlush(channel);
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
  // 快照先行：已有快照的订阅方以 snapshotSeq 为补放起点，
  // 与已派发游标取最大值，避免快照已覆盖的事件重复回放。
  const afterSeq = Math.max(
    channel.lastDeliveredSeq,
    ...[...channel.subscribers].map((s) => Math.max(s.afterSeq ?? 0, s.snapshotSeq ?? 0)),
    0,
  );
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
    const wasReconnect = channel.retry > 0;
    channel.retry = 0;
    setChannelState(channel, 'connected');
    // 断点加固：重连成功后主动快照对账——after_seq 补发覆盖事件尾，
    // 快照校准运行状态（终态事件若在断连期丢失，快照终态补齐呈现）。
    if (wasReconnect) signalSnapshotNeeded(channel, 'reset');
  });
  // 无名帧全量接收：单 'message' 监听承接全部事件（含 stream.reset /
  // snapshot.required，type 在 JSON 内由 parseRunMessage 分发）。
  source.addEventListener('message', (message) => parseRunMessage(channel, message as MessageEvent));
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
      pendingDeliver: [],
      frameHandle: null,
      frameIsRaf: false,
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
    cancelFrameFlush(ch);
    ch.pendingDeliver = [];
    ch.source?.close();
    ch.source = null;
    runChannels.delete(runId);
  };
}

export function getRunConnectionState(runId: string): RunConnectionState {
  return runChannels.get(runId)?.state ?? 'disconnected';
}

// ============================================================
// 批 4 实时合一：分析 trace 事件频道（原 api.ts subscribeAnalysisEvents 迁入）。
// 语义逐项不变：15s 无事件降级、连续 3 次连接错误降级、单条坏事件忽略。
// api.ts 仅再导出本实现，调用方零改动。
// ============================================================
import { normalizeTraceEvent, type TraceEvent } from '../types';

export function subscribeAnalysisEvents(
  id: string,
  handlers: { onEvent: (event: TraceEvent) => void; onOpen?: () => void; onFallback: (reason: string) => void },
): () => void {
  let closed = false;
  let errors = 0;
  let gotEvent = false;
  let fallbackFired = false;
  const fireFallback = (reason: string) => {
    if (!closed && !fallbackFired) {
      fallbackFired = true;
      handlers.onFallback(reason);
    }
  };
  let source: EventSource | null = null;
  try {
    source = new EventSource(`${getApiBase()}/api/analysis/${encodeURIComponent(id)}/events`, { withCredentials: true });
  } catch {
    fireFallback('浏览器不支持 EventSource');
    return () => undefined;
  }
  const noEventTimer = setTimeout(() => {
    if (!gotEvent) fireFallback('SSE 长时间无事件');
  }, 15000);
  source.addEventListener('open', () => {
    errors = 0;
    handlers.onOpen?.();
  });
  const onTraceMessage = (message: Event) => {
    gotEvent = true;
    errors = 0;
    try {
      const raw = JSON.parse((message as MessageEvent).data as string) as unknown;
      const seqHint = Number((message as MessageEvent).lastEventId);
      handlers.onEvent(normalizeTraceEvent(raw, 0, Number.isFinite(seqHint) && seqHint > 0 ? seqHint : undefined));
    } catch {
      // 单条坏事件忽略，不中断流。
    }
  };
  for (const type of ['trace', 'plan', 'tool_call', 'judgment', 'critic_challenge', 'response', 'replan', 'decision', 'tool_audit', 'skill_loaded', 'context_assembled']) {
    source.addEventListener(type, onTraceMessage);
  }
  source.onmessage = onTraceMessage;
  source.addEventListener('error', () => {
    errors += 1;
    if (errors >= 3) fireFallback('SSE 连接连续失败');
  });
  return () => {
    closed = true;
    clearTimeout(noEventTimer);
    source?.close();
  };
}

// ============================================================
// 批 4 实时合一：原始 Run 事件频道（原 codex-workbench/event-stream.ts
// 的 SseEventStream 迁入，Lab 控制台专用）。
// 与 SseEventStream 语义逐项等价：seq 去重、after_seq 续传、
// stream.reset 游标回退校准、指数退避重连、终态事件后主动关流、
// forceReconnect 带游标重连。帧归一化（PgEvent）由消费方负责。
// ============================================================
export type RawRunStreamState = 'connected' | 'reconnecting' | 'disconnected';

export interface RawRunEventHandlers {
  onEvent: (raw: Record<string, unknown>) => void;
  onState?: (s: RawRunStreamState) => void;
}

export interface RawRunSubscription {
  close: () => void;
  forceReconnect: () => void;
  readonly lastSeq: number;
}

const RAW_TERMINAL_TYPES = new Set(['run.completed', 'run.failed', 'run.interrupted']);

export function subscribeRawRunEvents(
  runId: string,
  handlers: RawRunEventHandlers,
  startSeq = 0,
): RawRunSubscription {
  let source: EventSource | null = null;
  let retry = 0;
  let timer: number | null = null;
  let closed = false;
  let lastSeq = startSeq;

  const scheduleRetry = () => {
    retry += 1;
    handlers.onState?.(retry > 6 ? 'disconnected' : 'reconnecting');
    const delay = Math.min(15000, 1000 * 2 ** Math.min(retry - 1, 4));
    timer = window.setTimeout(connect, delay);
  };

  function connect() {
    if (closed) return;
    let es: EventSource;
    try {
      es = new EventSource(`${getApiBase()}/api/agent/runs/${encodeURIComponent(runId)}/events?after_seq=${lastSeq}`, { withCredentials: true });
    } catch (e) {
      console.error('[live] 原始 Run 事件流建立失败', e);
      scheduleRetry();
      return;
    }
    source = es;
    es.addEventListener('open', () => {
      retry = 0;
      handlers.onState?.('connected');
    });
    es.addEventListener('message', (message) => {
      try {
        const raw = JSON.parse((message as MessageEvent).data) as Record<string, unknown>;
        if (raw?.type === 'stream.reset') {
          const p = (raw.payload ?? {}) as Record<string, unknown>;
          lastSeq = typeof p.last_event_seq === 'number' ? p.last_event_seq : 0;
          handlers.onState?.('reconnecting');
          return;
        }
        if (typeof raw?.seq !== 'number' || typeof raw?.type !== 'string') return;
        if (raw.seq <= lastSeq) return; // 重连补发去重
        lastSeq = raw.seq;
        handlers.onState?.('connected');
        handlers.onEvent(raw);
        if (RAW_TERMINAL_TYPES.has(raw.type)) {
          close();
          handlers.onState?.('connected');
        }
      } catch (e) {
        console.error('[live] 原始 Run 事件解析失败（已忽略单条）', e);
      }
    });
    es.addEventListener('error', () => {
      es.close();
      if (source === es) source = null;
      if (!closed) scheduleRetry();
    });
  }

  function close() {
    closed = true;
    if (timer) window.clearTimeout(timer);
    source?.close();
    source = null;
  }

  connect();
  return {
    close,
    forceReconnect: () => {
      source?.close();
      source = null;
      handlers.onState?.('reconnecting');
      timer = window.setTimeout(connect, 300);
    },
    get lastSeq() { return lastSeq; },
  };
}
