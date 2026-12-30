import { useCallback, useEffect, useState } from 'react';
import { History, Play, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { friendlyError } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EmptyState, ErrorState, FormField, LoadingState, SectionCard, fmtTime } from '../shared';
import {
  statusLabel, tcDelete, tcGet, tcPost,
  type ImBinding, type Schedule, type ScheduleRun, type Suite, type Template,
} from '../../api';

interface ReplayBody {
  run: ScheduleRun;
  replay?: { rounds?: { round: number; plan?: { rationale?: string }; evidence_total?: number }[]; stop_reason?: string } | null;
  replay_note: string;
}

export default function SchedulesPage() {
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [suites, setSuites] = useState<Suite[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [bindings, setBindings] = useState<ImBinding[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [name, setName] = useState('');
  const [instruction, setInstruction] = useState('');
  const [templateId, setTemplateId] = useState('');
  const [suiteId, setSuiteId] = useState('');
  const [periodKind, setPeriodKind] = useState<'daily' | 'weekly' | 'interval'>('daily');
  const [time, setTime] = useState('09:00');
  const [weekday, setWeekday] = useState(0);
  const [seconds, setSeconds] = useState(3600);
  const [pushChannel, setPushChannel] = useState('in_site');
  const [runs, setRuns] = useState<Record<string, ScheduleRun[]>>({});
  const [replay, setReplay] = useState<ReplayBody | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [sched, suiteBody, tpl, bind] = await Promise.all([
        tcGet<{ items: Schedule[] }>('/api/taskcenter/schedules'),
        tcGet<{ items: Suite[] }>('/api/taskcenter/suites'),
        tcGet<{ items: Template[] }>('/api/taskcenter/templates'),
        tcGet<{ items: ImBinding[] }>('/api/taskcenter/im/bindings'),
      ]);
      setSchedules(sched.items);
      setSuites(suiteBody.items);
      setTemplates(tpl.items);
      setBindings(bind.items);
    } catch (err) {
      setError(friendlyError(err, '定时任务加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const create = async () => {
    try {
      const period = periodKind === 'interval' ? { seconds }
        : periodKind === 'weekly' ? { time, weekday } : { time };
      const created = await tcPost<Schedule>('/api/taskcenter/schedules', {
        name, instruction, template_id: templateId || null, suite_id: suiteId || null,
        period_kind: periodKind, period, push_channel: pushChannel,
      });
      setNotice(created.scheduler_sync?.registered
        ? `定时任务已创建并注册到调度器，下次运行 ${fmtTime(created.next_run_at)}`
        : `定时任务已创建，调度注册状态：${created.scheduler_sync?.reason || '待注册'}`);
      setName('');
      setInstruction('');
      await load();
    } catch (err) { setNotice(friendlyError(err, '定时任务创建失败')); }
  };

  const toggle = async (s: Schedule) => {
    try {
      await tcPost(`/api/taskcenter/schedules/${s.id}/toggle`, { enabled: !s.enabled });
      await load();
    } catch (err) { setNotice(friendlyError(err, '定时任务启停失败')); }
  };

  const runNow = async (s: Schedule) => {
    try {
      const run = await tcPost<{ status: string }>(`/api/taskcenter/schedules/${s.id}/run-now`);
      setNotice(`手动触发完成：${statusLabel(run.status)}`);
      await load();
      await loadRuns(s.id);
    } catch (err) { setNotice(friendlyError(err, '手动触发失败')); }
  };

  const loadRuns = async (scheduleId: string) => {
    try {
      const body = await tcGet<{ items: ScheduleRun[] }>(`/api/taskcenter/schedules/${scheduleId}/runs`);
      setRuns((prev) => ({ ...prev, [scheduleId]: body.items }));
    } catch (err) { setNotice(friendlyError(err, '运行记录加载失败')); }
  };

  const loadReplay = async (runId: string) => {
    try {
      setReplay(await tcGet<ReplayBody>(`/api/taskcenter/schedules/runs/${runId}/replay`));
    } catch (err) { setNotice(friendlyError(err, '回放加载失败')); }
  };

  if (loading) return <LoadingState label="正在加载定时任务…" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <SectionCard title="新建定时任务" description="任务内容 + 周期 + 执行套件 + 结果推送渠道（底层 APScheduler 落库调度）">
        <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            <FormField label="任务名称">
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：每日周报" />
            </FormField>
            <FormField label="任务内容">
              <Input value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder="一句话说清每次要做什么" />
            </FormField>
            <FormField label="任务模板（可选）">
              <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                <option value="">不使用模板</option>
                {templates.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
              </select>
            </FormField>
            <FormField label="执行套件（默认自动路由）">
              <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
                <option value="">自动路由</option>
                {suites.map((s) => <option key={s.id} value={s.id} disabled={!s.enabled}>{s.label}{s.enabled ? '' : '（已停用）'}</option>)}
              </select>
            </FormField>
            <FormField label="周期">
              <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={periodKind} onChange={(e) => setPeriodKind(e.target.value as typeof periodKind)}>
                <option value="daily">每天</option>
                <option value="weekly">每周</option>
                <option value="interval">间隔</option>
              </select>
            </FormField>
            {periodKind === 'interval' ? (
              <FormField label="间隔秒数（≥5）">
                <Input type="number" min={5} value={seconds} onChange={(e) => setSeconds(Number(e.target.value))} />
              </FormField>
            ) : (
              <FormField label={periodKind === 'weekly' ? '星期与时间' : '时间'}>
                <div className="flex gap-2">
                  {periodKind === 'weekly' && (
                    <select className="h-9 rounded-md border bg-transparent px-2 text-sm"
                      value={weekday} onChange={(e) => setWeekday(Number(e.target.value))}>
                      {['周一', '周二', '周三', '周四', '周五', '周六', '周日'].map((d, i) => <option key={d} value={i}>{d}</option>)}
                    </select>
                  )}
                  <Input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
                </div>
              </FormField>
            )}
            <FormField label="结果推送渠道">
              <select className="h-9 w-full rounded-md border bg-transparent px-2 text-sm"
                value={pushChannel} onChange={(e) => setPushChannel(e.target.value)}>
                <option value="in_site">站内（任务列表）</option>
                {bindings.map((b) => (
                  <option key={b.id} value={`im:${b.id}`}>IM：{b.platform} / {b.channel_name || b.channel_id}</option>
                ))}
              </select>
            </FormField>
          </div>
          {notice && <p className="text-sm text-muted-foreground">{notice}</p>}
          <Button disabled={!name.trim() || instruction.trim().length < 4} onClick={() => void create()}>
            <Plus /> 创建定时任务
          </Button>
        </div>
      </SectionCard>

      <SectionCard title="定时任务" description="上次/下次运行、成功失败计数与启停；运行记录可回放"
        extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}>
        {schedules.length === 0 ? <EmptyState title="暂无定时任务" /> : (
          <div className="space-y-3">
            {schedules.map((s) => (
              <div key={s.id} className="rounded-md border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{s.name}</span>
                  <Badge variant={s.enabled ? 'success' : 'muted'}>{s.enabled ? '已启用' : '已停用'}</Badge>
                  <Badge variant="muted">{s.period_label}</Badge>
                  <Badge variant="muted">{s.suite_label || s.suite_id}</Badge>
                  {s.last_status && (
                    <Badge variant={s.last_status === 'success' ? 'success' : 'danger'}>上次{statusLabel(s.last_status)}</Badge>
                  )}
                </div>
                <p className="mt-1 text-sm">{s.instruction}</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  上次运行 {fmtTime(s.last_run_at) || '—'} · 下次运行 {fmtTime(s.next_run_at) || '—'} ·
                  共 {s.run_count} 次（成功 {s.success_count} / 失败 {s.fail_count}）· 推送 {s.push_channel}
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" onClick={() => void toggle(s)}>{s.enabled ? '停用' : '启用'}</Button>
                  <Button size="sm" variant="outline" onClick={() => void runNow(s)}><Play /> 立即运行</Button>
                  <Button size="sm" variant="outline" onClick={() => void loadRuns(s.id)}><History /> 运行记录</Button>
                  <Button size="sm" variant="outline" onClick={() => void tcDelete(`/api/taskcenter/schedules/${s.id}`).then(load)}>
                    <Trash2 /> 删除
                  </Button>
                </div>
                {(runs[s.id] || []).map((r) => (
                  <div key={r.id} className="mt-2 flex flex-wrap items-center gap-2 rounded bg-muted/40 p-2 text-xs">
                    <Badge variant={r.status === 'success' ? 'success' : 'danger'}>{statusLabel(r.status)}</Badge>
                    <span>{fmtTime(r.started_at)} → {fmtTime(r.finished_at)}</span>
                    <span>触发方式 {String(r.detail.trigger || '—')}</span>
                    <Button size="sm" variant="outline" onClick={() => void loadReplay(r.id)}>回放</Button>
                  </div>
                ))}
              </div>
            ))}
          </div>
        )}
        {replay && (
          <div className="mt-3 rounded-md border bg-muted/40 p-3 text-sm">
            <p className="font-medium">运行回放（{replay.run.id}）</p>
            <p className="text-xs text-muted-foreground">{replay.replay_note}；停止原因 {replay.replay?.stop_reason || '—'}</p>
            <ul className="mt-1 space-y-1 text-xs">
              {(replay.replay?.rounds || []).map((rd) => (
                <li key={rd.round}>第 {rd.round} 轮：{rd.plan?.rationale || ''}（证据累计 {rd.evidence_total ?? '—'} 条）</li>
              ))}
            </ul>
          </div>
        )}
      </SectionCard>
    </div>
  );
}
