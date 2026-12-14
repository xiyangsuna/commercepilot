import type { RunStep } from '../types';
import { AGENT_LABELS } from '../types';

const POS: Record<string, { x: number; y: number }> = {
  Supervisor: { x: 400, y: 58 },
  Scout: { x: 100, y: 205 },
  Trend: { x: 250, y: 205 },
  Brand: { x: 400, y: 205 },
  Selector: { x: 550, y: 205 },
  Support: { x: 700, y: 205 },
  Reporter: { x: 400, y: 325 },
};

const EDGES: [string, string][] = [
  ['Supervisor', 'Scout'], ['Supervisor', 'Trend'], ['Supervisor', 'Brand'], ['Supervisor', 'Selector'], ['Supervisor', 'Support'],
  ['Scout', 'Trend'], ['Trend', 'Brand'], ['Brand', 'Selector'], ['Selector', 'Support'],
  ['Scout', 'Reporter'], ['Selector', 'Reporter'], ['Support', 'Reporter'],
];

export default function AgentGraph({ steps, activeIndex, running }: { steps: RunStep[]; activeIndex: number; running: boolean }) {
  const doneAgents = new Set(steps.slice(0, activeIndex).map((step) => step.agent));
  const activeStep = running && activeIndex < steps.length ? steps[activeIndex] : null;
  const activeAgent = activeStep?.agent ?? null;
  const stepOf = (agent: string) => steps.find((step) => step.agent === agent);

  return (
    <div>
      <svg viewBox="0 0 800 390" className="block w-full" role="img" aria-label="Agent Team 执行状态图">
        {EDGES.map(([a, b]) => {
          const flowing = running && (activeAgent === a || activeAgent === b);
          const done = doneAgents.has(a) && doneAgents.has(b);
          return (
            <line
              key={`${a}-${b}`}
              x1={POS[a].x}
              y1={POS[a].y}
              x2={POS[b].x}
              y2={POS[b].y}
              stroke={flowing ? '#175cd3' : done ? '#027a48' : '#d0d5dd'}
              strokeWidth={flowing ? 2.5 : 1.5}
              className={flowing ? 'edge-flow' : ''}
            />
          );
        })}
        {Object.entries(POS).map(([name, point]) => {
          const isActive = activeAgent === name;
          const isDone = doneAgents.has(name) || (!running && steps.length > 0 && activeIndex >= steps.length && !!stepOf(name));
          const step = stepOf(name);
          return (
            <g key={name} className={isActive ? 'agent-node-active' : ''} style={{ transition: 'opacity 0.3s ease-out' }}>
              {isActive && <circle cx={point.x} cy={point.y} r={(name === 'Supervisor' ? 34 : 30) + 7} fill="none" stroke="#175cd3" strokeWidth={1.5} opacity={0.35} className="live-breath" />}
              <circle
                cx={point.x}
                cy={point.y}
                r={name === 'Supervisor' ? 34 : 30}
                fill={isActive ? '#eff4ff' : isDone ? '#ecfdf3' : '#ffffff'}
                stroke={isActive ? '#175cd3' : isDone ? '#027a48' : '#d0d5dd'}
                strokeWidth={2}
              />
              <text x={point.x} y={point.y - 2} textAnchor="middle" fill="#101828" fontSize="12" fontWeight="700">{name}</text>
              <text x={point.x} y={point.y + 13} textAnchor="middle" fill="#667085" fontSize="10">{AGENT_LABELS[name] ?? ''}</text>
              {step && (isDone || isActive) && (
                <text x={point.x} y={point.y + 52} textAnchor="middle" fill={isActive ? '#175cd3' : '#027a48'} fontSize="10">
                  {step.action.slice(0, 14)} · {step.duration_ms}ms
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {activeStep && <p className="text-center text-sm font-medium text-primary">正在执行：{activeStep.agent} — {activeStep.action}</p>}
      {!running && steps.length > 0 && <p className="text-center text-xs text-muted-foreground">已完成 {steps.length} 步，可在运行记录中回放</p>}
      {steps.length === 0 && <p className="text-center text-xs text-muted-foreground">运行 Agent Team 后，节点将按真实步骤顺序点亮</p>}
    </div>
  );
}
