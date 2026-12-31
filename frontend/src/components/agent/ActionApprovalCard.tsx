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
import { createGrant } from '../../api';
import { artifactText } from './ArtifactPreview';
import SafeMarkdown from './SafeMarkdown';
import { ApprovalStatusBadge, ExecutionStatusBadge, RiskBadge, artifactKindLabel, fmtDateTime, shortHash } from './statusMeta';

function valueText(v: unknown): string {
  if (v == null) return '（空）';
  if (typeof v === 'string') return v;
  try { return JSON.stringify(v, null, 2); } catch { return String(v); }
}

interface DiffRow { kind: 'context' | 'add' | 'remove'; oldNo: number | null; newNo: number | null; text: string }

function unifiedRows(oldValue: unknown, newValue: unknown): DiffRow[] {
  const parts = diffLines(valueText(oldValue), valueText(newValue));
  const rows: DiffRow[] = [];
  let oldNo = 1;
  let newNo = 1;
  for (const part of parts) {
    const lines = part.value.replace(/\n$/, '').split('\n');
    for (const line of lines) {
      if (part.added) rows.push({ kind: 'add', oldNo: null, newNo: newNo++, text: line });
      else if (part.removed) rows.push({ kind: 'remove', oldNo: oldNo++, newNo: null, text: line });
      else rows.push({ kind: 'context', oldNo: oldNo++, newNo: newNo++, text: line });
    }
  }
  return rows;
}

/** Diff 呈现（借 signoff-ui 模式：统一 diff + 行号 + 词级语义色，MIT 模式借鉴未引入包）。 */
export function ValueDiff({ oldValue, newValue }: { oldValue: unknown; newValue: unknown }) {
  const [mode, setMode] = useState<'unified' | 'split'>('unified');
  const parts = useMemo(() => diffLines(valueText(oldValue), valueText(newValue)), [oldValue, newValue]);
  const rows = useMemo(() => unifiedRows(oldValue, newValue), [oldValue, newValue]);
  const changed = parts.some((p) => p.added || p.removed);
  if (!changed) return <p className="text-sm text-muted-foreground">新旧内容一致。</p>;
  const adds = rows.filter((r) => r.kind === 'add').length;
  const removes = rows.filter((r) => r.kind === 'remove').length;
  return (
    <div className="overflow-hidden rounded-xl border">
      <div className="flex items-center gap-2 border-b bg-muted/40 px-3 py-1.5 text-xs">
        <span className="font-medium">变更对比</span>
        <span className="text-success">+{adds}</span>
        <span className="text-danger-foreground-deep">−{removes}</span>
        <span className="ml-auto flex rounded-md border bg-background p-0.5" role="group" aria-label="Diff 视图切换">
          {([['unified', '统一'], ['split', '并排']] as const).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={mode === key}
              onClick={() => setMode(key)}
              className={`rounded px-2 py-0.5 transition-colors ${mode === key ? 'bg-muted font-medium' : 'text-muted-foreground hover:text-foreground'}`}
            >
              {label}
            </button>
          ))}
        </span>
      </div>
      {mode === 'unified' ? (
        <div className="max-h-72 overflow-auto text-xs leading-5" role="region" aria-label="统一差异视图">
          <table className="w-full border-collapse font-mono">
            <tbody>
              {rows.map((row, i) => (
                <tr key={i} className={row.kind === 'add' ? 'bg-success-subtle' : row.kind === 'remove' ? 'bg-danger-subtle' : ''}>
                  <td className="w-10 select-none px-1.5 text-right align-top tabular-nums text-muted-foreground/70">{row.oldNo ?? ''}</td>
                  <td className="w-10 select-none px-1.5 text-right align-top tabular-nums text-muted-foreground/70">{row.newNo ?? ''}</td>
                  <td className={`w-5 select-none text-center align-top ${row.kind === 'add' ? 'text-success' : row.kind === 'remove' ? 'text-danger-foreground-deep' : 'text-muted-foreground/50'}`}>{row.kind === 'add' ? '+' : row.kind === 'remove' ? '−' : ' '}</td>
                  <td className={`whitespace-pre-wrap break-all pr-2 align-top ${row.kind === 'add' ? 'text-success' : row.kind === 'remove' ? 'text-danger-foreground-deep' : 'text-muted-foreground'}`}>{row.text || ' '}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="grid gap-0 md:grid-cols-2">
          <div className="border-danger-border bg-danger-subtle/50 p-3 md:border-r">
            <p className="text-xs font-medium text-danger-foreground-deep">改前</p>
            <div className="mt-1 max-h-64 overflow-auto text-xs leading-5">
              {parts.filter((p) => !p.added).map((p, i) => (
                <pre key={i} className={`whitespace-pre-wrap font-mono ${p.removed ? 'bg-danger-subtle text-danger-foreground-deep' : 'text-muted-foreground'}`}>{p.value.replace(/\n$/, '')}</pre>
              ))}
            </div>
          </div>
          <div className="bg-success-subtle/50 p-3">
            <p className="text-xs font-medium text-success">改后</p>
            <div className="mt-1 max-h-64 overflow-auto text-xs leading-5">
              {parts.filter((p) => !p.removed).map((p, i) => (
                <pre key={i} className={`whitespace-pre-wrap font-mono ${p.added ? 'bg-success-subtle text-success' : 'text-muted-foreground'}`}>{p.value.replace(/\n$/, '')}</pre>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function ActionApprovalCard({ approval, onDecided, onRefresh, selectable, selected, onToggleSelect, compact, threadId }: {
  approval: AgentApproval;
  onDecided?: (approval: AgentApproval, decision: ApprovalDecision) => void;
  onRefresh?: () => void;
  selectable?: boolean;
  selected?: boolean;
  onToggleSelect?: (approvalId: string, selected: boolean) => void;
  compact?: boolean;
  /** 传入时批准确认区提供「同时授权本线程同类工具」选项（会话授权）。 */
  threadId?: string;
}) {
  const [busy, setBusy] = useState<ApprovalDecision | ''>('');
  const [confirmingApprove, setConfirmingApprove] = useState(false);
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [editedText, setEditedText] = useState('');
  const [reason, setReason] = useState('');
  const [conflict, setConflict] = useState('');
  const [error, setError] = useState('');
  const [grantOnApprove, setGrantOnApprove] = useState(false);
  const [grantNote, setGrantNote] = useState('');

  const pending = approval.status === 'pending';
  const contentText = artifactText(approval.content ?? approval.new_value);
  const isExternal = approval.external_action || ['send_message', 'external_send', 'purchase', 'listing_publish'].includes(approval.kind);
  // 会话授权按注册工具名生效；审批载荷未提供工具名时不提供线程授权（后端 grants 会以 unknown_tool 拒绝动作动词）。
  const approvalRaw = approval as unknown as Record<string, unknown>;
  const actionRaw = (approvalRaw.action && typeof approvalRaw.action === 'object' ? approvalRaw.action : {}) as Record<string, unknown>;
  const grantToolName = String(approvalRaw.tool_name ?? actionRaw.tool_name ?? '');
  const impactText = [
    approval.target_label || approval.target_ref ? `对象：${approval.target_label || approval.target_ref}` : '',
    approval.authorization_scope || approval.scope_label ? `范围：${approval.authorization_scope || approval.scope_label}` : '',
    isExternal ? '对外动作，批准后执行并回传回执' : '站内写入，批准后执行并回传回执',
  ].filter(Boolean).join(' · ');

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
      if (decision === 'approve' && grantOnApprove && threadId && grantToolName) {
        try {
          await createGrant(threadId, grantToolName, approval.authorization_scope || approval.scope_label);
          setGrantNote(`已授权本线程工具 ${grantToolName}，可在右侧「授权」中撤销。`);
        } catch (grantErr) {
          console.warn('[workbench] grant failed:', grantErr);
          setGrantNote('批准已生效，但会话授权未创建成功；后续同类动作仍会逐次请你批准。');
        }
      }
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

  const onCardKeyDown = (e: React.KeyboardEvent) => {
    if (!pending || editing || rejecting || confirmingApprove) return;
    const tag = (e.target as HTMLElement).tagName;
    if (tag === 'TEXTAREA' || tag === 'INPUT' || tag === 'SELECT') return;
    if (e.key.toLowerCase() === 'y') { e.preventDefault(); setConfirmingApprove(true); }
    if (e.key.toLowerCase() === 'n') { e.preventDefault(); setRejecting(true); }
    if (e.key.toLowerCase() === 'e') { e.preventDefault(); setEditedText(contentText); setEditing(true); }
  };

  return (
    <article
      className="bx-card p-5 transition-shadow focus-within:shadow-md"
      aria-label={`待批准：${approval.title}`}
      tabIndex={pending ? 0 : undefined}
      onKeyDown={onCardKeyDown}
    >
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
            <ShieldAlert className="h-4 w-4 text-warning" />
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
          <p className="mt-1 text-xs text-muted-foreground">影响范围：{impactText}</p>
        </div>
      </div>

      {!compact && (
        <div className="mt-3 space-y-3">
          {(approval.old_value !== undefined || approval.new_value !== undefined) && (
            <ValueDiff oldValue={approval.old_value} newValue={approval.new_value} />
          )}
          {approval.old_value === undefined && approval.new_value === undefined && contentText && (
            <div className="max-h-72 overflow-auto rounded-xl border p-3">
              <SafeMarkdown text={contentText} />
            </div>
          )}
          <p className="text-xs leading-5 text-muted-foreground">
            批准只确认这份具体内容（版本 v{approval.artifact_version ?? '—'}）无误；{isExternal ? '对外执行是独立一步，批准后系统才会按授权范围执行并回传回执，不会扩大范围。' : '站内写入将在批准后执行并回传回执。'}
          </p>
        </div>
      )}

      {conflict && (
        <div className="mt-3 rounded-xl border border-danger-border bg-danger-subtle p-4 text-sm" role="alert">
          <p className="font-medium text-destructive">内容已变化，需要重新确认</p>
          <p className="mt-1 text-muted-foreground">{conflict}</p>
          {onRefresh && <Button size="sm" variant="outline" className="mt-2" onClick={onRefresh}><RefreshCw /> 查看最新内容</Button>}
        </div>
      )}
      {error && <p className="mt-3 text-sm text-destructive" role="alert">{error}</p>}
      {grantNote && <p className="mt-3 text-sm text-success" role="status">{grantNote}</p>}

      {pending && !editing && !rejecting && !confirmingApprove && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => setConfirmingApprove(true)}><Check /> 批准内容 <kbd className="rounded bg-primary-foreground/20 px-1 text-[10px]">Y</kbd></Button>
          <Button size="sm" variant="outline" onClick={() => { setEditedText(contentText); setEditing(true); }}><Pencil /> 编辑后批准 <kbd className="rounded bg-muted px-1 text-[10px]">E</kbd></Button>
          <Button size="sm" variant="destructive" onClick={() => setRejecting(true)}><X /> 驳回 <kbd className="rounded bg-destructive-foreground/20 px-1 text-[10px]">N</kbd></Button>
          <span className="text-[11px] text-muted-foreground">聚焦卡片后可用键盘 Y / E / N</span>
        </div>
      )}

      {pending && confirmingApprove && (
        <div className="mt-3 space-y-2 rounded-xl border border-warning-border bg-warning-subtle/60 p-4 text-sm" role="group" aria-label="确认批准">
          <p className="font-medium">第一步：批准这份内容</p>
          <p className="leading-6 text-muted-foreground">
            批准后{isExternal ? '系统将执行对外动作（发送/采购/上架以动作对象为准）并回传回执；执行范围严格限于上方授权范围。' : '系统将把内容写入站内草稿/工单并回传回执。'}
            内容或业务数据若在此后变化，本次批准自动失效，需要重新确认。
          </p>
          {threadId && (
            <div>
              <p className="text-sm font-medium">批准范围</p>
              <div className="mt-1.5 flex rounded-lg border bg-background p-0.5" role="group" aria-label="批准范围">
                <button
                  type="button"
                  aria-pressed={!grantOnApprove}
                  onClick={() => setGrantOnApprove(false)}
                  className={`flex-1 rounded-md px-3 py-1.5 text-sm transition-colors ${!grantOnApprove ? 'bg-muted font-medium' : 'text-muted-foreground hover:text-foreground'}`}
                >
                  仅本次
                </button>
                <button
                  type="button"
                  aria-pressed={grantOnApprove}
                  disabled={!grantToolName}
                  title={grantToolName ? undefined : '该审批未提供可授权的工具名'}
                  onClick={() => setGrantOnApprove(true)}
                  className={`flex-1 rounded-md px-3 py-1.5 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${grantOnApprove ? 'bg-muted font-medium' : 'text-muted-foreground hover:text-foreground'}`}
                >
                  本线程同类工具
                </button>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                {!grantToolName
                  ? '该审批未提供可授权的工具名，本次只能逐次批准；后续同类动作仍会逐次请你批准。'
                  : grantOnApprove
                    ? <>后续同类工具（<span className="font-mono">{grantToolName}</span>）不再逐次询问，可随时在右侧「授权」撤销；执行仍回传回执。</>
                    : '只批准这一次，后续同类动作仍逐次请你批准。'}
              </p>
            </div>
          )}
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
