// 统一运行列表（方案 §5.3）：RunningTasks / MyRuns / RunsPanel 收敛于此，
// 数据统一来自 listRuns，不再各组件自创查询模型与计数口径。
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Eye, Loader2, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { friendlyError, listRuns } from '../../api';
import { useLiveEvent } from '../../live/hooks';
import type { AgentRunListItem, RunStatus } from '../../types';
import { FourStatusBadges, domainLabel, fmtDateTime } from './statusMeta';
import { roleLabel } from './PlanView';

export const ACTIVE_RUN_STATUSES: RunStatus[] = ['queued', 'planning', 'running', 'pausing', 'cancelling'];
export const WAITING_RUN_STATUSES: RunStatus[] = ['waiting_input', 'waiting_approval'];

export type RunFilter = 'all' | 'active' | 'waiting' | 'completed' | 'failed';

export function filterRuns(items: AgentRunListItem[], filter: RunFilter): AgentRunListItem[] {
  switch (filter) {
    case 'active': return items.filter((i) => ACTIVE_RUN_STATUSES.includes(i.run_status));
    case 'waiting': return items.filter((i) => WAITING_RUN_STATUSES.includes(i.run_status) || i.run_status === 'paused');
    case 'completed': return items.filter((i) => i.run_status === 'completed');
    case 'failed': return items.filter((i) => ['failed', 'interrupted', 'cancelled'].includes(i.run_status));
    default: return items;
  }
}

export function RunListItemRow({ item, onOpenRun }: { item: AgentRunListItem; onOpenRun?: (runId: string) => void }) {
  return (
    <li className="rounded-lg border p-3">
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
            <span className="min-w-0 truncate">{item.goal}</span>
            {item.domain && <Badge variant="secondary" className="text-[11px]">{domainLabel(item.domain)}</Badge>}
          </p>
          <p className="mt-1.5"><FourStatusBadges runStatus={item.run_status} resultQuality={item.result_quality} approvalStatus={item.approval_status} executionStatus={item.execution_status} /></p>
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
            <span>更新：{fmtDateTime(item.updated_at ?? item.created_at)}</span>
            {item.current_role && <span>当前角色：{roleLabel(item.current_role)}</span>}
            {item.current_step && <span>当前步骤：{item.current_step}</span>}
            {item.artifact_count != null && <span>成果 {item.artifact_count} 份</span>}
          </p>
        </div>
        {onOpenRun && (
          <Button size="sm" variant="outline" onClick={() => onOpenRun(item.run_id)}>
            <Eye /> 进入运行现场
          </Button>
        )}
      </div>
    </li>
  );
}

export default function RunList({ onOpenRun, initialFilter = 'all', limit = 50, compact = false, refreshKey = 0 }: {
  onOpenRun?: (runId: string) => void;
  initialFilter?: RunFilter;
  limit?: number;
  compact?: boolean;
  refreshKey?: number;
}) {
  const [items, setItems] = useState<AgentRunListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<RunFilter>(initialFilter);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await listRuns({ limit });
      setItems(result.items);
    } catch (err) {
      setError(friendlyError(err, '运行列表加载失败'));
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [limit]);

  useEffect(() => { void load(); }, [load, refreshKey]);
  useLiveEvent('agent.progress', () => { void load(); });
  useLiveEvent('tasks.changed', () => { void load(); });

  const visible = useMemo(() => filterRuns(items, filter), [items, filter]);
  const counts = useMemo(() => ({
    all: items.length,
    active: filterRuns(items, 'active').length,
    waiting: filterRuns(items, 'waiting').length,
    completed: filterRuns(items, 'completed').length,
    failed: filterRuns(items, 'failed').length,
  }), [items]);

  const FILTERS: { key: RunFilter; label: string }[] = [
    { key: 'all', label: `全部 ${counts.all}` },
    { key: 'active', label: `执行中 ${counts.active}` },
    { key: 'waiting', label: `等待人工 ${counts.waiting}` },
    { key: 'completed', label: `已完成 ${counts.completed}` },
    { key: 'failed', label: `失败/中断 ${counts.failed}` },
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {!compact && FILTERS.map((f) => (
          <Button key={f.key} size="sm" variant={filter === f.key ? 'default' : 'outline'} onClick={() => setFilter(f.key)} aria-pressed={filter === f.key}>
            {f.label}
          </Button>
        ))}
        <Button size="sm" variant="ghost" className="ml-auto" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? 'animate-spin' : ''} /> 刷新
        </Button>
      </div>
      {loading && !items.length ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> 正在加载运行列表…</p>
      ) : error ? (
        <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm" role="alert">
          <p className="text-destructive">{error}</p>
          <p className="mt-1 text-muted-foreground">统一运行服务暂时不可用时，这里保持真实空状态，不展示模拟运行。</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void load()}>重试</Button>
        </div>
      ) : !visible.length ? (
        <EmptyState title="暂无运行" description="在 Agent 工作台交代一个经营目标后，运行会按真实状态出现在这里。" compact />
      ) : (
        <ul className="space-y-2">
          {visible.map((item) => <RunListItemRow key={item.run_id} item={item} onOpenRun={onOpenRun} />)}
        </ul>
      )}
    </div>
  );
}
