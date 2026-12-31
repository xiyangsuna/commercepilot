// 运行记录（Agent-first 收敛）：统一运行列表 + 每日简报。
// 运行详情统一进入运行现场，不再维护第二套回放视图。
import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api, friendlyError } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState, PageShell, SectionCard, toast } from './shared';
import RunList from './agent/RunList';

const SENSITIVE_LINE_TERMS = ['公祭日', '南京大屠杀', '政治', '军事', '战争', '台湾', '香港', '新疆', '西藏', '宗教'];

function filterReport(markdown: string): string {
  return markdown.split('\n').filter((line) => !SENSITIVE_LINE_TERMS.some((term) => line.includes(term))).join('\n');
}

export default function RunsPanel({ refreshKey, onOpenRun }: {
  refreshKey: number;
  onAnalysis?: (question: string) => void;
  onOpenRun?: (runId: string) => void;
}) {
  const [report, setReport] = useState<{ date: string; markdown: string } | null>(null);
  const [reportLoading, setReportLoading] = useState(false);

  const loadReport = async () => {
    setReportLoading(true);
    try {
      setReport(await api.dailyReport());
    } catch (err) {
      toast.error(friendlyError(err, '简报加载失败'));
    } finally {
      setReportLoading(false);
    }
  };

  return (
    <PageShell
      title="运行记录"
      kicker="RUNS"
      subtitle="统一运行列表：按执行中、等待人工、已完成、失败筛选；点击进入运行现场查看计划、证据与回执。"
      description="统一运行列表：按执行中、等待人工、已完成、失败筛选；点击进入运行现场查看计划、证据与回执。"
      breadcrumb={['CommercePilot', 'Agent', '运行记录']}
      workflow="筛选运行 → 进入运行现场 → 查看证据与结果"
    >
      <SectionCard title="统一运行列表" description="与工作台、待我处理共用同一运行口径，不再重复计数">
        <RunList onOpenRun={onOpenRun} refreshKey={refreshKey} />
      </SectionCard>

      <SectionCard title="每日简报" description="日报原文已过滤敏感话题行；经营结论请以经营复盘页为准" className="mt-8" extra={<Button variant="outline" size="sm" disabled={reportLoading} onClick={() => void loadReport()}><RefreshCw /> 拉取简报</Button>}>
        {report ? (
          <>
            <Badge variant="secondary" className="mb-3">{report.date}</Badge>
            <pre className="markdown-report max-h-[520px] overflow-auto rounded-lg border bg-muted/40 p-4 text-sm">{filterReport(report.markdown)}</pre>
          </>
        ) : <EmptyState title="尚未拉取简报" description="点击右上角「拉取简报」加载今日经营简报。" action={{ label: '拉取简报', onClick: () => void loadReport() }} />}
      </SectionCard>
    </PageShell>
  );
}
