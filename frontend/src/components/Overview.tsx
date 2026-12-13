import { useCallback, useEffect, useRef, useState } from 'react';
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip, Legend } from 'recharts';
import type { Summary, Brand, Candidate, TeamRun } from '../types';
import { api, liveMode, pushLocalRun } from '../api';
import AgentGraph from './AgentGraph';
import KpiCard from './KpiCard';
import TrendChart from './TrendChart';
import HotspotList from './HotspotList';
import RadarView from './RadarView';
import ConnectorStatusCard from './ConnectorStatusCard';
import { DemoBadge, ErrorState, Skeleton } from './shared';

const PIE_COLORS = ['#0891b2', '#65a30d', '#d97706', '#ea580c', '#c026d3', '#0284c7', '#e11d48', '#64748b', '#16a34a'];

export default function Overview({ market, replayRun, onRunsChanged }: { market: string; replayRun: TeamRun | null; onRunsChanged: () => void }) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [brands, setBrands] = useState<Brand[]>([]);
  const [topCand, setTopCand] = useState<Candidate | null>(null);
  const [goal, setGoal] = useState('分析宠物用品跨境选品机会，给出可下单建议');
  const [run, setRun] = useState<TeamRun | null>(null);
  const [activeIdx, setActiveIdx] = useState(0);
  const [animating, setAnimating] = useState(false);
  const [runBusy, setRunBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [report, setReport] = useState('');
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);

  const loadAll = useCallback(async (m: string) => {
    setLoading(true);
    try {
      const [s, b, a] = await Promise.all([api.summary(m), api.brands(m), api.analyze('', m, 10000)]);
      setSummary(s); setBrands(b.items); setTopCand(a.candidates[0] ?? null); setErr('');
    } catch (e) { setErr(e instanceof Error ? e.message : '数据加载失败'); }
    setLoading(false);
  }, []);

  useEffect(() => { void loadAll(market); }, [market, loadAll]);

  const playSteps = useCallback((r: TeamRun) => {
    timers.current.forEach(clearTimeout); timers.current = [];
    setRun(r); setActiveIdx(0); setAnimating(true);
    r.steps.forEach((_, i) => { timers.current.push(setTimeout(() => setActiveIdx(i + 1), 700 * (i + 1))); });
    timers.current.push(setTimeout(() => setAnimating(false), 700 * r.steps.length + 200));
  }, []);

  useEffect(() => { if (replayRun) playSteps(replayRun); }, [replayRun, playSteps]);

  const runTeam = async () => {
    if (!goal.trim() || runBusy) return;
    setRunBusy(true); setErr('');
    try {
      const r = await api.runTeam(goal, market);
      if (!liveMode) pushLocalRun(r);
      onRunsChanged();
      playSteps(r);
      void loadAll(market);
    } catch (e) { setErr(e instanceof Error ? e.message : '运行失败'); }
    setRunBusy(false);
  };

  const resume = async (decision: 'approve' | 'reject') => {
    if (!run) return;
    try { await api.resumeRun(run.run_id, decision); setRun({ ...run, status: 'completed', approvals: run.approvals.map((a) => ({ ...a, status: decision === 'approve' ? 'approved' : 'rejected' })) }); onRunsChanged(); }
    catch (e) { setErr(e instanceof Error ? e.message : '审批失败'); }
  };

  const loadReport = async () => { try { setReport((await api.dailyReport()).markdown); } catch (e) { setErr(e instanceof Error ? e.message : '简报加载失败'); } };
  const pieData = brands.slice(0, 8).map((b) => ({ name: b.name, value: Math.round(b.sov * 1000) / 10 }));

  return (
    <div className="space-y-4">
      {err && <ErrorState text={`出错了：${err}。可切换市场或稍后重试。`} onRetry={() => void loadAll(market)} />}
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="card p-4 xl:col-span-2">
          <div className="card-head">
            <span className="card-title">Agent 运行图</span>
            <span className="card-sub">一句话目标，总控调度专家协作</span>
            <span className="card-actions">
              <span className="badge" style={animating || runBusy ? { color: '#0369a1', borderColor: '#7dd3fc', background: '#f0f9ff' } : run ? { color: '#4d7c0f', borderColor: '#bef264', background: '#f7fee7' } : { color: '#64748b', borderColor: '#cbd5e1' }}>{animating || runBusy ? '运行中' : run ? '已完成' : '待运行'}</span>
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            <input className="input" style={{ flex: '1 1 280px' }} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="输入运营目标，如：分析宠物用品跨境选品机会" onKeyDown={(e) => { if (e.key === 'Enter') void runTeam(); }} aria-label="运营目标" />
            <button className="btn btn-primary" disabled={runBusy} onClick={() => void runTeam()}>{runBusy ? '团队运行中…' : '运行 Agent Team'}</button>
            {run && !animating && <button className="btn" onClick={() => playSteps(run)}>回放上次运行</button>}
          </div>
          <AgentGraph steps={run?.steps ?? []} activeIndex={animating ? activeIdx : (run?.steps.length ?? 0)} running={animating} />
          {run && !animating && <p className="mt-2 text-sm text-slate-800">结论：{run.conclusions} <span className="text-xs text-slate-500">（trace {run.trace_id}）</span></p>}
          {run?.status === 'awaiting_approval' && !animating && (
            <div className="mt-3 rounded-xl p-3 flex flex-wrap gap-2 items-center" style={{ background: '#fffbeb', border: '1px solid #fcd34d' }}>
              <span className="text-sm font-semibold" style={{ color: '#b45309' }}>审批门：存在待批准动作（{run.approvals.map((a) => a.type).join('、')}），批准后团队将继续执行。</span>
              <span className="ml-auto flex gap-2"><button className="btn btn-lime" onClick={() => void resume('approve')}>批准</button><button className="btn btn-danger" onClick={() => void resume('reject')}>拒绝</button></span>
            </div>
          )}
        </div>
        <div className="card p-4">
          <div className="card-head">
            <span className="card-title">热点排行</span>
            <span className="card-actions">{summary && <DemoBadge show={summary.is_demo} />}</span>
          </div>
          {summary ? <HotspotList items={summary.top_hotspots} compact /> : <p className="text-sm text-slate-500 py-8 text-center">热点加载中…</p>}
        </div>
      </div>
      {loading && !summary && <Skeleton rows={2} label="正在加载总览数据…" />}
      {summary && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-3">
            <KpiCard label="热点数" value={summary.kpis.hotspot_count} hint={summary.is_demo ? '含演示数据' : ''} />
            <KpiCard label="品牌数" value={summary.kpis.brand_count} accent="#65a30d" />
            <KpiCard label="平均速度" value={summary.kpis.avg_velocity} decimals={1} suffix="×" />
            <KpiCard label="待批工单" value={summary.kpis.pending_tickets} accent="#d97706" hint="去客服台审批" />
            <KpiCard label="GO 候选" value={summary.kpis.go_candidates} accent="#65a30d" hint="选品实验室查看" />
          </div>
          <div className="grid gap-4 xl:grid-cols-3">
            <div className="card p-4 xl:col-span-2">
              <div className="card-head"><span className="card-title">市场热度趋势</span><span className="card-sub">跨境 / 国内双线</span><span className="card-actions"><DemoBadge show={summary.is_demo} /></span></div>
              <TrendChart data={summary.trend_series} />
            </div>
            <div className="card p-4">
              <div className="card-head"><span className="card-title">品牌 SOV</span><span className="card-sub">声量份额</span></div>
              {pieData.length ? <ResponsiveContainer width="100%" height={240}><PieChart><Pie data={pieData} dataKey="value" nameKey="name" innerRadius={55} outerRadius={90} paddingAngle={2}>{pieData.map((_, i) => <Cell key={i} fill={PIE_COLORS[i % PIE_COLORS.length]} />)}</Pie><Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #e2e8f0' }} /><Legend /></PieChart></ResponsiveContainer> : <p className="text-sm text-slate-500 py-8 text-center">暂无品牌数据</p>}
            </div>
          </div>
          <div className="grid gap-4 xl:grid-cols-3">
            <div className="card p-4">
              <div className="card-head"><span className="card-title">选品雷达</span><span className="card-sub">Top 候选五维评分</span></div>
              {topCand ? <><RadarView c={topCand} height={240} /><p className="text-sm text-center text-slate-700">{topCand.name} · 总分 {topCand.total_score} · {topCand.verdict.toUpperCase()} <DemoBadge show={topCand.is_demo} /></p></> : <p className="text-sm text-slate-500 py-8 text-center">暂无选品候选</p>}
            </div>
            <div className="xl:col-span-2"><ConnectorStatusCard /></div>
          </div>
          <div className="card p-4">
            <div className="card-head"><span className="card-title">每日简报</span><span className="card-sub">热点 · 品牌 · 客服 · 选品</span><span className="card-actions"><button className="btn" onClick={() => void loadReport()}>拉取简报</button></span></div>
            {report ? <pre className="whitespace-pre-wrap text-sm text-slate-800" style={{ fontFamily: 'inherit' }}>{report}</pre> : <p className="text-sm text-slate-500">点击「拉取简报」生成今日运营简报（热点、品牌、客服、选品建议）。</p>}
          </div>
        </>
      )}
    </div>
  );
}
