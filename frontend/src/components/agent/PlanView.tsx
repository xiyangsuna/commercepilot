// 计划卡与协作图（方案 §5.2/§6.4）：规划图（计划步骤依赖）与
// 实际运行图（由 delegated/handoff 事件生成）分开呈现。
import { useMemo, useState } from 'react';
import { ArrowRight, Check, CircleHelp, GitBranch, Lock, Pencil, RefreshCw, Wrench } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { AGENT_LABELS, type AgentPlan, type PlanStep } from '../../types';
import type { Delegation, HandoffEdge, StepState } from './runReducer';
import { SideEffectBadge } from './statusMeta';

export function roleLabel(role?: string | null): string {
  if (!role) return '—';
  return AGENT_LABELS[role] ? `${AGENT_LABELS[role]}（${role}）` : role;
}

const STEP_STATUS_META: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted' }> = {
  pending: { label: '待执行', variant: 'muted' },
  running: { label: '执行中', variant: 'info' },
  completed: { label: '已完成', variant: 'success' },
  failed: { label: '失败', variant: 'danger' },
  skipped: { label: '已跳过', variant: 'muted' },
  waiting: { label: '等待中', variant: 'warning' },
};

function StepRow({ step, state, editable, disabled, onToggle }: {
  step: PlanStep;
  state?: StepState;
  editable: boolean;
  disabled: boolean;
  onToggle?: (stepId: string, enabled: boolean) => void;
}) {
  const meta = STEP_STATUS_META[state?.status ?? 'pending'];
  return (
    <li className={`rounded-lg border p-3 ${disabled ? 'opacity-50' : ''}`}>
      <div className="flex flex-wrap items-start gap-2">
        {editable && (
          <Checkbox
            checked={!disabled}
            onCheckedChange={(checked) => onToggle?.(step.step_id, checked === true)}
            aria-label={`启用步骤：${step.title || step.step_id}`}
            className="mt-0.5"
          />
        )}
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
            {step.title || step.step_id}
            <Badge variant={meta.variant}>{meta.label}</Badge>
            <SideEffectBadge sideEffect={step.side_effect} />
            {step.approval_required && <Badge variant="warning"><Lock className="mr-1 h-3 w-3" />需批准</Badge>}
          </p>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">
            负责：{roleLabel(step.agent_role)}
            {step.depends_on.length > 0 && <> · 依赖：{step.depends_on.join('、')}</>}
            {step.expected_output && <> · 产出：{step.expected_output}</>}
          </p>
          {step.allowed_tools.length > 0 && (
            <p className="mt-1 flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
              <Wrench className="h-3 w-3" />
              {step.allowed_tools.map((t) => <Badge key={t} variant="outline" className="text-[11px]">{t}</Badge>)}
            </p>
          )}
          {step.required_evidence.length > 0 && (
            <p className="mt-1 text-xs text-muted-foreground">需要证据：{step.required_evidence.join('、')}</p>
          )}
          {state?.summary && <p className="mt-1 text-xs leading-5">{state.summary}</p>}
        </div>
      </div>
    </li>
  );
}

export default function PlanView({ plan, stepStates, editable, confirming, conflict, onConfirm, onRefresh }: {
  plan: AgentPlan | null;
  stepStates: Record<string, StepState>;
  editable: boolean;
  confirming?: boolean;
  conflict?: string;
  onConfirm?: (plan: AgentPlan) => void;
  onRefresh?: () => void;
}) {
  const [disabledSteps, setDisabledSteps] = useState<Set<string>>(new Set());
  const [days, setDays] = useState<string>('');
  const [editing, setEditing] = useState(false);

  const effectivePlan = useMemo<AgentPlan | null>(() => {
    if (!plan) return null;
    const steps = plan.steps
      .filter((s) => !disabledSteps.has(s.step_id))
      .map((s) => ({ ...s, depends_on: s.depends_on.filter((d) => !disabledSteps.has(d)) }));
    const scope = { ...plan.scope };
    const daysNum = Number(days);
    if (days && Number.isFinite(daysNum) && daysNum > 0) {
      scope.time_range = { kind: 'last_days', days: daysNum };
    }
    return { ...plan, steps, scope };
  }, [plan, disabledSteps, days]);

  if (!plan) {
    return (
      <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground" role="status">
        计划生成中：Agent 正在理解目标并拆解步骤，计划出现后可在这里修改时间窗、范围与步骤。
      </div>
    );
  }

  const toggleStep = (stepId: string, enabled: boolean) => {
    setDisabledSteps((prev) => {
      const next = new Set(prev);
      if (enabled) next.delete(stepId); else next.add(stepId);
      return next;
    });
  };

  const canEdit = editable && editing;

  return (
    <div className="space-y-3">
      <div className="rounded-lg border bg-muted/40 p-3 text-sm">
        <p className="flex flex-wrap items-center gap-2 font-medium">
          <GitBranch className="h-4 w-4" /> 计划 v{plan.plan_version}
          <Badge variant="outline">{plan.steps.length} 个步骤</Badge>
        </p>
        {plan.goal && <p className="mt-1 leading-6 text-muted-foreground">目标：{plan.goal}</p>}
        {plan.success_criteria.length > 0 && (
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
            {plan.success_criteria.map((c) => <li key={c}>{c}</li>)}
          </ul>
        )}
      </div>

      {(plan.unknowns.length > 0 || plan.clarifications.length > 0) && (
        <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-sm">
          <p className="flex items-center gap-1.5 font-medium text-amber-800"><CircleHelp className="h-4 w-4" />尚不明确 / 需要你补充</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-amber-900/80">
            {[...plan.clarifications, ...plan.unknowns].map((u) => <li key={u}>{u}</li>)}
          </ul>
        </div>
      )}

      <ol className="space-y-2">
        {plan.steps.map((step) => (
          <StepRow
            key={step.step_id}
            step={step}
            state={stepStates[step.step_id]}
            editable={canEdit}
            disabled={disabledSteps.has(step.step_id)}
            onToggle={toggleStep}
          />
        ))}
      </ol>

      {conflict && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm" role="alert">
          <p className="font-medium text-destructive">内容已变化，需要重新确认</p>
          <p className="mt-1 text-muted-foreground">{conflict}</p>
          {onRefresh && <Button size="sm" variant="outline" className="mt-2" onClick={onRefresh}><RefreshCw /> 刷新到最新计划</Button>}
        </div>
      )}

      {editable && (
        <div className="space-y-2">
          {editing ? (
            <>
              <label className="flex items-center gap-2 text-sm">
                时间窗（最近天数）
                <Input
                  type="number" min={1} max={365} value={days}
                  onChange={(e) => setDays(e.target.value)}
                  placeholder="不改则保持原范围"
                  className="w-40"
                  aria-label="时间窗天数"
                />
              </label>
              <p className="text-xs text-muted-foreground">取消勾选的步骤不会执行，依赖它们的步骤会自动去掉该依赖。确认后以新计划版本执行，已执行步骤的历史不受影响。</p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" disabled={confirming || !effectivePlan?.steps.length} onClick={() => effectivePlan && onConfirm?.(effectivePlan)}>
                  <Check /> {confirming ? '确认中…' : '确认修改后的计划'}
                </Button>
                <Button size="sm" variant="outline" onClick={() => { setEditing(false); setDisabledSteps(new Set()); setDays(''); }}>放弃修改</Button>
              </div>
            </>
          ) : (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" disabled={confirming} onClick={() => onConfirm?.(plan)}>
                <Check /> {confirming ? '确认中…' : '确认计划并开始'}
              </Button>
              <Button size="sm" variant="outline" onClick={() => setEditing(true)}><Pencil /> 修改计划</Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** 实际运行图：由 delegated / handoff 事件生成的真实协作关系。 */
export function CollaborationGraph({ delegations, handoffs, currentRole }: {
  delegations: Delegation[];
  handoffs: HandoffEdge[];
  currentRole: string | null;
}) {
  if (!delegations.length && !handoffs.length) {
    return <p className="text-sm text-muted-foreground">尚未发生专家委派。简单任务可能由单个角色直接完成；出现委派或交接后，这里会按真实事件生成协作图。</p>;
  }
  return (
    <div className="space-y-3 text-sm">
      {currentRole && <p>当前负责：<Badge variant="info">{roleLabel(currentRole)}</Badge></p>}
      {delegations.length > 0 && (
        <ul className="space-y-1.5">
          {delegations.map((d, i) => (
            <li key={`${d.role}-${i}`} className="flex flex-wrap items-center gap-2 rounded-md border px-2.5 py-1.5">
              <Badge variant={d.status === 'completed' ? 'success' : d.status === 'running' ? 'info' : 'muted'}>
                {d.status === 'completed' ? '已完成' : d.status === 'running' ? '执行中' : '已委派'}
              </Badge>
              <span className="font-medium">{roleLabel(d.role)}</span>
              {d.summary && <span className="min-w-0 flex-1 truncate text-muted-foreground">{d.summary}</span>}
            </li>
          ))}
        </ul>
      )}
      {handoffs.length > 0 && (
        <ul className="space-y-1.5">
          {handoffs.map((h, i) => (
            <li key={`${h.from}-${h.to}-${i}`} className="flex flex-wrap items-center gap-1.5 rounded-md border px-2.5 py-1.5">
              <span>{roleLabel(h.from)}</span>
              <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" aria-label="交接给" />
              <span className="font-medium">{roleLabel(h.to)}</span>
              {h.summary && <span className="w-full text-xs text-muted-foreground">{h.summary}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
