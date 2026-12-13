import { useCallback, useEffect, useRef, useState } from 'react';
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip, Legend } from 'recharts';
import type { Summary, Brand, Candidate, TeamRun } from '../types';
import { api, liveMode, pushLocalRun } from '../api';
import AgentGraph from './AgentGraph';
import KpiCard from './KpiCard';
import TrendChart from './TrendChart';
import HotspotList from './HotspotList';
import RadarView from './RadarView';
import { DemoBadge, ErrorState, Skeleton } from './shared';

const PIE_COLORS = ['#22d3ee', '#a3e635', '#facc15', '#f97316', '#e879f9', '#38bdf8', '#fb7185', '#94a3b8', '#4ade80'];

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
      <div className="card p-4">
        <div className="flex flex-wrap gap-2">
          <input className="input" style={{ flex: '1 1 320px' }} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="输入运营目标，如：分析宠物用品跨境选品机会" onKeyDown={(e) => { if (e.key === 'Enter') void runTeam(); }} aria-label="运营目标" />
          <button className="btn btn-primary" disabled={runBusy} onClick={() => void runTeam()}>{runBusy ? '团队运行中…' : '运行 Agent Team'}</button>
          {run && !animating && <button className="btn" onClick={() => playSteps(run)}>回放上次运行</button>}
        </div>
        <AgentGraph steps={run?.steps ?? []} activeIndex={animating ? activeIdx : (run?.steps.length ?? 0)} running={animating} />
        {run && !animating && <p className="mt-2 text-sm text-slate-200">结论：{run.conclusions} <span className="text-xs text-slate-500">（trace {run.trace_id}）</span></p>}
        {run?.status === 'awaiting_approval' && !animating && (
          <div className="mt-3 rounded-xl p-3 flex flex-wrap gap-2 items-center" style={{ background: '#422006', border: '1px solid #713f12' }}>
            <span className="text-sm font-semibold" style={{ color: '#facc15' }}>审批门：存在待批准动作（{run.approvals.map((a) => a.type).join('、')}），批准后团队将继续执行。</span>
            <span className="ml-auto flex gap-2"><button className="btn btn-lime" onClick={() => void resume('approve')}>批准</button><button className="btn btn-danger" onClick={() => void resume('reject')}>拒绝</button></span>
          </div>
        )}
      </div>
      {loading && !summary && <Skeleton rows={2} label="正在加载总览数据…" />}
      {summary && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <KpiCard label="热点数" value={summary.kpis.hotspot_count} hint={summary.is_demo ? '含演示数据' : ''} />
            <KpiCard label="品牌数" value={summary.kpis.brand_count} accent="#a3e635" />
            <KpiCard label="平均速度" value={summary.kpis.avg_velocity} decimals={1} suffix="×" />
            <KpiCard label="待批工单" value={summary.kpis.pending_tickets} accent="#facc15" hint="去客服台审批" />
            <KpiCard label="GO 候选" value={summary.kpis.go_candidates} accent="#a3e635" hint="选品实验室查看" />
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="card p-4"><h4 className="font-semibold mb-2">市场热度趋势 <DemoBadge show={summary.is_demo} /></h4><TrendChart data={summary.trend_series} /></div>
            <div className="card p-4"><h4 className="font-semibold mb-2">品牌 SOV</h4>
              {pieData.length ? <ResponsiveContainer width="100%" height={240}><PieChart><Pie data={pieData} dataKey="value" nameKey="name" innerRadius={55} outerRadius={90} paddingAngle={2}>{pieData.map((_, i) => <Cell key={i} fill={PIE_COLORS[i % PIE_COLORS.length]} />)}</Pie><Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} /><Legend /></PieChart></ResponsiveContainer> : <p className="text-sm text-slate-500 py-8 text-center">暂无品牌数据</p>}
            </div>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="card p-4"><h4 className="font-semibold mb-3">热点排行</h4><HotspotList items={summary.top_hotspots} compact /></div>
            <div className="card p-4"><h4 className="font-semibold mb-2">选品雷达（Top 候选）</h4>{topCand ? <><RadarView c={topCand} height={240} /><p className="text-sm text-center text-slate-300">{topCand.name} · 总分 {topCand.total_score} · {topCand.verdict.toUpperCase()} <DemoBadge show={topCand.is_demo} /></p></> : <p className="text-sm text-slate-500 py-8 text-center">暂无选品候选</p>}</div>
          </div>
        </>
      )}
      <div className="card p-4">
        <div className="flex gap-2 items-center"><h4 className="font-semibold">每日简报</h4><button className="btn ml-auto" onClick={() => void loadReport()}>拉取简报</button></div>
        {report ? <pre className="mt-3 whitespace-pre-wrap text-sm text-slate-200" style={{ fontFamily: 'inherit' }}>{report}</pre> : <p className="mt-2 text-sm text-slate-500">点击「拉取简报」生成今日运营简报（热点、品牌、客服、选品建议）。</p>}
      </div>
    </div>
  );
}
