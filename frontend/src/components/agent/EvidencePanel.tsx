// 证据面板（方案 §8.2）：来源 / 数据时间 / 工具返回摘要 / 质量范围。
// 演示数据与真实来源明确分开标注；缺数据是业务信号，不与异常混淆。
import { Database, FileSearch, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import type { AgentEvidence } from '../../types';
import { domainLabel, fmtDateTime, shortHash } from './statusMeta';

export default function EvidencePanel({ evidence, total, loading, onLoadMore, onRefresh, highlightId }: {
  evidence: AgentEvidence[];
  total: number;
  loading?: boolean;
  onLoadMore?: () => void;
  onRefresh?: () => void;
  /** 对话流证据 chip 点击时高亮对应条目。 */
  highlightId?: string;
}) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-1.5 text-sm font-medium">
          <FileSearch className="h-4 w-4" /> 证据 {evidence.length}{total > evidence.length ? ` / ${total}` : ''} 条
        </p>
        {onRefresh && (
          <Button variant="ghost" size="sm" onClick={onRefresh} disabled={loading}>
            <RefreshCw className={loading ? 'animate-spin' : ''} /> 刷新
          </Button>
        )}
      </div>
      {!evidence.length ? (
        <EmptyState
          title="暂无证据"
          description="工具取证后，来源、数据时间与返回摘要会出现在这里。没有证据时系统不会给出经营结论。"
          compact
        />
      ) : (
        <ul className="space-y-2">
          {evidence.map((item) => (
            <li
              key={item.evidence_id}
              id={`evidence-${item.evidence_id}`}
              className={`rounded-lg border p-3 text-sm ${highlightId && item.evidence_id === highlightId ? 'border-primary ring-2 ring-primary/30' : ''}`}
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="flex items-center gap-1 font-medium"><Database className="h-3.5 w-3.5 text-muted-foreground" />{item.source}</span>
                {item.domain && <Badge variant="secondary" className="text-[11px]">{domainLabel(item.domain)}</Badge>}
                {item.is_demo
                  ? <Badge variant="danger" className="text-[11px]">演示数据</Badge>
                  : <Badge variant="success" className="text-[11px]">真实来源</Badge>}
                <span className="ml-auto text-xs text-muted-foreground">{fmtDateTime(item.fetched_at)}</span>
              </div>
              {item.summary && <p className="mt-1 leading-6 text-muted-foreground">{item.summary}</p>}
              <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
                {item.resource_ref && <span>对象：{item.resource_ref}</span>}
                {item.quality_scope && <span>适用范围：{item.quality_scope}</span>}
                {item.content_hash && <span>校验：{shortHash(item.content_hash)}</span>}
                {item.tool_call_id && <span>工具调用：{item.tool_call_id}</span>}
              </p>
            </li>
          ))}
        </ul>
      )}
      {onLoadMore && total > evidence.length && (
        <Button variant="outline" size="sm" className="w-full" onClick={onLoadMore} disabled={loading}>
          {loading ? '加载中…' : `加载更多（还有 ${total - evidence.length} 条）`}
        </Button>
      )}
    </div>
  );
}
