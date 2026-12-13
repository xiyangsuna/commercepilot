import { useState } from 'react';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';
import type { Brand, BrandDetail } from '../types';
import { api } from '../api';
import { DemoBadge, MarketBadge, Empty } from './shared';

export default function BrandPanel({ brands }: { brands: Brand[] }) {
  const [detail, setDetail] = useState<BrandDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const open = async (name: string) => {
    if (detail?.name === name) { setDetail(null); return; }
    setLoading(true); setErr('');
    try { setDetail(await api.brandDetail(name)); } catch (e) { setErr(e instanceof Error ? e.message : '加载失败'); }
    setLoading(false);
  };
  if (!brands.length) return <Empty text="暂无品牌数据，切换市场或等待数据源刷新" />;
  const maxSov = Math.max(...brands.map((b) => b.sov), 0.01);
  return (
    <div>
      {err && <p className="text-sm mb-3" style={{ color: '#fca5a5' }}>品牌详情加载失败：{err}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-sm" style={{ minWidth: 720 }}>
          <thead><tr className="text-left text-xs text-slate-500 border-b border-slate-800"><th className="py-2">品牌</th><th>市场</th><th>SOV</th><th>情感（正/中/负）</th><th>价格带</th><th>声量</th><th>关联热点</th><th></th></tr></thead>
          <tbody>
            {brands.map((b) => (
              <tr key={b.name} className="border-b border-slate-800/60 hover:bg-slate-900/60 cursor-pointer" onClick={() => void open(b.name)}>
                <td className="py-3 font-medium text-slate-100">{b.name} <DemoBadge show={b.is_demo} /><div className="text-xs text-slate-500">{b.category}</div></td>
                <td><MarketBadge m={b.market} /></td>
                <td style={{ minWidth: 110 }}><div className="h-2 rounded" style={{ background: '#1e293b' }}><div className="h-2 rounded" style={{ background: '#22d3ee', width: `${(b.sov / maxSov) * 100}%` }} /></div><span className="text-xs text-slate-400">{Math.round(b.sov * 100)}%</span></td>
                <td style={{ minWidth: 130 }}><div className="flex h-2 rounded overflow-hidden"><div style={{ background: '#a3e635', width: `${b.sentiment.positive * 100}%` }} /><div style={{ background: '#475569', width: `${b.sentiment.neutral * 100}%` }} /><div style={{ background: '#ef4444', width: `${b.sentiment.negative * 100}%` }} /></div><span className="text-xs text-slate-400">{Math.round(b.sentiment.positive * 100)}/{Math.round(b.sentiment.neutral * 100)}/{Math.round(b.sentiment.negative * 100)}</span></td>
                <td className="text-slate-300">{b.price_band}</td>
                <td className="text-slate-300">{b.volume.toLocaleString()}</td>
                <td className="text-slate-300">{b.hotspot_count}</td>
                <td><button className="btn" style={{ padding: '4px 10px' }}>{detail?.name === b.name ? '收起' : '详情'}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {loading && <p className="text-sm text-slate-400 mt-4">正在加载品牌详情…</p>}
      {detail && (
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <div className="card p-4">
            <h4 className="font-semibold mb-2">{detail.name} 情感趋势 <DemoBadge show={detail.is_demo} /></h4>
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={detail.sentiment_trend}><CartesianGrid stroke="#1e293b" strokeDasharray="3 3" /><XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 11 }} /><YAxis tick={{ fill: '#94a3b8', fontSize: 11 }} /><Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} /><Line type="monotone" dataKey="positive" name="正面%" stroke="#a3e635" strokeWidth={2} dot={false} /><Line type="monotone" dataKey="negative" name="负面%" stroke="#ef4444" strokeWidth={2} dot={false} /></LineChart>
            </ResponsiveContainer>
            <div className="mt-2 text-xs text-slate-400">关联热点：{detail.related_hotspots.length ? detail.related_hotspots.map((r) => `${r.topic}(${r.cooccurrence})`).join('、') : '暂无'}</div>
          </div>
          <div className="card p-4">
            <h4 className="font-semibold mb-2">竞品矩阵</h4>
            {detail.competitors.length === 0 ? <Empty text="暂无同品类竞品数据" /> : (
              <table className="w-full text-sm"><thead><tr className="text-left text-xs text-slate-500"><th className="py-1">竞品</th><th>声量</th><th>SOV</th><th>正面%</th><th>价格带</th></tr></thead>
              <tbody>{detail.competitors.map((c) => <tr key={c.name} className="border-t border-slate-800"><td className="py-2">{c.name}</td><td>{c.volume.toLocaleString()}</td><td>{Math.round(c.sov * 100)}%</td><td>{Math.round(c.sentiment_positive * 100)}%</td><td>{c.price_band}</td></tr>)}</tbody></table>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
