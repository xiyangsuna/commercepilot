import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import type { RealStoreDashboard, RealStoreTask } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState, SectionCard, fmtTime } from '../shared';

// 真实店铺最小闭环看板（链路 A）：草稿登记→逐项审批→人工发布后使用
// 登记→D+7/D+14 回填。默认白色背景（显式 bg-white），零裸 JSON。
// Agent 只写内部登记，不写链动小铺外部状态；发布/发送由 sang 人工完成。

const GRADE_LABEL: Record<string, string> = {
  direct: '直接通过', minor: '小改', major: '大改', rejected: '否决',
};
const STATUS_LABEL: Record<string, string> = {
  draft: '待审批', approved: '已批准未使用', used: '已实际使用',
  backfilled: '已回填', rejected: '已否决', skipped: '已跳过(登记原因)',
};

const EMPTY_TASKS: RealStoreTask[] = [];

export function RealStoreLoopAdmin() {
  const [notice, setNotice] = useState('');
  const [form, setForm] = useState({
    surface: 'listing', task_type: 'title', title: '', product: '',
    baseline_snapshot: '', draft_text: '', baseline_minutes: '',
  });
  const [finals, setFinals] = useState<Record<string, string>>({});
  const [locations, setLocations] = useState<Record<string, string>>({});
  const [evidence, setEvidence] = useState<Record<string, string>>({});
  const [skipReasons, setSkipReasons] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});

  // 批 6：拉取改 react-query（dashboard/tasks 与运营端首页/闭环中心共享同 key，数字同源）。
  // 原口径：拉取失败保留上次数据、不抛原始异常——query 失败时 data 保持上次缓存值，呈现不变。
  const queryClient = useQueryClient();
  const dashQuery = useQuery({ queryKey: ['real-store', 'dashboard'], queryFn: () => api.realStoreDashboard() });
  const tasksQuery = useQuery({ queryKey: ['real-store', 'tasks'], queryFn: () => api.realStoreTasks() });
  const dash: RealStoreDashboard | null = dashQuery.data ?? null;
  const tasks: RealStoreTask[] = tasksQuery.data?.tasks ?? EMPTY_TASKS;

  const load = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ['real-store', 'dashboard'] });
    await queryClient.invalidateQueries({ queryKey: ['real-store', 'tasks'] });
  }, [queryClient]);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setNotice('');
    try { await fn(); setNotice(ok); await load(); }
    catch (e) { setNotice(e instanceof Error ? e.message : '操作失败，请重试。'); }
  };

  const pct = (v: number | null) =>
    v === null || v === undefined ? '样本不足' : `${Math.round(v * 100)}%`;

  return (
    <div className="bg-card">
      <SectionCard title="真实店铺最小闭环（链路 A · 默认·待确认阈值）">
        {dash ? (
          <div className="grid grid-cols-2 gap-5 text-sm md:grid-cols-4">
            <div>草稿任务<br /><strong>{dash.draft_tasks}</strong> / {String(dash.thresholds.draft_tasks_min)}</div>
            <div>实际使用<br /><strong>{dash.used_tasks}</strong> / {String(dash.thresholds.used_min)}</div>
            <div>直接+小改<br /><strong>{pct(dash.direct_minor_rate)}</strong>（物料 {pct(dash.direct_minor_rate_by_surface.listing)} · 客服 {pct(dash.direct_minor_rate_by_surface.support)}）</div>
            <div>成本中位 / 批次<br /><strong>{dash.credits_median ?? '—'}</strong> / {dash.credits_total} credits（上限 {String(dash.thresholds.batch_credits_max)}）</div>
            <div>节省时间中位<br /><strong>{dash.saved_minutes_median ?? '样本不足'}</strong> 分钟（样本 {dash.saved_sample}）</div>
            <div>已回填<br /><strong>{dash.backfilled_tasks}</strong></div>
            <div className="col-span-2 text-muted-foreground">{dash.note} 逐项审批锁定；发布/发送由你人工完成，登记后才计实际使用。</div>
          </div>
        ) : null}
        {dash?.protocol && (
          <div className="mt-3 bx-card p-5 text-sm">
            <strong>冻结协议（首样本前置门禁）</strong>
            <p className="text-muted-foreground">{dash.protocol.sample_definition}；草稿与事前预测登记即锁定；无落点证据不计真实使用。</p>
            <p>观察窗：{dash.protocol.window_started
              ? `T0 ${fmtTime(dash.protocol.t0 ?? '')} · D+7 ${fmtTime(dash.protocol.d7_due ?? '')} · D+14 ${fmtTime(dash.protocol.d14_due ?? '')}`
              : '未起算（首个证据完整实际使用起算）'}
              {' '}· 跳过 {dash.protocol.skipped_tasks} · 证据完整使用 {dash.protocol.used_with_evidence}
              {' '}· 回填率 {pct(dash.protocol.backfill_rate)} · 严重逃逸 {dash.protocol.severe_escapes}</p>
            <div className="mt-2 grid gap-1 md:grid-cols-3">
              {dash.protocol.exit_checks.map((c) => (
                <span key={c.key}>{c.pass === null ? '○' : c.pass ? '✓' : '✗'} {c.label}：{c.value ?? '样本不足'} / {c.threshold}</span>
              ))}
            </div>
            <p className="text-muted-foreground">退出判定：{dash.protocol.exit_ready ? '全部达标' : '未达标（阈值默认·待确认）'}</p>
          </div>
        )}
        {!dash && <p className="text-sm text-muted-foreground">看板加载中…</p>}
        {notice && <p className="mt-3 text-sm">{notice}</p>}

        <div className="mt-4 grid gap-2 md:grid-cols-2">
          <select className="rounded-xl border bg-card px-3 py-2 text-sm" value={form.surface}
            onChange={(e) => setForm({ ...form, surface: e.target.value })}>
            <option value="listing">上架物料面</option>
            <option value="support">客服面</option>
          </select>
          <select className="rounded-xl border bg-card px-3 py-2 text-sm" value={form.task_type}
            onChange={(e) => setForm({ ...form, task_type: e.target.value })}>
            {['title', 'description', 'announcement', 'faq', 'aftersale_template',
              'support_reply', 'price_advice', 'stock_advice', 'other'].map((t) =>
              <option key={t} value={t}>{t}</option>)}
          </select>
          <input className="rounded-xl border bg-card px-3 py-2 text-sm" placeholder="任务标题"
            value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          <input className="rounded-xl border bg-card px-3 py-2 text-sm" placeholder="商品（可选）"
            value={form.product} onChange={(e) => setForm({ ...form, product: e.target.value })} />
          <textarea className="rounded-xl border bg-card px-3 py-2 text-sm" placeholder="发布前现行文案快照（回滚依据）"
            value={form.baseline_snapshot}
            onChange={(e) => setForm({ ...form, baseline_snapshot: e.target.value })} />
          <textarea className="rounded-xl border bg-card px-3 py-2 text-sm" placeholder="草稿文本（敏感词词检）"
            value={form.draft_text}
            onChange={(e) => setForm({ ...form, draft_text: e.target.value })} />
          <input className="rounded-xl border bg-card px-3 py-2 text-sm" placeholder="自己写大概分钟数（预登记基线）"
            value={form.baseline_minutes}
            onChange={(e) => setForm({ ...form, baseline_minutes: e.target.value })} />
          <Button onClick={() => act(() => api.realStoreRegister({
            ...form,
            baseline_minutes: form.baseline_minutes
              ? Number(form.baseline_minutes) : null,
          }), '草稿已登记，待逐项审批。')}>登记草稿</Button>
        </div>

        <div className="mt-4 space-y-3">
          {tasks.length === 0 && <EmptyState title="暂无真实草稿样本"
            description="登记第一条真实草稿后，这里逐条核对审批、使用与回填；不造假样本。" />}
          {tasks.map((t) => (
            <div key={t.task_id} className="bx-card p-5 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <strong>{t.title}</strong>
                <Badge>{t.surface === 'listing' ? '上架物料' : '客服'}</Badge>
                <Badge variant="secondary">{STATUS_LABEL[t.status] ?? t.status}</Badge>
                {t.grade && <Badge variant="outline">{GRADE_LABEL[t.grade] ?? t.grade}</Badge>}
                <span className="text-muted-foreground">{fmtTime(t.created_at)}</span>
              </div>
              <p className="mt-2 whitespace-pre-wrap">草稿：{t.draft_text}</p>
              {t.baseline_snapshot && <p className="mt-1 whitespace-pre-wrap text-muted-foreground">发布前快照：{t.baseline_snapshot}</p>}
              {t.status === 'draft' && (
                <div className="mt-2 flex gap-2">
                  <input className="flex-1 rounded border bg-card p-2"
                    placeholder="批准定稿（默认同草稿）"
                    value={finals[t.task_id] ?? t.draft_text}
                    onChange={(e) => setFinals({ ...finals, [t.task_id]: e.target.value })} />
                  <Button onClick={() => act(() => api.realStoreApprove(t.task_id, {
                    final_text: finals[t.task_id] ?? t.draft_text,
                  }), '已逐项批准。人工发布后请登记使用。')}>逐项批准</Button>
                  <Button variant="outline" onClick={() => act(() =>
                    api.realStoreApprove(t.task_id, {
                      final_text: t.draft_text, manual_grade: 'rejected',
                    }), '已否决并留痕。')}>否决</Button>
                </div>
              )}
              {t.status === 'approved' && (
                <div className="mt-2 flex gap-2">
                  <input className="flex-1 rounded border bg-card p-2"
                    placeholder="实际使用落点（商品页/公告/咨询）"
                    value={locations[t.task_id] ?? ''}
                    onChange={(e) => setLocations({ ...locations, [t.task_id]: e.target.value })} />
                  <input className="flex-1 rounded border bg-card p-2"
                    placeholder="落点证据：平台|商品或消息ID或链接（如 链动小铺|商品ID）"
                    value={evidence[t.task_id] ?? ''}
                    onChange={(e) => setEvidence({ ...evidence, [t.task_id]: e.target.value })} />
                  <Button onClick={() => {
                    const [platform, ref] = (evidence[t.task_id] ?? '').split('|').map((x) => x.trim());
                    return act(() => api.realStoreUse(t.task_id, locations[t.task_id] ?? '',
                      { platform, external_url: ref?.startsWith('http') ? ref : '', external_id: ref?.startsWith('http') ? '' : ref }),
                      '使用已登记，计入实际使用样本。');
                  }}>登记已使用</Button>
                </div>
              )}
              {t.status === 'draft' && (
                <div className="mt-2 flex gap-2">
                  <input className="flex-1 rounded border bg-card p-2"
                    placeholder="跳过原因（必填，计入披露防挑样本）"
                    value={skipReasons[t.task_id] ?? ''}
                    onChange={(e) => setSkipReasons({ ...skipReasons, [t.task_id]: e.target.value })} />
                  <Button variant="outline" onClick={() => act(() =>
                    api.realStoreSkip(t.task_id, skipReasons[t.task_id] ?? ''),
                    '已跳过并登记原因。')}>跳过登记</Button>
                </div>
              )}
              {t.skip_reason && <p className="mt-1 text-muted-foreground">跳过原因：{t.skip_reason}</p>}
              {(t.status === 'used' || t.status === 'backfilled') && (
                <div className="mt-2 flex gap-2">
                  <input className="flex-1 rounded border bg-card p-2"
                    placeholder="D+7/D+14 回填说明（咨询/订单/售后，无结果写原因）"
                    value={notes[t.task_id] ?? ''}
                    onChange={(e) => setNotes({ ...notes, [t.task_id]: e.target.value })} />
                  <Button onClick={() => act(() =>
                    api.realStoreBackfill(t.task_id, notes[t.task_id] ?? ''),
                    '结果已回填。')}>回填结果</Button>
                </div>
              )}
            </div>
          ))}
        </div>
      </SectionCard>
    </div>
  );
}
