import { useEffect, useRef, useState } from 'react';
import { liveClient } from './client';
import type { LiveEvent, LiveEventType, LiveSnapshot, LiveStatus } from './types';

/** 订阅实时事件（组件卸载自动退订）。 */
export function useLiveEvent(type: LiveEventType | '*', handler: (event: LiveEvent) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => liveClient.subscribe(type, (ev) => ref.current(ev)), [type]);
}

/** 实时连接状态（中文文案见 LIVE_STATUS_TEXT）。 */
export function useLiveStatus(): LiveStatus {
  const [status, setStatus] = useState<LiveStatus>(liveClient.getStatus());
  useEffect(() => liveClient.onStatus(setStatus), []);
  return status;
}

/** 最新快照（snapshot 首发 + 各差分事件合并）。 */
export function useLiveSnapshot(): LiveSnapshot | null {
  const [snapshot, setSnapshot] = useState<LiveSnapshot | null>(liveClient.snapshot);
  useLiveEvent('*', (ev) => {
    setSnapshot((prev) => {
      if (ev.type === 'snapshot' && ev.snapshot) return ev.snapshot;
      if (!prev) return prev;
      const next = { ...prev };
      if (ev.counts) next.counts = ev.counts;
      if (ev.tasks) next.tasks = ev.tasks;
      if (ev.agent) next.agent = ev.agent;
      if (ev.loop) next.loop = ev.loop;
      if (ev.alerts) next.alerts = ev.alerts;
      if (ev.hotspots) next.hotspots = ev.hotspots;
      return next;
    });
  });
  return snapshot;
}

/** 增量列表合并：返回带 isNew 标记的新列表（新行高亮入场用）。 */
export function mergeLiveList<T extends { id: string | number }>(
  prev: T[],
  next: T[],
): { items: T[]; newIds: Set<string | number> } {
  const prevIds = new Set(prev.map((i) => i.id));
  const newIds = new Set(next.filter((i) => !prevIds.has(i.id)).map((i) => i.id));
  return { items: next, newIds };
}
