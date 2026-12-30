// replay-player.ts（批 4）：P0 回放播放器 + 渲染延迟探针（非实时通道）。
// 原 codex-workbench/event-stream.ts 中与 SSE 无关的部分迁入此处；
// 回放按真实 offset_ms 倍速播放，探针供验收门测渲染延迟。
import type { PgEvent, ReplayFixture } from './types';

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
