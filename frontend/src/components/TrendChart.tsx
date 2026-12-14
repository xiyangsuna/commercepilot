import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { TrendPoint } from '../types';
import { EmptyState } from './shared';

export default function TrendChart({ data }: { data: TrendPoint[] }) {
  if (!data.length) return <EmptyState compact title="暂无趋势数据" description="数据更新后这里会展示跨境与国内走势。" />;
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={data} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
        <CartesianGrid stroke="#eaecf0" strokeDasharray="3 3" />
        <XAxis dataKey="date" tick={{ fill: '#667085', fontSize: 11 }} />
        <YAxis tick={{ fill: '#667085', fontSize: 11 }} />
        <Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #eaecf0', color: '#101828' }} />
        <Legend />
        <Line type="monotone" dataKey="cross_border" name="跨境" stroke="#175cd3" strokeWidth={2} dot={false} isAnimationActive animationDuration={650} animationEasing="ease-out" />
        <Line type="monotone" dataKey="domestic" name="国内" stroke="#027a48" strokeWidth={2} dot={false} isAnimationActive animationDuration={650} animationEasing="ease-out" />
      </LineChart>
    </ResponsiveContainer>
  );
}
