// PlanPanel：计划清单常驻（composer 上方迷你版 + 任务侧栏完整版共用渲染）。
import { useState } from 'react';
import type { PlanStep } from '../types';

export function PlanSteps({ steps }: { steps: PlanStep[] }) {
  return (
    <div className="cw-plan-steps">
      {steps.map((s, i) => (
        <div key={i} className="cw-plan-step">
          <span className={s.status === 'completed' ? 'cw-plan-check' : s.status === 'inProgress' ? 'cw-plan-spin' : 'cw-plan-check cw-dim'}>
            {s.status === 'completed' ? '✓' : s.status === 'inProgress' ? '◐' : '○'}
          </span>
          <span>{s.step}</span>
        </div>
      ))}
    </div>
  );
}

export default function PlanPanel({ steps, label }: { steps: PlanStep[]; label: string }) {
  const [open, setOpen] = useState(true);
  if (!steps.length) return null;
  const done = steps.filter((s) => s.status === 'completed').length;
  return (
    <div className="cw-plan" data-testid="plan-card">
      <button className="cw-plan-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="cw-plan-ico">☰</span>
        <span>{label} {done}/{steps.length}</span>
        <span className="cw-plan-bar"><span style={{ width: `${(done / steps.length) * 100}%` }} /></span>
        <span className={`cw-chev${open ? ' cw-open' : ''}`}>›</span>
      </button>
      {open && <PlanSteps steps={steps} />}
    </div>
  );
}
