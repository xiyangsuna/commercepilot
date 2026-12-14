// deep2-dynamic（R 线）：单例 SSE 客户端。
// - 指数退避重连（1s→2s→4s…上限 15s），状态经订阅广播，文案中文友好。
// - 事件合并节流：100ms 窗口内同类型事件只派发最新一条，渲染合并。
// - 不触碰 api.ts 的 GET 缓存逻辑；本层只新增订阅接口。
import { API_BASE } from '../api';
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
