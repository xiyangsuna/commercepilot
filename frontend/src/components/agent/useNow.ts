// 单时钟源（丝滑度改造 S7/S9）：全工作台共用一个 1s tick，
// 单 setInterval + 订阅者集合，消除各组件各自 setInterval(setNow,1000)。
// 最后一个订阅者离开时停表；active=false 时不订阅、返回当前时刻快照。
import { useEffect, useReducer } from 'react';

const subscribers = new Set<() => void>();
let timer: number | null = null;
let current = Date.now();

function ensureTimer() {
  if (timer != null) return;
  current = Date.now();
  timer = window.setInterval(() => {
    current = Date.now();
    for (const fn of [...subscribers]) fn();
  }, 1000);
}

function stopTimerIfIdle() {
  if (subscribers.size === 0 && timer != null) {
    window.clearInterval(timer);
    timer = null;
  }
}

/** 共享 1s 时钟：active 时每秒重渲染订阅组件；同一时刻所有订阅者读到同一 now。 */
export function useNow(active = true): number {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    if (!active) return undefined;
    ensureTimer();
    const fn = () => force();
    subscribers.add(fn);
    return () => {
      subscribers.delete(fn);
      stopTimerIfIdle();
    };
  }, [active]);
  return active ? current : Date.now();
}
