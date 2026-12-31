// 我的运行（Agent-first 收敛）：统一运行列表 + 历史选品结论回填查询。
// 运行详情统一进入运行现场，不再维护第二套回放视图。
import { useState } from 'react';
import { ListChecks, Search } from 'lucide-react';
import { api, friendlyError } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EmptyState, PageShell, SectionCard, StatusBadge, money } from './shared';
import RunList from './agent/RunList';

interface HistoryCase {
  case_id: string;
  verdict: string | null;
  created_at: string | null;
  outcome_status: string;
  conclusion_excerpt: string;
  outcome: { actual_gross_profit: number | null; listed: boolean | null } | null;
}

interface HistoryResult {
  status: string;
  matched_count: number;
  pending_count: number;
  hit_count: number;
  miss_count: number;
  hit_rate: number | null;
  badge: { label: string; tone: string; detail: string };
  cases: HistoryCase[];
}

const OUTCOME_BADGES: Record<string, { label: string; variant: 'success' | 'danger' | 'warning' | 'info' | 'muted' }> = {
  hit: { label: '命中', variant: 'success' },
  miss: { label: '未命中', variant: 'danger' },
  pending_outcome: { label: '待回填', variant: 'warning' },
  filled_no_profit: { label: '已回填未记毛利', variant: 'warning' },
  filled_non_go: { label: '已回填（非 go）', variant: 'info' },
};

export default function MyRuns({ onGoToday, onOpenRun }: {
  onAnalysis?: (question: string) => void;
  onGoToday?: () => void;
  onOpenRun?: (runId: string) => void;
}) {
  const [keyword, setKeyword] = useState('');
  const [history, setHistory] = useState<HistoryResult | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');

  const queryHistory = async () => {
    const kw = keyword.trim();
    if (kw.length < 2) {
      setHistoryError('关键词至少 2 个字');
      return;
    }
    setHistoryLoading(true);
    setHistoryError('');
    try {
      const result = await api.selectionDeepHistory(kw);
      setHistory(result as unknown as HistoryResult);
    } catch (err) {
      setHistoryError(friendlyError(err, '历史结论查询失败'));
      setHistory(null);
    } finally {
      setHistoryLoading(false);
    }
  };

  return (
    <PageShell
      title="我的运行"
      kicker="MY RUNS"
      subtitle="统一运行列表：回看你发起的任务运行，点击进入运行现场查看计划、证据与回执；待处理事项在「待我处理」集中处理。"
      description="统一运行列表：回看你发起的任务运行，点击进入运行现场查看计划、证据与回执；待处理事项在「待我处理」集中处理。"
      breadcrumb={['Agent', '我的运行']}
      workflow="筛选运行 → 进入运行现场 → 查看证据与结果"
    >
      <Alert variant="info">
        <ListChecks className="h-4 w-4" />
        <AlertTitle>审批与补充在运行现场完成</AlertTitle>
        <AlertDescription>
          本页只做列表入口；批准、驳回与补充信息请进入对应运行现场，或到「待我处理」集中处理。
          {onGoToday && <Button size="sm" className="ml-2" onClick={onGoToday}>去工作台</Button>}
        </AlertDescription>
      </Alert>

      <SectionCard title="统一运行列表" description="与工作台、成果中心共用同一运行口径" className="mt-8">
        <RunList onOpenRun={onOpenRun} />
      </SectionCard>

      <SectionCard title="历史选品结论" description="按关键词查询历史选品/分析结论的实际回填状态（命中口径与经营复盘一致：go 且回填实际毛利为正）" className="mt-8">
        <div className="flex flex-wrap gap-2">
          <Input className="w-[260px]" value={keyword} placeholder="关键词，如 宠物喂食器" onChange={(event) => setKeyword(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') void queryHistory(); }} aria-label="历史结论关键词" />
          <Button disabled={historyLoading} onClick={() => void queryHistory()}><Search /> {historyLoading ? '查询中…' : '查询历史结论'}</Button>
        </div>
        {historyError && <p className="mt-3 text-sm text-destructive">{historyError}</p>}
        {history && (
          <div className="mt-4 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={history.badge.tone === 'success' ? 'success' : history.badge.tone === 'warning' ? 'warning' : history.badge.tone === 'info' ? 'info' : 'muted'}>{history.badge.label}</Badge>
              <span className="text-sm text-muted-foreground">匹配 {history.matched_count} 条 · 命中 {history.hit_count} · 未命中 {history.miss_count} · 待回填 {history.pending_count}</span>
            </div>
            <p className="text-xs text-muted-foreground">{history.badge.detail}</p>
            {history.cases.length ? history.cases.slice(0, 8).map((item) => {
              const badge = OUTCOME_BADGES[item.outcome_status] ?? OUTCOME_BADGES.pending_outcome;
              return (
                <div key={item.case_id} className="flex flex-wrap items-center gap-2 border-b pb-2 last:border-0">
                  {item.verdict && <StatusBadge status={item.verdict} />}
                  <Badge variant={badge.variant}>{badge.label}</Badge>
                  <span className="text-sm">{item.conclusion_excerpt || '（无结论文本）'}</span>
                  {item.outcome?.actual_gross_profit != null && (
                    <span className="text-xs text-muted-foreground">实际毛利 {money(item.outcome.actual_gross_profit)}</span>
                  )}
                  <span className="text-xs text-muted-foreground">{item.created_at?.slice(0, 10) ?? ''}</span>
                </div>
              );
            }) : <EmptyState compact title="该关键词无历史结论" description="尚无历史选品/分析结论沉淀；完成一次选品或深度分析后，这里会显示结论与回填状态。" />}
            {history.pending_count > 0 && (
              <p className="text-sm">有 {history.pending_count} 条历史结论待回填，去经营复盘补实际毛利后命中率会自动更新。</p>
            )}
          </div>
        )}
      </SectionCard>
    </PageShell>
  );
}
