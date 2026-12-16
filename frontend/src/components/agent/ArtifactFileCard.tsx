// 成果文件卡（Codex 式）：文件名 / 类型 / 版本 / 状态 + 打开预览。
// 预览复用 ArtifactPreview（安全 Markdown、版本对比、下载、回执）。
import { useState } from 'react';
import { Download, Eye, FileText } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import type { AgentArtifact, AgentEvidence } from '../../types';
import ArtifactPreview, { artifactText } from './ArtifactPreview';
import { ApprovalStatusBadge, ExecutionStatusBadge, artifactKindLabel, fmtDateTime } from './statusMeta';

export function artifactFileName(artifact: AgentArtifact): string {
  const base = (artifact.title || artifactKindLabel(artifact.kind)).replace(/[\\/:*?"<>|]/g, ' ').trim() || artifactKindLabel(artifact.kind);
  return `${base}-v${artifact.version}.md`;
}

function download(artifact: AgentArtifact) {
  const text = artifactText(artifact.content) || artifact.summary || '';
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = artifactFileName(artifact);
  a.click();
  URL.revokeObjectURL(url);
}

export default function ArtifactFileCard({ artifact, versions, evidenceById, onOpenRun }: {
  artifact: AgentArtifact;
  versions?: AgentArtifact[];
  evidenceById?: Map<string, AgentEvidence>;
  onOpenRun?: (runId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const charCount = artifactText(artifact.content).length;

  return (
    <>
      <div className="flex items-center gap-3 rounded-xl border bg-card p-3" aria-label={`成果文件：${artifactFileName(artifact)}`}>
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-muted text-muted-foreground" aria-hidden>
          <FileText className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium">{artifactFileName(artifact)}</p>
          <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
            <Badge variant="secondary" className="text-[11px]">{artifactKindLabel(artifact.kind)}</Badge>
            <span>{fmtDateTime(artifact.updated_at ?? artifact.created_at)}</span>
            {charCount > 0 && <span>· {charCount.toLocaleString('zh-CN')} 字</span>}
            {(artifact.evidence_ids?.length ?? 0) > 0 && <span>· 引用证据 {artifact.evidence_ids!.length} 条</span>}
          </p>
          <p className="mt-1 flex flex-wrap gap-1.5">
            <ApprovalStatusBadge status={artifact.approval_status} />
            <ExecutionStatusBadge status={artifact.execution_status} />
          </p>
        </div>
        <span className="flex shrink-0 gap-1.5">
          <Button size="sm" variant="outline" onClick={() => setOpen(true)}><Eye /> 预览</Button>
          <Button size="sm" variant="ghost" onClick={() => download(artifact)} aria-label={`下载 ${artifactFileName(artifact)}`}><Download /></Button>
        </span>
      </div>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle className="text-base">{artifactFileName(artifact)}</SheetTitle>
          </SheetHeader>
          <div className="mt-4">
            <ArtifactPreview artifact={artifact} versions={versions} evidenceById={evidenceById} onOpenRun={onOpenRun} />
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
