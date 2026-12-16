import { useEffect, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { API_BASE } from '../api';
import { SectionCard, fmtTime } from './shared';

/**
 * 运营端自我更新摘要卡（线 B）：只看结果——本期新增能力一句话。
 * 治理细节（提案/审批/沙箱）在管理后台「自我更新」页。
 */
interface Summary {
  recent_capabilities: { repo: string; capability: string; integrated_at: string }[];
  last_scout_at?: string | null;
  pending_proposals: number;
}

export default function SelfUpdateSummaryCard() {
  const [summary, setSummary] = useState<Summary | null>(null);

  useEffect(() => {
    let cancelled = false;
    void fetch(`${API_BASE}/api/self-update/summary`, { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { if (!cancelled && data) setSummary(data as Summary); })
      .catch(() => { /* 摘要卡静默降级，不打扰运营主流程 */ });
    return () => { cancelled = true; };
  }, []);

  if (!summary || summary.recent_capabilities.length === 0) return null;

  return (
    <SectionCard
      title={<span className="inline-flex items-center gap-2"><Sparkles className="h-4 w-4" /> 本期新增能力</span>}
      description={summary.last_scout_at
        ? `系统定期侦察成熟开源工具并经沙箱验证后集成，最近侦察 ${fmtTime(summary.last_scout_at)}`
        : '系统定期侦察成熟开源工具并经沙箱验证后集成'}
    >
      <ul className="space-y-1 text-sm">
        {summary.recent_capabilities.map((c) => (
          <li key={c.repo} className="flex flex-wrap gap-2">
            <span>{c.capability}</span>
            <span className="text-muted-foreground">{fmtTime(c.integrated_at)}</span>
          </li>
        ))}
      </ul>
      {summary.pending_proposals > 0 && (
        <p className="mt-2 text-sm text-muted-foreground">
          另有 {summary.pending_proposals} 个工具集成提案等待管理员审批。
        </p>
      )}
    </SectionCard>
  );
}
