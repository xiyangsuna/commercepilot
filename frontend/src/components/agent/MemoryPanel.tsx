// 商家记忆面板（线6，运营端）：按类别分组查看/编辑/删除/停用、一键清空（带确认）。
// 记忆只记事实与决策（类目/成本/偏好/决策/否决/结论）；敏感内容后端拦截并在此提示。
import { useCallback, useEffect, useState } from 'react';
import { Brain, Loader2, Pencil, Plus, Power, RefreshCw, Trash2, TriangleAlert } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { friendlyError } from '../../api';
import { toast } from '../shared';
import { fmtDateTime } from './statusMeta';
import MemoryCitations from './MemoryCitations';
import {
  clearMemories, createMemory, deleteMemory, listMemories, runMemoryCitations,
  setMemoryStatus, updateMemory,
  type MemoryCitation, type MemoryConflict, type MerchantMemory,
} from '../../api';

const CATEGORY_ORDER = ['category', 'cost', 'preference', 'decision', 'rejected', 'conclusion'];
const CATEGORY_LABELS: Record<string, string> = {
  category: '类目', cost: '成本', preference: '偏好', decision: '决策', rejected: '否决', conclusion: '结论',
};

export default function MemoryPanel({ runId }: { runId?: string }) {
  const [memories, setMemories] = useState<MerchantMemory[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState('');
  const [editText, setEditText] = useState('');
  const [busy, setBusy] = useState('');
  const [confirmClear, setConfirmClear] = useState(false);
  const [newCategory, setNewCategory] = useState('cost');
  const [newContent, setNewContent] = useState('');
  const [citations, setCitations] = useState<MemoryCitation[]>([]);
  const [conflicts, setConflicts] = useState<MemoryConflict[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await listMemories();
      setMemories(data.memories);
    } catch (err) {
      setError(friendlyError(err, '记忆列表加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (!runId) { setCitations([]); setConflicts([]); return; }
    runMemoryCitations(runId)
      .then((d) => { setCitations(d.citations); setConflicts(d.conflicts); })
      .catch(() => { setCitations([]); setConflicts([]); });
  }, [runId]);

  const act = async (id: string, fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(id);
    try {
      await fn();
      toast.success(okMsg);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '操作失败，请稍后重试'));
    } finally {
      setBusy('');
    }
  };

  const add = async () => {
    if (!newContent.trim()) return;
    setBusy('add');
    try {
      await createMemory(newCategory, newContent.trim());
      toast.success('记忆已保存，后续任务将自动引用');
      setNewContent('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '保存失败：敏感内容会被拦截，请检查'));
    } finally {
      setBusy('');
    }
  };

  const grouped = CATEGORY_ORDER
    .map((cat) => ({ cat, items: memories.filter((m) => m.category === cat) }))
    .filter((g) => g.items.length > 0);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-1.5 text-sm font-medium"><Brain className="h-4 w-4" />商家记忆</p>
        <Button variant="ghost" size="icon" className="h-8 w-8" onClick={() => void load()} aria-label="刷新记忆">
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
        </Button>
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">
        跨任务沉淀的商家画像：类目、成本参数、偏好、历史决策与被否决方案。新任务自动引用并明示出处；
        记忆是上下文不是证据，密钥/令牌/身份证号类内容会被拦截写入。
      </p>

      <MemoryCitations citations={citations} conflicts={conflicts} />

      <div className="bx-card space-y-3 p-4">
        <p className="text-xs font-medium">手动添加记忆</p>
        <div className="flex gap-2">
          <select
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value)}
            className="h-9 rounded-md border bg-background px-2 text-sm"
            aria-label="记忆类别"
          >
            {CATEGORY_ORDER.map((c) => <option key={c} value={c}>{CATEGORY_LABELS[c]}</option>)}
          </select>
          <Input value={newContent} onChange={(e) => setNewContent(e.target.value)} placeholder="如：进价为 12.5元" className="flex-1" />
          <Button size="sm" onClick={() => void add()} disabled={busy === 'add' || !newContent.trim()}>
            <Plus className="h-4 w-4" /> 添加
          </Button>
        </div>
      </div>

      {error && <p className="rounded-xl border border-danger-border bg-danger-subtle px-3 py-2 text-xs text-danger-foreground-deep">{error}</p>}
      {!loading && memories.length === 0 && (
        <EmptyState title="暂无商家记忆" description="任务结论、你的纠正与手动添加的事实会沉淀到这里，后续任务自动引用。" compact />
      )}

      {grouped.map(({ cat, items }) => (
        <div key={cat} className="space-y-2">
          <p className="text-xs font-semibold text-muted-foreground">{CATEGORY_LABELS[cat]} · {items.length}</p>
          {items.map((m) => (
            <div key={m.id} className="bx-card space-y-1.5 p-4 text-sm">
              <div className="flex items-start gap-2">
                <span className="flex-1 leading-relaxed">{m.content}</span>
                {m.status === 'disabled'
                  ? <Badge variant="outline" className="shrink-0 text-[10px]">已停用</Badge>
                  : m.status === 'superseded'
                    ? <Badge variant="outline" className="shrink-0 text-[10px]">已被新记忆取代</Badge>
                    : <Badge variant="secondary" className="shrink-0 text-[10px]">生效中</Badge>}
              </div>
              <p className="text-[11px] text-muted-foreground">
                {m.source_thread_id ? `来源线程 ${m.source_thread_id.slice(0, 12)}…` : '运营端录入'}
                {' · '}{fmtDateTime(m.created_at)}{m.basis ? ` · ${m.basis}` : ''}
              </p>
              {editing === m.id ? (
                <div className="flex gap-2">
                  <Input value={editText} onChange={(e) => setEditText(e.target.value)} className="flex-1" />
                  <Button size="sm" disabled={busy === m.id} onClick={() => void act(m.id, async () => { await updateMemory(m.id, editText); setEditing(''); }, '记忆已更新')}>
                    保存
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setEditing('')}>取消</Button>
                </div>
              ) : (
                <div className="flex gap-1.5">
                  <Button size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => { setEditing(m.id); setEditText(m.content); }}>
                    <Pencil className="h-3 w-3" /> 编辑
                  </Button>
                  {m.status === 'disabled' ? (
                    <Button size="sm" variant="outline" className="h-7 px-2 text-xs" disabled={busy === m.id}
                      onClick={() => void act(m.id, () => setMemoryStatus(m.id, 'enable'), '记忆已启用')}>
                      <Power className="h-3 w-3" /> 启用
                    </Button>
                  ) : (
                    <Button size="sm" variant="outline" className="h-7 px-2 text-xs" disabled={busy === m.id}
                      onClick={() => void act(m.id, () => setMemoryStatus(m.id, 'disable'), '记忆已停用，后续任务不再引用')}>
                      <Power className="h-3 w-3" /> 停用
                    </Button>
                  )}
                  <Button size="sm" variant="outline" className="h-7 px-2 text-xs text-danger-foreground-deep" disabled={busy === m.id}
                    onClick={() => void act(m.id, () => deleteMemory(m.id), '记忆已删除，后续任务不再引用')}>
                    <Trash2 className="h-3 w-3" /> 删除
                  </Button>
                </div>
              )}
            </div>
          ))}
        </div>
      ))}

      {memories.length > 0 && (
        confirmClear ? (
          <div className="space-y-2 rounded-xl border border-danger-border bg-danger-subtle/70 p-4">
            <p className="flex items-center gap-1.5 text-xs font-medium text-danger-foreground-deep">
              <TriangleAlert className="h-4 w-4" /> 确定清空全部 {memories.length} 条商家记忆？清空后后续任务不再引用任何记忆，此操作不可恢复。
            </p>
            <div className="flex gap-2">
              <Button size="sm" variant="destructive" disabled={busy === 'clear'}
                onClick={() => void act('clear', async () => { await clearMemories(); setConfirmClear(false); }, '商家记忆已清空')}>
                确认清空
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setConfirmClear(false)}>取消</Button>
            </div>
          </div>
        ) : (
          <Button size="sm" variant="outline" className="text-danger-foreground-deep" onClick={() => setConfirmClear(true)}>
            <Trash2 className="h-3.5 w-3.5" /> 一键清空全部记忆
          </Button>
        )
      )}
    </div>
  );
}
