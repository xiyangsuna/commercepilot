import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, ClipboardList, Download, FileSpreadsheet, FileText, HelpCircle, Presentation, RefreshCw, Sparkles, XCircle } from 'lucide-react';
import { API_BASE, friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard } from './shared';

/**
 * 办公能力包（deep2-office）：对齐千问办公/豆包工作/WorkBuddy 的六项能力，
 * 以工具+技能形态挂在 Agent 团队循环引擎上。建议导航归属：Agent 团队中心
 * （办公任务由团队执行、产出进待批准集合，与团队中心同一工作流）。
 * 接入片段（协调者合并）：在 App.tsx 导航中新增
 *   { key: 'office', label: '办公能力包', icon: FileText }
 * 并在页面路由中渲染 <OfficePack />。
 */

type Json = Record<string, unknown>;

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: init?.body instanceof FormData ? undefined : { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!resp.ok) {
    let msg = statusFriendlyMessage(resp.status);
    try {
      const data = (await resp.clone().json()) as { error?: { message?: string } };
      const m = data.error?.message;
      if (m && isUserFacingMessage(m)) msg = m;
    } catch { /* 非 JSON 错误走状态映射 */ }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}

const TABS = [
  { key: 'reports', label: '报告生成', icon: FileText },
  { key: 'sheets', label: '表格分析', icon: FileSpreadsheet },
  { key: 'ppt', label: 'PPT 生成', icon: Presentation },
  { key: 'minutes', label: '会议纪要', icon: ClipboardList },
  { key: 'qa', label: '办公问答', icon: HelpCircle },
  { key: 'tasks', label: '任务与待批准', icon: Sparkles },
] as const;

type TabKey = (typeof TABS)[number]['key'];

export default function OfficePack() {
  const [tab, setTab] = useState<TabKey>('reports');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [overview, setOverview] = useState<Json | null>(null);
  const [connectors, setConnectors] = useState<Json[]>([]);

  const [reportKind, setReportKind] = useState('weekly');
  const [keyword, setKeyword] = useState('宠物用品');
  const [report, setReport] = useState<Json | null>(null);
  const [outline, setOutline] = useState<{ title: string; bullets: string[] }[]>([]);
  const [deckId, setDeckId] = useState('');

  const [csvText, setCsvText] = useState('');
  const [sheet, setSheet] = useState<Json | null>(null);
  const [backfillConfirmed, setBackfillConfirmed] = useState(false);
  const [backfillResult, setBackfillResult] = useState('');

  const [minutesText, setMinutesText] = useState('');
  const [minutes, setMinutes] = useState<Json | null>(null);
  const [actions, setActions] = useState<Json[]>([]);

  const [question, setQuestion] = useState('');
  const [qaResult, setQaResult] = useState<Json | null>(null);

  const [taskKind, setTaskKind] = useState('organize');
  const [taskQuestion, setTaskQuestion] = useState('');
  const [outputs, setOutputs] = useState<Json[]>([]);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');

  const loadBase = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [ov, conn, acts, outs] = await Promise.all([
        req<Json>('/api/office/overview'),
        req<{ connectors: Json[] }>('/api/office/connectors'),
        req<{ items: Json[] }>('/api/office/actions'),
        req<{ items: Json[] }>('/api/office/outputs'),
      ]);
      setOverview(ov);
      setConnectors(conn.connectors || []);
      setActions(acts.items || []);
      setOutputs(outs.items || []);
    } catch (err) {
      setError(friendlyError(err, '办公能力包加载失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadBase(); }, [loadBase]);

  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    setNotice('');
    try {
      await fn();
    } catch (err) {
      setNotice(friendlyError(err, '操作失败，请稍后重试'));
    } finally {
      setBusy('');
    }
  };

  const generateReport = () => run('report', async () => {
    const rep = await req<Json>('/api/office/reports', {
      method: 'POST',
      body: JSON.stringify({ kind: reportKind, keyword, days: 7 }),
    });
    setReport(rep);
    setOutline([]);
    setDeckId('');
    setNotice('报告已生成，数字来自站内真实数据，可在下方预览与下载。');
  });

  const buildOutline = () => run('outline', async () => {
    if (!report) throw new Error('请先生成报告，再生成 PPT 大纲。');
    const out = await req<{ outline: { title: string; bullets: string[] }[] }>(
      `/api/office/reports/${String(report.id)}/outline`, { method: 'POST', body: '{}' });
    setOutline(out.outline || []);
    setTab('ppt');
  });

  const createDeck = () => run('deck', async () => {
    if (!report) throw new Error('请先生成报告。');
    const deck = await req<Json>('/api/office/decks', {
      method: 'POST',
      body: JSON.stringify({ report_id: report.id, outline }),
    });
    setDeckId(String(deck.id));
    setNotice('演示稿已生成，可下载 .pptx 文件。');
  });

  const analyzePaste = () => run('sheet', async () => {
    const s = await req<Json>('/api/office/sheets/text', {
      method: 'POST',
      body: JSON.stringify({ filename: '粘贴表格.csv', csv_text: csvText }),
    });
    setSheet(s);
    setBackfillResult('');
    setBackfillConfirmed(false);
  });

  const analyzeFile = (file: File) => run('sheet', async () => {
    const form = new FormData();
    form.append('file', file);
    const s = await req<Json>('/api/office/sheets', { method: 'POST', body: form });
    setSheet(s);
    setBackfillResult('');
    setBackfillConfirmed(false);
  });

  const doBackfill = () => run('backfill', async () => {
    if (!sheet) throw new Error('请先分析表格。');
    const res = await req<Json>(`/api/office/sheets/${String(sheet.id)}/backfill`, {
      method: 'POST',
      body: JSON.stringify({ confirmed: backfillConfirmed }),
    });
    setBackfillResult(`已通过${String(res.import_path)}回填，结果见站内对应域。`);
    void loadBase();
  });

  const extractMinutes = () => run('minutes', async () => {
    const m = await req<Json>('/api/office/minutes', {
      method: 'POST',
      body: JSON.stringify({ text: minutesText, title: '会议纪要' }),
    });
    setMinutes(m);
  });

  const confirmActions = () => run('actions', async () => {
    if (!minutes) throw new Error('请先提取纪要。');
    await req(`/api/office/minutes/${String(minutes.id)}/confirm-actions`, {
      method: 'POST', body: '{}',
    });
    const acts = await req<{ items: Json[] }>('/api/office/actions');
    setActions(acts.items || []);
    setNotice('待办已转入行动队列。');
  });

  const askQa = () => run('qa', async () => {
    setQaResult(await req<Json>('/api/office/qa', {
      method: 'POST', body: JSON.stringify({ question }),
    }));
  });

  const runTask = () => run('task', async () => {
    await req('/api/office/tasks', {
      method: 'POST',
      body: JSON.stringify({ task_kind: taskKind, question: taskQuestion }),
    });
    const outs = await req<{ items: Json[] }>('/api/office/outputs');
    setOutputs(outs.items || []);
    setNotice('任务已由循环引擎执行，产出已进入待批准集合。');
  });

  const decide = (id: string, approved: boolean) => run('decide', async () => {
    await req(`/api/office/outputs/${id}/decide`, {
      method: 'POST', body: JSON.stringify({ approved }),
    });
    const outs = await req<{ items: Json[] }>('/api/office/outputs');
    setOutputs(outs.items || []);
  });

  const probe = (id: string) => run('probe', async () => {
    const res = await req<Json>(`/api/office/connectors/${id}/probe`, { method: 'POST', body: '{}' });
    setNotice(String(res.message || '探活完成'));
  });

  if (loading) return <LoadingState label="正在加载办公能力包…" />;
  if (error) return <ErrorState text={error} onRetry={() => void loadBase()} />;

  const analysis = (sheet?.analysis || {}) as Json;
  const pivots = (analysis.pivots || []) as Json[];
  const anomalies = (analysis.anomalies || []) as Json[];
  const charts = (analysis.chart_suggestions || []) as Json[];

  return (
    <PageShell title="办公能力包" description="文档/表格/PPT/纪要/问答/任务，与电商数据打通"
      breadcrumb={['Agent 团队中心', '办公能力包']} workflow="生成→确认→下载/回填/批准"
      extra={<Button variant="outline" size="sm" onClick={() => void loadBase()}><RefreshCw className="mr-1 h-4 w-4" />刷新</Button>}>
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <MetricCard title="待批准产出" value={String(overview?.pending_outputs ?? 0)} hint="循环引擎产出，批准后可发布" />
        <MetricCard title="待办行动" value={String(overview?.pending_actions ?? 0)} hint="会议纪要确认后转入" />
        <MetricCard title="能力项" value="6" hint="报告/表格/PPT/纪要/问答/任务" />
      </div>

      <div className="mb-4 flex flex-wrap gap-2">
        {TABS.map((t) => (
          <Button key={t.key} size="sm" variant={tab === t.key ? 'default' : 'outline'} onClick={() => setTab(t.key)}>
            <t.icon className="mr-1 h-4 w-4" />{t.label}
          </Button>
        ))}
      </div>
      {notice && <p className="mb-3 rounded-md bg-muted px-3 py-2 text-sm">{notice}</p>}

      {tab === 'reports' && (
        <SectionCard title="文档/报告生成" description="经营周报、选品分析、复盘报告；数字来自站内真实数据，空域明示缺项。">
          <div className="flex flex-wrap items-center gap-2">
            {[{ k: 'weekly', l: '经营周报' }, { k: 'selection', l: '选品分析' }, { k: 'review', l: '复盘报告' }].map((o) => (
              <Button key={o.k} size="sm" variant={reportKind === o.k ? 'default' : 'outline'} onClick={() => setReportKind(o.k)}>{o.l}</Button>
            ))}
            {reportKind === 'selection' && <Input className="w-40" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="选品关键词" />}
            <Button size="sm" disabled={busy === 'report'} onClick={generateReport}>一键生成</Button>
            {report && <Button size="sm" variant="outline" onClick={buildOutline}>生成 PPT 大纲</Button>}
          </div>
          {report ? (
            <div className="mt-4 space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{String(report.title)}</span>
                <Badge variant="muted">{String(report.mode_label || '')}</Badge>
                {['md', 'docx', 'pdf'].map((f) => (
                  <a key={f} href={`${API_BASE}/api/office/reports/${String(report.id)}/download?format=${f}`}
                    className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-muted">
                    <Download className="h-3.5 w-3.5" />{f === 'md' ? 'Markdown' : f === 'docx' ? 'Word' : 'PDF'}
                  </a>
                ))}
              </div>
              <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs leading-5">{String(report.markdown || '')}</pre>
            </div>
          ) : <EmptyState title="暂无报告" description="选择报告类型后一键生成，生成结果可下载为 Word/PDF/Markdown。" />}
        </SectionCard>
      )}

      {tab === 'sheets' && (
        <SectionCard title="表格分析" description="上传订单/库存/竞品 CSV/XLSX，或粘贴 CSV；分析零写入，回填须确认。">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1 rounded-md border px-3 py-1.5 text-sm hover:bg-muted">
                上传 CSV/XLSX
                <input type="file" accept=".csv,.xlsx,.xlsm" className="hidden"
                  onChange={(e) => { const f = e.target.files?.[0]; if (f) void analyzeFile(f); }} />
              </label>
              <span className="text-xs text-muted-foreground">或在下方粘贴 CSV 文本</span>
            </div>
            <textarea className="h-32 w-full rounded-md border p-2 text-sm" value={csvText}
              onChange={(e) => setCsvText(e.target.value)} placeholder={'日期,商品名称,销量,金额\n2026-12-12,宠物饮水机,3,300'} />
            <Button size="sm" disabled={busy === 'sheet'} onClick={analyzePaste}>分析粘贴的表格</Button>
            {sheet && (
              <div className="space-y-3 text-sm">
                <p>类型：{String(sheet.sheet_kind)}｜行数：{String(analysis.total_rows)}｜清洗后：{String(analysis.cleaned_rows)}｜重复行：{String(analysis.duplicate_rows)}｜异常：{String(analysis.anomaly_count)}</p>
                <p className="text-xs text-muted-foreground">{String(analysis.mode_label || '')}</p>
                {pivots.map((p, i) => (
                  <div key={i}>
                    <p className="font-medium">透视：按 {String(p.group_by)} 汇总 {String(p.measure)}</p>
                    <ul className="ml-4 list-disc">
                      {((p.rows || []) as Json[]).slice(0, 8).map((r, j) => <li key={j}>{String(r.key)}：{String(r.sum)}</li>)}
                    </ul>
                  </div>
                ))}
                {anomalies.length > 0 && (
                  <div>
                    <p className="font-medium">异常标注</p>
                    <ul className="ml-4 list-disc">
                      {anomalies.slice(0, 8).map((a, i) => <li key={i}>{a.row ? `第 ${String(a.row)} 行 ` : ''}{String(a.column || '')}：{String(a.note)}</li>)}
                    </ul>
                  </div>
                )}
                {charts.length > 0 && <p>图表建议：{charts.map((c) => `${String(c.type)}（${String(c.x)} × ${String(c.y)}）`).join('；')}</p>}
                <label className="flex items-center gap-2">
                  <input type="checkbox" checked={backfillConfirmed} onChange={(e) => setBackfillConfirmed(e.target.checked)} />
                  我已核对分析结果，确认把清洗后数据回填到站内（走既有导入路径）
                </label>
                <Button size="sm" disabled={!backfillConfirmed || busy === 'backfill'} onClick={doBackfill}>确认回填</Button>
                {backfillResult && <p>{backfillResult}</p>}
              </div>
            )}
          </div>
        </SectionCard>
      )}

      {tab === 'ppt' && (
        <SectionCard title="PPT 生成" description="先在报告页生成大纲，确认或修改后生成 .pptx。">
          {outline.length === 0 ? (
            <EmptyState title="暂无大纲" description="先到「报告生成」生成一份报告，再点「生成 PPT 大纲」。" />
          ) : (
            <div className="space-y-3">
              {outline.map((s, i) => (
                <div key={i} className="rounded-md border p-3">
                  <Input value={s.title} onChange={(e) => {
                    const next = [...outline]; next[i] = { ...next[i], title: e.target.value }; setOutline(next);
                  }} />
                  <ul className="ml-4 mt-2 list-disc text-sm">
                    {s.bullets.map((b, j) => <li key={j}>{b}</li>)}
                  </ul>
                </div>
              ))}
              <div className="flex items-center gap-2">
                <Button size="sm" disabled={busy === 'deck'} onClick={createDeck}>确认大纲并生成 PPT</Button>
                {deckId && (
                  <a href={`${API_BASE}/api/office/decks/${deckId}/download`}
                    className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs hover:bg-muted">
                    <Download className="h-3.5 w-3.5" />下载 .pptx
                  </a>
                )}
              </div>
            </div>
          )}
        </SectionCard>
      )}

      {tab === 'minutes' && (
        <SectionCard title="会议纪要" description="粘贴会议文本，规则提取决议/待办/负责人；待办确认后转行动队列。">
          <div className="space-y-3">
            <textarea className="h-36 w-full rounded-md border p-2 text-sm" value={minutesText}
              onChange={(e) => setMinutesText(e.target.value)}
              placeholder={'会议决定：下周一上新。\n张三负责整理素材，周四前完成。'} />
            <Button size="sm" disabled={busy === 'minutes'} onClick={extractMinutes}>提取纪要</Button>
            {minutes && (
              <div className="space-y-2 text-sm">
                <p className="text-xs text-muted-foreground">{String(minutes.mode_label || '')}</p>
                <p className="font-medium">决议</p>
                <ul className="ml-4 list-disc">{((minutes.decisions || []) as string[]).map((d, i) => <li key={i}>{d}</li>)}</ul>
                <p className="font-medium">待办</p>
                <ul className="ml-4 list-disc">
                  {((minutes.actions || []) as Json[]).map((a, i) => (
                    <li key={i}>{String(a.title)}（负责人：{String(a.owner)}{a.due ? `，截止：${String(a.due)}` : ''}）</li>
                  ))}
                </ul>
                <Button size="sm" variant="outline" onClick={confirmActions}>确认待办转入行动队列</Button>
              </div>
            )}
            <div>
              <p className="font-medium">行动队列</p>
              {actions.length === 0 ? <p className="text-sm text-muted-foreground">暂无待办。</p> : (
                <ul className="ml-4 list-disc text-sm">
                  {actions.map((a) => (
                    <li key={String(a.id)}>{String(a.title)}（{String(a.owner)}，{String(a.status)}）</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </SectionCard>
      )}

      {tab === 'qa' && (
        <SectionCard title="办公问答助手" description="基于站内知识库与数据快照回答，每条事实带引用；无依据时明示。">
          <div className="flex flex-wrap gap-2">
            <Input className="min-w-64 flex-1" value={question} onChange={(e) => setQuestion(e.target.value)}
              placeholder="例如：退款售后怎么回复 / 近7天销售金额多少" />
            <Button size="sm" disabled={busy === 'qa'} onClick={askQa}>提问</Button>
          </div>
          {qaResult && (
            <div className="mt-3 space-y-2 text-sm">
              <pre className="whitespace-pre-wrap rounded-md bg-muted p-3">{String(qaResult.answer || '')}</pre>
              <p className="text-xs text-muted-foreground">{String(qaResult.mode_label || '')}</p>
              {((qaResult.citations || []) as Json[]).map((c, i) => (
                <p key={i} className="text-xs">引用：{String(c.title)}{c.source_url ? `（${String(c.source_url)}）` : ''}</p>
              ))}
            </div>
          )}
        </SectionCard>
      )}

      {tab === 'tasks' && (
        <div className="space-y-4">
          <SectionCard title="办公任务执行" description="整理资料/生成文案/数据核对走自主循环引擎，产出进入待批准集合。">
            <div className="flex flex-wrap gap-2">
              {[{ k: 'organize', l: '整理资料' }, { k: 'copywriting', l: '生成文案' }, { k: 'data_check', l: '数据核对' }].map((o) => (
                <Button key={o.k} size="sm" variant={taskKind === o.k ? 'default' : 'outline'} onClick={() => setTaskKind(o.k)}>{o.l}</Button>
              ))}
              <Input className="min-w-64 flex-1" value={taskQuestion} onChange={(e) => setTaskQuestion(e.target.value)} placeholder="写清要办的办公任务" />
              <Button size="sm" disabled={busy === 'task'} onClick={runTask}>执行任务</Button>
            </div>
          </SectionCard>
          <SectionCard title="待批准集合" description="批准后可生成网页发布载荷（发布由发布管理执行）。">
            {outputs.length === 0 ? <EmptyState title="暂无产出" description="执行办公任务后，产出会出现在这里等待批准。" /> : (
              <div className="space-y-3">
                {outputs.map((o) => (
                  <div key={String(o.id)} className="rounded-md border p-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{String(o.title)}</span>
                      <Badge variant={o.status === 'approved' ? 'success' : o.status === 'rejected' ? 'warning' : 'muted'}>{String(o.status)}</Badge>
                      {o.status === 'pending' && (
                        <>
                          <Button size="sm" variant="outline" onClick={() => decide(String(o.id), true)}><CheckCircle2 className="mr-1 h-4 w-4" />批准</Button>
                          <Button size="sm" variant="outline" onClick={() => decide(String(o.id), false)}><XCircle className="mr-1 h-4 w-4" />驳回</Button>
                        </>
                      )}
                    </div>
                    <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted p-2 text-xs">{String(o.content || '')}</pre>
                  </div>
                ))}
              </div>
            )}
          </SectionCard>
          <SectionCard title="外部平台对接" description="千问/豆包走官方模型 API；WorkBuddy 走开放平台 Open API + MCP。未配置时明示。">
            <div className="space-y-3 text-sm">
              {connectors.map((c) => (
                <div key={String(c.id)} className="rounded-md border p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{String(c.platform)}</span>
                    <Badge variant={c.status === 'configured' ? 'success' : 'warning'}>{String(c.status)}</Badge>
                    <Button size="sm" variant="outline" onClick={() => probe(String(c.id))}>探活</Button>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">{String(c.note || '')}</p>
                  <p className="mt-1 text-xs">能力对齐：{String(c.office_alignment || '')}</p>
                </div>
              ))}
            </div>
          </SectionCard>
        </div>
      )}
    </PageShell>
  );
}
