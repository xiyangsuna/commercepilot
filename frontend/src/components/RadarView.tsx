import { RadarChart, Radar, PolarGrid, PolarAngleAxis, PolarRadiusAxis, ResponsiveContainer, Tooltip } from 'recharts';
import type { Candidate, Scores } from '../types';

export const SCORE_LABELS: Record<keyof Scores, string> = { demand: '需求', competition: '竞争', margin: '毛利', trend: '趋势', risk: '风险' };

export default function RadarView({ c, height = 260 }: { c: Candidate; height?: number }) {
  const data = (Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((k) => ({ dim: SCORE_LABELS[k], score: c.scores[k] }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <RadarChart data={data}><PolarGrid stroke="#e2e8f0" /><PolarAngleAxis dataKey="dim" tick={{ fill: '#64748b', fontSize: 12 }} /><PolarRadiusAxis domain={[0, 100]} tick={{ fill: '#64748b', fontSize: 10 }} /><Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #e2e8f0' }} /><Radar name={c.name} dataKey="score" stroke="#0891b2" fill="#0891b2" fillOpacity={0.3} /></RadarChart>
    </ResponsiveContainer>
  );
}
