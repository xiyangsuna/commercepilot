// 产物预览（方案 §5.2/§8.2）：完整预览 / 证据引用 / 版本对比 /
// 下载 / 业务深链。Markdown 经 SafeMarkdown 安全渲染。
import { useMemo, useState } from 'react';
import { diffLines } from 'diff';
import { Download, ExternalLink, FileOutput, GitCompareArrows } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { AgentArtifact, AgentEvidence, BusinessRef } from '../../types';
import SafeMarkdown, { safeHref } from './SafeMarkdown';
import { ApprovalStatusBadge, ExecutionStatusBadge, artifactKindLabel, fmtDateTime, shortHash } from './statusMeta';

export function artifactText(content: unknown): string {
  if (typeof content === 'string') return content;
  if (content && typeof content === 'object') {
    const obj = content as Record<string, unknown>;
    const md = obj.markdown ?? obj.content ?? obj.text ?? obj.body;
    if (typeof md === 'string' && md.trim()) return md;
    const summary = typeof obj.summary === 'string' ? obj.summary : '';
    const rest = JSON.stringify(obj, null, 2);
    return summary ? `${summary}\n\n\`\`\`\n${rest}\n\`\`\`` : `\`\`\`\n${rest}\n\`\`\``;
  }
  return '';
}

function businessLink(ref: AgentArtifact['business_ref']): { label: string; href: string; external: boolean } | null {
  if (!ref) return null;
  if (typeof ref === 'string') {
    const href = safeHref(ref);
    return href ? { label: '打开业务对象', href, external: !href.startsWith('#') } : null;
  }
  const obj = ref as BusinessRef;
  if (obj.route) return { label: obj.label || '打开业务页', href: `#${obj.route.replace(/^#/, '')}`, external: false };
  if (obj.url) {
    const href = safeHref(obj.url);
    return href ? { label: obj.label || '打开业务对象', href, external: true } : null;
  }
  return null;
}

function downloadArtifact(artifact: AgentArtifact) {
  const text = artifactText(artifact.content) || artifact.summary || '';
  const isMd = typeof artifact.content === 'string' || (artifact.content != null && typeof artifact.content === 'object');
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${artifactKindLabel(artifact.kind)}-v${artifact.version}${isMd ? '.md' : '.txt'}`;
  a.click();
  URL.revokeObjectURL(url);
}

function VersionDiff({ a, b }: { a: AgentArtifact; b: AgentArtifact }) {
  const parts = useMemo(() => diffLines(artifactText(a.content), artifactText(b.content)), [a, b]);
  if (!parts.some((p) => p.added || p.removed)) {
    return <p className="text-sm text-muted-foreground">两个版本内容一致。</p>;
  }
  return (
    <div className="max-h-96 overflow-auto rounded-xl border text-xs leading-5" role="region" aria-label="版本差异">
      {parts.map((part, i) => (
        <pre key={i} className={`whitespace-pre-wrap px-3 py-1 ${part.added ? 'bg-success-subtle text-success' : part.removed ? 'bg-danger-subtle text-danger-foreground-deep line-through' : 'text-muted-foreground'}`}>
          {(part.added ? '+ ' : part.removed ? '- ' : '  ') + part.value.replace(/\n$/, '')}
        </pre>
      ))}
    </div>
  );
}

export default function ArtifactPreview({ artifact, versions, evidenceById, onOpenRun }: {
  artifact: AgentArtifact;
  /** 同一成果的其他版本（用于版本对比），不含当前版本也可。 */
  versions?: AgentArtifact[];
  evidenceById?: Map<string, AgentEvidence>;
  onOpenRun?: (runId: string) => void;
}) {
  const [compareId, setCompareId] = useState<string>('');
  const allVersions = useMemo(() => {
    const map = new Map<string, AgentArtifact>();
    for (const v of versions ?? []) map.set(`${v.artifact_id}@${v.version}`, v);
    map.set(`${artifact.artifact_id}@${artifact.version}`, artifact);
    return [...map.values()].sort((a, b) => b.version - a.version);
  }, [artifact, versions]);
  const compareTarget = allVersions.find((v) => `${v.artifact_id}@${v.version}` === compareId && v.version !== artifact.version);
  const link = businessLink(artifact.business_ref);
  const text = artifactText(artifact.content);
  const receipt = artifact.receipt;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex items-center gap-1.5 font-medium"><FileOutput className="h-4 w-4" />{artifact.title || artifactKindLabel(artifact.kind)}</span>
        <Badge variant="outline">v{artifact.version}</Badge>
        <ApprovalStatusBadge status={artifact.approval_status} />
        <ExecutionStatusBadge status={artifact.execution_status} />
        <span className="ml-auto flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => downloadArtifact(artifact)}><Download /> 下载</Button>
          {link && (
            <Button variant="outline" size="sm" asChild>
              <a href={link.href} {...(link.external ? { target: '_blank', rel: 'noreferrer noopener' } : {})}>
                <ExternalLink /> {link.label}
              </a>
            </Button>
          )}
        </span>
      </div>
      <p className="flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
        <span>内容校验：{shortHash(artifact.content_hash)}</span>
        <span>生成：{fmtDateTime(artifact.created_at)}</span>
        {artifact.updated_at && <span>更新：{fmtDateTime(artifact.updated_at)}</span>}
      </p>

      {artifact.summary && artifact.summary !== text && (
        <p className="rounded-xl border bg-muted/40 p-4 text-sm leading-6">{artifact.summary}</p>
      )}
      {text ? (
        <div className="max-h-[480px] overflow-auto rounded-xl border p-3">
          <SafeMarkdown text={text} />
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">该成果暂无可预览正文（可能仅包含结构化字段或尚未生成）。</p>
      )}

      {(artifact.evidence_ids?.length ?? 0) > 0 && (
        <div>
          <p className="text-sm font-medium">证据引用</p>
          <ul className="mt-1 space-y-1">
            {artifact.evidence_ids!.map((id) => {
              const ev = evidenceById?.get(id);
              return (
                <li key={id} className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <Badge variant="outline" className="text-[11px]">{id}</Badge>
                  {ev ? <span>{ev.source} · {fmtDateTime(ev.fetched_at)}{ev.summary ? ` · ${ev.summary}` : ''}</span> : <span>证据详情见证据区</span>}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {allVersions.length > 1 && (
        <div className="space-y-2">
          <label className="flex flex-wrap items-center gap-2 text-sm">
            <GitCompareArrows className="h-4 w-4" /> 与其他版本对比
            <Select value={compareId} onValueChange={setCompareId}>
              <SelectTrigger className="w-44" aria-label="选择对比版本"><SelectValue placeholder="选择版本" /></SelectTrigger>
              <SelectContent>
                {allVersions.filter((v) => v.version !== artifact.version).map((v) => (
                  <SelectItem key={`${v.artifact_id}@${v.version}`} value={`${v.artifact_id}@${v.version}`}>v{v.version}（{fmtDateTime(v.created_at)}）</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          {compareTarget && <VersionDiff a={compareTarget} b={artifact} />}
        </div>
      )}

      {receipt && (
        <div className="rounded-xl border border-success-border bg-success-subtle/60 p-4 text-sm">
          <p className="font-medium text-success">业务回执</p>
          <p className="mt-1 leading-6 text-success/80">
            {typeof receipt.summary === 'string' ? receipt.summary : '动作已执行并收到业务回执。'}
            {typeof receipt.ref_id === 'string' && ` 回执对象：${receipt.ref_id}`}
          </p>
          {onOpenRun && typeof receipt.run_id === 'string' && (
            <Button variant="link" size="sm" className="px-0" onClick={() => onOpenRun(receipt.run_id as string)}>查看执行运行</Button>
          )}
        </div>
      )}
      {artifact.execution_status === 'unknown' && (
        <p className="rounded-xl border border-danger-border bg-danger-subtle p-4 text-sm text-danger-foreground-deep" role="alert">
          该动作已提交但未收到回执，结果未知。系统不会自动重发，请先核对业务对象当前状态。
        </p>
      )}
    </div>
  );
}
