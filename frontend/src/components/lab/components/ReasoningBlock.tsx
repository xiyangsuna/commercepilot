// Reasoning 折叠（双通道）：Codex reasoning 与 Qoder commentary 同区呈现、来源标注。
// 流式时展开呼吸态，完成收起为一行「思考了 Xs」（耗时由 item 生命周期计算，协议不给时长）。
import { useEffect, useState } from 'react';
import type { Block } from '../types';

type Reasoning = Extract<Block, { kind: 'reasoning' }>;

export default function ReasoningBlock({ block, forceOpen }: { block: Reasoning; forceOpen?: boolean }) {
  const [open, setOpen] = useState<boolean>(Boolean(forceOpen));
  const [touched, setTouched] = useState(false);
  useEffect(() => {
    if (!touched) setOpen(block.streaming || Boolean(forceOpen));
  }, [block.streaming, forceOpen, touched]);
  const secs = block.completedOffsetMs !== undefined
    ? Math.max(0.1, (block.completedOffsetMs - block.startedOffsetMs) / 1000).toFixed(1)
    : null;
  const firstLine = block.text.split('\n')[0]?.slice(0, 30) ?? '';
  return (
    <div className="cw-reasoning" data-testid="reasoning-block">
      <button
        className="cw-reasoning-head"
        onClick={() => { setTouched(true); setOpen(!open); }}
        aria-expanded={open}
      >
        <span className={`cw-chev${open ? ' cw-open' : ''}`}>›</span>
        <span>{block.streaming ? '思考中…' : secs ? `思考了 ${secs}s` : '思考'}</span>
        <span className="cw-reasoning-src">{block.channel === 'delegate' ? '执行引擎' : '内核'}</span>
        {!open && firstLine && <span className="cw-reasoning-sub">{firstLine}…</span>}
      </button>
      {open && <div className="cw-reasoning-body">{block.text || '…'}</div>}
    </div>
  );
}
