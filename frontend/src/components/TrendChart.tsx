import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend } from 'recharts';
import type { TrendPoint } from '../types';

export default function TrendChart({ data }: { data: TrendPoint[] }) {
  if (!data.length) return <p className="text-sm text-slate-500 py-8 text-center">暂无趋势数据</p>;
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={data} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
        <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
        <XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 11 }} />
        <YAxis tick={{ fill: '#94a3b8', fontSize: 11 }} />
        <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', color: '#e2e8f0' }} />
        <Legend />
        <Line type="monotone" dataKey="cross_border" name="跨境" stroke="#22d3ee" strokeWidth={2} dot={false} />
        <Line type="monotone" dataKey="domestic" name="国内" stroke="#a3e635" strokeWidth={2} dot={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}
