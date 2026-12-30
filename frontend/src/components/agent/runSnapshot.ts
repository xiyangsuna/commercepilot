// 由 runReducer.ts 按 action 域机械拆分而来（逐字搬运，行为等价）；公共入口仍为 ./runReducer。
import { type AgentApproval, type AgentArtifact, type RunSnapshot } from '../../types';
import { normalizeStreamMode } from '../streamMode';
import { parseClaim, parseConfidence, parseReceipt } from './conclusionContract';
import { type StepRunState, type PendingQuestion, type AssumedNotice, type StepState, type ConclusionSection, type RunViewState } from './runState';
import { str } from './runParseUtils';
import { recommendedLabelOf, parsePendingQuestion, isGenericQuestion, upsertAnswered } from './runQuestions';
import { modeSignalOf, modelSignalOf } from './runEventSignals';

export function upsertArtifact(list: AgentArtifact[], next: AgentArtifact): AgentArtifact[] {
  const idx = list.findIndex((a) => a.artifact_id === next.artifact_id && a.version === next.version);
  if (idx >= 0) {
    const copy = [...list];
    copy[idx] = { ...copy[idx], ...next };
    return copy;
  }
  return [...list, next];
}

export function upsertApproval(list: AgentApproval[], next: AgentApproval): AgentApproval[] {
  if (!next.approval_id) return list;
  const idx = list.findIndex((a) => a.approval_id === next.approval_id);
  if (idx >= 0) {
    const copy = [...list];
    copy[idx] = { ...copy[idx], ...next };
    return copy;
  }
  return [...list, next];
}

export function patchStep(state: RunViewState, stepId: string | null, patch: Partial<StepState>): Record<string, StepState> {
  if (!stepId) return state.steps;
  const prev = state.steps[stepId] ?? { stepId, status: 'pending' as StepRunState, role: null, summary: '', toolCallIds: [] };
  return { ...state.steps, [stepId]: { ...prev, ...patch } };
}

export function applySnapshot(state: RunViewState, snapshot: RunSnapshot): RunViewState {
  // 快照覆盖状态真源；事件列表保留 seq <= last_event_seq 的历史，
  // 步骤派生态按快照 current_step 校正（已完成步骤由事件回放重建时不丢失）。
  const steps = { ...state.steps };
  if (snapshot.plan) {
    for (const step of snapshot.plan.steps) {
      if (!steps[step.step_id]) {
        steps[step.step_id] = { stepId: step.step_id, status: 'pending', role: step.agent_role, summary: '', toolCallIds: [] };
      }
    }
    if (snapshot.current_step && steps[snapshot.current_step]?.status === 'pending') {
      steps[snapshot.current_step] = { ...steps[snapshot.current_step], status: 'running' };
    }
    if (['completed', 'failed', 'cancelled', 'interrupted'].includes(snapshot.run_status)) {
      for (const step of snapshot.plan.steps) {
        const st = steps[step.step_id];
        if (!st) continue;
        if (st.status === 'running' || st.status === 'waiting') {
          steps[step.step_id] = { ...st, status: snapshot.run_status === 'completed' ? 'completed' : 'skipped' };
        } else if (st.status === 'pending') {
          steps[step.step_id] = { ...st, status: 'skipped' };
        }
      }
    }
  }
  let artifacts = state.artifacts;
  for (const a of snapshot.artifacts) artifacts = upsertArtifact(artifacts, a);
  let approvals = state.approvals;
  for (const a of snapshot.approvals ?? []) approvals = upsertApproval(approvals, a);
  const active = ['running', 'planning'].includes(snapshot.run_status);
  // 提问双通道之快照通道：waiting_input 时快照必须能独立渲染问题卡，
  // 不依赖 input.required 事件是否被回放窗口覆盖（治「提示回复问题却看不到问题」）。
  let pendingQuestion = state.pendingQuestion;
  let answeredQuestions = state.answeredQuestions;
  if (snapshot.run_status === 'waiting_input') {
    const rawPending = (snapshot as { pending_question?: unknown }).pending_question;
    let candidate: PendingQuestion | null = null;
    if (rawPending && typeof rawPending === 'object') {
      candidate = parsePendingQuestion(rawPending as Record<string, unknown>, 'q-snapshot', snapshot.updated_at ?? '', 'snapshot');
    }
    if (!candidate && (snapshot.plan?.clarifications.length ?? 0) > 0) {
      candidate = parsePendingQuestion(
        { clarifications: snapshot.plan!.clarifications, missing_items: snapshot.missing_items ?? [] },
        'q-snapshot', snapshot.updated_at ?? '', 'snapshot',
      );
    }
    if (!candidate && snapshot.blocking_reason) {
      candidate = parsePendingQuestion({ question: snapshot.blocking_reason }, 'q-snapshot', snapshot.updated_at ?? '', 'snapshot');
    }
    if (!candidate) {
      candidate = {
        questionId: 'q-snapshot',
        question: 'Agent 需要你补充信息后才能继续，请在下方说明你的补充。',
        header: '', context: [...(snapshot.plan?.unknowns ?? [])],
        options: [], multiSelect: false, allowFreeText: true,
        defaultAssumption: '', deadlineAt: '', timeoutAction: '', autoFilled: false, autoFillValue: '', autoFillReason: '', askedAt: snapshot.updated_at ?? '', source: 'snapshot',
      };
    }
    const alreadyAnswered = answeredQuestions.some((a) => a.question === candidate!.question)
      // 通用兜底文案不重复造卡：本轮已有已回答条目时，真实问题已由事件通道覆盖。
      || (isGenericQuestion(candidate.question) && answeredQuestions.length > 0);
    const eventIsNewer = pendingQuestion?.source === 'event' && state.lastSeq > snapshot.last_event_seq;
    if (!alreadyAnswered && !eventIsNewer) {
      pendingQuestion = pendingQuestion && pendingQuestion.question === candidate.question
        ? { ...candidate, askedAt: pendingQuestion.askedAt || candidate.askedAt }
        : candidate;
    } else if (alreadyAnswered && pendingQuestion?.source === 'snapshot') {
      pendingQuestion = null;
    }
  } else if (pendingQuestion) {
    // 非阻塞自动填充卡：deadline 前保留为可改入口（后端不改变 run_status），到期由 expireQuestion 收起。
    const autoFillAlive = pendingQuestion.autoFilled
      && !['completed', 'failed', 'cancelled', 'interrupted'].includes(snapshot.run_status)
      && (!pendingQuestion.deadlineAt || new Date(pendingQuestion.deadlineAt).getTime() > Date.now());
    if (!autoFillAlive) {
      // 快照已离开 waiting_input：问题视为已处理，固化为已回答条目（自动填充时明示推荐值）。
      answeredQuestions = upsertAnswered(answeredQuestions, {
        questionId: pendingQuestion.questionId,
        question: pendingQuestion.question,
        answer: pendingQuestion.autoFilled
          ? `已按推荐值继续：${recommendedLabelOf(pendingQuestion)}`
          : '',
        at: snapshot.updated_at ?? new Date().toISOString(),
        autoAssumed: pendingQuestion.autoFilled || undefined,
      });
      pendingQuestion = null;
    }
  }
  // 自动填充提示：计划期默认假设（scope.assumptions）+ 澄清超时已采用（scope.assumed）。
  const scope = (snapshot.plan?.scope ?? {}) as Record<string, unknown>;
  const assumedNotices = [...state.assumedNotices];
  const pushNotice = (n: AssumedNotice) => {
    if (n.label && !assumedNotices.some((x) => x.id === n.id)) assumedNotices.push(n);
  };
  if (Array.isArray(scope.assumptions)) {
    for (const a of scope.assumptions as Record<string, unknown>[]) {
      const label = str(a?.label).trim();
      pushNotice({ id: `plan-${str(a?.key) || label}`, kind: 'plan-default', label, question: '', at: snapshot.updated_at ?? '' });
    }
  }
  if (Array.isArray(scope.assumed)) {
    for (const a of scope.assumed as Record<string, unknown>[]) {
      const label = str(a?.assumption).trim();
      pushNotice({ id: `timeout-${str(a?.at) || label}`, kind: 'clarification-timeout', label, question: '', at: str(a?.at) });
    }
  }
  // 快照自带结论/四段回执：历史运行打开时不依赖事件回放窗口重建回执；
  // 事件通道已给出更新结论（lastSeq 超过快照）时不覆盖。
  let snapReceipt = state.receipt;
  let snapConclusion = state.conclusion;
  let snapSections = state.conclusionSections;
  const snapshotIsFresh = snapshot.last_event_seq >= state.lastSeq;
  if (snapshotIsFresh && (snapshot.receipt || snapshot.conclusion)) {
    const receipt = parseReceipt(snapshot.receipt ?? undefined);
    if (receipt) snapReceipt = receipt;
    const concl = (snapshot.conclusion ?? {}) as Record<string, unknown>;
    const claimsRaw = Array.isArray(concl.claims) && concl.claims.length
      ? concl.claims : (receipt?.claims ?? []);
    const claimSections: ConclusionSection[] = claimsRaw.map((c, i) => {
      const claim = parseClaim(c);
      return {
        index: i, text: claim.text, evidenceIds: claim.evidenceIds,
        kind: 'claim', at: snapshot.updated_at ?? '', level: claim.level,
        levelBasis: claim.levelBasis, gaps: [], risks: [],
      };
    }).filter((s) => s.text);
    const gaps = receipt?.gaps ?? [];
    const risks = receipt?.risks ?? [];
    const sections: ConclusionSection[] = [...claimSections];
    if (gaps.length) sections.push({ index: sections.length, text: '', evidenceIds: [], kind: 'gap', at: snapshot.updated_at ?? '', level: null, levelBasis: [], gaps, risks: [] });
    if (risks.length) sections.push({ index: sections.length, text: '', evidenceIds: [], kind: 'risk', at: snapshot.updated_at ?? '', level: null, levelBasis: [], gaps: [], risks });
    const conf = parseConfidence(concl.confidence ?? receipt?.confidence);
    const qualityRaw = str(concl.quality).trim();
    if (claimSections.length || receipt) {
      snapConclusion = {
        text: claimSections.map((s) => s.text).join('\n\n') || (state.conclusion?.text ?? ''),
        evidenceIds: [...new Set(claimSections.flatMap((s) => s.evidenceIds))],
        confidence: '',
        confidenceLevel: conf.level,
        confidenceBasis: conf.basis,
        quality: qualityRaw === 'verified' || qualityRaw === 'partial' ? qualityRaw : '',
        status: str(concl.status),
        gaps,
        risks,
      };
      if (sections.length) snapSections = sections;
    }
  }
  // 执行模式双通道：快照 config_snapshot / conclusion.execution_mode；事件已给出时不被旧快照覆盖。
  const snapMode = modeSignalOf({
    execution_mode: snapshot.config_snapshot?.execution_mode ?? snapshot.conclusion?.execution_mode ?? '',
    fast_path: (snapshot as { fast_path?: unknown }).fast_path,
    intent: (snapshot as { intent?: unknown }).intent,
  });
  const executionMode = state.executionMode && snapshot.last_event_seq < state.lastSeq
    ? state.executionMode
    : (snapMode.mode || state.executionMode);
  // 模型/流式/意图快照通道：事件已给出更新值时不被旧快照覆盖（与执行模式同口径）。
  const eventNewer = snapshot.last_event_seq < state.lastSeq;
  const snapModel = modelSignalOf({
    model: snapshot.config_snapshot?.model ?? snapshot.model ?? snapshot.conclusion?.model ?? '',
    provider: snapshot.config_snapshot?.provider ?? snapshot.provider ?? '',
    stream_mode: snapshot.config_snapshot?.stream_mode ?? snapshot.stream_mode ?? snapshot.conclusion?.stream_mode ?? '',
  });
  const runModel = eventNewer && state.runModel ? state.runModel : (snapModel.model || state.runModel);
  const runProvider = eventNewer && state.runProvider ? state.runProvider : (snapModel.provider || state.runProvider);
  const streamMode = eventNewer && state.streamMode
    ? state.streamMode
    : (normalizeStreamMode(snapModel.streamMode) || state.streamMode);
  const intentInfo = eventNewer && state.intentInfo
    ? state.intentInfo
    : (snapshot.intent_info ?? state.intentInfo);
  return {
    ...state,
    snapshot,
    executionMode,
    runModel,
    runProvider,
    streamMode,
    intentInfo,
    fastPath: state.fastPath || snapMode.fast || intentInfo?.route === 'fast_path',
    receipt: snapReceipt,
    conclusion: snapConclusion,
    conclusionSections: snapSections,
    // 正式计划已在快照中：草稿预览使命结束，权威计划替换呈现。
    planPreview: snapshot.plan ? null : state.planPreview,
    lastSeq: Math.max(state.lastSeq, snapshot.last_event_seq),
    steps,
    artifacts,
    approvals,
    evidenceTotal: Math.max(state.evidenceTotal, snapshot.evidence_count),
    budgetUsed: { ...state.budgetUsed, ...snapshot.budget_used },
    planRationale: snapshot.plan?.rationale || state.planRationale,
    currentRole: snapshot.current_role ?? state.currentRole,
    blockingReason: snapshot.blocking_reason ?? (snapshot.run_status === 'waiting_input' ? state.blockingReason : null),
    pendingQuestion,
    assumedNotices,
    answeredQuestions,
    clarificationQuestion: pendingQuestion?.question ?? null,
    missingItems: snapshot.missing_items?.length ? snapshot.missing_items : state.missingItems,
    modelWaitSince: active ? (state.modelWaitSince ?? Date.now()) : null,
  };
}

