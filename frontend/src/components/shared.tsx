import type { Provenance } from '../types';
import { provenanceOf } from '../types';

export const PROVENANCE_META: Record<Provenance, { label: string; color: string; bg: string; border: string }> = {
  real: { label: '真实', color: '#a3e635', bg: '#1a2e05', border: '#365314' },
  demo: { label: '演示', color: '#94a3b8', bg: '#1e293b', border: '#334155' },
  fallback: { label: '回退演示', color: '#fb923c', bg: '#431407', border: '#7c2d12' },
};

export function ProvenanceBadge({ kind, item }: { kind?: Provenance; item?: { is_demo?: boolean; fallback_demo?: boolean; provenance?: string } }) {
  const k = kind ?? (item ? provenanceOf(item) : 'demo');
  const m = PROVENANCE_META[k];
  return <span className="badge" style={{ color: m.color, borderColor: m.border, background: m.bg }}>{m.label}</span>;
}

export function DemoBadge({ show }: { show: boolean }) {
  if (!show) return null;
  return <ProvenanceBadge kind="demo" />;
}

export function MarketBadge({ m }: { m: string }) {
  const map: Record<string, [string, string]> = { cross_border: ['跨境', '#22d3ee'], domestic: ['国内', '#a3e635'], both: ['双市场', '#facc15'] };
  const [label, color] = map[m] ?? [m, '#94a3b8'];
  return <span className="badge" style={{ color, borderColor: '#334155' }}>{label}</span>;
}

export function Empty({ text }: { text: string }) {
  return <div className="py-10 text-center text-sm text-slate-500">{text}</div>;
}

export function ErrorBox({ text }: { text: string }) {
  return <div className="card p-4 text-sm" style={{ borderColor: '#7f1d1d', color: '#fca5a5' }}>{text}</div>;
}

export function ErrorState({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div className="card p-6 text-center" style={{ borderColor: '#7f1d1d' }}>
      <p className="text-sm font-semibold" style={{ color: '#fca5a5' }}>{text}</p>
      <p className="mt-1 text-xs text-slate-500">后端不可达或请求失败时，页面不会伪造数据；可重试，或切回演示模式查看样本。</p>
      {onRetry && <button className="btn btn-primary mt-3" onClick={onRetry}>重试</button>}
    </div>
  );
}

export function Skeleton({ rows = 3, label = '加载中…' }: { rows?: number; label?: string }) {
  return (
    <div className="space-y-3" role="status" aria-label={label}>
      <div className="skel" style={{ height: 28, width: '38%' }} />
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="card p-4 space-y-2">
          <div className="skel" style={{ height: 14, width: `${72 - i * 9}%` }} />
          <div className="skel" style={{ height: 12, width: '92%' }} />
          <div className="skel" style={{ height: 12, width: '64%' }} />
        </div>
      ))}
      <p className="text-xs text-slate-500 text-center">{label}</p>
    </div>
  );
}

export function DemoBanner({ text = '演示模式：以下为内置演示样本，连接后端并配置真实数据源后将切换为真实数据' }: { text?: string }) {
  return (
    <div className="rounded-xl px-4 py-2 text-sm font-semibold text-center" style={{ background: '#422006', border: '1px solid #713f12', color: '#facc15' }}>{text}</div>
  );
}

export function fmtTime(ts?: string | null): string {
  if (!ts) return '—';
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString('zh-CN', { hour12: false });
}

export function ScoreBar({ value, color = '#22d3ee', height = 6 }: { value: number; color?: string; height?: number }) {
  const pct = Math.max(0, Math.min(100, value > 1 ? value : value * 100));
  return (
    <div className="rounded overflow-hidden" style={{ background: '#1e293b', height }}>
      <div className="rounded" style={{ background: color, height, width: `${pct}%`, transition: 'width .6s ease' }} />
    </div>
  );
}
