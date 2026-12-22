// DelegateCard：delegate_qoder 嵌套卡——委托参数、elicitation 放行记录、
// Qoder commentary 思考子流、委托内工具时间线、结果与 credits（§1.7 双通道）。
import { useState } from 'react';
import type { Block } from '../types';
import { toolStatusLabel } from './ToolCard';

type Tool = Extract<Block, { kind: 'tool' }>;

export default function DelegateCard({ block, elicitationNote, defaultOpen }: { block: Tool; elicitationNote?: string; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(Boolean(defaultOpen));
  const [showThink, setShowThink] = useState(Boolean(defaultOpen));
  const d = block.delegate;
  return (
    <div className="cw-toolcard" data-testid="delegate-card">
      <button className="cw-toolcard-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="cw-tool-ico">⚙</span>
        <span className="cw-tool-name">delegate_qoder</span>
        <span className="cw-tool-server">{block.server || 'selection'} MCP · Qoder 挂靠</span>
        <span className={`cw-tool-status cw-${block.status}`}>{toolStatusLabel(block)}</span>
        <span className={`cw-chev${open ? ' cw-open' : ''}`}>›</span>
      </button>
      {open && (
        <div className="cw-toolcard-body">
          <div className="cw-tool-sec">
            <div className="cw-tool-sec-t">委托参数</div>
            <pre className="cw-tool-pre">{JSON.stringify(block.args, null, 2)}</pre>
          </div>
          {elicitationNote && (
            <div className="cw-tool-sec">
              <div className="cw-tool-sec-t">审批（MCP elicitation）</div>
              <div className="cw-tool-line">{elicitationNote}</div>
            </div>
          )}
          {d && d.commentaries.length > 0 && (
            <div className="cw-tool-sec">
              <button className="cw-mini-toggle" onClick={() => setShowThink(!showThink)}>
                <span className={`cw-chev${showThink ? ' cw-open' : ''}`}>›</span>
                Qoder 思考（commentary ×{d.commentaries.length}）
              </button>
              {showThink && (
                <div className="cw-qthink">
                  {d.commentaries.map((c) => (
                    <div key={c.seq} className="cw-qthink-line">{c.text}</div>
                  ))}
                </div>
              )}
            </div>
          )}
          {d && d.tools.length > 0 && (
            <div className="cw-tool-sec">
              <div className="cw-tool-sec-t">Qoder 工具调用（{d.tools.length}）</div>
              <div className="cw-qtools">
                {d.tools.map((t, i) => (
                  <div key={`${t.startedSeq}-${i}`} className="cw-qtool">
                    <div className="cw-qtool-head">
                      <span className={`cw-dot cw-${t.status}`} />
                      <span className="cw-mono">{t.toolName}</span>
                      <span className="cw-qtool-args cw-mono">{t.argsSummary}</span>
                      {t.evidenceRefs.length > 0 && t.evidenceRefs.map((r) => <span key={r} className="cw-ev-chip">{r}</span>)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="cw-tool-sec">
            <div className="cw-tool-sec-t">结果</div>
            <div className="cw-tool-line">
              {block.status === 'running'
                ? '委托执行中，工具时间线实时更新…'
                : d
                  ? `证据 ${new Set(d.tools.flatMap((t) => t.evidenceRefs)).size} 条 · credits ${d.credits ?? '—'} · Qoder turns ${d.turns ?? '—'}`
                  : block.resultText.slice(0, 300)}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
