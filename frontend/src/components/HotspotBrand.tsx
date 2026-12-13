import { useCallback, useEffect, useState } from 'react';
import type { Hotspot, Brand } from '../types';
import { api } from '../api';
import HotspotList from './HotspotList';
import BrandPanel from './BrandPanel';
import { ErrorState, Skeleton } from './shared';

export default function HotspotBrand({ market }: { market: string }) {
  const [view, setView] = useState<'hotspot' | 'brand'>('hotspot');
  const [hotspots, setHotspots] = useState<Hotspot[]>([]);
  const [brands, setBrands] = useState<Brand[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');

  const load = useCallback(async () => {
    setLoading(true); setErr('');
    try {
      const [h, b] = await Promise.all([api.hotspots(market), api.brands(market)]);
      setHotspots(h.items); setBrands(b.items);
    } catch (e) { setErr(e instanceof Error ? e.message : '加载失败'); }
    setLoading(false);
  }, [market]);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2 items-center">
        <h3 className="text-lg font-bold">热点品牌</h3>
        <span className="text-xs text-slate-500">分析的取证面：热点信号与品牌格局为深度分析提供证据</span>
        <span className="ml-auto flex gap-1">
          <button className="btn" style={view === 'hotspot' ? { borderColor: '#0891b2', color: '#0891b2' } : undefined} onClick={() => setView('hotspot')}>热点中心</button>
          <button className="btn" style={view === 'brand' ? { borderColor: '#0891b2', color: '#0891b2' } : undefined} onClick={() => setView('brand')}>品牌雷达</button>
        </span>
      </div>
      {err && <ErrorState text={`加载失败：${err}`} onRetry={() => void load()} />}
      {loading && <Skeleton rows={2} label="正在加载热点与品牌数据…" />}
      {!loading && !err && (view === 'hotspot' ? <HotspotList items={hotspots} /> : <BrandPanel brands={brands} />)}
    </div>
  );
}
