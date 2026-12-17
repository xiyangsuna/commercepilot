import { useEffect, useRef, useState } from 'react';
import { liveClient, subscribeRun, type RunConnectionState, type RunSubscriptionHandlers } from './client';
import type { RunEvent } from '../types';
import type { LiveEvent, LiveEventType, LiveSnapshot, LiveStatus } from './types';

/**
 * 订阅单运行事件流（共享连接、保序去重）。handlers 变化不重建连接；
 * afterSeq 仅在 runId 变化时作为初始游标；snapshotSeq 持续同步到
 * 通道订阅对象，断线重连时 connect 以 max(snapshotSeq,lastDelivered)
 * 为补放起点（快照先行，见 client.ts）。返回连接状态。
 */
export function useRunSubscription(
  runId: string | null,
  handlers: Omit<RunSubscriptionHandlers, 'onConnectionState'>,
): RunConnectionState {
  const [state, setState] = useState<RunConnectionState>('disconnected');
  const ref = useRef(handlers);
  ref.current = handlers;
  const subRef = useRef<RunSubscriptionHandlers | null>(null);
  const afterSeq = handlers.afterSeq ?? 0;
  const snapshotSeq = handlers.snapshotSeq ?? 0;
  // snapshotSeq 更新不重建连接：直接写回通道内的订阅对象，
  // 下一次 connect（重连/重订阅）即以最新快照游标补放。
  useEffect(() => {
    if (subRef.current) subRef.current.snapshotSeq = snapshotSeq;
  }, [snapshotSeq]);
  useEffect(() => {
    if (!runId) return undefined;
    const sub: RunSubscriptionHandlers = {
      afterSeq,
      snapshotSeq: ref.current.snapshotSeq ?? 0,
      onEvent: (ev: RunEvent) => ref.current.onEvent(ev),
      onSnapshotNeeded: (reason) => ref.current.onSnapshotNeeded(reason),
      onConnectionState: setState,
    };
    subRef.current = sub;
    const unsub = subscribeRun(runId, sub);
    return () => {
      if (subRef.current === sub) subRef.current = null;
      unsub();
    };
    // afterSeq 只在进入运行页时定基线，运行中不因快照更新重建连接。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);
  return state;
}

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
