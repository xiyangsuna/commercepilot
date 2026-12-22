// ToolCard：mcpToolCall 具名 renderer 通用卡（状态/参数/结果），未知工具走同一折叠卡。
import { useState } from 'react';
import type { Block } from '../types';

type Tool = Extract<Block, { kind: 'tool' }>;

export function toolStatusLabel(block: Tool): string {
  if (block.status === 'running') return block.progressText ? `运行中 · ${block.progressText}` : '运行中…';
  if (block.status === 'failed') return '失败';
  return block.durationMs ? `已完成 · ${(block.durationMs / 1000).toFixed(1)}s` : '已完成';
}

export default function ToolCard({ block, defaultOpen }: { block: Tool; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(Boolean(defaultOpen));
  return (
    <div className="cw-toolcard" data-testid={`toolcard-${block.toolName}`}>
      <button className="cw-toolcard-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="cw-tool-ico">⚙</span>
        <span className="cw-tool-name">{block.toolName}</span>
        {block.server && <span className="cw-tool-server">{block.server} MCP</span>}
        <span className={`cw-tool-status cw-${block.status}`}>{toolStatusLabel(block)}</span>
        <span className={`cw-chev${open ? ' cw-open' : ''}`}>›</span>
      </button>
      {open && (
        <div className="cw-toolcard-body">
          <div className="cw-tool-sec">
            <div className="cw-tool-sec-t">参数</div>
            <pre className="cw-tool-pre">{JSON.stringify(block.args, null, 2)}</pre>
          </div>
          {block.resultText && (
            <div className="cw-tool-sec">
              <div className="cw-tool-sec-t">结果</div>
              <div className="cw-tool-line cw-mono">{block.resultText.slice(0, 600)}</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
