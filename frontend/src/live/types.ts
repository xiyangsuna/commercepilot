// deep2-dynamic（R 线）：全局实时事件类型（与 backend/app/sse.py 对齐）
export type LiveStatus = 'connecting' | 'open' | 'reconnecting' | 'closed';

export interface LiveCounts {
  pending_tickets: number;
  pending_send: number;
  proposals_pending: number;
  approvals_total: number;
}

export interface LiveSnapshot {
  counts: LiveCounts;
  tasks: { by_status: Record<string, number>; latest: { id?: string; kind?: string; status?: string } | null };
  agent: { runs_total: number; awaiting_approval: number; running_analyses: { id?: string; status?: string }[] };
  loop: { runs: { run_id?: string; status?: string; steps?: number; rounds?: number }[] };
  alerts: { open: number; latest_id?: number | string | null; latest_title?: string | null };
  hotspots: { signature: string; top: { id?: string; topic?: string; heat?: number }[] };
  ts: number;
}

export type LiveEventType =
  | 'snapshot'
  | 'approvals.count_changed'
  | 'tasks.changed'
  | 'agent.progress'
  | 'loop.round'
  | 'alerts.changed'
  | 'hotspots.changed';

export interface LiveEvent {
  seq: number;
  type: LiveEventType;
  snapshot?: LiveSnapshot;
  counts?: LiveCounts;
  tasks?: LiveSnapshot['tasks'];
  agent?: LiveSnapshot['agent'];
  loop?: LiveSnapshot['loop'];
  alerts?: LiveSnapshot['alerts'];
  hotspots?: LiveSnapshot['hotspots'];
}

export const LIVE_STATUS_TEXT: Record<LiveStatus, string> = {
  connecting: '正在连接实时数据…',
  open: '实时数据已连接',
  reconnecting: '实时连接已断开，正在重连…',
  closed: '实时连接已关闭',
};
