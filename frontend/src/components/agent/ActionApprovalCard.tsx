// 动作审批卡（方案 §8.3）：审批绑定具体动作版本（artifact 版本/hash），
// 批准文案与执行对外动作分开两步；409/412 明确提示内容已变化。
import { useMemo, useState } from 'react';
import { diffLines } from 'diff';
import { Check, Pencil, RefreshCw, ShieldAlert, X } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Textarea } from '@/components/ui/textarea';
import { decideApproval, friendlyError, isVersionConflict } from '../../api';
import type { AgentApproval, ApprovalDecision } from '../../types';
import { artifactText } from './ArtifactPreview';
import SafeMarkdown from './SafeMarkdown';
import { ApprovalStatusBadge, ExecutionStatusBadge, RiskBadge, artifactKindLabel, fmtDateTime, shortHash } from './statusMeta';

function valueText(v: unknown): string {
  if (v == null) return '（空）';
  if (typeof v === 'string') return v;
  try { return JSON.stringify(v, null, 2); } catch { return String(v); }
}

export function ValueDiff({ oldValue, newValue }: { oldValue: unknown; newValue: unknown }) {
  const parts = useMemo(() => diffLines(valueText(oldValue), valueText(newValue)), [oldValue, newValue]);
  const changed = parts.some((p) => p.added || p.removed);
  if (!changed) return <p className="text-sm text-muted-foreground">新旧内容一致。</p>;
  return (
    <div className="grid gap-2 md:grid-cols-2">
      <div className="rounded-lg border border-red-200 bg-red-50/50 p-3">
        <p className="text-xs font-medium text-red-700">旧值</p>
        <div className="mt-1 max-h-64 overflow-auto text-xs leading-5">
          {parts.filter((p) => !p.added).map((p, i) => (
            <pre key={i} className={`whitespace-pre-wrap ${p.removed ? 'bg-red-100 text-red-900' : 'text-muted-foreground'}`}>{p.value.replace(/\n$/, '')}</pre>
          ))}
        </div>
      </div>
      <div className="rounded-lg border border-emerald-200 bg-emerald-50/50 p-3">
        <p className="text-xs font-medium text-emerald-700">新值</p>
        <div className="mt-1 max-h-64 overflow-auto text-xs leading-5">
          {parts.filter((p) => !p.removed).map((p, i) => (
            <pre key={i} className={`whitespace-pre-wrap ${p.added ? 'bg-emerald-100 text-emerald-900' : 'text-muted-foreground'}`}>{p.value.replace(/\n$/, '')}</pre>
          ))}
        </div>
      </div>
    </div>
  );
}

export default function ActionApprovalCard({ approval, onDecided, onRefresh, selectable, selected, onToggleSelect, compact }: {
  approval: AgentApproval;
  onDecided?: (approval: AgentApproval, decision: ApprovalDecision) => void;
  onRefresh?: () => void;
  selectable?: boolean;
  selected?: boolean;
  onToggleSelect?: (approvalId: string, selected: boolean) => void;
  compact?: boolean;
}) {
  const [busy, setBusy] = useState<ApprovalDecision | ''>('');
  const [confirmingApprove, setConfirmingApprove] = useState(false);
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [editedText, setEditedText] = useState('');
  const [reason, setReason] = useState('');
  const [conflict, setConflict] = useState('');
  const [error, setError] = useState('');

  const pending = approval.status === 'pending';
  const contentText = artifactText(approval.content ?? approval.new_value);
  const isExternal = approval.external_action || ['send_message', 'external_send', 'purchase', 'listing_publish'].includes(approval.kind);

  const decide = async (decision: ApprovalDecision, extra: { edited_content?: unknown; reason?: string } = {}) => {
    setBusy(decision);
    setError('');
    setConflict('');
    try {
      const result = await decideApproval(approval.approval_id, {
        decision,
        expected_artifact_version: approval.artifact_version ?? undefined,
        expected_artifact_hash: approval.artifact_hash ?? undefined,
        ...extra,
      });
      onDecided?.(result.approval ?? approval, decision);
      setConfirmingApprove(false);
      setEditing(false);
      setRejecting(false);
    } catch (err) {
      if (isVersionConflict(err)) {
        setConflict('内容已变化（版本失配）：你看到的版本不是最新版本。已为你刷新，请核对最新内容后重新确认。');
        onRefresh?.();
      } else {
        setError(friendlyError(err, '处理失败，请稍后重试'));
      }
    } finally {
      setBusy('');
    }
  };

  return (
    <article className="rounded-xl border bg-card p-4 shadow-sm" aria-label={`待批准：${approval.title}`}>
      <div className="flex flex-wrap items-start gap-2">
        {selectable && pending && (
          <Checkbox
            checked={selected}
            onCheckedChange={(checked) => onToggleSelect?.(approval.approval_id, checked === true)}
            aria-label={`选择 ${approval.title} 参与批量处理`}
            className="mt-1"
          />
        )}
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 font-medium">
            <ShieldAlert className="h-4 w-4 text-amber-600" />
            {approval.title}
            <Badge variant="secondary">{artifactKindLabel(approval.kind)}</Badge>
            <RiskBadge risk={approval.risk_level} />
          </p>
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
            {(approval.target_label || approval.target_ref) && <span>动作对象：{approval.target_label || approval.target_ref}</span>}
            {approval.artifact_version != null && <span>产物版本：v{approval.artifact_version}</span>}
            {approval.artifact_hash && <span>内容校验：{shortHash(approval.artifact_hash)}</span>}
            <span>提出：{fmtDateTime(approval.created_at)}</span>
            {approval.expires_at && <span>有效期至：{fmtDateTime(approval.expires_at)}</span>}
          </p>
          <p className="mt-1 flex flex-wrap items-center gap-1.5">
            <ApprovalStatusBadge status={approval.status} />
            {approval.execution_status && <ExecutionStatusBadge status={approval.execution_status} />}
            {isExternal && <Badge variant="danger">对外动作</Badge>}
          </p>
          {(approval.authorization_scope || approval.scope_label) && (
            <p className="mt-1 text-xs text-muted-foreground">授权范围：{approval.authorization_scope || approval.scope_label}</p>
          )}
        </div>
      </div>

      {!compact && (
        <div className="mt-3 space-y-3">
          {(approval.old_value !== undefined || approval.new_value !== undefined) && (
            <ValueDiff oldValue={approval.old_value} newValue={approval.new_value} />
          )}
          {approval.old_value === undefined && approval.new_value === undefined && contentText && (
            <div className="max-h-72 overflow-auto rounded-lg border p-3">
              <SafeMarkdown text={contentText} />
            </div>
          )}
          <p className="text-xs leading-5 text-muted-foreground">
            批准只确认这份具体内容（版本 v{approval.artifact_version ?? '—'}）无误；{isExternal ? '对外执行是独立一步，批准后系统才会按授权范围执行并回传回执，不会扩大范围。' : '站内写入将在批准后执行并回传回执。'}
          </p>
        </div>
      )}

      {conflict && (
        <div className="mt-3 rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm" role="alert">
          <p className="font-medium text-destructive">内容已变化，需要重新确认</p>
          <p className="mt-1 text-muted-foreground">{conflict}</p>
          {onRefresh && <Button size="sm" variant="outline" className="mt-2" onClick={onRefresh}><RefreshCw /> 查看最新内容</Button>}
        </div>
      )}
      {error && <p className="mt-3 text-sm text-destructive" role="alert">{error}</p>}

      {pending && !editing && !rejecting && !confirmingApprove && (
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" onClick={() => setConfirmingApprove(true)}><Check /> 批准内容</Button>
          <Button size="sm" variant="outline" onClick={() => { setEditedText(contentText); setEditing(true); }}><Pencil /> 编辑后批准</Button>
          <Button size="sm" variant="destructive" onClick={() => setRejecting(true)}><X /> 驳回</Button>
        </div>
      )}

      {pending && confirmingApprove && (
        <div className="mt-3 space-y-2 rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-sm" role="group" aria-label="确认批准">
          <p className="font-medium">第一步：批准这份内容</p>
          <p className="leading-6 text-muted-foreground">
            批准后{isExternal ? '系统将执行对外动作（发送/采购/上架以动作对象为准）并回传回执；执行范围严格限于上方授权范围。' : '系统将把内容写入站内草稿/工单并回传回执。'}
            内容或业务数据若在此后变化，本次批准自动失效，需要重新确认。
          </p>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy === 'approve'} onClick={() => void decide('approve')}>
              <Check /> {busy === 'approve' ? '处理中…' : isExternal ? '确认批准并执行' : '确认批准'}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setConfirmingApprove(false)}>再想想</Button>
          </div>
        </div>
      )}

      {pending && editing && (
        <div className="mt-3 space-y-2">
          <Textarea
            value={editedText}
            onChange={(e) => setEditedText(e.target.value)}
            rows={6}
            aria-label="编辑批准内容"
            placeholder="修改后的内容将生成新版本，原版本保留审计记录"
          />
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy === 'edit' || !editedText.trim()} onClick={() => void decide('edit', { edited_content: editedText })}>
              <Check /> {busy === 'edit' ? '处理中…' : '保存修改并批准新版本'}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setEditing(false)}>取消编辑</Button>
          </div>
        </div>
      )}

      {pending && rejecting && (
        <div className="mt-3 space-y-2">
          <Textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={3}
            aria-label="驳回原因"
            placeholder="驳回原因（可选）：Agent 会据此调整后重新规划"
          />
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="destructive" disabled={busy === 'reject'} onClick={() => void decide('reject', { reason })}>
              <X /> {busy === 'reject' ? '处理中…' : '确认驳回'}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setRejecting(false)}>取消</Button>
          </div>
        </div>
      )}
    </article>
  );
}
