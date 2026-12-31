// 计划卡与协作图（方案 §5.2/§6.4）：规划图（计划步骤依赖）与
// 实际运行图（由 delegated/handoff 事件生成）分开呈现。
// 清单原地更新语义移植自 openai/codex 的 update_plan todo 清单（Apache-2.0，
// codex-rs/tui/src/history_cell/plans.rs）：同一步骤原地推进状态、重规划只标注增量，不复述全文。
import { memo, useMemo, useState } from 'react';
import { ArrowRight, Check, Circle, CircleHelp, GitBranch, Loader2, Lock, Pencil, RefreshCw, TriangleAlert, Wrench, X } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { AGENT_LABELS, type AgentPlan, type PlanStep } from '../../types';
import type { Delegation, HandoffEdge, LivePlanStep, PlanPreview, StepState, ToolCallState } from './runReducer';
import { SideEffectBadge } from './statusMeta';
import { humanToolTitle } from './toolHuman';
import { useNow } from './useNow';

const PLAN_CHANGE_LABELS: Record<string, string> = { added: 'v2 新增', modified: '已修改', rerun: '重跑' };

/** 步内实时子状态：正在跑哪个工具（人话）+ 已运行时长；等待步说明在等什么。 */
function StepSubStatus({ state, toolCalls }: { state?: StepState; toolCalls?: Record<string, ToolCallState> }) {
  const running = (state?.toolCallIds ?? [])
    .map((id) => toolCalls?.[id])
    .filter((c): c is ToolCallState => Boolean(c) && c!.status === 'running');
  const now = useNow(running.length > 0);
  if (state?.status === 'waiting') {
    return <p className="mt-0.5 text-xs leading-5 text-warning-foreground-deep">这一步在等你的回答或批准，处理后自动继续。</p>;
  }
  if (!running.length) return null;
  const call = running[running.length - 1];
  const sec = call.startedAt ? Math.max(0, Math.floor((now - new Date(call.startedAt).getTime()) / 1000)) : null;
  return (
    <p className="mt-0.5 flex items-center gap-1.5 text-xs leading-5 text-primary">
      <span className="live-breath h-1.5 w-1.5 rounded-full bg-primary" aria-hidden />
      正在{humanToolTitle(call.tool, call.humanSummary)}
      {call.progressLabel ? ` · ${call.progressLabel}` : ''}
      {sec != null && Number.isFinite(sec) ? ` · 已运行 ${sec}s` : ''}
    </p>
  );
}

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
  degraded: { label: '已降级完成', variant: 'warning' },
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
    <li className={`bx-card p-4 ${disabled ? 'opacity-50' : ''}`}>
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

function ChecklistIcon({ status }: { status: string }) {
  if (status === 'completed') return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-success text-white" aria-hidden><Check className="h-3 w-3" /></span>;
  if (status === 'degraded') return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-warning text-white" aria-hidden><TriangleAlert className="h-3 w-3" /></span>;
  if (status === 'running') return <Loader2 className="h-5 w-5 shrink-0 animate-spin text-primary" aria-hidden />;
  if (status === 'failed') return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-destructive text-white" aria-hidden><X className="h-3 w-3" /></span>;
  if (status === 'waiting') return <CircleHelp className="h-5 w-5 shrink-0 text-warning" aria-hidden />;
  return <Circle className="h-5 w-5 shrink-0 text-muted-foreground/50" aria-hidden />;
}

function PlanViewInner({ plan, stepStates, editable, confirming, conflict, onConfirm, onRefresh, variant = 'full', rationale, ruleEngine, toolCalls, planChanges, lastPlanDiff, questionPending, liveSteps, livePlanChanges, livePlanRemoved }: {
  plan: AgentPlan | null;
  stepStates: Record<string, StepState>;
  editable: boolean;
  confirming?: boolean;
  conflict?: string;
  onConfirm?: (plan: AgentPlan) => void;
  onRefresh?: () => void;
  /** checklist：Codex 式清单（对话流内嵌，实时勾选）；full：原计划卡。 */
  variant?: 'full' | 'checklist';
  /** 规划理由摘要（事件 rationale 优先于计划自带字段）。 */
  rationale?: string;
  /** 规则引擎路径明示徽标。 */
  ruleEngine?: boolean;
  /** 工具调用状态（步内子状态派生）。 */
  toolCalls?: Record<string, ToolCallState>;
  /** 重规划增量标记（stepId → 新增/已修改/重跑）。 */
  planChanges?: Record<string, 'added' | 'modified' | 'rerun'>;
  /** 最近一次重规划增量摘要（含人话修订原因 human_summary）。 */
  lastPlanDiff?: { version: number; added: number; modified: number; rerun: number; reason: string; humanSummary?: string } | null;
  /** 有待答问题时计划确认降为次级（提问优先，避免双主 CTA）。 */
  questionPending?: boolean;
  /** plan.updated 聚合步骤表：状态权威通道，含计划外新增步与 degraded。 */
  liveSteps?: LivePlanStep[];
  /** 最近一次 plan.updated 的增量标记（模型改计划：新增/改题/状态变化）。 */
  livePlanChanges?: Record<string, 'added' | 'modified' | 'status'>;
  /** 最近一次 plan.updated 被移除的步骤（删除线呈现）。 */
  livePlanRemoved?: { stepId: string; title: string }[];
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
      <div className="rounded-2xl border border-dashed p-5 text-sm text-muted-foreground" role="status">
        问题拆解中：Agent 正在理解目标并拆解子问题，拆解出现后可在这里修改时间窗、范围与子问题。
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

  if (variant === 'checklist') {
    // plan.updated 聚合表为状态权威：live 步状态覆盖派生态，计划外新增步并入清单。
    const liveById = new Map((liveSteps ?? []).map((s) => [s.stepId, s]));
    const liveOnlySteps = (liveSteps ?? []).filter((s) => !plan.steps.some((ps) => ps.step_id === s.stepId));
    const totalSteps = plan.steps.length + liveOnlySteps.length;
    const statusOf = (stepId: string) => liveById.get(stepId)?.status ?? stepStates[stepId]?.status ?? 'pending';
    const doneCount = [...plan.steps.map((s) => s.step_id), ...liveOnlySteps.map((s) => s.stepId)]
      .filter((id) => statusOf(id) === 'completed' || statusOf(id) === 'degraded').length;
    const degradedCount = [...plan.steps.map((s) => s.step_id), ...liveOnlySteps.map((s) => s.stepId)]
      .filter((id) => statusOf(id) === 'degraded').length;
    const diffParts = lastPlanDiff
      ? [
          lastPlanDiff.added ? `新增 ${lastPlanDiff.added} 步` : '',
          lastPlanDiff.modified ? `修改 ${lastPlanDiff.modified} 步` : '',
          lastPlanDiff.rerun ? `重跑 ${lastPlanDiff.rerun} 步` : '',
        ].filter(Boolean)
      : [];
    return (
      <div className="bx-card p-5" aria-label={`问题拆解，已拆解为 ${totalSteps} 个子问题，已完成 ${doneCount} / ${totalSteps}`}>
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
          <GitBranch className="h-4 w-4 text-muted-foreground" /> 问题拆解
          <Badge variant="outline" className="text-[11px]">v{plan.plan_version}</Badge>
          {ruleEngine && <Badge variant="info" className="text-[11px]" title="规则引擎执行：步骤、工具与证据均来自真实事件">规则执行</Badge>}
          {degradedCount > 0 && <Badge variant="warning" className="text-[11px]">{degradedCount} 步已降级完成</Badge>}
          <span className="ml-auto text-xs tabular-nums text-muted-foreground">{doneCount} / {totalSteps} 已完成</span>
        </p>
        <p className="mt-1 text-xs leading-5 text-muted-foreground">
          已拆解为 {totalSteps} 个子问题，按顺序逐个取证处理；子问题状态随执行实时更新。
        </p>
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={totalSteps} aria-valuenow={doneCount} aria-label="子问题完成进度">
          <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${totalSteps ? Math.round((doneCount / totalSteps) * 100) : 0}%` }} />
        </div>
        {lastPlanDiff && (diffParts.length > 0 || lastPlanDiff.humanSummary) && (
          <p className="mt-2 rounded-md bg-info-subtle px-2.5 py-1.5 text-xs leading-5 text-accent-foreground/80" role="status">
            计划已调整到 v{lastPlanDiff.version}
            {diffParts.length > 0 ? `：${diffParts.join(' · ')}` : ''}
            {lastPlanDiff.humanSummary
              ? `。${lastPlanDiff.humanSummary}`
              : lastPlanDiff.reason ? `（${lastPlanDiff.reason}）` : ''}
            。已完成且未受影响的步骤保留。
          </p>
        )}
        {plan.goal && <p className="mt-1 text-sm leading-6 text-muted-foreground">{plan.goal}</p>}
        {(rationale || plan.rationale) && (
          <p className="mt-1.5 rounded-md bg-muted/50 px-2.5 py-2 text-xs leading-5 text-muted-foreground">
            <span className="font-medium text-foreground">规划理由：</span>{rationale || plan.rationale}
          </p>
        )}
        <ol className="mt-2.5 space-y-1">
          {plan.steps.map((step) => {
            const st = stepStates[step.step_id];
            const status = statusOf(step.step_id);
            const disabled = disabledSteps.has(step.step_id);
            const change = planChanges?.[step.step_id];
            const isCurrent = status === 'running' || status === 'waiting';
            const isDegraded = status === 'degraded';
            return (
              <li key={step.step_id} className={`flex animate-in items-start gap-2.5 rounded-md px-1.5 py-1.5 fade-in duration-500 ${disabled ? 'opacity-45' : ''} ${isCurrent ? 'border-l-2 border-primary bg-primary/5' : isDegraded ? 'border-l-2 border-warning-border bg-warning-subtle/50' : 'border-l-2 border-transparent'}`}>
                {canEdit ? (
                  <Checkbox
                    checked={!disabled}
                    onCheckedChange={(checked) => toggleStep(step.step_id, checked === true)}
                    aria-label={`启用步骤：${step.title || step.step_id}`}
                    className="mt-0.5"
                  />
                ) : <ChecklistIcon status={status} />}
                <div className="min-w-0 flex-1">
                  <p className={`flex flex-wrap items-center gap-1.5 text-sm ${status === 'completed' ? 'text-muted-foreground' : 'font-medium'}`}>
                    <span className={status === 'completed' ? 'line-through decoration-muted-foreground/50' : ''}>{step.title || step.step_id}</span>
                    {isCurrent && <span className="live-breath h-1.5 w-1.5 rounded-full bg-primary" aria-hidden />}
                    {change && <Badge variant="info" className="text-[11px]">{PLAN_CHANGE_LABELS[change]}</Badge>}
                    {livePlanChanges?.[step.step_id] === 'modified' && <Badge variant="info" className="text-[11px]">模型已改题</Badge>}
                    {isDegraded && <Badge variant="warning" className="text-[11px]">已降级</Badge>}
                    <SideEffectBadge sideEffect={step.side_effect} />
                    {step.approval_required && <Badge variant="warning" className="text-[11px]"><Lock className="mr-0.5 h-3 w-3" />需批准</Badge>}
                  </p>
                  <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
                    {roleLabel(step.agent_role)}
                    {step.expected_output && <> · 产出：{step.expected_output}</>}
                    {st?.summary && status === 'completed' && <> · {st.summary}</>}
                  </p>
                  <StepSubStatus state={st} toolCalls={toolCalls} />
                  {step.rationale && status !== 'completed' && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">理由：{step.rationale}</p>}
                </div>
                <span className="shrink-0 text-[11px] text-muted-foreground">{STEP_STATUS_META[status]?.label}</span>
              </li>
            );
          })}
          {liveOnlySteps.map((ls) => (
            <li key={ls.stepId} className={`flex animate-in items-start gap-2.5 rounded-md px-1.5 py-1.5 fade-in duration-500 ${ls.status === 'degraded' ? 'border-l-2 border-warning-border bg-warning-subtle/50' : livePlanChanges?.[ls.stepId] ? 'border-l-2 border-info-border bg-info-subtle/50' : 'border-l-2 border-transparent'}`}>
              <ChecklistIcon status={ls.status} />
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-1.5 text-sm font-medium">
                  {ls.title || ls.stepId}
                  <Badge variant="info" className="text-[11px]">计划更新新增</Badge>
                  {livePlanChanges?.[ls.stepId] === 'modified' && <Badge variant="info" className="text-[11px]">模型已改题</Badge>}
                  {ls.status === 'degraded' && <Badge variant="warning" className="text-[11px]">已降级</Badge>}
                </p>
              </div>
              <span className="shrink-0 text-[11px] text-muted-foreground">{STEP_STATUS_META[ls.status]?.label}</span>
            </li>
          ))}
          {(livePlanRemoved ?? []).map((rm) => (
            <li key={`removed-${rm.stepId}`} className="flex items-start gap-2.5 rounded-md px-1.5 py-1.5 opacity-60">
              <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-muted text-muted-foreground" aria-hidden><X className="h-3 w-3" /></span>
              <p className="min-w-0 flex-1 text-sm text-muted-foreground line-through">{rm.title || rm.stepId}</p>
              <Badge variant="muted" className="shrink-0 text-[11px]">模型已移除</Badge>
            </li>
          ))}
        </ol>
        {(plan.unknowns.length > 0 || plan.clarifications.length > 0) && (
          <p className="mt-2 rounded-md border border-warning-border bg-warning-subtle/60 px-2.5 py-2 text-xs leading-5 text-warning-foreground-deep/80">
            尚不明确：{[...plan.clarifications, ...plan.unknowns].join('；')}
          </p>
        )}
        {conflict && (
          <div className="mt-2 rounded-md border border-destructive/40 bg-destructive/5 p-2.5 text-sm" role="alert">
            <p className="font-medium text-destructive">内容已变化，需要重新确认</p>
            <p className="mt-0.5 text-muted-foreground">{conflict}</p>
            {onRefresh && <Button size="sm" variant="outline" className="mt-2" onClick={onRefresh}><RefreshCw /> 刷新到最新计划</Button>}
          </div>
        )}
        {editable && (
          <div className="mt-3 space-y-2">
            {editing ? (
              <>
                <label className="flex items-center gap-2 text-sm">
                  时间窗（最近天数）
                  <Input type="number" min={1} max={365} value={days} onChange={(e) => setDays(e.target.value)} placeholder="不改则保持原范围" className="w-40" aria-label="时间窗天数" />
                </label>
                <p className="text-xs text-muted-foreground">取消勾选的步骤不会执行，依赖它们的步骤会自动去掉该依赖。</p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" disabled={confirming || !effectivePlan?.steps.length} onClick={() => effectivePlan && onConfirm?.(effectivePlan)}><Check /> {confirming ? '确认中…' : '确认修改后的计划'}</Button>
                  <Button size="sm" variant="outline" onClick={() => { setEditing(false); setDisabledSteps(new Set()); setDays(''); }}>放弃修改</Button>
                </div>
              </>
            ) : (
              <div className="space-y-1.5">
                {questionPending && (
                  <p className="text-xs leading-5 text-warning-foreground-deep">先回答上面的问题，Agent 会按你的答复调整计划；计划确认在回答后进行。</p>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant={questionPending ? 'outline' : 'default'} disabled={confirming} onClick={() => onConfirm?.(plan)}><Check /> {confirming ? '确认中…' : '确认计划并开始'}</Button>
                  <Button size="sm" variant="outline" onClick={() => setEditing(true)}><Pencil /> 修改计划</Button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="rounded-xl border bg-muted/40 p-4 text-sm">
        <p className="flex flex-wrap items-center gap-2 font-medium">
          <GitBranch className="h-4 w-4" /> 问题拆解 v{plan.plan_version}
          <Badge variant="outline">已拆解为 {plan.steps.length} 个子问题</Badge>
        </p>
        {plan.goal && <p className="mt-1 leading-6 text-muted-foreground">目标：{plan.goal}</p>}
        {plan.success_criteria.length > 0 && (
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
            {plan.success_criteria.map((c) => <li key={c}>{c}</li>)}
          </ul>
        )}
      </div>

      {(plan.unknowns.length > 0 || plan.clarifications.length > 0) && (
        <div className="rounded-xl border border-warning-border bg-warning-subtle/60 p-4 text-sm">
          <p className="flex items-center gap-1.5 font-medium text-warning-foreground-deep"><CircleHelp className="h-4 w-4" />尚不明确 / 需要你补充</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-warning-foreground-deep/80">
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

/** memo 化：plan/stepStates/toolCalls 引用不变时整卡跳过重渲染（事件帧内只更新变化的步）。 */
const PlanView = memo(PlanViewInner);
export default PlanView;

/**
 * 模型计划清单（plan.updated 驱动，无快照正式计划时）：模型经 update_plan 维护的可见待办，
 * 步骤增删/改题/状态变化原地更新并高亮，移除步以删除线呈现。清单不是执行前契约，
 * 模型可随时调整——文案明示这一点，不冒充已确认计划。
 */
export const LivePlanView = memo(function LivePlanView({ liveSteps, liveVersion, changes, removed, toolCalls, stepStates }: {
  liveSteps: LivePlanStep[];
  liveVersion: number;
  changes?: Record<string, 'added' | 'modified' | 'status'>;
  removed?: { stepId: string; title: string }[];
  toolCalls?: Record<string, ToolCallState>;
  stepStates?: Record<string, StepState>;
}) {
  const doneCount = liveSteps.filter((s) => s.status === 'completed' || s.status === 'degraded').length;
  const degradedCount = liveSteps.filter((s) => s.status === 'degraded').length;
  const changeSummary = changes
    ? [
        Object.values(changes).filter((c) => c === 'added').length ? `新增 ${Object.values(changes).filter((c) => c === 'added').length} 步` : '',
        Object.values(changes).filter((c) => c === 'modified').length ? `改题 ${Object.values(changes).filter((c) => c === 'modified').length} 步` : '',
        (removed?.length ?? 0) > 0 ? `移除 ${removed!.length} 步` : '',
      ].filter(Boolean)
    : [];
  return (
    <div className="bx-card p-5" aria-label={`问题拆解，已拆解为 ${liveSteps.length} 个子问题，已完成 ${doneCount} / ${liveSteps.length}`}>
      <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
        <GitBranch className="h-4 w-4 text-muted-foreground" /> 问题拆解
        <Badge variant="info" className="text-[11px]" title="模型在执行中维护的子问题清单，可随证据调整">模型实时维护</Badge>
        {liveVersion > 0 && <Badge variant="outline" className="text-[11px]">v{liveVersion}</Badge>}
        {degradedCount > 0 && <Badge variant="warning" className="text-[11px]">{degradedCount} 步已降级完成</Badge>}
        <span className="ml-auto text-xs tabular-nums text-muted-foreground">{doneCount} / {liveSteps.length} 已完成</span>
      </p>
      <p className="mt-1 text-xs leading-5 text-muted-foreground">
        已拆解为 {liveSteps.length} 个子问题，逐个取证处理；状态随执行实时更新，模型调整会原地高亮。
      </p>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={liveSteps.length} aria-valuenow={doneCount} aria-label="子问题完成进度">
        <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${liveSteps.length ? Math.round((doneCount / liveSteps.length) * 100) : 0}%` }} />
      </div>
      {changeSummary.length > 0 && (
        <p className="mt-2 rounded-md bg-info-subtle px-2.5 py-1.5 text-xs leading-5 text-accent-foreground/80" role="status">
          模型已调整计划：{changeSummary.join(' · ')}。已完成步骤保留。
        </p>
      )}
      <ol className="mt-2.5 space-y-1">
        {liveSteps.map((ls) => {
          const change = changes?.[ls.stepId];
          const isCurrent = ls.status === 'running' || ls.status === 'waiting';
          return (
            <li key={ls.stepId} className={`flex animate-in items-start gap-2.5 rounded-md px-1.5 py-1.5 fade-in duration-500 ${isCurrent ? 'border-l-2 border-primary bg-primary/5' : ls.status === 'degraded' ? 'border-l-2 border-warning-border bg-warning-subtle/50' : change ? 'border-l-2 border-info-border bg-info-subtle/50' : 'border-l-2 border-transparent'}`}>
              <ChecklistIcon status={ls.status} />
              <div className="min-w-0 flex-1">
                <p className={`flex flex-wrap items-center gap-1.5 text-sm ${ls.status === 'completed' ? 'text-muted-foreground' : 'font-medium'}`}>
                  <span className={ls.status === 'completed' ? 'line-through decoration-muted-foreground/50' : ''}>{ls.title || ls.stepId}</span>
                  {isCurrent && <span className="live-breath h-1.5 w-1.5 rounded-full bg-primary" aria-hidden />}
                  {change === 'added' && <Badge variant="info" className="text-[11px]">模型新增</Badge>}
                  {change === 'modified' && <Badge variant="info" className="text-[11px]">模型已改题</Badge>}
                  {ls.status === 'degraded' && <Badge variant="warning" className="text-[11px]">已降级</Badge>}
                </p>
                <StepSubStatus state={stepStates?.[ls.stepId]} toolCalls={toolCalls} />
              </div>
              <span className="shrink-0 text-[11px] text-muted-foreground">{STEP_STATUS_META[ls.status]?.label}</span>
            </li>
          );
        })}
        {(removed ?? []).map((rm) => (
          <li key={`removed-${rm.stepId}`} className="flex items-start gap-2.5 rounded-md px-1.5 py-1.5 opacity-60">
            <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-muted text-muted-foreground" aria-hidden><X className="h-3 w-3" /></span>
            <p className="min-w-0 flex-1 text-sm text-muted-foreground line-through">{rm.title || rm.stepId}</p>
            <Badge variant="muted" className="shrink-0 text-[11px]">模型已移除</Badge>
          </li>
        ))}
      </ol>
    </div>
  );
});

/**
 * 计划草稿预览（plan.preview / plan.step_added）：确定性骨架先行上屏，
 * 灰色步骤 +「草稿 · 规划中」明示；plan.created 到达后由正式计划权威替换。
 * step_added 增量追加的步以 opacity 入场（keyed li 挂载动画）。
 */
export const PlanPreviewView = memo(function PlanPreviewView({ preview }: { preview: PlanPreview }) {
  return (
    <div className="rounded-2xl border border-dashed bg-card p-5 shadow-xs" aria-label={`问题拆解草稿，已生成 ${preview.steps.length} / ${preview.total} 个子问题`}>
      <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
        <GitBranch className="h-4 w-4 text-muted-foreground" /> 问题拆解
        <Badge variant="outline" className="text-[11px]">草稿 · 拆解中</Badge>
        <span className="ml-auto text-xs tabular-nums text-muted-foreground">{preview.steps.length} / {preview.total} 个子问题</span>
      </p>
      <p className="mt-1 text-xs leading-5 text-muted-foreground">{preview.note}。正式拆解生成后将自动替换本草稿，草稿子问题不会被执行。</p>
      <ol className="mt-2.5 space-y-1">
        {preview.steps.map((step) => (
          <li key={step.stepId} className="flex animate-in items-start gap-2.5 rounded-md px-1.5 py-1.5 opacity-70 fade-in duration-500">
            <Circle className="h-5 w-5 shrink-0 text-muted-foreground/50" aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="text-sm text-muted-foreground">{step.title || step.stepId}</p>
              {step.agentRole && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">{roleLabel(step.agentRole)}</p>}
            </div>
            <span className="shrink-0 text-[11px] text-muted-foreground">草稿</span>
          </li>
        ))}
      </ol>
      {preview.steps.length < preview.total && (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground" role="status">
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> 子问题拆解中…
        </p>
      )}
    </div>
  );
});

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
