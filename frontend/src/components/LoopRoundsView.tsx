import { AlertTriangle, CheckCircle2, Coins, Footprints, Layers, ShieldAlert, TrendingUp } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Progress } from '@/components/ui/progress';

// ---- 自主循环（deep2-loop）：轮次/证据增长/预算成本/缰绳状态展示 ----
export interface LoopToolResult {
  tool: string;
  status: string;
  duration_ms?: number;
  summary?: string;
  error?: string | null;
  evidence_delta?: number;
  new_evidence_ids?: string[];
}

export interface LoopRound {
  round: number;
  plan: { action: string; rationale: string; tool_calls: string[] };
  tool_results: LoopToolResult[];
  evidence_delta: number;
  evidence_total: number;
  new_evidence_ids: string[];
  reflection: {
    present_kinds: string[];
    missing_kinds: string[];
    sufficient: boolean;
    note: string;
    gate_forecast?: { independent_source_count?: number; evidence_count?: number; blockers?: string[] };
  };
  budget: { steps_used: number; max_steps: number; cost_cny: number; cost_cap_cny: number; round_cost_cny?: number };
  reins: { step_budget: boolean; cost_cap: boolean; no_new_evidence_streak: number };
  mode: string;
}

export interface LoopRunData {
  run_id: string;
  task_kind: string;
  question: string;
  status: string;
  mode: string;
  stop_reason?: string | null;
  steps: number;
  max_steps: number;
  cost_cny: number;
  cost_cap_cny: number;
  rounds: LoopRound[];
  conclusion?: {
    verdict: string;
    verdict_label: string;
    conclusion: string;
    confidence?: { score: number; level: string; calibrated_score?: number };
    gate?: { passed: boolean; reasons: string[] };
    loop?: { mode_label?: string; within_budget?: boolean; degraded?: boolean; degrade_reason?: string | null };
  } | null;
  gate?: { passed: boolean; reasons: string[] } | null;
  error?: string | null;
}

const STOP_LABELS: Record<string, string> = {
  sufficient: '证据充分，正常结束',
  planner_finish: '规划器结束',
  step_budget: '步数预算触发',
  cost_cap: '成本上限触发',
  no_new_evidence: '证据增量停滞触发',
};

function reinBadges(round: LoopRound) {
  const badges: { label: string; danger: boolean }[] = [];
  if (round.reins.step_budget) badges.push({ label: '步数预算已满', danger: true });
  if (round.reins.cost_cap) badges.push({ label: '成本上限已达', danger: true });
  if (round.reins.no_new_evidence_streak > 0) {
    badges.push({ label: `无新证据连续 ${round.reins.no_new_evidence_streak} 轮`, danger: round.reins.no_new_evidence_streak >= 2 });
  }
  if (round.reflection.sufficient) badges.push({ label: '证据充分', danger: false });
  return badges;
}

export default function LoopRoundsView({ run }: { run: LoopRunData }) {
  const rounds = run.rounds ?? [];
  const maxTotal = Math.max(1, ...rounds.map((r) => r.evidence_total));
  const stepPct = run.max_steps > 0 ? Math.min(100, (run.steps / run.max_steps) * 100) : 0;
  const costPct = run.cost_cap_cny > 0 ? Math.min(100, (run.cost_cny / run.cost_cap_cny) * 100) : 0;
  const blocked = run.status === 'blocked_by_critic';
  const gateReasons = run.gate?.reasons ?? run.conclusion?.gate?.reasons ?? [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={run.mode === 'llm' ? 'info' : 'muted'}>
          {run.mode === 'llm' ? 'LLM 规划循环' : '规则版循环（非 LLM 推理）'}
        </Badge>
        <Badge variant={blocked ? 'danger' : run.status === 'completed' ? 'success' : 'warning'}>
          {blocked ? 'Critic 门禁拦截' : run.status === 'completed' ? '已完成' : run.status}
        </Badge>
        {run.stop_reason && <Badge variant="outline">停止原因：{STOP_LABELS[run.stop_reason] ?? run.stop_reason}</Badge>}
        {run.conclusion?.loop?.degraded && (
          <Badge variant="warning">LLM 降级规则规划：{run.conclusion.loop.degrade_reason ?? ''}</Badge>
        )}
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        <div className="rounded-lg border p-3">
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="flex items-center gap-1.5 font-medium"><Footprints className="h-4 w-4" />步数预算</span>
            <span className="text-muted-foreground">{run.steps} / {run.max_steps} 步</span>
          </div>
          <Progress value={stepPct} />
        </div>
        <div className="rounded-lg border p-3">
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="flex items-center gap-1.5 font-medium"><Coins className="h-4 w-4" />成本上限</span>
            <span className="text-muted-foreground">¥{run.cost_cny.toFixed(4)} / ¥{run.cost_cap_cny.toFixed(2)}</span>
          </div>
          <Progress value={costPct} />
          {run.mode === 'rule' && <p className="mt-1 text-xs text-muted-foreground">规则版循环无 LLM 成本（¥0）</p>}
        </div>
      </div>

      {run.status === 'running' && (
        <div className="rounded-lg border border-primary/30 bg-primary/5 p-3" role="status" aria-label={`循环运行中，已完成 ${rounds.length} 轮`}>
          <div className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 font-medium"><span className="live-breath h-2 w-2 rounded-full bg-primary" />循环运行中</span>
            <span className="text-muted-foreground">已完成 {rounds.length} 轮 · 累计证据 {rounds.length ? rounds[rounds.length - 1].evidence_total : 0} 条</span>
          </div>
          <Progress value={run.max_steps > 0 ? Math.min(100, (rounds.length / run.max_steps) * 100) : 0} className="mt-2 [&>div]:transition-all [&>div]:duration-500" />
        </div>
      )}

      {rounds.length > 0 && (
        <div className="rounded-lg border p-3">
          <div className="mb-2 flex items-center gap-1.5 text-sm font-medium">
            <TrendingUp className="h-4 w-4" />证据增长（累计条数 / 轮次增量）
          </div>
          <div className="flex items-end gap-2" role="img" aria-label={`证据增长：${rounds.map((r) => `第${r.round}轮累计${r.evidence_total}条`).join('，')}`}>
            {rounds.map((r) => (
              <div key={r.round} className="flex flex-1 flex-col items-center gap-1">
                <span className="text-xs font-medium">+{r.evidence_delta}</span>
                <div
                  className={`live-bar-grow w-full rounded-t ${r.evidence_delta === 0 ? 'bg-destructive/50' : 'bg-primary/70'}`}
                  style={{ height: `${Math.max(6, (r.evidence_total / maxTotal) * 72)}px`, animationDelay: `${r.round * 90}ms` }}
                  title={`第 ${r.round} 轮：新增 ${r.evidence_delta} 条，累计 ${r.evidence_total} 条`}
                />
                <span className="text-xs text-muted-foreground">R{r.round} · {r.evidence_total}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <ol className="space-y-3">
        {rounds.map((r) => (
          <li key={r.round} className="live-round-in rounded-lg border p-3 text-sm" style={{ animationDelay: `${r.round * 70}ms` }}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{r.round}</span>
              <span className="font-medium">第 {r.round} 轮</span>
              {r.plan.tool_calls.map((t) => <Badge key={t} variant="outline">{t}</Badge>)}
              <Badge variant={r.evidence_delta > 0 ? 'success' : 'danger'}>证据 +{r.evidence_delta}（累计 {r.evidence_total}）</Badge>
              {reinBadges(r).map((b) => (
                <Badge key={b.label} variant={b.danger ? 'danger' : 'success'}>
                  {b.danger ? <AlertTriangle className="mr-1 h-3 w-3" /> : <CheckCircle2 className="mr-1 h-3 w-3" />}
                  {b.label}
                </Badge>
              ))}
            </div>
            <p className="mt-2 leading-6 text-muted-foreground">计划：{r.plan.rationale}</p>
            {r.tool_results.map((tr) => (
              <p key={tr.tool} className="mt-1 leading-6">
                <span className="font-medium">{tr.tool}</span>
                <span className={tr.status === 'ok' ? 'text-muted-foreground' : 'text-destructive'}>
                  ：{tr.status === 'ok' ? tr.summary || '完成' : `失败 ${tr.error ?? ''}`}
                </span>
                {typeof tr.duration_ms === 'number' && <span className="text-xs text-muted-foreground">（{tr.duration_ms}ms）</span>}
              </p>
            ))}
            <p className="mt-2 leading-6">
              <span className="font-medium">反思：</span>
              <span className="text-muted-foreground">{r.reflection.note}</span>
              {r.reflection.missing_kinds.length > 0 && (
                <span className="text-muted-foreground"> 缺：{r.reflection.missing_kinds.join('、')}</span>
              )}
              {typeof r.reflection.gate_forecast?.independent_source_count === 'number' && (
                <span className="text-muted-foreground"> 独立来源 {r.reflection.gate_forecast.independent_source_count} 个</span>
              )}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              <Layers className="mr-1 inline h-3 w-3" />
              预算：{r.budget.steps_used}/{r.budget.max_steps} 步 · 成本 ¥{r.budget.cost_cny.toFixed(4)}/¥{r.budget.cost_cap_cny.toFixed(2)}
            </p>
          </li>
        ))}
      </ol>

      {rounds.length === 0 && run.status === 'running' && (
        <p className="text-sm text-muted-foreground">循环已启动，等待首轮取证…</p>
      )}

      {blocked && gateReasons.length > 0 && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm">
          <p className="flex items-center gap-1.5 font-medium text-destructive">
            <ShieldAlert className="h-4 w-4" />Critic 终审门禁拦截原因
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-muted-foreground">
            {gateReasons.map((reason) => <li key={reason}>{reason}</li>)}
          </ul>
        </div>
      )}

      {run.conclusion && (
        <div className="rounded-lg border bg-muted/40 p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={blocked ? 'danger' : 'success'}>{run.conclusion.verdict_label}</Badge>
            {run.conclusion.confidence && (
              <span className="text-xs text-muted-foreground">
                置信度 {run.conclusion.confidence.score}（{run.conclusion.confidence.level}）
                {typeof run.conclusion.confidence.calibrated_score === 'number'
                  ? ` · 校准 ${run.conclusion.confidence.calibrated_score}` : ''}
              </span>
            )}
          </div>
          <p className="mt-2 leading-6">{run.conclusion.conclusion}</p>
        </div>
      )}
    </div>
  );
}
