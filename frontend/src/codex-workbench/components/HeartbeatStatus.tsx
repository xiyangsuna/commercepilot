// HeartbeatStatus：运行中状态条——宿主心跳真实等待状态（§1.6），不编造进度百分比。
import type { RunState } from '../types';

export default function HeartbeatStatus({ run, connState }: { run: RunState | null; connState: string }) {
  if (!run || run.status !== 'running') {
    if (connState === 'reconnecting') {
      return <div className="cw-heartbeat cw-warn" data-testid="heartbeat">连接中断，正在重连补齐…</div>;
    }
    return null;
  }
  const hb = run.heartbeat;
  const waited = hb?.waitedS;
  return (
    <div className="cw-heartbeat" data-testid="heartbeat">
      <span className="cw-spinner" />
      <span>
        {hb ? `${hb.phase}${hb.activeTool ? ` · ${hb.activeTool}` : ''}${waited !== undefined ? ` · 已等待 ${waited}s` : ''}` : '运行中…'}
      </span>
      <span className="cw-muted">事件 {run.metrics.eventCount} 条</span>
      {connState === 'reconnecting' && <span className="cw-warn-text">重连中…</span>}
    </div>
  );
}
