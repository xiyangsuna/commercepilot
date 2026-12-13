import { motion } from 'framer-motion';
import type { RunStep } from '../types';
import { AGENT_LABELS } from '../types';

const POS: Record<string, { x: number; y: number }> = {
  Supervisor: { x: 400, y: 60 },
  Scout: { x: 100, y: 210 },
  Trend: { x: 250, y: 210 },
  Brand: { x: 400, y: 210 },
  Selector: { x: 550, y: 210 },
  Support: { x: 700, y: 210 },
  Reporter: { x: 400, y: 330 },
};
const EDGES: [string, string][] = [
  ['Supervisor', 'Scout'], ['Supervisor', 'Trend'], ['Supervisor', 'Brand'], ['Supervisor', 'Selector'], ['Supervisor', 'Support'],
  ['Scout', 'Trend'], ['Trend', 'Brand'], ['Brand', 'Selector'], ['Selector', 'Support'],
  ['Scout', 'Reporter'], ['Selector', 'Reporter'], ['Support', 'Reporter'],
];

export default function AgentGraph({ steps, activeIndex, running }: { steps: RunStep[]; activeIndex: number; running: boolean }) {
  const doneAgents = new Set(steps.slice(0, activeIndex).map((s) => s.agent));
  const activeStep = running && activeIndex < steps.length ? steps[activeIndex] : null;
  const activeAgent = activeStep?.agent ?? null;
  const stepOf = (a: string) => steps.find((s) => s.agent === a);
  return (
    <div>
      <svg viewBox="0 0 800 400" className="w-full" role="img" aria-label="Agent Team 节点图">
        {EDGES.map(([a, b]) => {
          const flowing = running && (activeAgent === a || activeAgent === b);
          const done = doneAgents.has(a) && doneAgents.has(b);
          return <line key={`${a}-${b}`} x1={POS[a].x} y1={POS[a].y} x2={POS[b].x} y2={POS[b].y} stroke={flowing ? '#0891b2' : done ? '#65a30d' : '#e2e8f0'} strokeWidth={flowing ? 2.5 : 1.5} className={flowing ? 'edge-flow' : ''} />;
        })}
        {Object.entries(POS).map(([name, p]) => {
          const isActive = activeAgent === name;
          const isDone = doneAgents.has(name) || (!running && steps.length > 0 && activeIndex >= steps.length && !!stepOf(name));
          const st = stepOf(name);
          return (
            <g key={name} className={isActive ? 'node-active' : ''}>
              <motion.circle cx={p.x} cy={p.y} r={name === 'Supervisor' ? 34 : 30} fill={isActive ? '#a5f3fc' : isDone ? '#f7fee7' : '#ffffff'} stroke={isActive ? '#0891b2' : isDone ? '#65a30d' : '#cbd5e1'} strokeWidth={2} animate={{ scale: isActive ? 1.12 : 1 }} style={{ transformOrigin: `${p.x}px ${p.y}px` }} />
              <text x={p.x} y={p.y - 2} textAnchor="middle" fill="#0f172a" fontSize="12" fontWeight="700">{name}</text>
              <text x={p.x} y={p.y + 13} textAnchor="middle" fill="#64748b" fontSize="10">{AGENT_LABELS[name] ?? ''}</text>
              {st && (isDone || isActive) && <text x={p.x} y={p.y + 52} textAnchor="middle" fill={isActive ? '#0891b2' : '#65a30d'} fontSize="10">{st.action.slice(0, 14)} · {st.duration_ms}ms</text>}
            </g>
          );
        })}
      </svg>
      {activeStep && <p className="text-center text-sm" style={{ color: '#0891b2' }}>正在执行：{activeStep.agent} — {activeStep.action}</p>}
      {!running && steps.length > 0 && <p className="text-center text-xs text-slate-500">已完成 {steps.length} 步，可点击「回放」重播动画</p>}
      {steps.length === 0 && <p className="text-center text-xs text-slate-500">输入目标并运行 Agent Team，节点将按步骤顺序点亮</p>}
    </div>
  );
}
