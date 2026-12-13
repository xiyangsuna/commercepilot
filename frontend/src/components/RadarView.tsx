import { RadarChart, Radar, PolarGrid, PolarAngleAxis, PolarRadiusAxis, ResponsiveContainer, Tooltip } from 'recharts';
import type { Candidate, Scores } from '../types';

export const SCORE_LABELS: Record<keyof Scores, string> = { demand: '需求', competition: '竞争', margin: '毛利', trend: '趋势', risk: '风险' };

export default function RadarView({ c, height = 260 }: { c: Candidate; height?: number }) {
  const data = (Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => ({ dim: SCORE_LABELS[k], score: c.scores[k] }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <RadarChart data={data}><PolarGrid stroke="#1e293b" /><PolarAngleAxis dataKey="dim" tick={{ fill: '#94a3b8', fontSize: 12 }} /><PolarRadiusAxis domain={[0, 100]} tick={{ fill: '#64748b', fontSize: 10 }} /><Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b' }} /><Radar name={c.name} dataKey="score" stroke="#22d3ee" fill="#22d3ee" fillOpacity={0.3} /></RadarChart>
    </ResponsiveContainer>
  );
}
