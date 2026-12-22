// ApprovalCard：三档作用域（Allow once / Allow for session / 拒绝）。
// 决定经审批接口回传；防重放：提交中/已决定后禁用。Enter 批准 · Esc 拒绝（卡片聚焦时）。
import { useState } from 'react';
import type { ArtifactItem, Block } from '../types';
import { presentArtifact } from '../artifact-presenter';

type Approval = Extract<Block, { kind: 'approval' }>;

const DECISION_LABEL: Record<string, string> = {
  accept_once: '已批准（仅本次）',
  accept_session: '已批准（本会话）',
  accept: '已批准', // P1a approval_decided 回显口径
  decline: '已拒绝',
  cancel: '已取消',
};

export default function ApprovalCard({
  block,
  artifact,
  credits,
  onDecide,
}: {
  block: Approval;
  artifact?: ArtifactItem;
  credits?: number;
  onDecide: (approvalId: string, decision: 'accept_once' | 'accept_session' | 'decline') => Promise<void>;
}) {
  const [submitting, setSubmitting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const decided = Boolean(block.decision);

  const decide = async (decision: 'accept_once' | 'accept_session' | 'decline') => {
    if (decided || submitting) return;
    setSubmitting(decision);
    setError(null);
    try {
      await onDecide(block.approvalId, decision);
    } catch (e) {
      console.error('[codex-workbench] 审批决定提交失败', e);
      setError(e instanceof Error ? e.message : '提交失败，请重试');
    } finally {
      setSubmitting(null);
    }
  };

  return (
    <div
      className="cw-approval"
      data-testid="approval-card"
      tabIndex={0}
      onKeyDown={(e) => {
        if (decided) return;
        if (e.key === 'Enter') { e.preventDefault(); void decide('accept_once'); }
        if (e.key === 'Escape') { e.preventDefault(); void decide('decline'); }
      }}
    >
      <div className="cw-approval-head">
        <span className="cw-approval-ico">!</span>
        <div>
          <div className="cw-approval-title">审批 · {block.title}</div>
          <div className="cw-approval-sub">
            {block.approvalKind === 'draft_publish'
              ? '草稿只保存未发送，批准后才可发送/上架'
              : block.message || '需要你的批准后继续执行'}
          </div>
        </div>
        <span className="cw-approval-badge">{decided ? '已处理' : '待审批'}</span>
      </div>
      <div className="cw-approval-body">
        {artifact && (() => {
          const p = presentArtifact(artifact.kind, artifact.content ?? artifact.conclusionDetail, artifact.title);
          return (
            <div className="cw-approval-artifact" data-testid="approval-artifact">
              <div className="cw-kv"><span>{p.kindLabel}</span><b>{p.title}</b></div>
              {p.sections.slice(0, 3).map((sec) => (
                <div key={sec.label} className="cw-artifact-sec">
                  <div className="cw-artifact-sec-t">{sec.label}</div>
                  {sec.text && <div className="cw-artifact-detail">{sec.text.length > 600 ? `${sec.text.slice(0, 600)}…` : sec.text}</div>}
                  {sec.rows?.map((r) => <div key={r.label} className="cw-kv"><span>{r.label}</span>{r.value}</div>)}
                  {sec.items && <ul className="cw-artifact-items">{sec.items.map((i) => <li key={i}>{i}</li>)}</ul>}
                </div>
              ))}
              <details className="cw-tech-details">
                <summary>技术详情</summary>
                <pre className="cw-tool-pre">{p.techJson}</pre>
              </details>
            </div>
          );
        })()}
        {block.evidenceRefs.length > 0 && (
          <div className="cw-kv"><span>依据</span>证据 {block.evidenceRefs.length} 条（{block.evidenceRefs[0]}…）{credits !== undefined && <> · credits {credits.toFixed(2)}</>}</div>
        )}
        {block.p0Decision && !decided && <div className="cw-kv"><span>录制</span><span className="cw-muted">P0 真跑中宿主决定：{block.p0Decision}（回放可重新操作）</span></div>}
      </div>
      {decided ? (
        <div className="cw-approval-done" data-testid="approval-decided">
          {DECISION_LABEL[block.decision ?? ''] ?? `已选择：${block.decision}`}
          {block.decisionNote && <span className="cw-muted">（{block.decisionNote}）</span>}
        </div>
      ) : (
        <div className="cw-approval-actions">
          <button className="cw-btn cw-primary" disabled={Boolean(submitting)} onClick={() => void decide('accept_once')}>
            {submitting === 'accept_once' ? '提交中…' : 'Allow once'}
          </button>
          <button className="cw-btn" disabled={Boolean(submitting)} onClick={() => void decide('accept_session')}>
            {submitting === 'accept_session' ? '提交中…' : 'Allow for session'}
          </button>
          <button className="cw-btn cw-danger" disabled={Boolean(submitting)} onClick={() => void decide('decline')}>
            {submitting === 'decline' ? '提交中…' : '拒绝'}
          </button>
          <span className="cw-approval-keys">Enter 批准 · Esc 拒绝</span>
        </div>
      )}
      {error && <div className="cw-approval-error">{error}，请检查连接后重试。</div>}
    </div>
  );
}
