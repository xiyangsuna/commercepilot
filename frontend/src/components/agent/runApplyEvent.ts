// 由 runReducer.ts 按 action 域机械拆分而来（逐字搬运，行为等价）；公共入口仍为 ./runReducer。
import { normalizeAgentApproval, normalizeAgentArtifact, normalizePlan, parseIntentInfo, type RunEvent, type RunSnapshot } from '../../types';
import { parseClaim, parseConfidence, parseGapItems, parseReceipt, parseRiskItems, parseStepIds, parseToolResultRefs, splitStableTail } from './conclusionContract';
import { type StepRunState, type ToolCallState, type ReflectionRound, type PlanRound, type ReasoningItem, type LivePlanStep, type StreamingMessage, type PlannedRoute, type RouteSwitch, type SessionGrantState, type PreviewStep, type ConclusionSection, type RunViewState } from './runState';
import { str, strArr } from './runParseUtils';
import { missingTextOf, parsePendingQuestion, questionIdOfEvent, routeSwitchIdOfEvent, upsertAnswered } from './runQuestions';
import { humanSummaryOf, evidenceSummaryOf, gapPatchOf, upsertGap, paramsSummaryOf, numOrNull, modeSignalOf, modelSignalOf, deciderSourceOf, mergePartialArgs, streamMessageIdOfEvent, stepRunStateOf, phaseDetailOf, phaseLabelOf, pushActivityNote } from './runEventSignals';
import { upsertArtifact, upsertApproval, patchStep } from './runSnapshot';

export function applyEvent(state: RunViewState, event: RunEvent): RunViewState {
  // O(1) 去重（eventIds Set）+ 二分增量插入，替代 events.some 全扫 + 全排序的 O(n²)。
  // client 通道已按 seq 定序派发，绝大多数事件直接尾插；乱序/回放重叠由二分插入兜底。
  if (event.event_id && state.eventIds.has(event.event_id)) {
    return state;
  }
  let eventIds = state.eventIds;
  if (event.event_id) {
    eventIds = new Set(state.eventIds);
    eventIds.add(event.event_id);
  }
  const events = state.events.slice();
  if (event.seq > 0) {
    let lo = 0;
    let hi = events.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (events[mid].seq <= event.seq) lo = mid + 1;
      else hi = mid;
    }
    events.splice(lo, 0, event);
  } else {
    events.push(event);
  }
  const p = event.payload ?? {};
  let next: RunViewState = {
    ...state,
    events,
    eventIds,
    lastSeq: Math.max(state.lastSeq, event.seq),
    lastEventAtMs: Date.now(),
    firstEventAt: state.firstEventAt ?? event.occurred_at,
  };
  const snap = state.snapshot;
  // 执行模式事件通道：run.started/run.completed/conclusion.* 等携带 execution_mode 时即时更新
  // （回退标注与快速通道呈现不依赖快照刷新时机）。
  const modeSig = modeSignalOf(p);
  if (modeSig.mode || modeSig.fast) {
    next = {
      ...next,
      executionMode: modeSig.mode || next.executionMode,
      fastPath: next.fastPath || modeSig.fast,
    };
  }
  // 模型/流式档位事件通道：run.started 等携带 model/stream_mode 时即时更新
  // （状态行与回执的模型徽标不依赖快照刷新时机）。
  const modelSig = modelSignalOf(p);
  if (modelSig.model || modelSig.provider || modelSig.streamMode) {
    next = {
      ...next,
      runModel: modelSig.model || next.runModel,
      runProvider: modelSig.provider || next.runProvider,
      streamMode: modelSig.streamMode || next.streamMode,
    };
  }
  // 意图识别事件通道：intent.identified 为每任务首事件；route=fast_path 同步快速通道信号。
  if (event.type === 'intent.identified') {
    const intentInfo = parseIntentInfo(p);
    if (intentInfo) {
      next = {
        ...next,
        intentInfo,
        fastPath: next.fastPath || intentInfo.route === 'fast_path',
      };
    }
  }

  // 断点加固：单条坏事件不得中断整流——switch 异常时保留已记录事件与 seq 推进，继续处理后续事件。
  try {
  switch (event.type) {
    case 'run.started':
      next = { ...next, modelWaitSince: Date.now() };
      break;
    case 'run.completed':
    case 'run.failed':
    case 'run.cancelled':
    case 'run.paused':
    case 'run.interrupted': {
      // 终态步骤收尾：运行中步按已收尾处理，未开始步诚实标「已跳过」（本轮未执行），不假装完成。
      const terminalSteps = { ...state.steps };
      if (event.type !== 'run.paused') {
        for (const [stepId, st] of Object.entries(terminalSteps)) {
          if (st.status === 'running' || st.status === 'waiting') {
            terminalSteps[stepId] = { ...st, status: event.type === 'run.completed' ? 'completed' : 'skipped' };
          } else if (st.status === 'pending') {
            terminalSteps[stepId] = { ...st, status: 'skipped' };
          }
        }
      }
      next = {
        ...next, modelWaitSince: null, steps: terminalSteps,
        streamingMessages: state.streamingMessages.map((m) => ({ ...m, done: true })),
        // 终态收尾：未收到 reasoning.completed 的思考段按已累积文本收口，不再显示「思考中」。
        reasoningItems: state.reasoningItems.map((r) => (r.done ? r : { ...r, done: true, stableText: r.text, tailText: '' })),
      };
      // 完成回执四段（契约 receipt）：终态必达回执，partial 亦完整四段。
      const receipt = parseReceipt(p.receipt);
      if (receipt) next = { ...next, receipt };
      const conclObj = (p.conclusion && typeof p.conclusion === 'object' ? p.conclusion : {}) as Record<string, unknown>;
      const conclusionText = (typeof p.conclusion === 'string' ? str(p.conclusion) : '')
        || str(p.conclusion_summary)
        || (receipt?.claims.map((c) => c.text).join('\n\n') ?? '');
      const conf = parseConfidence(p.confidence ?? conclObj.confidence ?? receipt?.confidence);
      const qualityRaw = str(p.quality ?? p.result_quality).trim();
      if (conclusionText || receipt) {
        next = {
          ...next,
          conclusion: {
            text: conclusionText || (state.conclusion?.text ?? ''),
            evidenceIds: strArr(p.evidence_ids).length
              ? strArr(p.evidence_ids)
              : (receipt ? [...new Set(receipt.claims.flatMap((c) => c.evidenceIds))] : (state.conclusion?.evidenceIds ?? [])),
            confidence: str(p.confidence_label) || state.conclusion?.confidence || '',
            confidenceLevel: conf.level ?? state.conclusion?.confidenceLevel ?? null,
            confidenceBasis: conf.basis.length ? conf.basis : (state.conclusion?.confidenceBasis ?? []),
            quality: qualityRaw === 'verified' || qualityRaw === 'partial' ? qualityRaw : (state.conclusion?.quality ?? ''),
            status: str(p.status) || state.conclusion?.status || '',
            gaps: receipt?.gaps.length ? receipt.gaps : (state.conclusion?.gaps ?? []),
            risks: receipt?.risks.length ? receipt.risks : (state.conclusion?.risks ?? []),
          },
        };
      }
      const missing = missingTextOf(p.missing_items ?? p.missing);
      if (missing.length) next = { ...next, missingItems: missing };
      break;
    }
    case 'plan.updated': {
      // 计划聚合事件（Codex turn/plan/updated 同构）：完整步骤状态表原地更新，
      // 计划卡只消费这一条通道；含 degraded（降级步）状态。
      // 模型经 update_plan 改计划时 diff 出增/改/状态变化/移除，计划卡原地高亮呈现。
      const stepsRaw = Array.isArray(p.steps) ? (p.steps as Record<string, unknown>[]) : [];
      const liveSteps: LivePlanStep[] = stepsRaw.map((s) => ({
        stepId: str(s.step_id ?? s.id),
        title: str(s.title ?? s.name ?? s.text ?? s.content),
        status: stepRunStateOf(str(s.status)),
      })).filter((s) => s.stepId);
      const version = typeof p.plan_version === 'number' ? p.plan_version : state.livePlanVersion;
      let steps = state.steps;
      for (const ls of liveSteps) {
        const prev = steps[ls.stepId] ?? { stepId: ls.stepId, status: 'pending' as StepRunState, role: null, summary: '', toolCallIds: [] };
        steps = { ...steps, [ls.stepId]: { ...prev, status: ls.status } };
      }
      // 与上一版聚合表 diff（首版到达时不标增量，避免整表闪烁）。
      const prevById = new Map(state.livePlanSteps.map((s) => [s.stepId, s]));
      const changes: Record<string, 'added' | 'modified' | 'status'> = {};
      if (state.livePlanSteps.length > 0) {
        for (const ls of liveSteps) {
          const prev = prevById.get(ls.stepId);
          if (!prev) changes[ls.stepId] = 'added';
          else if (prev.title !== ls.title) changes[ls.stepId] = 'modified';
          else if (prev.status !== ls.status) changes[ls.stepId] = 'status';
        }
      }
      const removed = state.livePlanSteps.length > 0
        ? state.livePlanSteps.filter((s) => !liveSteps.some((ls) => ls.stepId === s.stepId))
          .map((s) => ({ stepId: s.stepId, title: s.title }))
        : [];
      next = {
        ...next,
        livePlanSteps: liveSteps.length ? liveSteps : state.livePlanSteps,
        livePlanVersion: version,
        livePlanChanges: liveSteps.length ? changes : state.livePlanChanges,
        livePlanRemoved: liveSteps.length ? removed : state.livePlanRemoved,
        steps,
        snapshot: snap && version ? { ...snap, plan_version: version } : snap,
      };
      break;
    }
    case 'plan.created':
    case 'plan.revised': {
      const plan = normalizePlan(p.plan);
      const prevTotal = snap?.plan?.steps.length ?? 0;
      if (!plan && event.type === 'plan.revised') {
        // 契约形态修订（无完整计划载荷）：added_steps/rerun_steps + human_summary 人话原因。
        const addedIds = parseStepIds(p.added_steps);
        const rerunIds = parseStepIds(p.rerun_steps);
        const changes: Record<string, 'added' | 'modified' | 'rerun'> = { ...state.planChanges };
        for (const id of addedIds) changes[id] = 'added';
        for (const id of rerunIds) changes[id] = 'rerun';
        const version = typeof p.plan_version === 'number' ? p.plan_version : (snap?.plan_version ?? state.livePlanVersion);
        const humanSummary = str(p.human_summary).trim();
        next = {
          ...next,
          planChanges: changes,
          lastPlanDiff: {
            version, added: addedIds.length, modified: 0, rerun: rerunIds.length,
            reason: str(p.reason), humanSummary,
          },
          livePlanVersion: version,
          replanNotes: [...state.replanNotes, humanSummary || `计划已调整（v${version}）${str(p.reason) ? `：${str(p.reason)}` : ''}`],
          snapshot: snap && version ? { ...snap, plan_version: version } : snap,
        };
        break;
      }
      if (plan) {
        const note = event.type === 'plan.revised'
          ? `计划已调整（v${plan.plan_version}）：已知步骤 ${prevTotal} → ${plan.steps.length}${str(p.reason) ? `，原因：${str(p.reason)}` : ''}`
          : `计划已生成（v${plan.plan_version}）：共 ${plan.steps.length} 个已知步骤`;
        // 重规划增量：优先消费后端 diff（added/rerun），再以新旧计划步集 diff 补 modified。
        let planChanges = state.planChanges;
        let lastPlanDiff = state.lastPlanDiff;
        if (event.type === 'plan.revised') {
          const prevSteps = new Map((snap?.plan?.steps ?? []).map((s) => [s.step_id, s]));
          const diffRaw = (p.diff && typeof p.diff === 'object' ? p.diff : {}) as Record<string, unknown>;
          const rerunIds = new Set(strArr(diffRaw.rerun));
          const addedIds = new Set(strArr(diffRaw.added));
          const changes: Record<string, 'added' | 'modified' | 'rerun'> = {};
          for (const step of plan.steps) {
            const prev = prevSteps.get(step.step_id);
            if (rerunIds.has(step.step_id)) changes[step.step_id] = 'rerun';
            else if (!prev || addedIds.has(step.step_id)) changes[step.step_id] = 'added';
            else if (prev.title !== step.title || prev.expected_output !== step.expected_output) changes[step.step_id] = 'modified';
          }
          planChanges = changes;
          const count = (k: string) => Object.values(changes).filter((v) => v === k).length;
          lastPlanDiff = {
            version: plan.plan_version,
            added: count('added'), modified: count('modified'), rerun: count('rerun'),
            reason: str(p.reason),
            humanSummary: str(p.human_summary).trim(),
          };
        }
        next = {
          ...next,
          // 正式计划权威替换草稿预览（Codex delta/completed 权威分离模式）。
          planPreview: null,
          snapshot: snap ? { ...snap, plan, plan_version: plan.plan_version } : snap,
          replanNotes: [...state.replanNotes, note],
          planRationale: str(p.rationale ?? p.planning_rationale) || plan.rationale || state.planRationale,
          planConfirmed: event.type === 'plan.revised' ? state.planConfirmed : false,
          planChanges,
          lastPlanDiff,
        };
        for (const step of plan.steps) {
          if (!next.steps[step.step_id]) {
            next = { ...next, steps: patchStep(next, step.step_id, { role: step.agent_role }) };
          }
        }
        // 重规划后若新计划仍带澄清条目，问题通道由随后的 input.required 填充；此处不提前渲染。
      }
      break;
    }
    case 'plan.confirmed':
      next = { ...next, planConfirmed: true, modelWaitSince: Date.now() };
      break;
    case 'message.status':
    case 'run.heartbeat': {
      // 心跳带真实 phase/label/elapsed_s（4s 周期）：驱动状态行阶段文案，
      // lastEventAtMs 已在基线刷新，stale 误报随之消失。
      const { phase, label } = phaseLabelOf(p);
      const elapsedS = numOrNull(p.elapsed_s);
      const atMs = Date.now();
      next = {
        ...next,
        latestPhase: { phase, label: label || state.latestPhase?.label || '', elapsedS, at: event.occurred_at, atMs },
        latestSignal: { kind: 'phase', label: label || phase, atMs },
        modelWaitSince: elapsedS != null ? atMs - elapsedS * 1000 : (state.modelWaitSince ?? atMs),
      };
      break;
    }
    case 'plan.phase': {
      const { phase, label } = phaseLabelOf(p);
      const detail = phaseDetailOf(p);
      const atMs = Date.now();
      const milestones = [...state.phaseMilestones];
      const last = milestones[milestones.length - 1];
      if (!last || last.phase !== phase || last.label !== label || last.detail !== detail) {
        milestones.push({ phase, label, detail, at: event.occurred_at, seq: event.seq });
      }
      next = {
        ...next,
        latestPhase: { phase, label: detail ? `${label} · ${detail}` : label, elapsedS: numOrNull(p.elapsed_s), at: event.occurred_at, atMs },
        phaseMilestones: milestones,
        latestSignal: { kind: 'phase', label: detail ? `${label} · ${detail}` : label, atMs },
      };
      break;
    }
    case 'plan.round': {
      const roundNum = typeof p.round === 'number' ? p.round : state.planRounds.length + 1;
      const label = str(p.label ?? p.summary).trim() || `第 ${roundNum} 轮规划`;
      const detail = str(p.rationale ?? p.reason ?? p.note).trim();
      const atMs = Date.now();
      const entry: PlanRound = {
        round: roundNum, label, detail,
        basedOnEvidenceIds: strArr(p.based_on_evidence_ids),
        toolResultRefs: parseToolResultRefs(p.tool_result_refs),
        at: event.occurred_at, seq: event.seq,
      };
      const rounds = [...state.planRounds];
      const existingIdx = rounds.findIndex((r) => r.round === roundNum);
      if (existingIdx >= 0) rounds[existingIdx] = entry; else rounds.push(entry);
      next = {
        ...next,
        planRounds: rounds,
        latestPhase: { phase: 'planning', label, elapsedS: numOrNull(p.elapsed_s), at: event.occurred_at, atMs },
        phaseMilestones: [...state.phaseMilestones, { phase: 'planning', label, detail, at: event.occurred_at, seq: event.seq }],
        latestSignal: { kind: 'phase', label, atMs },
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `plan-round-${event.seq}`, kind: 'plan-round',
          label, detail, at: event.occurred_at, seq: event.seq,
        }),
      };
      break;
    }
    case 'reasoning.delta':
    case 'reasoning.completed': {
      // 流式推理摘要（Codex reasoning item）：delta 增量拼接，completed 落权威全文。
      const itemId = str(p.item_id) || event.item_id || `reasoning-${event.seq || event.event_id}`;
      const roundNum = typeof p.round === 'number' ? p.round : 0;
      const done = event.type === 'reasoning.completed';
      const list = [...state.reasoningItems];
      const idx = list.findIndex((r) => r.itemId === itemId);
      const prev = idx >= 0 ? list[idx] : undefined;
      const text = done
        ? (str(p.text) || prev?.text || '')
        : (prev?.text ?? '') + str(p.delta_text ?? p.text_delta ?? p.delta ?? p.text);
      if (!text && !prev) break;
      const { stable, tail } = splitStableTail(text, done);
      const item: ReasoningItem = {
        itemId, round: roundNum || prev?.round || 0,
        text, stableText: stable, tailText: tail, done,
        at: event.occurred_at, seq: prev?.seq ?? event.seq,
      };
      if (idx >= 0) list[idx] = item; else list.push(item);
      next = {
        ...next,
        reasoningItems: list,
        modelWaitSince: null,
        latestSignal: { kind: 'phase', label: done ? '思考摘要已完成' : '思考中…', atMs: Date.now() },
      };
      break;
    }
    case 'plan.preview': {
      const stepsRaw = Array.isArray(p.steps) ? (p.steps as Record<string, unknown>[]) : [];
      const steps: PreviewStep[] = stepsRaw.map((s, i) => ({
        stepId: str(s.step_id ?? s.id) || `preview-${i + 1}`,
        title: str(s.title ?? s.name),
        agentRole: str(s.agent_role ?? s.role),
      })).filter((s) => s.title || s.stepId);
      const note = str(p.note).trim() || '确定性骨架草稿，模型规划完成后替换为正式计划';
      const atMs = Date.now();
      next = {
        ...next,
        planPreview: { steps, draft: p.draft !== false, note, total: steps.length },
        latestPhase: { phase: 'planning', label: '已生成计划草稿，模型规划中', elapsedS: numOrNull(p.elapsed_s), at: event.occurred_at, atMs },
        latestSignal: { kind: 'phase', label: '已生成计划草稿，模型规划中', atMs },
      };
      break;
    }
    case 'plan.step_added': {
      const stepRaw = (p.step && typeof p.step === 'object' ? p.step : p) as Record<string, unknown>;
      const step: PreviewStep = {
        stepId: str(stepRaw.step_id ?? stepRaw.id) || `preview-step-${event.seq}`,
        title: str(stepRaw.title ?? stepRaw.name),
        agentRole: str(stepRaw.agent_role ?? stepRaw.role),
      };
      const prev = state.planPreview ?? { steps: [], draft: true, note: '计划步生成中', total: 0 };
      const steps = [...prev.steps];
      const existing = steps.findIndex((s) => s.stepId === step.stepId);
      const indexRaw = typeof p.index === 'number' ? p.index : steps.length;
      if (existing >= 0) steps[existing] = step;
      else steps.splice(Math.max(0, Math.min(indexRaw, steps.length)), 0, step);
      const total = typeof p.total === 'number' ? p.total : Math.max(prev.total, steps.length);
      const atMs = Date.now();
      const label = str(p.label).trim() || `计划步生成中（${steps.length}/${total}）`;
      next = {
        ...next,
        planPreview: { ...prev, steps, total },
        latestPhase: { phase: 'planning', label, elapsedS: numOrNull(p.elapsed_s), at: event.occurred_at, atMs },
        latestSignal: { kind: 'phase', label, atMs },
      };
      break;
    }
    case 'input.required': {
      const parsed = parsePendingQuestion(p, questionIdOfEvent(event), event.occurred_at, 'event')
        ?? parsePendingQuestion({ clarifications: snap?.plan?.clarifications ?? [] }, questionIdOfEvent(event), event.occurred_at, 'event')
        ?? {
          questionId: questionIdOfEvent(event),
          question: 'Agent 需要你补充信息后才能继续，请在下方说明你的补充。',
          header: '', context: [], options: [], multiSelect: false, allowFreeText: true,
          defaultAssumption: '', deadlineAt: '', timeoutAction: '', autoFilled: false, autoFillValue: '', autoFillReason: '', askedAt: event.occurred_at, source: 'event' as const,
        };
      // 回放已答问题（用户已在快照通道作答）：直接固化为已回答条目并合并，不再复活待答卡。
      const answeredAfter = state.answeredQuestions.find((a) => a.at >= event.occurred_at && a.answer);
      if (answeredAfter && !state.pendingQuestion) {
        next = {
          ...next,
          answeredQuestions: upsertAnswered(state.answeredQuestions, {
            questionId: parsed.questionId, question: parsed.question,
            answer: answeredAfter.answer, at: answeredAfter.at,
          }),
        };
        break;
      }
      next = {
        ...next,
        pendingQuestion: parsed,
        clarificationQuestion: parsed.question,
        blockingReason: parsed.question,
        modelWaitSince: null,
        steps: patchStep(next, event.step_id, { status: 'waiting' }),
      };
      break;
    }
    case 'input.received': {
      const answer = str(p.answer ?? p.text ?? p.message ?? p.input).trim();
      const pending = state.pendingQuestion;
      next = {
        ...next,
        pendingQuestion: null,
        clarificationQuestion: null,
        blockingReason: null,
        modelWaitSince: Date.now(),
        answeredQuestions: pending
          ? upsertAnswered(state.answeredQuestions, { questionId: pending.questionId, question: pending.question, answer, at: event.occurred_at })
          : state.answeredQuestions,
      };
      break;
    }
    case 'evidence.gap_diagnosed':
    case 'evidence.repair_attempted': {
      const patch = gapPatchOf(p, event.occurred_at);
      next = { ...next, evidenceGaps: upsertGap(state.evidenceGaps, patch, 'repairing', event.occurred_at) };
      break;
    }
    case 'evidence.repaired': {
      const patch = gapPatchOf(p, event.occurred_at);
      next = { ...next, evidenceGaps: upsertGap(state.evidenceGaps, patch, 'repaired', event.occurred_at) };
      break;
    }
    case 'evidence.action_required': {
      const patch = gapPatchOf(p, event.occurred_at);
      next = { ...next, evidenceGaps: upsertGap(state.evidenceGaps, patch, 'action_required', event.occurred_at) };
      break;
    }
    case 'input.auto_filled': {
      // 非阻塞自动填充：主流程已按推荐值推进；问题卡转为可改入口 + 明示条。
      const value = str(p.value).trim();
      const reason = str(p.reason).trim();
      const noticeId = `autofill-${str(p.question_id) || event.occurred_at}`;
      const label = reason || (value ? `已按推荐值 ${value} 继续` : '已按推荐值继续');
      next = {
        ...next,
        pendingQuestion: state.pendingQuestion
          ? { ...state.pendingQuestion, autoFilled: true, autoFillValue: value || state.pendingQuestion.autoFillValue, autoFillReason: reason || state.pendingQuestion.autoFillReason }
          : state.pendingQuestion,
        assumedNotices: state.assumedNotices.some((n) => n.id === noticeId)
          ? state.assumedNotices
          : [...state.assumedNotices, {
            id: noticeId,
            kind: 'auto-filled' as const,
            label,
            question: state.pendingQuestion?.question ?? '',
            at: event.occurred_at,
          }],
      };
      break;
    }
    case 'clarification.timeout': {
      // 超时自动填充：问题固化为「已按推荐值继续」，并产生明示提示条（可改）。
      const assumption = str(p.assumption).trim() || (state.pendingQuestion?.defaultAssumption ?? '');
      const noticeId = `timeout-${str(p.deadline_at) || event.occurred_at}`;
      next = {
        ...next,
        pendingQuestion: null,
        clarificationQuestion: null,
        blockingReason: null,
        answeredQuestions: state.pendingQuestion
          ? upsertAnswered(state.answeredQuestions, {
            questionId: state.pendingQuestion.questionId,
            question: state.pendingQuestion.question,
            answer: assumption ? `超时自动按推荐值继续：${assumption}` : '超时自动按推荐值继续',
            at: event.occurred_at,
            autoAssumed: true,
          })
          : state.answeredQuestions,
        assumedNotices: assumption && !state.assumedNotices.some((n) => n.id === noticeId)
          ? [...state.assumedNotices, {
            id: noticeId,
            kind: 'clarification-timeout' as const,
            label: assumption,
            question: state.pendingQuestion?.question ?? str(p.question).trim(),
            at: event.occurred_at,
          }]
          : state.assumedNotices,
      };
      break;
    }
    case 'step.skipped': {
      next = {
        ...next,
        steps: patchStep(next, (event.step_id ?? str(p.step_id)) || null, {
          status: 'skipped',
          summary: str(p.reason ?? p.summary),
        }),
      };
      break;
    }
    case 'step.blocked': {
      next = {
        ...next,
        steps: patchStep(next, (event.step_id ?? str(p.step_id)) || null, {
          status: 'waiting',
          summary: str(p.reason),
        }),
      };
      break;
    }
    case 'agent.delegated': {
      const role = str(p.to_role ?? p.role) || event.agent_role || '';
      if (role) {
        next = {
          ...next,
          delegations: [...state.delegations, { role, stepId: event.step_id, status: 'delegated', summary: str(p.summary ?? p.objective), at: event.occurred_at }],
          steps: patchStep(next, event.step_id, { role }),
        };
      }
      break;
    }
    case 'agent.started': {
      const role = event.agent_role || str(p.role);
      next = {
        ...next,
        currentRole: role || state.currentRole,
        steps: patchStep(next, event.step_id, { status: 'running', role: role || undefined }),
      };
      break;
    }
    case 'agent.completed': {
      const role = event.agent_role || str(p.role);
      next = {
        ...next,
        steps: patchStep(next, event.step_id, { status: 'completed', summary: str(p.summary) || state.steps[event.step_id ?? '']?.summary || '' }),
        delegations: state.delegations.map((d) => (d.role === role && d.status !== 'completed' ? { ...d, status: 'completed' as const } : d)),
      };
      break;
    }
    case 'agent.handoff': {
      const from = str(p.from_role ?? p.from) || event.agent_role || '';
      const to = str(p.to_role ?? p.to);
      if (from && to) {
        next = {
          ...next,
          handoffs: [...state.handoffs, { from, to, at: event.occurred_at, summary: str(p.summary), stepId: event.step_id }],
          currentRole: to,
        };
      }
      break;
    }
    case 'tool.started': {
      const callId = str(p.tool_call_id) || `${event.event_id}`;
      const tool = str(p.tool) || state.toolCalls[callId]?.tool || '工具';
      const ev = evidenceSummaryOf(p);
      const existing = state.toolCalls[callId];
      next = {
        ...next,
        modelWaitSince: null,
        toolCalls: {
          ...state.toolCalls,
          [callId]: {
            toolCallId: callId, tool, stepId: event.step_id ?? existing?.stepId ?? null, status: 'running',
            // 参数流先行时占位卡已存在：started 只补齐身份与决定来源，不丢已流式参数。
            startedAt: existing?.startedAt ?? event.occurred_at, finishedAt: null, summary: str(p.summary),
            evidenceIds: strArr(p.evidence_ids), paramsSummary: paramsSummaryOf(p) || existing?.paramsSummary || '',
            sideEffect: str(p.side_effect) || existing?.sideEffect || '', durationMs: null, evidenceSummary: ev.text,
            humanSummary: humanSummaryOf(p) || existing?.humanSummary || '', progressLabel: str(p.progress_label).trim(),
            evidenceCount: ev.count, evidenceSources: ev.sources, framesCount: existing?.framesCount ?? 0,
            elapsedS: numOrNull(p.elapsed_s) ?? existing?.elapsedS ?? null, retryCount: existing?.retryCount ?? 0, lastRetryReason: existing?.lastRetryReason ?? '',
            errorKind: '', retryable: null, suggestedAction: '', fallbackTools: [],
            routeLinked: false, routeLabel: '',
            partialArgsText: mergePartialArgs(existing?.partialArgsText ?? '', str(p.partial_args_text)),
            deciderSource: deciderSourceOf(p) || existing?.deciderSource || '',
          },
        },
        steps: patchStep(next, event.step_id, {
          status: 'running',
          toolCallIds: [...new Set([...(state.steps[event.step_id ?? '']?.toolCallIds ?? []), callId])],
        }),
      };
      break;
    }
    case 'tool.progress': {
      const callId = str(p.tool_call_id) || Object.keys(state.toolCalls).find((id) => state.toolCalls[id].status === 'running' && state.toolCalls[id].stepId === event.step_id) || '';
      const prev = callId ? state.toolCalls[callId] : undefined;
      const partialArgsText = mergePartialArgs(prev?.partialArgsText ?? '', str(p.partial_args_text ?? p.args_delta ?? p.input_json_delta));
      if (prev) {
        const frames = Array.isArray(p.frames) ? p.frames.length : (typeof p.frame_count === 'number' ? p.frame_count : prev.framesCount);
        const phase = str(p.phase);
        const elapsedS = numOrNull(p.elapsed_s) ?? prev.elapsedS;
        const progressLabel = str(p.progress_label ?? p.label).trim()
          || (phase === 'frames_captured' ? `已截取 ${frames} 帧页面证据`
            : phase === 'running' ? `执行中${elapsedS != null ? ` · 已运行 ${Math.round(elapsedS)}s` : ''}`
              : phase ? `阶段：${phase}` : prev.progressLabel);
        next = {
          ...next,
          toolCalls: {
            ...state.toolCalls,
            [callId]: {
              ...prev, progressLabel, framesCount: frames, elapsedS,
              humanSummary: humanSummaryOf(p) || prev.humanSummary,
              partialArgsText,
              deciderSource: deciderSourceOf(p) || prev.deciderSource,
              tool: str(p.tool) || prev.tool,
            },
          },
        };
      } else if (callId && (partialArgsText || str(p.tool))) {
        // 参数流先于 tool.started 到达（SDK input_json_delta）：先建「正在准备调用」占位卡，
        // started 到达后原地补齐，不丢流式参数。
        next = {
          ...next,
          modelWaitSince: null,
          toolCalls: {
            ...state.toolCalls,
            [callId]: {
              toolCallId: callId, tool: str(p.tool) || '工具', stepId: event.step_id, status: 'running',
              startedAt: event.occurred_at, finishedAt: null, summary: '',
              evidenceIds: [], paramsSummary: '', sideEffect: str(p.side_effect), durationMs: null,
              evidenceSummary: '', humanSummary: humanSummaryOf(p), progressLabel: str(p.progress_label).trim(),
              evidenceCount: null, evidenceSources: [], framesCount: 0,
              elapsedS: numOrNull(p.elapsed_s), retryCount: 0, lastRetryReason: '',
              errorKind: '', retryable: null, suggestedAction: '', fallbackTools: [],
              routeLinked: false, routeLabel: '',
              partialArgsText, deciderSource: deciderSourceOf(p),
            },
          },
          steps: patchStep(next, event.step_id, {
            status: 'running',
            toolCallIds: [...new Set([...(state.steps[event.step_id ?? '']?.toolCallIds ?? []), callId])],
          }),
        };
      }
      break;
    }
    case 'tool.completed':
    case 'tool.failed':
    case 'tool.outcome_unknown':
    case 'tool.cancelled': {
      const callId = str(p.tool_call_id) || Object.keys(state.toolCalls).find((id) => state.toolCalls[id].status === 'running' && state.toolCalls[id].stepId === event.step_id) || `${event.event_id}`;
      const prev = state.toolCalls[callId];
      const status = event.type === 'tool.completed' ? 'succeeded' : event.type === 'tool.failed' ? 'failed' : 'unknown';
      const explicitDuration = typeof p.duration_ms === 'number' ? p.duration_ms
        : typeof p.elapsed_ms === 'number' ? p.elapsed_ms : null;
      const derivedDuration = prev?.startedAt
        ? Math.max(0, new Date(event.occurred_at).getTime() - new Date(prev.startedAt).getTime())
        : null;
      const mergedEvidenceIds = [...new Set([...(prev?.evidenceIds ?? []), ...strArr(p.evidence_ids)])];
      const ev = evidenceSummaryOf(p);
      const frames = Array.isArray(p.frames) ? p.frames.length : (prev?.framesCount ?? 0);
      next = {
        ...next,
        modelWaitSince: Date.now(),
        toolCalls: {
          ...state.toolCalls,
          [callId]: {
            toolCallId: callId,
            tool: str(p.tool) || prev?.tool || '工具',
            stepId: event.step_id ?? prev?.stepId ?? null,
            status,
            startedAt: prev?.startedAt ?? null,
            finishedAt: event.occurred_at,
            summary: str(p.summary ?? p.error) || prev?.summary || '',
            evidenceIds: mergedEvidenceIds,
            paramsSummary: paramsSummaryOf(p) || prev?.paramsSummary || '',
            sideEffect: str(p.side_effect) || prev?.sideEffect || '',
            durationMs: explicitDuration ?? (derivedDuration != null && Number.isFinite(derivedDuration) ? derivedDuration : null),
            evidenceSummary: ev.text || prev?.evidenceSummary || '',
            humanSummary: humanSummaryOf(p) || prev?.humanSummary || '',
            progressLabel: '',
            evidenceCount: ev.count ?? prev?.evidenceCount ?? null,
            evidenceSources: ev.sources.length ? ev.sources : (prev?.evidenceSources ?? []),
            framesCount: frames,
            elapsedS: numOrNull(p.elapsed_s) ?? prev?.elapsedS ?? null,
            retryCount: prev?.retryCount ?? 0,
            lastRetryReason: prev?.lastRetryReason ?? '',
            // 结构化错误分类（上一轮网关已落地）：失败回喂的分类/可重试/建议/替代工具。
            errorKind: str(p.error_kind).trim() || prev?.errorKind || '',
            retryable: typeof p.retryable === 'boolean' ? p.retryable : (prev?.retryable ?? null),
            suggestedAction: str(p.suggested_action).trim() || prev?.suggestedAction || '',
            fallbackTools: strArr(p.fallback_tools).length ? strArr(p.fallback_tools) : (prev?.fallbackTools ?? []),
            routeLinked: prev?.routeLinked ?? false,
            routeLabel: prev?.routeLabel ?? '',
            partialArgsText: mergePartialArgs(prev?.partialArgsText ?? '', str(p.partial_args_text)),
            deciderSource: deciderSourceOf(p) || prev?.deciderSource || '',
          },
        },
      };
      if (status === 'failed') {
        next = { ...next, steps: patchStep(next, event.step_id, { status: 'failed', summary: str(p.error ?? p.summary) }) };
      }
      break;
    }
    case 'tool.retry': {
      // 网关重试可见（S12）：工具卡原地徽标 + 状态行信号，不新建卡片刷屏。
      const toolName = str(p.tool);
      const callId = str(p.tool_call_id)
        || Object.keys(state.toolCalls).find((id) => state.toolCalls[id].status === 'running' && (!toolName || state.toolCalls[id].tool === toolName))
        || '';
      const prev = callId ? state.toolCalls[callId] : undefined;
      const attempt = typeof p.attempt === 'number' ? p.attempt : (prev?.retryCount ?? 0) + 1;
      const reason = str(p.reason ?? p.error).trim();
      const backoffMs = numOrNull(p.backoff_ms);
      const label = `工具重试中（第 ${attempt} 次）${reason ? `：${reason}` : ''}${backoffMs != null ? ` · ${Math.round(backoffMs / 100) / 10}s 后重试` : ''}`;
      next = {
        ...next,
        latestSignal: { kind: 'retry', label, atMs: Date.now() },
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `tool-retry-${event.seq}`, kind: 'tool-retry',
          label, detail: toolName, at: event.occurred_at, seq: event.seq,
        }),
      };
      if (prev) {
        next = {
          ...next,
          toolCalls: {
            ...state.toolCalls,
            [callId]: { ...prev, retryCount: attempt, lastRetryReason: reason || prev.lastRetryReason, progressLabel: label },
          },
        };
      }
      break;
    }
    case 'tool.routed':
    case 'tool.args_repaired':
    case 'tool.result_compressed':
    case 'tool.budget_allocated':
    case 'tool.parallel_started': {
      // 工具治理轻量事件：进活动条目并推进新鲜度，不丢弃（S1/S12）。
      const toolName = str(p.tool ?? p.tool_name);
      const label = event.type === 'tool.routed' ? `工具路由${toolName ? `：${toolName}` : ''}${str(p.provider ?? p.route) ? ` → ${str(p.provider ?? p.route)}` : ''}`
        : event.type === 'tool.args_repaired' ? '工具参数已自动修复，继续执行'
          : event.type === 'tool.result_compressed' ? '工具结果已压缩后继续分析'
            : event.type === 'tool.budget_allocated' ? '工具预算已分配'
              : '工具并行启动';
      const callId = str(p.tool_call_id);
      const prev = callId ? state.toolCalls[callId] : undefined;
      next = {
        ...next,
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `${event.type}-${event.seq}`, kind: event.type,
          label, detail: str(p.summary ?? p.reason ?? p.note), at: event.occurred_at, seq: event.seq,
        }),
      };
      if (prev && event.type === 'tool.args_repaired' && prev.status === 'running') {
        next = {
          ...next,
          toolCalls: {
            ...state.toolCalls,
            [callId]: { ...prev, progressLabel: label, suggestedAction: prev.suggestedAction || 'args_repaired' },
          },
        };
      }
      break;
    }
    case 'decider.decision': {
      const detail = str(p.decision_label ?? p.decision ?? p.summary ?? p.label).trim();
      next = {
        ...next,
        latestSignal: { kind: 'decider', label: detail ? `决策：${detail}` : '决策已完成', atMs: Date.now() },
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `decider-${event.seq}`, kind: 'decider',
          label: detail ? `决策：${detail}` : '决策已完成', detail: str(p.reason ?? p.rationale), at: event.occurred_at, seq: event.seq,
        }),
      };
      break;
    }
    case 'memory.recalled':
    case 'memory.conflict':
    case 'memory.sedimented': {
      const count = typeof p.count === 'number' ? p.count : (Array.isArray(p.memories) ? p.memories.length : null);
      const label = event.type === 'memory.recalled'
        ? `已召回商家记忆${count != null ? ` ${count} 条` : ''}（上下文，非证据）`
        : event.type === 'memory.sedimented'
          ? `记忆沉淀${typeof p.written_count === 'number' ? ` ${p.written_count} 条` : ''}`
          : '记忆冲突已识别，按最新事实处理';
      next = {
        ...next,
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `${event.type}-${event.seq}`, kind: event.type,
          label, detail: str(p.summary ?? p.note), at: event.occurred_at, seq: event.seq,
        }),
      };
      break;
    }
    case 'assumption.verified': {
      next = {
        ...next,
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `assumption-${event.seq}`, kind: 'assumption',
          label: '默认假设已核验', detail: str(p.assumption ?? p.summary ?? p.label), at: event.occurred_at, seq: event.seq,
        }),
      };
      break;
    }
    case 'watchdog.triggered':
    case 'watchdog.recovered': {
      const triggered = event.type === 'watchdog.triggered';
      const note = str(p.note ?? p.summary ?? p.reason).trim()
        || (triggered ? '看门狗检测到停滞，正在自动恢复' : '看门狗已恢复执行');
      next = {
        ...next,
        watchdogNote: note,
        watchdogStatus: triggered ? 'triggered' : 'recovered',
        latestSignal: { kind: 'watchdog', label: note, atMs: Date.now() },
        activityNotes: pushActivityNote(state, {
          id: event.event_id || `watchdog-${event.seq}`, kind: event.type,
          label: note, detail: '', at: event.occurred_at, seq: event.seq,
        }),
      };
      break;
    }
    case 'evidence.added': {
      // 历史回放时快照已计入的证据不重复计数（seq <= 快照游标）。
      const alreadyCounted = snap != null && event.seq > 0 && event.seq <= snap.last_event_seq;
      const added = alreadyCounted ? 0 : (strArr(p.evidence_ids).length || 1);
      next = { ...next, evidenceTotal: state.evidenceTotal + added };
      break;
    }
    case 'critic.completed': {
      const note = str(p.summary ?? p.verdict_label ?? p.verdict);
      if (note) next = { ...next, criticNotes: [...state.criticNotes, note] };
      break;
    }
    case 'reflection.round':
    case 'reflection.completed': {
      const roundNum = typeof p.round === 'number' ? p.round : state.reflections.length + 1;
      const wantsRequery = p.requery === true || p.needs_requery === true || Boolean(str(p.requery_query ?? p.query));
      const entry: ReflectionRound = {
        round: roundNum,
        summary: str(p.summary ?? p.reflection ?? p.note ?? p.thinking_summary),
        decision: str(p.decision ?? p.next_action ?? p.decision_label) || (wantsRequery ? '证据未齐，决定补查' : ''),
        requeryQuery: str(p.requery_query ?? p.query),
        requeryStatus: wantsRequery ? 'requested' : 'none',
        requerySummary: '',
        at: event.occurred_at,
        basedOnEvidenceIds: strArr(p.based_on_evidence_ids),
        toolResultRefs: parseToolResultRefs(p.tool_result_refs),
      };
      const existing = state.reflections.findIndex((r) => r.round === roundNum);
      const list = [...state.reflections];
      if (existing >= 0) list[existing] = { ...list[existing], ...entry, requeryStatus: entry.requeryStatus === 'none' ? list[existing].requeryStatus : entry.requeryStatus };
      else list.push(entry);
      next = {
        ...next, reflections: list, modelWaitSince: Date.now(),
        latestSignal: { kind: 'reflection', label: `第 ${roundNum} 轮反思${entry.decision ? ` · ${entry.decision}` : ''}`, atMs: Date.now() },
      };
      break;
    }
    case 'requery':
    case 'requery.started':
    case 'requery.requested':
    case 'requery.completed':
    case 'requery.failed': {
      const status: ReflectionRound['requeryStatus'] = event.type === 'requery.completed' ? 'completed'
        : event.type === 'requery.failed' ? 'failed' : 'requested';
      const query = str(p.query ?? p.requery_query ?? p.question);
      const summary = str(p.summary ?? p.result_summary ?? p.reason);
      const list = [...state.reflections];
      const roundNum = typeof p.round === 'number' ? p.round : (list.length ? list[list.length - 1].round : 1);
      const idx = list.findIndex((r) => r.round === roundNum);
      if (idx >= 0) {
        list[idx] = {
          ...list[idx],
          requeryStatus: status,
          requeryQuery: query || list[idx].requeryQuery,
          requerySummary: status === 'requested' ? (summary || list[idx].requerySummary) : (summary || list[idx].requerySummary),
          decision: list[idx].decision || '证据未齐，决定补查',
        };
      } else {
        list.push({
          round: roundNum, summary: '', decision: '证据未齐，决定补查',
          requeryQuery: query, requeryStatus: status, requerySummary: summary, at: event.occurred_at,
          basedOnEvidenceIds: strArr(p.based_on_evidence_ids),
          toolResultRefs: parseToolResultRefs(p.tool_result_refs),
        });
      }
      next = {
        ...next, reflections: list, modelWaitSince: status === 'requested' ? null : Date.now(),
        latestSignal: { kind: 'reflection', label: status === 'completed' ? '补查完成，继续反思' : status === 'failed' ? '补查未成功，正在换路' : '证据未齐，正在补查', atMs: Date.now() },
      };
      break;
    }
    case 'critic.challenge': {
      const challengeId = str(p.challenge_id ?? p.id) || event.event_id;
      next = { ...next, latestSignal: { kind: 'critic', label: 'Critic 质疑审查中', atMs: Date.now() } };
      if (!state.criticChallenges.some((c) => c.challengeId === challengeId)) {
        next = {
          ...next,
          criticChallenges: [...state.criticChallenges, {
            challengeId,
            target: str(p.target ?? p.target_claim ?? p.claim),
            issue: str(p.issue ?? p.detail ?? p.summary ?? p.challenge),
            severity: str(p.severity),
            status: 'open',
            revision: '',
            at: event.occurred_at,
          }],
        };
      }
      break;
    }
    case 'critic.revision':
    case 'critic.revised': {
      const challengeId = str(p.challenge_id ?? p.id);
      const revision = str(p.revision ?? p.summary ?? p.resolution ?? p.fix);
      const list = [...state.criticChallenges];
      let idx = challengeId ? list.findIndex((c) => c.challengeId === challengeId) : -1;
      if (idx < 0) idx = list.map((c, i) => (c.status === 'open' ? i : -1)).filter((i) => i >= 0).pop() ?? -1;
      if (idx >= 0) list[idx] = { ...list[idx], status: 'revised', revision: revision || list[idx].revision };
      else if (revision) list.push({ challengeId: challengeId || event.event_id, target: str(p.target ?? p.target_claim), issue: '', severity: '', status: 'revised', revision, at: event.occurred_at });
      next = { ...next, criticChallenges: list, latestSignal: { kind: 'critic', label: 'Critic 质疑已修正，继续生成结论', atMs: Date.now() } };
      break;
    }
    case 'conclusion.delta': {
      // 分节增量（契约 section_kind: claim|gap|risk）：逐节追加渲染，
      // claim 带等级与依据，gap/risk 节带结构化条目；旧形态 claim_text 兼容。
      const kind = str(p.section_kind ?? p.kind) || 'claim';
      const claimRaw = (p.claim && typeof p.claim === 'object' ? p.claim : p) as Record<string, unknown>;
      const claim = parseClaim(claimRaw);
      const gaps = kind === 'gap' ? parseGapItems(p.items ?? p.gaps ?? p.gap_items) : [];
      const risks = kind === 'risk' ? parseRiskItems(p.items ?? p.risks ?? p.risk_items) : [];
      const index = typeof p.section_index === 'number' ? p.section_index : state.conclusionSections.length;
      const section: ConclusionSection = {
        index,
        text: claim.text || str(p.text),
        evidenceIds: claim.evidenceIds.length ? claim.evidenceIds : strArr(p.evidence_ids),
        kind,
        at: event.occurred_at,
        level: claim.level,
        levelBasis: claim.levelBasis,
        gaps,
        risks,
      };
      if (!section.text && !gaps.length && !risks.length) break;
      const sections = [...state.conclusionSections];
      const existing = sections.findIndex((s) => s.index === index);
      if (existing >= 0) sections[existing] = section;
      else {
        sections.push(section);
        sections.sort((a, b) => a.index - b.index);
      }
      next = {
        ...next,
        conclusionSections: sections,
        latestSignal: { kind: 'conclusion', label: `正在生成结论 · 已产出 ${sections.length} 节`, atMs: Date.now() },
      };
      break;
    }
    case 'conclusion.emitted':
    case 'conclusion.created':
    case 'conclusion.ready':
    case 'run.conclusion': {
      // 权威收尾（契约：status/quality/confidence/receipt）：claims 分节覆盖增量，
      // gap/risk 节与整单置信度一并落权威；partial 为降级结论而非失败。
      const receipt = parseReceipt(p.receipt);
      const claimsRaw = Array.isArray(p.claims) ? p.claims : (receipt?.claims ?? []);
      const claimSections: ConclusionSection[] = claimsRaw.map((c, i) => {
        const claim = parseClaim(c);
        const o = (c && typeof c === 'object' ? c : {}) as Record<string, unknown>;
        return {
          index: typeof o.section_index === 'number' ? o.section_index : i,
          text: claim.text,
          evidenceIds: claim.evidenceIds,
          kind: str(o.section_kind ?? o.kind) || 'claim',
          at: event.occurred_at,
          level: claim.level,
          levelBasis: claim.levelBasis,
          gaps: [],
          risks: [],
        };
      }).filter((s) => s.text);
      const gaps = parseGapItems(p.gaps ?? p.gap_items).length
        ? parseGapItems(p.gaps ?? p.gap_items)
        : (receipt?.gaps ?? []);
      const risks = parseRiskItems(p.risks ?? p.risk_items).length
        ? parseRiskItems(p.risks ?? p.risk_items)
        : (receipt?.risks ?? []);
      const sections: ConclusionSection[] = [...claimSections];
      if (gaps.length) {
        sections.push({
          index: sections.length, text: '', evidenceIds: [], kind: 'gap',
          at: event.occurred_at, level: null, levelBasis: [], gaps, risks: [],
        });
      }
      if (risks.length) {
        sections.push({
          index: sections.length, text: '', evidenceIds: [], kind: 'risk',
          at: event.occurred_at, level: null, levelBasis: [], gaps: [], risks,
        });
      }
      const text = (typeof p.conclusion === 'string' ? str(p.conclusion) : '')
        || str(p.summary ?? p.text)
        || claimSections.map((s) => s.text).join('\n\n');
      const conf = parseConfidence(p.confidence ?? receipt?.confidence);
      const qualityRaw = str(p.quality ?? p.result_quality).trim();
      if (text || sections.length) {
        const evidenceIds = strArr(p.evidence_ids).length
          ? strArr(p.evidence_ids)
          : [...new Set(claimSections.flatMap((s) => s.evidenceIds))];
        next = {
          ...next,
          conclusion: {
            text: text || (state.conclusion?.text ?? ''),
            evidenceIds,
            confidence: str(p.confidence_label),
            confidenceLevel: conf.level,
            confidenceBasis: conf.basis,
            quality: qualityRaw === 'verified' || qualityRaw === 'partial' ? qualityRaw : '',
            status: str(p.status),
            gaps,
            risks,
          },
          conclusionSections: sections.length ? sections : state.conclusionSections,
          receipt: receipt ?? state.receipt,
          latestSignal: { kind: 'conclusion', label: '结论已生成', atMs: Date.now() },
        };
      }
      const missing = missingTextOf(p.missing_items ?? p.missing);
      if (missing.length) next = { ...next, missingItems: missing };
      else if (gaps.length) next = { ...next, missingItems: gaps.map((g) => g.item) };
      break;
    }
    case 'approval.required': {
      const approvalRaw = (p.approval && typeof p.approval === 'object' ? p.approval : p) as Record<string, unknown>;
      const approval = normalizeAgentApproval({ run_id: event.run_id, ...approvalRaw });
      next = {
        ...next,
        approvals: upsertApproval(state.approvals, approval),
        blockingReason: '等待批准',
        modelWaitSince: null,
      };
      break;
    }
    case 'approval.decided':
    case 'approval.expired':
    case 'approval.timeout': {
      const approvalId = str(p.approval_id);
      const decision = str(p.decision);
      next = {
        ...next,
        approvals: state.approvals.map((a) => (a.approval_id === approvalId
          ? { ...a, status: event.type === 'approval.decided' ? (decision === 'reject' ? 'rejected' as const : 'approved' as const) : 'expired' as const }
          : a)),
        blockingReason: null,
        activityNotes: event.type === 'approval.timeout'
          ? pushActivityNote(state, {
            id: event.event_id || `approval-timeout-${event.seq}`, kind: 'approval-timeout',
            label: '批准已超时，按超时策略继续', detail: '', at: event.occurred_at, seq: event.seq,
          })
          : state.activityNotes,
      };
      break;
    }
    case 'artifact.created':
    case 'artifact.revised': {
      const artifactRaw = (p.artifact && typeof p.artifact === 'object' ? p.artifact : p) as Record<string, unknown>;
      const artifact = normalizeAgentArtifact(artifactRaw);
      if (artifact.artifact_id) next = { ...next, artifacts: upsertArtifact(state.artifacts, artifact) };
      break;
    }
    case 'action.receipt': {
      const artifactId = str(p.artifact_id);
      if (artifactId) {
        next = {
          ...next,
          artifacts: state.artifacts.map((a) => (a.artifact_id === artifactId
            ? { ...a, execution_status: 'succeeded' as const, receipt: p }
            : a)),
        };
      }
      break;
    }
    case 'budget.updated': {
      const used = (p.budget_used && typeof p.budget_used === 'object' ? p.budget_used : p) as Record<string, unknown>;
      next = {
        ...next,
        budgetUsed: {
          ...state.budgetUsed,
          ...(typeof used.steps_used === 'number' ? { steps_used: used.steps_used } : {}),
          ...(typeof used.tool_calls_used === 'number' ? { tool_calls_used: used.tool_calls_used } : {}),
          ...(typeof used.credits_used === 'number' ? { credits_used: used.credits_used } : {}),
          ...(typeof used.wall_seconds_used === 'number' ? { wall_seconds_used: used.wall_seconds_used } : {}),
        },
      };
      break;
    }
    case 'message.delta': {
      // 模型文本流（契约 {item_id, delta_text, phase: commentary|answer}；兼容旧 delta/final 口径）。
      const delta = str(p.delta_text ?? p.delta ?? p.text ?? p.content);
      if (!delta) break;
      const phaseRaw = str(p.phase ?? p.kind).trim().toLowerCase();
      const roleRaw = str(p.role) || event.agent_role || 'agent';
      const phase: StreamingMessage['phase'] = phaseRaw === 'commentary' || phaseRaw === 'reasoning' || phaseRaw === 'final' || phaseRaw === 'answer'
        ? phaseRaw
        : roleRaw === 'reasoning' ? 'reasoning' : '';
      const baseId = streamMessageIdOfEvent(event);
      const list = [...state.streamingMessages];
      let idx = list.findIndex((m) => m.messageId === baseId);
      // 同一 item 由 commentary 转 answer：拆为新段，定稿回答独立突出呈现，不与中途汇报混排。
      if (idx >= 0 && phase === 'answer' && list[idx].phase === 'commentary') {
        idx = list.findIndex((m) => m.messageId === `${baseId}#answer`);
        if (idx < 0) {
          list.push({ messageId: `${baseId}#answer`, role: roleRaw, text: delta, done: false, firstSeq: event.seq, phase });
          next = { ...next, streamingMessages: list, modelWaitSince: null };
          break;
        }
      }
      if (idx >= 0) list[idx] = { ...list[idx], text: list[idx].text + delta, phase: phase || list[idx].phase };
      else list.push({ messageId: baseId, role: roleRaw, text: delta, done: false, firstSeq: event.seq, phase });
      next = { ...next, streamingMessages: list, modelWaitSince: null };
      break;
    }
    case 'message.completed':
    case 'message.final': {
      const messageId = str(p.item_id) || event.item_id || str(p.message_id);
      const finalText = str(p.text ?? p.content);
      const matches = (m: StreamingMessage) => !messageId
        ? !m.done
        : m.messageId === messageId || m.messageId === `${messageId}#answer`;
      const lastMatchIdx = state.streamingMessages.map((m, i) => (matches(m) ? i : -1)).filter((i) => i >= 0).pop() ?? -1;
      const list = state.streamingMessages.map((m, i) => (
        matches(m)
          ? { ...m, text: i === lastMatchIdx && finalText ? finalText : m.text, done: true }
          : m
      ));
      next = { ...next, streamingMessages: list };
      break;
    }
    case 'steer.received':
    case 'steer.applied':
    case 'steer.rejected': {
      const status = event.type === 'steer.applied' ? 'applied' as const
        : event.type === 'steer.rejected' ? 'rejected' as const : 'received' as const;
      const steerId = str(p.steer_id);
      const clientKey = str(p.idempotency_key ?? p.client_key);
      const text = str(p.message ?? p.text);
      const appliesAt = str(p.applies_at_step_title ?? p.applies_at ?? p.step_title).trim()
        || (str(p.applies_at_step) ? `步骤 ${str(p.applies_at_step)}` : '');
      const rejectReason = str(p.reason ?? p.reject_reason ?? p.error).trim();
      const list = [...state.steers];
      const idx = list.findIndex((s) => (steerId && s.steerId === steerId) || (clientKey && s.clientKey === clientKey) || (s.status === 'pending' && text && s.text === text));
      if (idx >= 0) {
        list[idx] = {
          ...list[idx], status, steerId: steerId || list[idx].steerId,
          text: text || list[idx].text, at: event.occurred_at,
          appliesAt: appliesAt || list[idx].appliesAt,
          rejectReason: rejectReason || list[idx].rejectReason,
        };
      } else {
        list.push({ steerId: steerId || event.event_id, text, status, at: event.occurred_at, clientKey, appliesAt, rejectReason });
      }
      next = { ...next, steers: list };
      break;
    }
    case 'session_grant.created':
    case 'session_grant.revoked':
    case 'session_grant.used': {
      const toolName = str(p.tool_name ?? p.tool);
      if (!toolName) break;
      const list = [...state.grants];
      const idx = list.findIndex((g) => g.toolName === toolName);
      if (event.type === 'session_grant.created') {
        const grant: SessionGrantState = { toolName, scope: str(p.scope ?? p.scope_label), status: 'active', usedCount: idx >= 0 ? list[idx].usedCount : 0, at: event.occurred_at };
        if (idx >= 0) list[idx] = grant; else list.push(grant);
      } else if (event.type === 'session_grant.revoked') {
        if (idx >= 0) list[idx] = { ...list[idx], status: 'revoked', at: event.occurred_at };
      } else if (idx >= 0) {
        list[idx] = { ...list[idx], usedCount: list[idx].usedCount + 1, at: event.occurred_at };
      }
      next = { ...next, grants: list };
      break;
    }
    case 'route.planned':
    case 'route.switched':
    case 'route.attempted':
    case 'route.exhausted': {
      // 路线引擎事件（v22 契约 agent_routes.py）：planned 给候选全集，
      // switched/attempted 按 route_id 更新同一条目，exhausted 为穷尽
      // 收尾条目。路线切换不改变步骤终态——任务继续执行而非中断。
      const switchId = routeSwitchIdOfEvent(event);
      const routesRaw = Array.isArray(p.routes) ? (p.routes as Record<string, unknown>[]) : [];
      const planned: PlannedRoute[] = routesRaw.map((r) => ({
        routeId: str(r.route_id),
        kind: str(r.kind),
        kindLabel: str(r.kind_label),
        title: str(r.title),
        score: typeof r.score === 'number' ? r.score : null,
        gainLabel: str(r.gain_label),
      })).filter((r) => r.routeId);
      const routePlan = event.type === 'route.planned' && planned.length
        ? planned : state.routePlan;
      const routeId = str(p.route_id ?? p.to_route);
      const plannedHit = routePlan.find((r) => r.routeId === routeId);
      // 路线组键：route.planned 开新组，后续 switched/attempted/exhausted 归入当前组；
      // 无 planned 先行时按步骤归组。前端按组聚合为一张可展开卡。
      const lastPlanned = [...state.routeSwitches].reverse().find((r) => r.eventType === 'route.planned');
      const groupId = event.type === 'route.planned'
        ? `rg-${event.seq || event.event_id}`
        : (lastPlanned?.groupId || `rg-step-${event.step_id ?? 'main'}`);
      const entry: RouteSwitch = {
        switchId,
        eventType: event.type,
        stepId: event.step_id,
        kind: str(p.route_kind ?? p.kind) || plannedHit?.kind || '',
        kindLabel: str(p.kind_label) || plannedHit?.kindLabel || '',
        fromRoute: str(p.from_route),
        toRoute: routeId,
        title: plannedHit?.title || str(p.title),
        reason: str(p.reason),
        humanSummary: str(p.human_summary),
        gainLabel: str(p.gain_label) || plannedHit?.gainLabel || '',
        score: typeof p.score === 'number' ? p.score : plannedHit?.score ?? null,
        outcome: event.type === 'route.planned' ? 'planned'
          : event.type === 'route.exhausted' ? 'exhausted'
            : str(p.outcome) || 'pending',
        attempt: typeof p.attempt === 'number' ? p.attempt : 0,
        evidenceCount: Array.isArray(p.evidence_ids) ? p.evidence_ids.length : 0,
        routeCount: typeof p.route_count === 'number' ? p.route_count : planned.length,
        routesTried: strArr(p.routes_tried),
        attemptsTotal: typeof p.attempts_total === 'number' ? p.attempts_total : 0,
        at: event.occurred_at,
        seq: event.seq,
        groupId,
      };
      const list = [...state.routeSwitches];
      const idx = list.findIndex((r) => r.switchId === switchId);
      if (idx >= 0) {
        const prev = list[idx];
        list[idx] = {
          ...prev,
          eventType: entry.eventType,
          kind: entry.kind || prev.kind,
          kindLabel: entry.kindLabel || prev.kindLabel,
          fromRoute: entry.fromRoute || prev.fromRoute,
          title: entry.title || prev.title,
          reason: entry.reason || prev.reason,
          humanSummary: entry.humanSummary || prev.humanSummary,
          gainLabel: entry.gainLabel || prev.gainLabel,
          score: entry.score ?? prev.score,
          outcome: entry.outcome,
          attempt: entry.attempt || prev.attempt,
          evidenceCount: prev.evidenceCount + entry.evidenceCount,
          at: entry.at,
        };
      } else {
        list.push(entry);
      }
      const routeLabel = entry.humanSummary || entry.title
        || (event.type === 'route.planned' ? '已规划替代路线' : event.type === 'route.exhausted' ? '替代路线已用尽' : '正在切换路线继续');
      // 工具卡 error_kind 联动：同步骤失败工具标记「已自动换路线」，思考链不断档。
      let toolCalls = state.toolCalls;
      if (event.type !== 'route.planned') {
        let changed = false;
        const patched: Record<string, ToolCallState> = { ...toolCalls };
        for (const [id, call] of Object.entries(patched)) {
          if (call.status !== 'failed') continue;
          if (event.step_id && call.stepId && call.stepId !== event.step_id) continue;
          patched[id] = { ...call, routeLinked: true, routeLabel };
          changed = true;
        }
        if (changed) toolCalls = patched;
      }
      next = {
        ...next, routeSwitches: list, routePlan, toolCalls, modelWaitSince: Date.now(),
        latestSignal: { kind: 'route', label: routeLabel, atMs: Date.now() },
      };
      break;
    }
    default:
      break;
  }

  // 运行状态随事件推进（快照到达后以快照为准）。
  if (snap && event.type.startsWith('run.')) {
    const statusMap: Record<string, RunSnapshot['run_status']> = {
      'run.queued': 'queued', 'run.started': 'running', 'run.completed': 'completed',
      'run.failed': 'failed', 'run.paused': 'paused', 'run.cancelled': 'cancelled',
      'run.interrupted': 'interrupted',
    };
    const mapped = statusMap[event.type];
    if (mapped) {
      next = {
        ...next,
        snapshot: {
          ...(next.snapshot ?? snap),
          run_status: mapped,
          stop_reason: str(p.stop_reason) || (next.snapshot ?? snap).stop_reason,
        },
      };
    }
  }
  if (snap && event.type === 'input.required') {
    next = { ...next, snapshot: { ...(next.snapshot ?? snap), run_status: 'waiting_input' } };
  }
  if (snap && event.type === 'approval.required') {
    next = { ...next, snapshot: { ...(next.snapshot ?? snap), run_status: 'waiting_approval', approval_status: 'pending' } };
  }
  } catch {
    return next;
  }
  return next;
}

