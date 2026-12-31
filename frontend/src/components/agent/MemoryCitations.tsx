// 记忆引用徽标（线6，独立组件，最小侵入）：计划/结论引用商家记忆时展示出处。
// 记忆是上下文不是证据：徽标文案明示，点开看出处线程与时间。
import { useState } from 'react';
import { Brain, ChevronDown, ChevronUp, TriangleAlert } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { fmtDateTime } from './statusMeta';
import type { MemoryCitation, MemoryConflict } from '../../api';

export function MemoryCitationBadge({ citation }: { citation: MemoryCitation }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="inline-flex flex-col gap-1">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1 rounded-full border border-info-border bg-accent px-1.5 py-0.5 text-[11px] font-medium text-accent-foreground hover:bg-accent"
        title="商家长期记忆引用（上下文，非业务证据）"
      >
        <Brain className="h-3 w-3" />
        记忆·{citation.category_label}
        {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
      </button>
      {open && (
        <span className="block max-w-[320px] rounded-md border border-info-border bg-accent/60 p-2 text-[11px] leading-relaxed text-accent-foreground">
          {citation.content}
          <span className="mt-1 block text-accent-foreground/80">
            出处：{citation.source_thread_id ? `线程 ${citation.source_thread_id.slice(0, 12)}…` : '运营端录入'}
            {' · '}{fmtDateTime(citation.created_at)}
            {citation.basis ? ` · ${citation.basis}` : ''}
          </span>
          <span className="block text-accent-foreground/70">记忆为上下文引用，结论证据仍需真实数据源。</span>
        </span>
      )}
    </span>
  );
}

export default function MemoryCitations({ citations, conflicts }: { citations: MemoryCitation[]; conflicts?: MemoryConflict[] }) {
  if (!citations.length && !(conflicts?.length)) return null;
  return (
    <div className="space-y-2">
      {citations.length > 0 && (
        <div className="flex flex-wrap items-start gap-1.5">
          <span className="text-xs font-medium text-muted-foreground">本轮引用记忆</span>
          {citations.map((c) => <MemoryCitationBadge key={c.memory_id} citation={c} />)}
        </div>
      )}
      {(conflicts ?? []).map((cf, i) => (
        <p key={i} className="flex items-start gap-1.5 rounded-md border border-warning-border bg-warning-subtle/70 p-2 text-xs text-warning-foreground-deep">
          <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>记忆冲突：旧「{cf.old_content}」（{fmtDateTime(cf.old_created_at)}）已被新「{cf.new_content}」（{fmtDateTime(cf.new_created_at)}）取代，{cf.resolution}。</span>
        </p>
      ))}
      <Badge variant="outline" className="text-[10px]">记忆引用带来源与时间 · 非证据来源</Badge>
    </div>
  );
}
