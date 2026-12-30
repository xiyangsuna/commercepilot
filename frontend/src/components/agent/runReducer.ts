// 单运行状态 reducer（方案 §5.4）：快照 + 事件按 seq 合并。
// 快照是状态真源；事件只做增量推进，seq 不单调的事件一律忽略，
// 避免乱序/重放把状态倒退。步骤与工具状态由事件派生，不猜测。
// 本文件已按 action 域拆分：类型/状态在 runState，提问解析在 runQuestions，载荷信号在 runEventSignals，
// 快照合并在 runSnapshot，事件归约在 runApplyEvent；此处保留 runReducer 本体与全部原公共导出（再导出），import 方零改动。
import { type RunViewState, initialRunState, type RunAction } from './runState';
import { recommendedLabelOf, upsertAnswered } from './runQuestions';
import { upsertArtifact, applySnapshot } from './runSnapshot';
import { applyEvent } from './runApplyEvent';

export function runReducer(state: RunViewState, action: RunAction): RunViewState {
  switch (action.type) {
    case 'reset':
      return initialRunState;
    case 'snapshot':
      // 坏快照不中断整流：保留现有状态，事件流继续推进。
      try { return applySnapshot(state, action.snapshot); } catch { return state; }
    case 'event':
      return applyEvent(state, action.event);
    case 'events': {
      let nextState = state;
      for (const ev of action.events) nextState = applyEvent(nextState, ev);
      return nextState;
    }
    case 'localCancel': {
      // 乐观中断：立即呈现 cancelling；后端 run.cancelled/快照到达后对齐，
      // 命令失败时调用方拉快照恢复真实状态。
      if (!state.snapshot || ['completed', 'failed', 'cancelled', 'interrupted'].includes(state.snapshot.run_status)) return state;
      return { ...state, snapshot: { ...state.snapshot, run_status: 'cancelling' } };
    }
    case 'evidence': {
      const byId = new Map(state.evidence.map((e) => [e.evidence_id, e]));
      for (const item of action.items) byId.set(item.evidence_id, item);
      return { ...state, evidence: [...byId.values()], evidenceTotal: Math.max(action.total, byId.size) };
    }
    case 'artifacts': {
      let artifacts = state.artifacts;
      for (const a of action.items) artifacts = upsertArtifact(artifacts, a);
      return { ...state, artifacts };
    }
    case 'localSteer': {
      if (state.steers.some((s) => s.clientKey === action.clientKey)) return state;
      return {
        ...state,
        steers: [...state.steers, { steerId: '', text: action.text, status: 'pending' as const, at: new Date().toISOString(), clientKey: action.clientKey, appliesAt: '', rejectReason: '' }],
      };
    }
    case 'localAnswer': {
      // 本地乐观固化：答复发出即把问题卡转为已回答条目，input.received 到达后补齐/确认。
      const pending = state.pendingQuestion;
      if (!pending) return state;
      return {
        ...state,
        pendingQuestion: null,
        clarificationQuestion: null,
        blockingReason: null,
        modelWaitSince: Date.now(),
        answeredQuestions: upsertAnswered(state.answeredQuestions, { questionId: pending.questionId, question: pending.question, answer: action.text, at: new Date().toISOString() }),
      };
    }
    case 'dismissAssumed': {
      if (state.dismissedAssumedIds.includes(action.id)) return state;
      return { ...state, dismissedAssumedIds: [...state.dismissedAssumedIds, action.id] };
    }
    case 'expireQuestion': {
      // 自动填充卡到收起时机：固化为已按推荐值继续（明示条保留可改入口）。
      const pending = state.pendingQuestion;
      if (!pending || !pending.autoFilled) return state;
      return {
        ...state,
        pendingQuestion: null,
        clarificationQuestion: null,
        answeredQuestions: upsertAnswered(state.answeredQuestions, {
          questionId: pending.questionId,
          question: pending.question,
          answer: `已按推荐值继续：${recommendedLabelOf(pending)}`,
          at: new Date().toISOString(),
          autoAssumed: true,
        }),
      };
    }
    default:
      return state;
  }
}

/**
 * 用户触点计数（16:05 B 负担原则 + 回执四段）：输入确认与审批分列，
 * 自动填充单列（不计入用户动手次数）。后端回执 touchpoints 到达时以回执为准，
 * 未到达时按真实事件计数（已答选项 + 已决策审批 + 自动填充提示），不编造。
 */
export function touchpointCount(state: RunViewState): {
  total: number; approvals: number; questions: number; autoFilled: number;
} {
  const receiptTp = state.receipt?.touchpoints;
  const approvals = receiptTp?.approval ?? state.approvals.filter((a) => a.status !== 'pending').length;
  const questions = receiptTp?.input ?? state.answeredQuestions.filter((q) => !q.autoAssumed).length;
  const autoFilled = receiptTp?.autoFilled ?? (
    state.assumedNotices.length
    + state.answeredQuestions.filter((q) => q.autoAssumed).length
    + state.events.filter((e) => e.type === 'input.auto_filled').length
  );
  return { total: approvals + questions, approvals, questions, autoFilled };
}

/** 已完成 / 已知步骤数（无假百分比；重规划时分母随计划更新；degraded 步计入已收尾并单列）。 */
export function stepProgress(state: RunViewState): { done: number; total: number; failed: number; degraded: number } {
  const plan = state.snapshot?.plan;
  const liveTotal = state.livePlanSteps.length;
  const total = plan?.steps.length ?? liveTotal;
  let done = 0;
  let failed = 0;
  let degraded = 0;
  const stepIds = plan ? plan.steps.map((s) => s.step_id) : state.livePlanSteps.map((s) => s.stepId);
  for (const stepId of stepIds) {
    const s = state.steps[stepId]?.status;
    if (s === 'completed') done += 1;
    if (s === 'degraded') { done += 1; degraded += 1; }
    if (s === 'failed') failed += 1;
  }
  return { done, total, failed, degraded };
}

export type { StepRunState, ToolCallState, QuestionOption, PendingQuestion, EvidenceGap, AssumedNotice, AnsweredQuestion, ReflectionRound, PlanRound, ReasoningItem, LivePlanStep, CriticChallenge, RunConclusion, StreamingMessage, SteerMark, PlannedRoute, RouteSwitch, SessionGrantState, StepState, LatestPhase, PhaseMilestone, PreviewStep, PlanPreview, ConclusionSection, ActivityNote, LatestSignal, HandoffEdge, Delegation, RunViewState, RunAction } from './runState';
export { initialRunState } from './runState';
export { parseQuestionOptions, recommendedLabelOf, missingTextOf, parsePendingQuestion, questionIdOfEvent, routeSwitchIdOfEvent, isGenericQuestion, upsertAnswered } from './runQuestions';
export { streamMessageIdOfEvent, isPlanFallbackRun, runStreamMode, runModelLabel, isFastPathRun } from './runEventSignals';
