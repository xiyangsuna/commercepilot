import { useEffect, useMemo, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { BarChart, Bar, XAxis, YAxis, ResponsiveContainer, Tooltip, CartesianGrid, Cell } from 'recharts';
import type { Candidate, ProfitInput, Scores } from '../types';
import { api, type SelectionSearchResult } from '../api';
import { calcProfit } from '../demoData';
import { MarketBadge, Empty, ErrorState, ProvenanceBadge, Skeleton, fmtTime } from './shared';
import RadarView, { SCORE_LABELS } from './RadarView';

export { RadarView };
const VERDICT: Record<string, { label: string; color: string; bg: string }> = { go: { label: 'GO', color: '#65a30d', bg: '#f7fee7' }, watch: { label: 'WATCH', color: '#d97706', bg: '#fffbeb' }, no_go: { label: 'NO-GO', color: '#dc2626', bg: '#fef2f2' } };
const DATA_STATUS_META: Record<string, { label: string; color: string; bg: string }> = {
  real: { label: '真实数据', color: '#65a30d', bg: '#f7fee7' },
  needs_key_fallback: { label: '待 Key 回退演示', color: '#ea580c', bg: '#fff7ed' },
  unreachable_fallback: { label: '源不可达回退演示', color: '#ea580c', bg: '#fff7ed' },
  demo: { label: '演示数据', color: '#64748b', bg: '#e2e8f0' },
};

function Slider({ label, value, min, max, step = 1, fmt, onChange }: { label: string; value: number; min: number; max: number; step?: number; fmt: (v: number) => string; onChange: (v: number) => void }) {
  return (
    <div>
      <div className="flex justify-between text-xs"><span className="text-slate-500">{label}</span><span style={{ color: '#0891b2' }}>{fmt(value)}</span></div>
      <input type="range" className="w-full" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} aria-label={label} />
    </div>
  );
}

function quantile(sorted: number[], q: number): number {
  if (!sorted.length) return 0;
  const pos = (sorted.length - 1) * q;
  const base = Math.floor(pos);
  const rest = pos - base;
  return sorted[base + 1] != null ? sorted[base] + rest * (sorted[base + 1] - sorted[base]) : sorted[base];
}

function priceBand(cands: Candidate[]) {
  const prices = cands.map((c) => c.price_cny).sort((a, b) => a - b);
  if (!prices.length) return null;
  const p25 = quantile(prices, 0.25); const median = quantile(prices, 0.5); const p75 = quantile(prices, 0.75);
  const lowShare = prices.filter((p) => p <= p25).length / prices.length;
  const buckets: { band: string; count: number }[] = [];
  const min = prices[0]; const max = prices[prices.length - 1];
  const width = Math.max(10, Math.ceil((max - min) / 6 / 10) * 10);
  for (let start = Math.floor(min / width) * width; start <= max; start += width) {
    buckets.push({ band: `¥${start}–${start + width}`, count: prices.filter((p) => p >= start && p < start + width).length });
  }
  return { count: prices.length, min, p25: Math.round(p25), median: Math.round(median), p75: Math.round(p75), max, lowShare, buckets };
}

function scoreReason(c: Candidate, k: keyof Scores): string {
  if (c.score_reasons?.[k]) return c.score_reasons[k]!;
  const fallback: Record<keyof Scores, string> = {
    demand: `需求分 ${c.scores.demand}：基于类目热度与样本量${c.sample_count ? `（样本 ${c.sample_count}）` : ''}综合`,
    competition: `竞争分 ${c.scores.competition}：分数越高竞争越缓和，结合价格带下沿占比判读价格战信号`,
    margin: `毛利分 ${c.scores.margin}：售价 ¥${c.price_cny} − 货源 ¥${c.cost_cny}（1688 工厂价口径）→ 单件利润 ¥${c.profit.unit_profit}`,
    trend: `趋势分 ${c.scores.trend}：热点速度与佐证源数加权`,
    risk: `风险分 ${c.scores.risk}：退货率按类目经验估计（估计值），分数越高风险越低`,
  };
  return fallback[k];
}

export default function SelectionLab({ market }: { market: string }) {
  const [keyword, setKeyword] = useState('宠物智能喂食器');
  const [mkt, setMkt] = useState(market);
  const [budget, setBudget] = useState(10000);
  const [cands, setCands] = useState<Candidate[]>([]);
  const [searchMeta, setSearchMeta] = useState<SelectionSearchResult | null>(null);
  const [sel, setSel] = useState<Candidate | null>(null);
  const [openExplain, setOpenExplain] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [weights, setWeights] = useState<Scores>({ demand: 0.25, competition: 0.2, margin: 0.25, trend: 0.15, risk: 0.15 });
  const [pf, setPf] = useState<ProfitInput>({ price_cny: 299, cost_cny: 128, shipping_cny: 6, platform_fee_rate: 0.05, ad_rate: 0.1, return_rate: 0.08, return_loss_rate: 0.5, fixed_cost_cny: 3000 });
  const [profit, setProfit] = useState(() => calcProfit(pf));

  useEffect(() => { setMkt(market); }, [market]);
  useEffect(() => { setProfit(calcProfit(pf)); }, [pf]);

  const runSearch = async () => {
    setLoading(true); setErr('');
    try {
      const r = await api.selectionSearch(keyword, mkt, budget);
      // 权重重排（前端即时重算总分展示，后端权重以 analyze 为准时亦可重跑）
      const sum = Object.values(weights).reduce((a, b) => a + b, 0) || 1;
      const w = Object.fromEntries(Object.entries(weights).map(([k, v]) => [k, v / sum])) as unknown as Scores;
      const rescored = r.candidates.map((c) => ({ ...c, total_score: Math.round((c.scores.demand * w.demand + c.scores.competition * w.competition + c.scores.margin * w.margin + c.scores.trend * w.trend + c.scores.risk * w.risk) * 10) / 10 })).sort((a, b) => b.total_score - a.total_score);
      setCands(rescored); setSearchMeta(r); setSel(rescored[0] ?? null);
      if (rescored[0]) setPf((p) => ({ ...p, price_cny: rescored[0].price_cny, cost_cny: rescored[0].cost_cny }));
    } catch (e) { setErr(e instanceof Error ? e.message : '搜索失败'); }
    setLoading(false);
  };
  useEffect(() => { void runSearch(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const pct = (v: number) => `${Math.round(v * 100)}%`;
  const money = (v: number) => `¥${v}`;
  const breakevenText = useMemo(() => (profit.breakeven_units == null ? '无法回本（单件亏损）' : `${profit.breakeven_units} 单`), [profit]);
  const band = useMemo(() => priceBand(cands), [cands]);
  const dsMeta = searchMeta ? DATA_STATUS_META[searchMeta.data_status] : null;
  const realCount = cands.filter((c) => !c.is_demo && !c.fallback_demo).length;

  return (
    <div className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 items-end">
          <div style={{ flex: '1 1 200px' }}><label className="text-xs text-slate-500">真实搜索关键词</label><input className="input" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="如：宠物智能喂食器 / 车载香氛" onKeyDown={(e) => { if (e.key === 'Enter') void runSearch(); }} /></div>
          <div style={{ flex: '0 1 150px' }}><label className="text-xs text-slate-500">市场</label><select className="input" value={mkt} onChange={(e) => setMkt(e.target.value)}><option value="cross_border">跨境</option><option value="domestic">国内</option><option value="both">双市场</option></select></div>
          <div style={{ flex: '0 1 150px' }}><label className="text-xs text-slate-500">预算（元）</label><input className="input" type="number" value={budget} onChange={(e) => setBudget(Number(e.target.value))} /></div>
          <button className="btn btn-primary" disabled={loading} onClick={() => void runSearch()}>{loading ? '搜索中…' : '真实搜索并评分'}</button>
        </div>
        {searchMeta && dsMeta && (
          <div className="mt-3 flex flex-wrap gap-2 items-center rounded-xl px-3 py-2" style={{ background: dsMeta.bg, border: `1px solid ${dsMeta.color}` }}>
            <span className="badge" style={{ color: dsMeta.color, borderColor: dsMeta.color }}>{dsMeta.label}</span>
            <span className="text-sm" style={{ color: dsMeta.color }}>{searchMeta.notice}</span>
            <span className="text-xs text-slate-500">样本 {searchMeta.sample_count} · 真实条目 {realCount} · 演示/回退 {cands.length - realCount}</span>
            {searchMeta.data_status === 'needs_key_fallback' && <span className="text-xs text-slate-500">解锁：Shopme 邮件申请 navi@shopmeagent.com 获取官方 Key，配置后自动切换真实搜索</span>}
          </div>
        )}
        <p className="mt-2 text-xs text-slate-500">口径说明：货源价为 1688 工厂价口径（不含运费、税费，单价受起订量阶梯影响）；真实徽章只给 is_demo=false 的条目，回退条目以橙色「回退演示」标注。</p>
      </div>
      {err && <ErrorState text={`搜索失败：${err}`} onRetry={() => void runSearch()} />}
      {loading && cands.length === 0 && <Skeleton rows={2} label="正在搜索商品并计算五维评分…" />}

      {band && (
        <div className="card p-4">
          <div className="flex flex-wrap gap-2 items-center">
            <h4 className="font-semibold">价格带分布</h4>
            {searchMeta && <ProvenanceBadge kind={searchMeta.data_status === 'real' ? 'real' : 'fallback'} />}
            <span className="text-xs text-slate-500">样本 {band.count} · 中位 ¥{band.median} · P25 ¥{band.p25} · P75 ¥{band.p75} · 区间 ¥{band.min}–¥{band.max}</span>
            <span className="badge" style={{ color: band.lowShare > 0.35 ? '#dc2626' : '#65a30d', borderColor: '#cbd5e1' }}>价格战信号：下沿占比 {Math.round(band.lowShare * 100)}%</span>
          </div>
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={band.buckets} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
              <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
              <XAxis dataKey="band" tick={{ fill: '#64748b', fontSize: 10 }} interval={0} angle={-18} textAnchor="end" height={44} />
              <YAxis tick={{ fill: '#64748b', fontSize: 11 }} allowDecimals={false} />
              <Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #e2e8f0', color: '#0f172a' }} formatter={(v) => [`${v ?? 0} 个样本`, '商品数']} />
              <Bar dataKey="count" name="商品数" radius={[4, 4, 0, 0]}>
                {band.buckets.map((_, i) => <Cell key={i} fill={i === 0 ? '#ea580c' : '#0891b2'} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <p className="text-xs text-slate-500">橙色为最低价格带（价格战信号观察区）；样本不足 20 个真实商品时，价格带结论只作测款假设（与分析现场 Critic 标准一致）。</p>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-5">
        <div className="lg:col-span-3 space-y-3">
          {cands.length === 0 && !loading && <Empty text="暂无候选，输入关键词后点击真实搜索" />}
          {cands.map((c) => {
            const v = VERDICT[c.verdict];
            const explainOpen = openExplain === c.id;
            return (
              <motion.div key={c.id} layout className="card p-4" style={{ borderColor: sel?.id === c.id ? '#0891b2' : '#e2e8f0' }}>
                <div className="cursor-pointer" onClick={() => { setSel(c); setPf((p) => ({ ...p, price_cny: c.price_cny, cost_cny: c.cost_cny })); }}>
                  <div className="flex flex-wrap gap-2 items-center">
                    <span className="font-semibold">{c.name}</span>
                    <ProvenanceBadge item={c} />
                    <MarketBadge m={c.market} />
                    <span className="badge" style={{ color: v.color, borderColor: v.color, background: v.bg }}>{v.label}</span>
                    <span className="ml-auto text-lg font-bold" style={{ color: '#0891b2' }}>{c.total_score}</span>
                  </div>
                  <div className="mt-2 grid grid-cols-5 gap-2">
                    {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => (
                      <div key={k}><div className="text-xs text-slate-500">{SCORE_LABELS[k]} {c.scores[k]}</div><div className="h-1.5 rounded" style={{ background: '#e2e8f0' }}><div className="h-1.5 rounded" style={{ background: '#65a30d', width: `${c.scores[k]}%` }} /></div></div>
                    ))}
                  </div>
                  <p className="mt-2 text-xs text-slate-500">{c.verdict_reason}</p>
                  <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-700 items-center">
                    <span>售价 ¥{c.price_cny}</span><span>货源 ¥{c.cost_cny}（1688 工厂价口径）</span>
                    <span style={{ color: c.profit.unit_profit >= 0 ? '#65a30d' : '#dc2626' }}>单件利润 ¥{c.profit.unit_profit}（{Math.round(c.profit.margin_rate * 100)}%）</span>
                    <span>回本 {c.profit.breakeven_units ?? '—'} 单</span>
                    {c.platforms.map((p) => <span key={p} className="badge" style={{ color: '#64748b', borderColor: '#cbd5e1' }}>{p}</span>)}
                    {c.approval_status === 'pending_approval' && <span className="badge" style={{ color: '#d97706', borderColor: '#fcd34d' }}>待审批</span>}
                    {!c.is_demo && c.url && <a className="font-semibold" style={{ color: '#0891b2' }} href={c.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>商品链接 ↗</a>}
                  </div>
                  <p className="mt-1 text-[11px] text-slate-500">来源：{c.source ?? c.platform ?? c.platforms[0] ?? '—'}{c.fetched_at ? ` · 抓取 ${fmtTime(c.fetched_at)}` : ''}{c.sample_count ? ` · 样本 ${c.sample_count}` : ''}{c.voc_status === 'unavailable' ? ' · VOC 评价痛点 unavailable' : ''}</p>
                </div>
                <button className="btn mt-3" style={{ padding: '4px 10px', fontSize: 12 }} onClick={() => setOpenExplain(explainOpen ? null : c.id)} aria-expanded={explainOpen}>{explainOpen ? '收起评分解释' : '评分解释（五维证据）'}</button>
                <AnimatePresence initial={false}>
                  {explainOpen && (
                    <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
                      <div className="mt-2 space-y-1">
                        {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => (
                          <p key={k} className="text-xs text-slate-700"><span className="font-semibold" style={{ color: '#0891b2' }}>{SCORE_LABELS[k]} {c.scores[k]}</span> — {scoreReason(c, k)}</p>
                        ))}
                        {c.price_band_stats && <p className="text-xs text-slate-500">价格带：样本 {c.price_band_stats.count}，中位 ¥{c.price_band_stats.median}，P25 ¥{c.price_band_stats.p25}，P75 ¥{c.price_band_stats.p75}，下沿占比 {Math.round(c.price_band_stats.low_band_share * 100)}%{c.price_band_stats.top3_concentration != null ? `，Top3 集中度 ${Math.round(c.price_band_stats.top3_concentration * 100)}%` : ''}</p>}
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </motion.div>
            );
          })}
          <div className="card p-4">
            <h4 className="font-semibold mb-2">五维权重（调整后重排）</h4>
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => <Slider key={k} label={SCORE_LABELS[k]} value={weights[k]} min={0} max={0.5} step={0.05} fmt={pct} onChange={(v) => setWeights((w) => ({ ...w, [k]: v }))} />)}
            </div>
            <button className="btn mt-3" disabled={loading} onClick={() => void runSearch()}>按新权重重跑搜索评分</button>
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
              <Slider label="货源价（1688 工厂价）" value={pf.cost_cny} min={1} max={800} fmt={money} onChange={(v) => setPf({ ...pf, cost_cny: v })} />
              <Slider label="运费" value={pf.shipping_cny} min={0} max={100} fmt={money} onChange={(v) => setPf({ ...pf, shipping_cny: v })} />
              <Slider label="平台费率" value={pf.platform_fee_rate} min={0} max={0.2} step={0.01} fmt={pct} onChange={(v) => setPf({ ...pf, platform_fee_rate: v })} />
              <Slider label="广告率" value={pf.ad_rate} min={0} max={0.3} step={0.01} fmt={pct} onChange={(v) => setPf({ ...pf, ad_rate: v })} />
              <Slider label="退货率" value={pf.return_rate} min={0} max={0.4} step={0.01} fmt={pct} onChange={(v) => setPf({ ...pf, return_rate: v })} />
              <Slider label="退货损耗率" value={pf.return_loss_rate} min={0} max={1} step={0.05} fmt={pct} onChange={(v) => setPf({ ...pf, return_loss_rate: v })} />
              <Slider label="固定投入" value={pf.fixed_cost_cny} min={0} max={50000} step={500} fmt={money} onChange={(v) => setPf({ ...pf, fixed_cost_cny: v })} />
            </div>
            <div className="mt-4 grid grid-cols-3 gap-2 text-center">
              <div><div className="text-xs text-slate-500">单件利润</div><div className="text-xl font-bold" style={{ color: profit.loss_warning ? '#dc2626' : '#65a30d' }}>¥{profit.unit_profit}</div></div>
              <div><div className="text-xs text-slate-500">毛利率</div><div className="text-xl font-bold" style={{ color: profit.loss_warning ? '#dc2626' : '#0891b2' }}>{Math.round(profit.margin_rate * 1000) / 10}%</div></div>
              <div><div className="text-xs text-slate-500">回本单量</div><div className="text-xl font-bold text-slate-900">{breakevenText}</div></div>
            </div>
            {profit.loss_warning && <p className="mt-3 text-sm font-semibold" style={{ color: '#dc2626' }}>亏损警告：当前参数下单件利润为负，请提高售价或降低货源价/费率。</p>}
            <div className="mt-3 text-xs text-slate-500">拆解：平台费 ¥{profit.breakdown.platform_fee} · 广告 ¥{profit.breakdown.ad_cost} · 退货损耗 ¥{profit.breakdown.return_loss}。货源价为 1688 工厂价口径，下单前请询含税含运到手价校准。</div>
          </div>
        </div>
      </div>
    </div>
  );
}
