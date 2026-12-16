// 进行中任务（Agent-first 收敛）：统一运行列表的执行中视图，
// 数据来自 listRuns；点击进入运行现场。旧团队运行接口保留兜底。
import { useCallback, useEffect, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useLiveEvent } from '../live/hooks';
import { Loader2 } from 'lucide-react';
import { Badge } from './ui/badge';
import { api, listRuns } from '../api';
import { ACTIVE_RUN_STATUSES } from './agent/RunList';
import { roleLabel } from './agent/PlanView';

interface RunningItem {
  id: string;
  title: string;
  agent: string;
  stage: string;
  elapsedSeconds: number | null;
}

export default function RunningTasks({ compact = false, onOpenRun }: {
  compact?: boolean;
  onOpenRun?: (runId: string) => void;
}) {
  const [tasks, setTasks] = useState<RunningItem[]>([]);
  const [newIds, setNewIds] = useState<Set<string>>(new Set());
  const prevIds = useRef<Set<string>>(new Set());
  const parentRef = useRef<HTMLUListElement>(null);
  const virtualizer = useVirtualizer({ count: tasks.length, getScrollElement: () => parentRef.current, estimateSize: () => 30, overscan: 4 });

  const apply = useCallback((next: RunningItem[]) => {
    const ids = new Set(next.map((x) => x.id));
    setNewIds(new Set([...ids].filter((id) => !prevIds.current.has(id))));
    prevIds.current = ids;
    setTasks(next);
  }, []);

  const load = useCallback(async () => {
    try {
      const { items } = await listRuns({ limit: 50 });
      apply(items
        .filter((i) => ACTIVE_RUN_STATUSES.includes(i.run_status))
        .map((i) => ({
          id: i.run_id,
          title: i.goal,
          agent: i.current_role ?? '',
          stage: i.current_step ?? '',
          elapsedSeconds: i.created_at ? Math.max(0, Math.floor((Date.now() - new Date(i.created_at).getTime()) / 1000)) : null,
        })));
      return;
    } catch {
      // 统一服务不可用：兜底旧接口。
    }
    try {
      const r = await api.teamRunning();
      apply(r.tasks.map((t) => ({
        id: t.id,
        title: t.title,
        agent: t.agent,
        stage: t.current_stage,
        elapsedSeconds: t.elapsed_ms == null ? null : Math.floor(t.elapsed_ms / 1000),
      })));
    } catch {
      setTasks([]);
    }
  }, [apply]);

  useEffect(() => { void load(); }, [load]);
  useLiveEvent('tasks.changed', () => { void load(); });
  useLiveEvent('agent.progress', () => { void load(); });
  useLiveEvent('loop.round', () => { void load(); });

  if (!tasks.length) return null;

  const visible = tasks.length > 8 ? virtualizer.getVirtualItems().map((vi) => tasks[vi.index]) : tasks;

  return (
    <div className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2.5">
      <p className="flex items-center gap-2 text-sm font-medium">
        <Loader2 className="h-4 w-4 animate-spin text-primary" /> 正在执行 {tasks.length}
      </p>
      <ul ref={parentRef} className={`${compact ? 'mt-1.5 space-y-1' : 'mt-2 space-y-2'} ${tasks.length > 8 ? 'max-h-64 overflow-auto' : ''}`}>
        {visible.map((t) => (
          <li key={t.id} className={`flex flex-wrap items-center gap-2 text-sm ${newIds.has(t.id) ? 'live-row-new' : ''}`}>
            <Badge variant="secondary">{t.agent ? roleLabel(t.agent) : 'Agent'}</Badge>
            {onOpenRun ? (
              <button type="button" className="font-medium text-primary hover:underline" onClick={() => onOpenRun(t.id)}>{t.title}</button>
            ) : (
              <span className="font-medium">{t.title}</span>
            )}
            {t.stage && <span className="text-muted-foreground">正在：{t.stage}</span>}
            {t.elapsedSeconds != null && <span className="text-xs tabular-nums text-muted-foreground">已耗时 {t.elapsedSeconds}s</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}
