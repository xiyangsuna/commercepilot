import { useCallback, useEffect, useState } from 'react';
import { Plus, RefreshCw, Trash2 } from 'lucide-react';
import { friendlyError } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EmptyState, ErrorState, FormField, LoadingState, SectionCard } from '../shared';
import { LOOP_KIND_LABELS, tcDelete, tcGet, tcPatch, tcPost, type SkillItem, type Suite } from '../../api';

interface SuiteForm {
  label: string; description: string; loop_kind: string;
  agents: string[]; skills: string[]; tools: string[]; model_mode: string;
}

const EMPTY_FORM: SuiteForm = {
  label: '', description: '', loop_kind: 'custom', agents: [], skills: [], tools: [], model_mode: 'auto',
};

function ChipPicker({ label, options, value, onChange }: {
  label: string; options: string[]; value: string[]; onChange: (v: string[]) => void;
}) {
  return (
    <FormField label={label}>
      <div className="flex flex-wrap gap-1.5">
        {options.map((o) => {
          const active = value.includes(o);
          return (
            <button key={o} type="button"
              className={`rounded-full border px-2.5 py-1 text-xs ${active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground'}`}
              onClick={() => onChange(active ? value.filter((v) => v !== o) : [...value, o])}>
              {o}
            </button>
          );
        })}
      </div>
    </FormField>
  );
}

export default function SuitesPage() {
  const [suites, setSuites] = useState<Suite[]>([]);
  const [agentOptions, setAgentOptions] = useState<string[]>([]);
  const [toolOptions, setToolOptions] = useState<string[]>([]);
  const [skillOptions, setSkillOptions] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState<SuiteForm>(EMPTY_FORM);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [suiteBody, skillBody] = await Promise.all([
        tcGet<{ items: Suite[]; agents: string[]; tools: string[] }>('/api/taskcenter/suites'),
        tcGet<{ items: SkillItem[] }>('/api/taskcenter/skills'),
      ]);
      setSuites(suiteBody.items);
      setAgentOptions(suiteBody.agents);
      setToolOptions(suiteBody.tools);
      setSkillOptions(skillBody.items.filter((s) => s.valid !== false).map((s) => s.name));
    } catch (err) {
      setError(friendlyError(err, '专家套件加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const toggle = async (suite: Suite) => {
    try {
      await tcPost(`/api/taskcenter/suites/${suite.id}/toggle`, { enabled: !suite.enabled });
      await load();
    } catch (err) { setNotice(friendlyError(err, '套件启停失败')); }
  };

  const remove = async (suite: Suite) => {
    try {
      await tcDelete(`/api/taskcenter/suites/${suite.id}`);
      await load();
    } catch (err) { setNotice(friendlyError(err, '套件删除失败')); }
  };

  const startEdit = (suite: Suite | null) => {
    setEditing(suite ? suite.id : 'new');
    setForm(suite ? {
      label: suite.label, description: suite.description, loop_kind: suite.loop_kind,
      agents: suite.agents, skills: suite.skills, tools: suite.tools,
      model_mode: suite.model_route?.mode || 'auto',
    } : EMPTY_FORM);
  };

  const save = async () => {
    try {
      if (editing === 'new') {
        await tcPost('/api/taskcenter/suites', {
          label: form.label, description: form.description, loop_kind: form.loop_kind,
          agents: form.agents, skills: form.skills, tools: form.tools,
          model_route: { mode: form.model_mode },
        });
      } else if (editing) {
        await tcPatch(`/api/taskcenter/suites/${editing}`, {
          label: form.label, description: form.description,
          agents: form.agents, skills: form.skills, tools: form.tools,
          model_route: { mode: form.model_mode },
        });
      }
      setEditing(null);
      await load();
    } catch (err) { setNotice(friendlyError(err, '套件保存失败')); }
  };

  if (loading) return <LoadingState label="正在加载专家套件…" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <SectionCard title="专家套件" description="预置套件一键启停；可自定义套件（增删 Agent 与技能、工具权限与模型路由）"
        extra={(
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>
            <Button size="sm" onClick={() => startEdit(null)}><Plus /> 新建自定义套件</Button>
          </div>
        )}>
        {notice && <p className="mb-3 text-sm text-muted-foreground">{notice}</p>}
        {suites.length === 0 ? <EmptyState title="暂无套件" /> : (
          <div className="grid gap-3 lg:grid-cols-2">
            {suites.map((s) => (
              <div key={s.id} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{s.label}</span>
                  <Badge variant={s.enabled ? 'success' : 'muted'}>{s.enabled ? '已启用' : '已停用'}</Badge>
                  <Badge variant="muted">{s.is_preset ? '预置' : '自定义'}</Badge>
                  <Badge variant="muted">{LOOP_KIND_LABELS[s.loop_kind] ?? s.loop_kind}</Badge>
                </div>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">{s.description}</p>
                <p className="mt-2 text-xs">Agent：{s.agents.join('、') || '—'}</p>
                <p className="text-xs">技能：{s.skills.join('、') || '—'} · 工具：{s.tools.join('、') || '—'}</p>
                <p className="text-xs text-muted-foreground">
                  模型路由：{s.model_route?.mode || 'auto'}{s.model_route?.note ? `（${s.model_route.note}）` : ''}
                </p>
                <div className="mt-2 flex gap-2">
                  <Button size="sm" variant={s.enabled ? 'outline' : 'default'} onClick={() => void toggle(s)}>
                    {s.enabled ? '停用' : '启用'}
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => startEdit(s)}>编辑组合</Button>
                  {!s.is_preset && (
                    <Button size="sm" variant="outline" onClick={() => void remove(s)}><Trash2 /> 删除</Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      {editing && (
        <SectionCard title={editing === 'new' ? '新建自定义套件' : '编辑套件组合'}
          description="Agent 组合、技能与工具权限决定套件的执行能力；循环类型决定底层 LoopEngine 任务类型">
          <div className="space-y-3">
            <div className="grid gap-3 md:grid-cols-3">
              <FormField label="套件名称">
                <Input value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} placeholder="例如：周报专用套件" />
              </FormField>
              <FormField label="循环类型">
                <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                  value={form.loop_kind} disabled={editing !== 'new'}
                  onChange={(e) => setForm({ ...form, loop_kind: e.target.value })}>
                  {Object.entries(LOOP_KIND_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </FormField>
              <FormField label="默认模型路由">
                <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                  value={form.model_mode} onChange={(e) => setForm({ ...form, model_mode: e.target.value })}>
                  <option value="auto">auto（跟随全局）</option>
                  <option value="rule">rule（规则循环）</option>
                  <option value="llm">llm（优先 LLM 规划）</option>
                </select>
              </FormField>
            </div>
            <FormField label="说明">
              <Input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </FormField>
            <ChipPicker label="Agent 组合（至少一个）" options={agentOptions} value={form.agents}
              onChange={(v) => setForm({ ...form, agents: v })} />
            <ChipPicker label="技能" options={skillOptions} value={form.skills}
              onChange={(v) => setForm({ ...form, skills: v })} />
            <ChipPicker label="工具权限" options={toolOptions} value={form.tools}
              onChange={(v) => setForm({ ...form, tools: v })} />
            <div className="flex gap-2">
              <Button onClick={() => void save()}>保存套件</Button>
              <Button variant="outline" onClick={() => setEditing(null)}>取消</Button>
            </div>
          </div>
        </SectionCard>
      )}
    </div>
  );
}
