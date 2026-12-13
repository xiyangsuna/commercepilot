export function DemoBadge({ show }: { show: boolean }) {
  if (!show) return null;
  return <span className="badge" style={{ color: '#facc15', borderColor: '#713f12', background: '#422006' }}>演示</span>;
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
