import { useMemo, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import type { Hotspot } from '../types';
import { DemoBadge, MarketBadge, Empty } from './shared';

type SortKey = 'heat' | 'velocity' | 'corroboration_score';

export default function HotspotList({ items, compact = false }: { items: Hotspot[]; compact?: boolean }) {
  const [q, setQ] = useState('');
  const [sort, setSort] = useState<SortKey>('heat');
  const [openId, setOpenId] = useState<string | null>(null);
  const list = useMemo(() => {
    const f = items.filter((h) => !q || h.topic.includes(q) || h.category.includes(q) || h.brands.join('').includes(q));
    return [...f].sort((a, b) => b[sort] - a[sort]);
  }, [items, q, sort]);
  const maxHeat = Math.max(1, ...list.map((h) => h.heat));
  return (
    <div>
      {!compact && (
        <div className="flex flex-wrap gap-2 mb-4">
          <input className="input" style={{ maxWidth: 280 }} placeholder="搜索话题 / 品类 / 品牌…" value={q} onChange={(e) => setQ(e.target.value)} />
          <select className="input" style={{ maxWidth: 160 }} value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            <option value="heat">按热度</option><option value="velocity">按速度</option><option value="corroboration_score">按佐证分</option>
          </select>
          <span className="text-xs text-slate-500 self-center">共 {list.length} 条</span>
        </div>
      )}
      {list.length === 0 && <Empty text="暂无热点数据，换个关键词或切换市场试试" />}
      <div className="space-y-3">
        {list.map((h, i) => (
          <motion.div key={h.id} className="card p-4" layout initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.04, 0.4) }}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-slate-900">{h.topic}</span>
              <MarketBadge m={h.market} /><DemoBadge show={h.is_demo} />
              <span className="badge" style={{ color: '#64748b', borderColor: '#cbd5e1' }}>{h.category}</span>
              {h.baseline_missing && <span className="badge" style={{ color: '#d97706', borderColor: '#fcd34d' }}>基线缺失</span>}
              <span className="ml-auto text-sm" style={{ color: '#0891b2' }}>热度 {h.heat}</span>
              <span className="badge" style={{ color: '#65a30d', borderColor: '#bef264' }}>速度 {h.velocity}×</span>
              <span className="badge" style={{ color: '#64748b', borderColor: '#cbd5e1' }}>佐证 {h.source_count} 源 · {h.corroboration_score}</span>
            </div>
            <div className="mt-2 h-2 rounded-full" style={{ background: '#e2e8f0' }}>
              <motion.div className="h-2 rounded-full" style={{ background: '#0891b2' }} initial={{ width: 0 }} animate={{ width: `${(h.heat / maxHeat) * 100}%` }} transition={{ duration: 0.7 }} />
            </div>
            <div className="mt-2 flex flex-wrap gap-1 items-center">
              {h.brands.map((b) => <span key={b} className="badge" style={{ color: '#334155', borderColor: '#cbd5e1' }}>{b}</span>)}
              {!compact && <button className="btn ml-auto" style={{ padding: '4px 10px' }} onClick={() => setOpenId(openId === h.id ? null : h.id)}>{openId === h.id ? '收起证据' : `证据 (${h.evidence.length})`}</button>}
            </div>
            <AnimatePresence>
              {openId === h.id && (
                <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
                  <div className="mt-3 space-y-2">
                    {h.evidence.length === 0 && <p className="text-xs text-slate-500">暂无证据条目</p>}
                    {h.evidence.map((e, j) => (
                      <div key={j} className="rounded-lg p-3 text-xs" style={{ background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                        <div className="flex gap-2 items-center"><span style={{ color: '#0891b2' }}>{e.source}</span><DemoBadge show={e.is_demo} />{e.url && e.url !== '#' ? <a href={e.url} target="_blank" rel="noreferrer" className="underline text-slate-700">{e.title}</a> : <span className="text-slate-800">{e.title}</span>}</div>
                        <p className="mt-1 text-slate-500">{e.excerpt}</p>
                      </div>
                    ))}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </motion.div>
        ))}
      </div>
    </div>
  );
}
