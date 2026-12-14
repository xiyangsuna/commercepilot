// 进行中任务实时流（refactor-framework P2-21）：团队中心与首页可见谁在调什么工具、已耗时。
import { useEffect, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useLiveEvent } from '../live/hooks';
import { Loader2 } from 'lucide-react';
import { Badge } from './ui/badge';
import { api } from '../api';

type Task = { kind: string; id: string; title: string; agent: string; current_stage: string; progress: string; started_at: string | null; elapsed_ms: number | null };

export default function RunningTasks({ compact = false }: { compact?: boolean }) {
  const [tasks, setTasks] = useState<Task[]>([]);

  const [newIds, setNewIds] = useState<Set<string>>(new Set());
  const prevIds = useRef<Set<string>>(new Set());
  const parentRef = useRef<HTMLUListElement>(null);
  const virtualizer = useVirtualizer({ count: tasks.length, getScrollElement: () => parentRef.current, estimateSize: () => 30, overscan: 4 });
  const load = () => {
    api.teamRunning()
      .then((r) => {
        const ids = new Set(r.tasks.map((x) => x.id));
        setNewIds(new Set([...ids].filter((id) => !prevIds.current.has(id))));
        prevIds.current = ids;
        setTasks(r.tasks);
      })
      .catch(() => setTasks([]));
  };
  useEffect(() => { load(); }, []);
  // SSE 实时驱动刷新（替代 5s 轮询）；任务/Agent/循环变化即更新。
  useLiveEvent('tasks.changed', load);
  useLiveEvent('agent.progress', load);
  useLiveEvent('loop.round', load);

  if (!tasks.length) return null;

  return (
    <div className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2.5">
      <p className="flex items-center gap-2 text-sm font-medium">
        <Loader2 className="h-4 w-4 animate-spin text-primary" /> 进行中任务 {tasks.length}
      </p>
      <ul ref={parentRef} className={`${compact ? 'mt-1.5 space-y-1' : 'mt-2 space-y-2'} ${tasks.length > 8 ? 'max-h-64 overflow-auto' : ''}`}>
        {(tasks.length > 8 ? virtualizer.getVirtualItems().map((vi) => tasks[vi.index]) : tasks).map((t) => (
          <li key={t.id} className={`flex flex-wrap items-center gap-2 text-sm ${newIds.has(t.id) ? 'live-row-new' : ''}`}>
            <Badge variant="secondary">{t.agent || 'Agent'}</Badge>
            <span className="font-medium">{t.title}</span>
            {t.current_stage && <span className="text-muted-foreground">正在：{t.current_stage}</span>}
            {t.progress && <span className="text-xs text-muted-foreground">进度 {t.progress}</span>}
            {t.elapsed_ms != null && <span className="text-xs tabular-nums text-muted-foreground">已耗时 {(t.elapsed_ms / 1000).toFixed(0)}s</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}
