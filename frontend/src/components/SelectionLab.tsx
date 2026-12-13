import { useEffect, useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import { RadarChart, Radar, PolarGrid, PolarAngleAxis, PolarRadiusAxis, ResponsiveContainer, Tooltip } from 'recharts';
import type { Candidate, ProfitInput, Scores } from '../types';
import { api } from '../api';
import { calcProfit } from '../demoData';
import { DemoBadge, MarketBadge, Empty } from './shared';

const SCORE_LABELS: Record<keyof Scores, string> = { demand: '需求', competition: '竞争', margin: '毛利', trend: '趋势', risk: '风险' };
const VERDICT: Record<string, { label: string; color: string; bg: string }> = { go: { label: 'GO', color: '#a3e635', bg: '#1a2e05' }, watch: { label: 'WATCH', color: '#facc15', bg: '#422006' }, no_go: { label: 'NO-GO', color: '#ef4444', bg: '#450a0a' } };

function Slider({ label, value, min, max, step = 1, fmt, onChange }: { label: string; value: number; min: number; max: number; step?: number; fmt: (v: number) => string; onChange: (v: number) => void }) {
  return (
    <div>
      <div className="flex justify-between text-xs"><span className="text-slate-400">{label}</span><span style={{ color: '#22d3ee' }}>{fmt(value)}</span></div>
      <input type="range" className="w-full" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
    </div>
  );
}

export function RadarView({ c, height = 260 }: { c: Candidate; height?: number }) {
  const data = (Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => ({ dim: SCORE_LABELS[k], score: c.scores[k] }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <RadarChart data={data}><PolarGrid stroke="#1e293b" /><PolarAngleAxis dataKey="dim" tick={{ fill: '#94a3b8', fontSize: 12 }} /><PolarRadiusAxis domain={[0, 100]} tick={{ fill: '#64748b', fontSize: 10 }} /><Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} /><Radar name={c.name} dataKey="score" stroke="#22d3ee" fill="#22d3ee" fillOpacity={0.3} /></RadarChart>
    </ResponsiveContainer>
  );
}

export default function SelectionLab({ market }: { market: string }) {
  const [keyword, setKeyword] = useState('宠物用品');
  const [mkt, setMkt] = useState(market);
  const [budget, setBudget] = useState(10000);
  const [cands, setCands] = useState<Candidate[]>([]);
  const [sel, setSel] = useState<Candidate | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [weights, setWeights] = useState<Scores>({ demand: 0.25, competition: 0.2, margin: 0.25, trend: 0.15, risk: 0.15 });
  const [pf, setPf] = useState<ProfitInput>({ price_cny: 299, cost_cny: 128, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.1, return_rate: 0.08, return_loss_rate: 0.5, fixed_cost_cny: 3000 });
  const [profit, setProfit] = useState(() => calcProfit(pf));

  useEffect(() => { setMkt(market); }, [market]);
  useEffect(() => { setProfit(calcProfit(pf)); }, [pf]);

  const run = async (w: Scores = weights) => {
    setLoading(true); setErr('');
    try {
      const sum = Object.values(w).reduce((a, b) => a + b, 0) || 1;
      const norm = Object.fromEntries(Object.entries(w).map(([k, v]) => [k, v / sum])) as unknown as Scores;
      const r = await api.analyze(keyword, mkt, budget, norm);
      setCands(r.candidates); setSel(r.candidates[0] ?? null);
      if (r.candidates[0]) setPf((p) => ({ ...p, price_cny: r.candidates[0].price_cny, cost_cny: r.candidates[0].cost_cny }));
    } catch (e) { setErr(e instanceof Error ? e.message : '分析失败'); }
    setLoading(false);
  };
  useEffect(() => { void run(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const pct = (v: number) => `${Math.round(v * 100)}%`;
  const money = (v: number) => `¥${v}`;
  const breakevenText = useMemo(() => (profit.breakeven_units == null ? '无法回本（单件亏损）' : `${profit.breakeven_units} 单`), [profit]);

  return (
    <div className="space-y-4">
      <div className="card p-4 flex flex-wrap gap-2 items-end">
        <div style={{ flex: '1 1 200px' }}><label className="text-xs text-slate-400">关键词</label><input className="input" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="如：宠物用品 / 汽车收纳" /></div>
        <div style={{ flex: '0 1 150px' }}><label className="text-xs text-slate-400">市场</label><select className="input" value={mkt} onChange={(e) => setMkt(e.target.value)}><option value="cross_border">跨境</option><option value="domestic">国内</option><option value="both">双市场</option></select></div>
        <div style={{ flex: '0 1 150px' }}><label className="text-xs text-slate-400">预算（元）</label><input className="input" type="number" value={budget} onChange={(e) => setBudget(Number(e.target.value))} /></div>
        <button className="btn btn-primary" disabled={loading} onClick={() => void run()}>{loading ? '分析中…' : '开始选品分析'}</button>
      </div>
      {err && <p className="text-sm" style={{ color: '#fca5a5' }}>分析失败：{err}</p>}
      <div className="grid gap-4 lg:grid-cols-5">
        <div className="lg:col-span-3 space-y-3">
          {cands.length === 0 && !loading && <Empty text="暂无候选，输入关键词后点击分析" />}
          {cands.map((c) => {
            const v = VERDICT[c.verdict];
            return (
              <motion.div key={c.id} layout className="card p-4 cursor-pointer" style={{ borderColor: sel?.id === c.id ? '#22d3ee' : '#1e293b' }} onClick={() => { setSel(c); setPf((p) => ({ ...p, price_cny: c.price_cny, cost_cny: c.cost_cny })); }}>
                <div className="flex flex-wrap gap-2 items-center">
                  <span className="font-semibold">{c.name}</span><DemoBadge show={c.is_demo} /><MarketBadge m={c.market} />
                  <span className="badge" style={{ color: v.color, borderColor: v.color, background: v.bg }}>{v.label}</span>
                  <span className="ml-auto text-lg font-bold" style={{ color: '#22d3ee' }}>{c.total_score}</span>
                </div>
                <div className="mt-2 grid grid-cols-5 gap-2">
                  {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => (
                    <div key={k}><div className="text-xs text-slate-500">{SCORE_LABELS[k]} {c.scores[k]}</div><div className="h-1.5 rounded" style={{ background: '#1e293b' }}><div className="h-1.5 rounded" style={{ background: '#a3e635', width: `${c.scores[k]}%` }} /></div></div>
                  ))}
                </div>
                <p className="mt-2 text-xs text-slate-400">{c.verdict_reason}</p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-300">
                  <span>售价 ¥{c.price_cny}</span><span>货源 ¥{c.cost_cny}</span>
                  <span style={{ color: c.profit.unit_profit >= 0 ? '#a3e635' : '#ef4444' }}>单件利润 ¥{c.profit.unit_profit}（{Math.round(c.profit.margin_rate * 100)}%）</span>
                  <span>回本 {c.profit.breakeven_units ?? '—'} 单</span>
                  {c.platforms.map((p) => <span key={p} className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>{p}</span>)}
                  {c.approval_status === 'pending_approval' && <span className="badge" style={{ color: '#facc15', borderColor: '#713f12' }}>待审批</span>}
                </div>
              </motion.div>
            );
          })}
          <div className="card p-4">
            <h4 className="font-semibold mb-2">五维权重（调整后重跑）</h4>
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => <Slider key={k} label={SCORE_LABELS[k]} value={weights[k]} min={0} max={0.5} step={0.05} fmt={pct} onChange={(v) => setWeights((w) => ({ ...w, [k]: v }))} />)}
            </div>
            <button className="btn mt-3" disabled={loading} onClick={() => void run()}>按新权重重跑分析</button>
          </div>
        </div>
        <div className="lg:col-span-2 space-y-4">
          <div className="card p-4">
            <h4 className="font-semibold">五维雷达{sel ? ` · ${sel.name}` : ''}</h4>
            {sel ? <RadarView c={sel} /> : <Empty text="点选左侧候选查看雷达图" />}
          </div>
          <div className="card p-4">
            <h4 className="font-semibold mb-3">利润计算器（实时）</h4>
            <div className="space-y-3">
              <Slider label="售价" value={pf.price_cny} min={10} max={1000} fmt={money} onChange={(v) => setPf({ ...pf, price_cny: v })} />
              <Slider label="货源价" value={pf.cost_cny} min={1} max={800} fmt={money} onChange={(v) => setPf({ ...pf, cost_cny: v })} />
              <Slider label="运费" value={pf.shipping_cny} min={0} max={100} fmt={money} onChange={(v) => setPf({ ...pf, shipping_cny: v })} />
              <Slider label="平台费率" value={pf.platform_fee_rate} min={0} max={0.2} step={0.01} fmt={pct} onChange={(v) => setPf({ ...pf, platform_fee_rate: v })} />
              <Slider label="广告率" value={pf.ad_rate} min={0} max={0.3} step={0.01} fmt={pct} onChange={(v) => setPf({ ...pf, ad_rate: v })} />
              <Slider label="退货率" value={pf.return_rate} min={0} max={0.4} step={0.01} fmt={pct} onChange={(v) => setPf({ ...pf, return_rate: v })} />
              <Slider label="退货损耗率" value={pf.return_loss_rate} min={0} max={1} step={0.05} fmt={pct} onChange={(v) => setPf({ ...pf, return_loss_rate: v })} />
              <Slider label="固定投入" value={pf.fixed_cost_cny} min={0} max={50000} step={500} fmt={money} onChange={(v) => setPf({ ...pf, fixed_cost_cny: v })} />
            </div>
            <div className="mt-4 grid grid-cols-3 gap-2 text-center">
              <div><div className="text-xs text-slate-500">单件利润</div><div className="text-xl font-bold" style={{ color: profit.loss_warning ? '#ef4444' : '#a3e635' }}>¥{profit.unit_profit}</div></div>
              <div><div className="text-xs text-slate-500">毛利率</div><div className="text-xl font-bold" style={{ color: profit.loss_warning ? '#ef4444' : '#22d3ee' }}>{Math.round(profit.margin_rate * 1000) / 10}%</div></div>
              <div><div className="text-xs text-slate-500">回本单量</div><div className="text-xl font-bold text-slate-100">{breakevenText}</div></div>
            </div>
            {profit.loss_warning && <p className="mt-3 text-sm font-semibold" style={{ color: '#ef4444' }}>亏损警告：当前参数下单件利润为负，请提高售价或降低货源价/费率。</p>}
            <div className="mt-3 text-xs text-slate-500">拆解：平台费 ¥{profit.breakdown.platform_fee} · 广告 ¥{profit.breakdown.ad_cost} · 退货损耗 ¥{profit.breakdown.return_loss}</div>
          </div>
        </div>
      </div>
    </div>
  );
}
