// 成果中心：已交付成果聚合（数据来自 workspace.delivered + 各运行产物）。
import { useCallback, useEffect, useState } from 'react';
import { FileOutput, Loader2, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { friendlyError, getWorkspace, listArtifacts } from '../../api';
import type { AgentArtifact } from '../../types';
import ArtifactPreview from './ArtifactPreview';
import { RunListItemRow } from './RunList';

interface DeliveredArtifact { runId: string; goal: string; artifact: AgentArtifact }

export default function AgentResults({ onOpenRun }: { onOpenRun: (runId: string) => void }) {
  const [items, setItems] = useState<DeliveredArtifact[]>([]);
  const [runs, setRuns] = useState<Awaited<ReturnType<typeof getWorkspace>>['delivered']>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const ws = await getWorkspace();
      setRuns(ws.delivered);
      const collected: DeliveredArtifact[] = [];
      for (const run of ws.delivered.slice(0, 12)) {
        try {
          const result = await listArtifacts(run.run_id);
          for (const artifact of result.items) collected.push({ runId: run.run_id, goal: run.goal, artifact });
        } catch {
          // 单个运行产物拉取失败不阻塞其余成果。
        }
      }
      setItems(collected);
    } catch (err) {
      setError(friendlyError(err, '成果加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="page-shell space-y-8">
      <div className="flex items-center justify-between gap-2">
        <h1 className="flex items-center gap-2 text-display font-bold"><FileOutput className="h-6 w-6 text-primary" /> 成果中心</h1>
        <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? 'animate-spin' : ''} /> 刷新
        </Button>
      </div>
      {loading && !items.length && !runs.length ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> 正在汇总已交付成果…</p>
      ) : error ? (
        <div className="rounded-2xl border border-danger-border bg-danger-subtle p-5 text-sm" role="alert">
          <p className="text-destructive">{error}</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void load()}>重试</Button>
        </div>
      ) : !items.length && !runs.length ? (
        <EmptyState title="暂无已交付成果" description="任务完成并交付报告、草稿或方案后，成果会出现在这里，可预览、对比版本并下载。" />
      ) : (
        <>
          {items.length > 0 && (
            <div className="grid gap-6 xl:grid-cols-2">
              {items.map(({ runId, goal, artifact }) => (
                <Card key={`${runId}-${artifact.artifact_id}@${artifact.version}`}>
                  <CardContent className="space-y-3 p-6">
                    <p className="truncate text-xs text-muted-foreground">来自任务：{goal}</p>
                    <ArtifactPreview artifact={artifact} versions={items.filter((i) => i.artifact.artifact_id === artifact.artifact_id).map((i) => i.artifact)} />
                    <Button variant="link" size="sm" className="px-0" onClick={() => onOpenRun(runId)}>进入运行现场查看证据与回执</Button>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
          {runs.length > 0 && (
            <section aria-label="已交付任务">
              <h2 className="mb-2 text-sm font-medium">已交付任务</h2>
              <ul className="space-y-3">
                {runs.map((run) => <RunListItemRow key={run.run_id} item={run} onOpenRun={onOpenRun} />)}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}
