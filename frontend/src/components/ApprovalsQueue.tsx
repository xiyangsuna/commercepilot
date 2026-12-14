// 待批准集合队列（refactor-framework P2-19）：按类分组、逐类审、批量发布、过期标记。
import { useCallback, useEffect, useState } from 'react';
import { Check, GripVertical, X, RefreshCw } from 'lucide-react';
import { useLiveEvent } from '../live/hooks';
import { DndContext, PointerSensor, useSensor, useSensors, type DragEndEvent } from '@dnd-kit/core';
import { SortableContext, arrayMove, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Checkbox } from './ui/checkbox';
import { EmptyState } from './ui/empty-state';
import { SectionCard } from './shared';
import { api, friendlyError } from '../api';
import { toast } from 'sonner';

type Group = {
  class: string; class_label: string; count: number; expired_count: number;
  items: { id: string; title: string; detail: string; agent: string; created_at: string | null; age_days: number | null; expired: boolean }[];
};

function SortableRow({ id, isNew, children }: { id: string; isNew: boolean; children: React.ReactNode }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id });
  return (
    <li ref={setNodeRef} style={{ transform: CSS.Transform.toString(transform), transition }}
      className={`flex items-start gap-3 px-3 py-2.5 ${isNew ? 'live-row-new' : ''} ${isDragging ? 'live-dragging' : ''}`} {...attributes}>
      <button type="button" {...listeners} className="mt-1 shrink-0 cursor-grab touch-none text-muted-foreground" aria-label="拖拽调整处理顺序">
        <GripVertical className="h-4 w-4" />
      </button>
      {children}
    </li>
  );
}

export default function ApprovalsQueue() {
  const [groups, setGroups] = useState<Group[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});
  const [busy, setBusy] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [order, setOrder] = useState<Record<string, string[]>>(() => {
    try { return JSON.parse(localStorage.getItem('cp-approvals-order') ?? '{}') as Record<string, string[]>; } catch { return {}; }
  });
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }));
  const [newIds, setNewIds] = useState<Set<string>>(new Set());
  const prevIdsRef = useState<Set<string>>(new Set())[0];

  const orderedItems = (g: Group) => {
    const saved = order[g.class] ?? [];
    const byId = new Map(g.items.map((i) => [i.id, i]));
    const head = saved.filter((id) => byId.has(id)).map((id) => byId.get(id)!);
    const tail = g.items.filter((i) => !saved.includes(i.id));
    return [...head, ...tail];
  };

  const onDragEnd = (cls: string) => (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const g = groups.find((x) => x.class === cls);
    if (!g) return;
    const ids = orderedItems(g).map((i) => i.id);
    const from = ids.indexOf(String(active.id)); const to = ids.indexOf(String(over.id));
    if (from < 0 || to < 0) return;
    const next = { ...order, [cls]: arrayMove(ids, from, to) };
    setOrder(next);
    try { localStorage.setItem('cp-approvals-order', JSON.stringify(next)); } catch { /* 存储不可用时仅内存 */ }
  };

  const load = useCallback(async () => {
    try {
      const r = await api.teamApprovals();
      const allIds = new Set(r.groups.flatMap((g) => g.items.map((i) => i.id)));
      setNewIds(new Set([...allIds].filter((id) => !prevIdsRef.has(id))));
      prevIdsRef.clear(); allIds.forEach((id) => prevIdsRef.add(id));
      setGroups(r.groups);
      setTotal(r.total);
      setSelected({});
    } catch (err) {
      toast.error(friendlyError(err, '待批准集合加载失败'));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useLiveEvent('approvals.count_changed', () => { void load(); });

  const toggle = (cls: string, id: string) => {
    setSelected((prev) => {
      const set = new Set(prev[cls] ?? []);
      if (set.has(id)) set.delete(id); else set.add(id);
      return { ...prev, [cls]: set };
    });
  };

  const decide = async (cls: string, ids: string[], decision: 'approve' | 'reject') => {
    if (!ids.length) return;
    setBusy(`${cls}-${decision}`);
    try {
      const r = await api.approvalsBatchDecide(cls, ids, decision);
      toast.success(`已${decision === 'approve' ? '批准' : '驳回'} ${r.decided} 项${r.failed ? `，失败 ${r.failed} 项` : ''}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '处理失败'));
    } finally {
      setBusy('');
    }
  };

  const nonEmpty = groups.filter((g) => g.count > 0);

  return (
    <SectionCard
      title="待批准集合"
      description="Agent 产出先进入集合待审：逐类审理后批量发布；超过 7 天未审标记过期。发布前不落库、不发送。拖拽手柄可调整处理顺序（本机保存）。"
      extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {loaded && total === 0 ? (
        <EmptyState title="暂无待批准事项" description="Agent 产出（调价、客服草稿、活动方案等）会先进入这里等你审理。" />
      ) : (
        <div className="space-y-5">
          {nonEmpty.map((g) => {
            const sel = selected[g.class] ?? new Set<string>();
            return (
              <div key={g.class}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-medium">
                    {g.class_label} <Badge variant="warning">{g.count}</Badge>
                    {g.expired_count > 0 && <Badge variant="danger" className="ml-1">过期 {g.expired_count}</Badge>}
                    <span className="ml-2 text-xs text-muted-foreground">已选 {sel.size}/{g.count}</span>
                  </p>
                  <div className="flex gap-2">
                    <Button size="sm" disabled={!sel.size || busy === `${g.class}-approve`} onClick={() => void decide(g.class, [...sel], 'approve')}>
                      <Check /> 批量批准所选
                    </Button>
                    <Button size="sm" variant="destructive" disabled={!sel.size || busy === `${g.class}-reject`} onClick={() => void decide(g.class, [...sel], 'reject')}>
                      <X /> 批量驳回
                    </Button>
                    <Button size="sm" variant="outline" disabled={busy === `${g.class}-approve`} onClick={() => void decide(g.class, g.items.map((i) => i.id), 'approve')}>
                      全部批准发布
                    </Button>
                  </div>
                </div>
                <DndContext sensors={sensors} onDragEnd={onDragEnd(g.class)}>
                <SortableContext items={orderedItems(g).map((i) => i.id)} strategy={verticalListSortingStrategy}>
                <ul className="mt-2 divide-y rounded-lg border">
                  {orderedItems(g).map((item) => (
                    <SortableRow key={item.id} id={item.id} isNew={newIds.has(item.id)}>
                      <Checkbox checked={sel.has(item.id)} onCheckedChange={() => toggle(g.class, item.id)} className="mt-0.5" />
                      <div className="min-w-0 flex-1">
                        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                          {item.title}
                          <Badge variant="secondary" className="text-[11px]">{item.agent}</Badge>
                          {item.expired && <Badge variant="danger" className="text-[11px]">已过期 {item.age_days} 天</Badge>}
                          {!item.expired && item.age_days != null && <span className="text-[11px] text-muted-foreground">{item.age_days} 天前</span>}
                        </p>
                        {item.detail && <p className="mt-0.5 text-sm leading-6 text-muted-foreground">{item.detail}</p>}
                      </div>
                      <div className="flex shrink-0 gap-1.5">
                        <Button size="sm" variant="outline" onClick={() => void decide(g.class, [item.id], 'approve')}><Check /> 批准</Button>
                        <Button size="sm" variant="ghost" onClick={() => void decide(g.class, [item.id], 'reject')}><X /> 驳回</Button>
                      </div>
                    </SortableRow>
                  ))}
                </ul>
                </SortableContext>
                </DndContext>
              </div>
            );
          })}
        </div>
      )}
    </SectionCard>
  );
}
