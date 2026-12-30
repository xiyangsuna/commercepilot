// pg-event.ts（批 4）：Lab 控制台的原始 Run 事件帧归一化（纯函数）。
// 原 codex-workbench/event-stream.ts 的 normalizeLiveEvent 迁入；
// SSE 连接本身已收敛到 live/ 的 subscribeRawRunEvents 单点。
import type { PgEvent } from './types';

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

