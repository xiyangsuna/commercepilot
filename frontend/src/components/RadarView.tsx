import { PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer, Tooltip } from 'recharts';
import type { Candidate, Scores } from '../types';

export const SCORE_LABELS: Record<keyof Scores, string> = {
  demand: '需求',
  competition: '竞争',
  margin: '毛利',
  trend: '趋势',
  risk: '风险',
};

export default function RadarView({ c, height = 260 }: { c: Candidate; height?: number }) {
  // 缺失维度为 null：雷达断开该点（connectNulls=false），不冒充 0 分。
  const data = (Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((key) => ({
    dim: c.scores[key] == null ? `${SCORE_LABELS[key]}·无信号` : SCORE_LABELS[key],
    score: c.scores[key],
  }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <RadarChart data={data}>
        <PolarGrid stroke="#eaecf0" />
        <PolarAngleAxis dataKey="dim" tick={{ fill: '#475467', fontSize: 12 }} />
        <PolarRadiusAxis domain={[0, 100]} tick={{ fill: '#98a2b3', fontSize: 10 }} />
        <Tooltip
          contentStyle={{ background: '#ffffff', border: '1px solid #eaecf0' }}
          formatter={(value) => [value == null ? '无信号' : Number(value).toFixed(1), c.name]}
        />
        <Radar name={c.name} dataKey="score" stroke="#175cd3" fill="#175cd3" fillOpacity={0.22} connectNulls={false} />
      </RadarChart>
    </ResponsiveContainer>
  );
}
