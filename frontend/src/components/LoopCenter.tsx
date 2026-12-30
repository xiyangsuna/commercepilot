// 真实闭环中心（阶段 A 提为一级导航入口）：真实店铺最小闭环的运营端只读视图。
// 数据走现有 api.realStoreDashboard / realStoreTasks（管理端接口，与管理后台
// RealStoreLoopAdmin 同源）；登记/审批/使用/回填等写操作仍在管理端完成，
// 本页不新增任何写路径。接口未接通（无权限/离线）时明示空状态，不展示模拟数据。
// 注：LoopRoundsView 是自主循环单次运行的轮次视图（由 AnalysisStudio 以
// LoopRunData 挂载），没有独立页面的数据入口，故本页不强行挂载它。
import { useCallback, useEffect, useState } from 'react';
import { CalendarClock, CheckCircle2, Circle, XCircle } from 'lucide-react';
import { api, type RealStoreDashboard, type RealStoreTask } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState, SectionCard, fmtTime } from './shared';

const GRADE_LABEL: Record<string, string> = {
  direct: '直接通过', minor: '小改', major: '大改', rejected: '否决',
};
const STATUS_LABEL: Record<string, string> = {
  draft: '待审批', approved: '已批准未使用', used: '已实际使用',
  backfilled: '已回填', rejected: '已否决', skipped: '已跳过(登记原因)',
};

function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? '样本不足' : `${Math.round(v * 100)}%`;
}

export default function LoopCenter() {
  const [dash, setDash] = useState<RealStoreDashboard | null>(null);
  const [tasks, setTasks] = useState<RealStoreTask[]>([]);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    try {
      const [d, t] = await Promise.all([api.realStoreDashboard(), api.realStoreTasks()]);
      setDash(d);
      setTasks(t.tasks);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoaded(true);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const protocol = dash?.protocol;

  return (
    <>
      <h1 className="mb-3 flex items-center gap-2 text-xl font-semibold"><CalendarClock className="h-5 w-5" /> 真实闭环</h1>
      <p className="mb-4 text-sm text-muted-foreground">
        草稿登记 → 逐项审批 → 人工发布后使用登记 → D+7 / D+14 回填。本页为运营端只读视图，
        登记与回填操作在管理后台的真实闭环看板完成。
      </p>

      {!loaded ? (
        <p className="text-sm text-muted-foreground">正在加载闭环看板…</p>
      ) : failed || !dash ? (
        <EmptyState
          title="闭环看板未接通"
          description="真实闭环看板为管理端数据（admin-only 接口），当前账号无权限或后端未连接，未展示任何模拟数字。接通后此处自动呈现真实样本数据。"
          action={<Button size="sm" variant="outline" onClick={() => void load()}>重试</Button>}
        />
      ) : (
        <div className="space-y-4">
          <SectionCard title="样本进度（链路 A · 阈值默认·待确认）">
            <div className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
              <div>草稿任务<br /><strong>{dash.draft_tasks}</strong> / {String(dash.thresholds.draft_tasks_min)}</div>
              <div>实际使用<br /><strong>{dash.used_tasks}</strong> / {String(dash.thresholds.used_min)}</div>
              <div>直接+小改<br /><strong>{pct(dash.direct_minor_rate)}</strong></div>
              <div>已回填<br /><strong>{dash.backfilled_tasks}</strong>（回填率 {pct(protocol?.backfill_rate)}）</div>
            </div>
            {protocol && (
              <p className="mt-3 text-sm text-muted-foreground">
                {protocol.sample_definition}；观察窗：{protocol.window_started
                  ? `T0 ${fmtTime(protocol.t0)} · D+7 ${fmtTime(protocol.d7_due)} · D+14 ${fmtTime(protocol.d14_due)}`
                  : '未开始（尚无首个 T0）'}
                {' '}· 跳过 {protocol.skipped_tasks} · 证据完整使用 {protocol.used_with_evidence} · 严重逃逸 {protocol.severe_escapes}
              </p>
            )}
          </SectionCard>

          {protocol && protocol.exit_checks.length > 0 && (
            <SectionCard title="退出检查">
              <ul className="space-y-2 text-sm">
                {protocol.exit_checks.map((c) => (
                  <li key={c.key} className="flex items-center gap-2">
                    {c.pass === null
                      ? <Circle className="h-4 w-4 text-muted-foreground" />
                      : c.pass
                        ? <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                        : <XCircle className="h-4 w-4 text-destructive" />}
                    <span className="flex-1">{c.label}</span>
                    <span className="text-muted-foreground">{c.value ?? '—'} / {c.threshold}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-3 text-sm text-muted-foreground">退出判定：{protocol.exit_ready ? '全部达标' : '未达标（阈值默认·待确认）'}</p>
            </SectionCard>
          )}

          <SectionCard title={`样本任务（${tasks.length}）`}>
            {tasks.length === 0 ? (
              <p className="text-sm text-muted-foreground">暂无登记的样本任务。首个样本从管理后台真实闭环看板登记开始。</p>
            ) : (
              <ul className="divide-y">
                {tasks.map((t) => (
                  <li key={t.task_id} className="py-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{t.title || t.product || t.task_id}</span>
                      <Badge variant="secondary">{STATUS_LABEL[t.status] ?? t.status}</Badge>
                      {t.grade && <Badge variant="outline">{GRADE_LABEL[t.grade] ?? t.grade}</Badge>}
                      <span className="text-muted-foreground">{t.surface} · {t.task_type}</span>
                    </div>
                    <div className="mt-1 text-muted-foreground">
                      登记 {fmtTime(t.created_at)}
                      {t.used_at && <> · 使用 {fmtTime(t.used_at)}{t.used_location ? ` @ ${t.used_location}` : ''}</>}
                      {t.outcome_note && <> · 结果：{t.outcome_note}</>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </SectionCard>
        </div>
      )}
    </>
  );
}
