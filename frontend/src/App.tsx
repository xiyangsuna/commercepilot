import { useCallback, useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip, Legend } from 'recharts';
import type { Summary, Hotspot, Brand, Candidate, TeamRun } from './types';
import { api, probeHealth, liveMode, healthInfo, pushLocalRun } from './api';
import AgentGraph from './components/AgentGraph';
import KpiCard from './components/KpiCard';
import TrendChart from './components/TrendChart';
import HotspotList from './components/HotspotList';
import BrandPanel from './components/BrandPanel';
import SelectionLab, { RadarView } from './components/SelectionLab';
import SupportDesk from './components/SupportDesk';
import SourcesPanel from './components/SourcesPanel';
import RunsPanel from './components/RunsPanel';
import { DemoBadge, ErrorBox } from './components/shared';

const TABS = ['总览', '热点中心', '品牌雷达', '选品实验室', '客服台', '数据源', '运行记录'] as const;
const MARKETS = [{ v: 'cross_border', label: '跨境' }, { v: 'domestic', label: '国内' }, { v: 'both', label: '双市场' }];
const PIE_COLORS = ['#22d3ee', '#a3e635', '#facc15', '#f97316', '#e879f9', '#38bdf8', '#fb7185', '#94a3b8', '#4ade80'];

export default function App() {
  const [ready, setReady] = useState(false);
  const [live, setLive] = useState(false);
  const [tab, setTab] = useState<(typeof TABS)[number]>('总览');
  const [market, setMarket] = useState('both');
  const [summary, setSummary] = useState<Summary | null>(null);
  const [hotspots, setHotspots] = useState<Hotspot[]>([]);
  const [brands, setBrands] = useState<Brand[]>([]);
  const [topCand, setTopCand] = useState<Candidate | null>(null);
  const [goal, setGoal] = useState('分析宠物用品跨境选品机会，给出可下单建议');
  const [run, setRun] = useState<TeamRun | null>(null);
  const [activeIdx, setActiveIdx] = useState(0);
  const [animating, setAnimating] = useState(false);
  const [runBusy, setRunBusy] = useState(false);
  const [err, setErr] = useState('');
  const [runsKey, setRunsKey] = useState(0);
  const [report, setReport] = useState('');
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);

  const loadAll = useCallback(async (m: string) => {
    try {
      const [s, h, b, a] = await Promise.all([api.summary(m), api.hotspots(m), api.brands(m), api.analyze('', m, 10000)]);
      setSummary(s); setHotspots(h.items); setBrands(b.items); setTopCand(a.candidates[0] ?? null);
    } catch (e) { setErr(e instanceof Error ? e.message : '数据加载失败'); }
  }, []);

  useEffect(() => { (async () => { const ok = await probeHealth(); setLive(ok); setReady(true); await loadAll('both'); })(); }, [loadAll]);
  useEffect(() => { if (ready) void loadAll(market); }, [market, ready, loadAll]);

  const playSteps = useCallback((r: TeamRun) => {
    timers.current.forEach(clearTimeout); timers.current = [];
    setRun(r); setActiveIdx(0); setAnimating(true);
    r.steps.forEach((_, i) => { timers.current.push(setTimeout(() => setActiveIdx(i + 1), 700 * (i + 1))); });
    timers.current.push(setTimeout(() => setAnimating(false), 700 * r.steps.length + 200));
  }, []);

  const runTeam = async () => {
    if (!goal.trim() || runBusy) return;
    setRunBusy(true); setErr('');
    try {
      const r = await api.runTeam(goal, market);
      if (!liveMode) pushLocalRun(r);
      setRunsKey((k) => k + 1);
      playSteps(r);
      void loadAll(market);
    } catch (e) { setErr(e instanceof Error ? e.message : '运行失败'); }
    setRunBusy(false);
  };

  const resume = async (decision: 'approve' | 'reject') => {
    if (!run) return;
    try { await api.resumeRun(run.run_id, decision); setRun({ ...run, status: 'completed', approvals: run.approvals.map((a) => ({ ...a, status: decision === 'approve' ? 'approved' : 'rejected' })) }); setRunsKey((k) => k + 1); }
    catch (e) { setErr(e instanceof Error ? e.message : '审批失败'); }
  };

  const loadReport = async () => { try { setReport((await api.dailyReport()).markdown); } catch (e) { setErr(e instanceof Error ? e.message : '简报加载失败'); } };

  const engineLabel = live ? (healthInfo?.engine_mode === 'llm-assisted' ? 'BYOK 增强' : '规则引擎') : '规则引擎（演示）';
  const pieData = brands.slice(0, 8).map((b) => ({ name: b.name, value: Math.round(b.sov * 1000) / 10 }));

  return (
    <div className="min-h-screen" style={{ background: '#0a0f1a' }}>
      <header className="sticky top-0 z-20 border-b border-slate-800" style={{ background: 'rgba(10,15,26,.92)', backdropFilter: 'blur(8px)' }}>
        <div className="mx-auto max-w-7xl px-4 py-3 flex flex-wrap gap-3 items-center">
          <div>
            <div className="text-xl font-bold tracking-tight">Commerce<span style={{ color: '#22d3ee' }}>Pilot</span></div>
            <div className="text-xs text-slate-400">多 Agent 电商运营团队 · 跨境 + 国内</div>
          </div>
          <div className="flex rounded-xl overflow-hidden border border-slate-700 ml-auto" role="group" aria-label="市场切换">
            {MARKETS.map((m) => <button key={m.v} onClick={() => setMarket(m.v)} className="px-4 py-2 text-sm font-semibold" style={{ background: market === m.v ? '#0891b2' : '#0f172a', color: market === m.v ? '#ecfeff' : '#94a3b8' }}>{m.label}</button>)}
          </div>
          <span className="flex items-center gap-2 text-xs"><span className="inline-block w-2.5 h-2.5 rounded-full" style={{ background: live ? '#a3e635' : '#facc15', boxShadow: `0 0 8px ${live ? '#a3e635' : '#facc15'}` }} />{live ? '后端已连接' : '演示模式'}</span>
          <span className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{engineLabel}</span>
        </div>
        <nav className="mx-auto max-w-7xl px-4 pb-2 flex gap-1 overflow-x-auto">
          {TABS.map((t) => <button key={t} onClick={() => setTab(t)} className="px-4 py-2 rounded-lg text-sm font-semibold whitespace-nowrap" style={{ background: tab === t ? '#1e293b' : 'transparent', color: tab === t ? '#22d3ee' : '#94a3b8', border: `1px solid ${tab === t ? '#22d3ee' : 'transparent'}` }}>{t}</button>)}
        </nav>
      </header>

      {!live && ready && (
        <div className="mx-auto max-w-7xl px-4 mt-3"><div className="rounded-xl px-4 py-2 text-sm font-semibold text-center" style={{ background: '#422006', border: '1px solid #713f12', color: '#facc15' }}>演示模式（后端未连接）— 当前展示内置演示数据，启动后端后将自动切换为真实 API</div></div>
      )}

      <main className="mx-auto max-w-7xl px-4 py-4 pb-12">
        {err && <div className="mb-4"><ErrorBox text={`出错了：${err}。可切换市场或稍后重试。`} /></div>}
        {!ready && <p className="text-slate-400 py-10 text-center">正在探测后端连接…</p>}
        <AnimatePresence mode="wait">
          <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.2 }}>
            {tab === '总览' && (
              <div className="space-y-4">
                <div className="card p-4">
                  <div className="flex flex-wrap gap-2">
                    <input className="input" style={{ flex: '1 1 320px' }} value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="输入运营目标，如：分析宠物用品跨境选品机会" onKeyDown={(e) => { if (e.key === 'Enter') void runTeam(); }} />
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
            )}
            {tab === '热点中心' && <HotspotList items={hotspots} />}
            {tab === '品牌雷达' && <BrandPanel brands={brands} />}
            {tab === '选品实验室' && <SelectionLab market={market} />}
            {tab === '客服台' && <SupportDesk />}
            {tab === '数据源' && <SourcesPanel />}
            {tab === '运行记录' && <RunsPanel refreshKey={runsKey} onReplay={(r) => { setTab('总览'); setTimeout(() => playSteps(r), 60); }} />}
          </motion.div>
        </AnimatePresence>
      </main>
      <footer className="border-t border-slate-800 py-4 text-center text-xs text-slate-500">CommercePilot · LangGraph 外层编排 + OpenAI Agents SDK 内层执行 · 规则引擎默认可用，BYOK 可选增强 · 演示数据均有标记</footer>
    </div>
  );
}
