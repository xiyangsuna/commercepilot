import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend } from 'recharts';
import type { TrendPoint } from '../types';

export default function TrendChart({ data }: { data: TrendPoint[] }) {
  if (!data.length) return <p className="text-sm text-slate-500 py-8 text-center">暂无趋势数据</p>;
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={data} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
        <CartesianGrid stroke="#e2e8f0" strokeDasharray="3 3" />
        <XAxis dataKey="date" tick={{ fill: '#64748b', fontSize: 11 }} />
        <YAxis tick={{ fill: '#64748b', fontSize: 11 }} />
        <Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #e2e8f0', color: '#0f172a' }} />
        <Legend />
        <Line type="monotone" dataKey="cross_border" name="跨境" stroke="#0891b2" strokeWidth={2} dot={false} />
        <Line type="monotone" dataKey="domestic" name="国内" stroke="#65a30d" strokeWidth={2} dot={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}
