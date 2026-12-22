// event-stream.ts：SSE 消费（seq 游标断线重连补齐）+ P0 回放播放器。
// 重连口径与既有 live/client.ts 一致：after_seq 补发 + 指数退避；
// 单条坏事件忽略不中断流。回放按真实 offset_ms 倍速播放（验收门③测渲染延迟）。
import type { PgEvent, ReplayFixture } from './types';

export interface StreamHandlers {
  onEvent: (ev: PgEvent) => void;
  onState?: (s: 'connected' | 'reconnecting' | 'disconnected') => void;
}

/** 渲染延迟探针：事件到达 → 下一帧渲染完成的时间差（验收门③证据）。 */
export const latencyProbe = {
  samples: [] as number[],
  pendingEmitAt: 0,
  markEmit() {
    this.pendingEmitAt = performance.now();
  },
  markRendered() {
    if (!this.pendingEmitAt) return;
    const d = performance.now() - this.pendingEmitAt;
    this.pendingEmitAt = 0;
    this.samples.push(d);
    if (this.samples.length > 400) this.samples.shift();
  },
  summary() {
    if (!this.samples.length) return { count: 0, maxMs: 0, avgMs: 0 };
    const max = Math.max(...this.samples);
    const avg = this.samples.reduce((a, b) => a + b, 0) / this.samples.length;
    return { count: this.samples.length, maxMs: Math.round(max * 10) / 10, avgMs: Math.round(avg * 10) / 10 };
  },
};

/**
 * P1a 实际帧适配（2026-12-21 联调对齐）：既有 SSE 帧为
 * {seq,type,occurred_at,payload,...}（id: seq + data: JSON，无名帧）；
 * payload 为 codex_kernel 事件映射器形状（codex_params 原始通知 +
 * text_delta/item_id/token_usage/turn_status 等结构化字段）。
 * 这里归一化为映射层（item-to-parts）消费的形状：
 * payload.item / payload.delta / payload.itemId / payload.tokenUsage /
 * payload.turn / payload.status，并由 occurred_at 推导 ts_ms/offset_ms。
 * approval.required（既有底座事件）在此忽略——审批卡以
 * approval_requested/approval_decided 别名为准，避免重复卡。
 */
export function normalizeLiveEvent(raw: Record<string, unknown>, firstTsMs: number): PgEvent | null {
  const seq = typeof raw.seq === 'number' ? raw.seq : NaN;
  const type = typeof raw.type === 'string' ? raw.type : '';
  if (!Number.isFinite(seq) || !type) return null;
  if (type === 'approval.required') return null; // 与 approval_requested 并行，忽略防重复卡
  const p: Record<string, unknown> = raw.payload && typeof raw.payload === 'object'
    ? { ...(raw.payload as Record<string, unknown>) } : {};
  const cp: Record<string, unknown> = p.codex_params && typeof p.codex_params === 'object'
    ? (p.codex_params as Record<string, unknown>) : {};
  if (p.item === undefined && cp.item !== undefined) p.item = cp.item;
  if (p.delta === undefined) p.delta = p.text_delta ?? cp.delta;
  if (p.itemId === undefined) p.itemId = p.item_id ?? cp.itemId;
  if (p.tokenUsage === undefined) p.tokenUsage = p.token_usage ?? cp.tokenUsage ?? cp.usage;
  if (p.turn === undefined && cp.turn !== undefined) p.turn = cp.turn;
  if (p.status === undefined) p.status = p.turn_status ?? (p.turn && typeof p.turn === 'object' ? (p.turn as Record<string, unknown>).status : undefined);
  if (p.plan === undefined && cp.plan !== undefined) p.plan = cp.plan;
  if (p.explanation === undefined && cp.explanation !== undefined) p.explanation = cp.explanation;
  // delegate_tool_completed：后端 ok 布尔 → 映射层 status
  if (type === 'delegate_tool_completed' && p.status === undefined) p.status = p.ok === false ? 'failed' : 'completed';
  // host_heartbeat：后端 label/waiting_s → 映射层 phase/waited_s
  if (type === 'host_heartbeat') {
    if (p.phase === undefined || p.phase === 'engine_starting') p.phase = p.label ?? p.phase;
    if (p.waited_s === undefined) p.waited_s = p.waiting_s;
  }
  const occurred = typeof raw.occurred_at === 'string' ? Date.parse(raw.occurred_at) : NaN;
  const tsMs = Number.isFinite(occurred) ? occurred : undefined;
  return {
    run_id: typeof raw.run_id === 'string' ? raw.run_id : '',
    seq,
    type,
    ts_ms: tsMs,
    offset_ms: tsMs !== undefined && firstTsMs > 0 ? Math.max(0, tsMs - firstTsMs) : undefined,
    payload: p,
  };
}

export class SseEventStream {
  private source: EventSource | null = null;
  private retry = 0;
  private timer: number | null = null;
  private closed = false;
  private firstTsMs = 0;
  lastSeq: number;

  private urlForSeq: (afterSeq: number) => string;
  private handlers: StreamHandlers;

  constructor(
    urlForSeq: (afterSeq: number) => string,
    handlers: StreamHandlers,
    startSeq = 0,
  ) {
    this.urlForSeq = urlForSeq;
    this.handlers = handlers;
    this.lastSeq = startSeq;
  }

  start() {
    this.closed = false;
    this.connect();
  }

  private connect() {
    if (this.closed) return;
    let source: EventSource;
    try {
      source = new EventSource(this.urlForSeq(this.lastSeq), { withCredentials: true });
    } catch (e) {
      console.error('[codex-workbench] SSE 建立失败', e);
      this.scheduleRetry();
      return;
    }
    this.source = source;
    source.addEventListener('open', () => {
      this.retry = 0;
      this.handlers.onState?.('connected');
    });
    source.addEventListener('message', (message) => {
      try {
        const raw = JSON.parse((message as MessageEvent).data) as Record<string, unknown>;
        // stream.reset：游标超前/过期，后端已校准到 last_event_seq；
        // 本地游标同步回退并提示重连补齐（随后事件按新游标继续）。
        if (raw?.type === 'stream.reset') {
          const p = (raw.payload ?? {}) as Record<string, unknown>;
          const last = typeof p.last_event_seq === 'number' ? p.last_event_seq : 0;
          this.lastSeq = last;
          this.firstTsMs = 0;
          this.handlers.onState?.('reconnecting');
          return;
        }
        if (typeof raw?.seq !== 'number' || typeof raw?.type !== 'string') return;
        if (raw.seq <= this.lastSeq) return; // 重连补发去重
        const occurred = typeof raw.occurred_at === 'string' ? Date.parse(raw.occurred_at) : NaN;
        if (!this.firstTsMs && Number.isFinite(occurred)) this.firstTsMs = occurred;
        const data = normalizeLiveEvent(raw, this.firstTsMs);
        if (!data) { this.lastSeq = raw.seq; return; } // 被忽略类型仍推进游标
        this.lastSeq = data.seq;
        this.handlers.onState?.('connected'); // reset/重连后首条事件即恢复已连接呈现
        latencyProbe.markEmit();
        this.handlers.onEvent(data);
        // 底座终态事件后后端关流：主动关闭，避免终态后误报「重连中」
        if (data.type === 'run.completed' || data.type === 'run.failed' || data.type === 'run.interrupted') {
          this.close();
          this.handlers.onState?.('connected');
        }
      } catch (e) {
        console.error('[codex-workbench] 事件解析失败（已忽略单条）', e);
      }
    });
    source.addEventListener('error', () => {
      source.close();
      if (this.source === source) this.source = null;
      if (!this.closed) this.scheduleRetry();
    });
  }

  private scheduleRetry() {
    this.retry += 1;
    this.handlers.onState?.(this.retry > 6 ? 'disconnected' : 'reconnecting');
    const delay = Math.min(15000, 1000 * 2 ** Math.min(this.retry - 1, 4));
    this.timer = window.setTimeout(() => this.connect(), delay);
  }

  /** 主动断开重连（断线补齐实测入口）：关闭当前连接，带游标重连。 */
  forceReconnect() {
    this.source?.close();
    this.source = null;
    this.handlers.onState?.('reconnecting');
    this.timer = window.setTimeout(() => this.connect(), 300);
  }

  close() {
    this.closed = true;
    if (this.timer) window.clearTimeout(this.timer);
    this.source?.close();
    this.source = null;
  }
}

/** P0 回放播放器：按录制 offset_ms / speed 逐条发射；支持 seek 同步补齐到指定 seq。 */
export class ReplayPlayer {
  private timer: number | null = null;
  private idx = 0;
  playing = false;
  speed: number;
  onBoundary?: () => void; // delegate_turn_boundary 到达时回调（steer 注入点）

  private fixture: ReplayFixture;
  private emit: (ev: PgEvent) => void;

  constructor(
    fixture: ReplayFixture,
    emit: (ev: PgEvent) => void,
    speed = 30,
  ) {
    this.fixture = fixture;
    this.emit = emit;
    this.speed = speed;
  }

  get total() {
    return this.fixture.events.length;
  }
  get position() {
    return this.idx;
  }
  get done() {
    return this.idx >= this.fixture.events.length;
  }

  /** 同步应用前 n 条事件（截图定格/断线补齐模拟）。 */
  seek(n: number) {
    this.pause();
    const target = Math.min(n, this.fixture.events.length);
    while (this.idx < target) {
      const ev = this.fixture.events[this.idx];
      this.idx += 1;
      latencyProbe.markEmit();
      this.emit(ev);
    }
  }

  play() {
    if (this.done) return;
    this.playing = true;
    this.step();
  }

  private step = () => {
    if (!this.playing || this.done) {
      this.playing = false;
      return;
    }
    const ev = this.fixture.events[this.idx];
    this.idx += 1;
    latencyProbe.markEmit();
    this.emit(ev);
    if (ev.type === 'delegate_turn_boundary') this.onBoundary?.();
    if (this.done) {
      this.playing = false;
      return;
    }
    const next = this.fixture.events[this.idx];
    const deltaMs = Math.max(0, (next.offset_ms ?? 0) - (ev.offset_ms ?? 0));
    const wait = Math.min(1200, Math.max(4, deltaMs / this.speed));
    this.timer = window.setTimeout(this.step, wait);
  };

  pause() {
    this.playing = false;
    if (this.timer) window.clearTimeout(this.timer);
    this.timer = null;
  }

  reset() {
    this.pause();
    this.idx = 0;
  }
}
