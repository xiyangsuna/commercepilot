// 批 4 巨型文件拆分：AssistantChat 的消息构建纯逻辑（part 缓存 + buildMessages）
// 迁入本模块，AssistantChat.tsx 只留渲染组件，行为与口径不变。
import type { ThreadMessageLike } from '@assistant-ui/react';
import {
  isFastPathRun, questionIdOfEvent, routeSwitchIdOfEvent, streamMessageIdOfEvent,
  type RunViewState, type StreamingMessage, type ToolCallState,
} from './runReducer';

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));
type Part = Exclude<ThreadMessageLike['content'], string>[number];

/**
 * part 增量缓存（S7）：以 item 键（toolCallId/stepId/section/groupId/noteId…）
 * 缓存 part 对象，签名不变时复用同一对象引用，state 变化只重建变化的 part；
 * 未变化 part 在 assistant-ui 侧不触发重渲染。缓存跨帧保留、按 runId 分键。
 */
const partCache = new Map<string, { sig: string; part: Part }>();
function cachedPart(key: string, sig: string, make: () => Part): Part {
  const hit = partCache.get(key);
  if (hit && hit.sig === sig) return hit.part;
  const part = make();
  if (partCache.size > 4000) partCache.clear();
  partCache.set(key, { sig, part });
  return part;
}

/** 轻量活动条目 id（与 runReducer pushActivityNote 的 id 派生保持一致）。 */
function noteIdOfEvent(event: { event_id: string; seq: number; type: string }): string {
  if (event.event_id) return event.event_id;
  switch (event.type) {
    case 'tool.retry': return `tool-retry-${event.seq}`;
    case 'decider.decision': return `decider-${event.seq}`;
    case 'assumption.verified': return `assumption-${event.seq}`;
    case 'watchdog.triggered':
    case 'watchdog.recovered': return `watchdog-${event.seq}`;
    case 'plan.round': return `plan-round-${event.seq}`;
    case 'approval.timeout': return `approval-timeout-${event.seq}`;
    default: return `${event.type}-${event.seq}`;
  }
}

const NOTE_EVENT_TYPES = new Set([
  'decider.decision', 'memory.recalled', 'memory.conflict', 'memory.sedimented',
  'tool.routed', 'tool.args_repaired', 'tool.result_compressed',
  'tool.budget_allocated', 'tool.parallel_started', 'tool.retry',
  'assumption.verified', 'watchdog.triggered', 'watchdog.recovered',
  'approval.timeout',
]);

export function buildMessages(args: {
  state: RunViewState;
  goal: string;
  priorUserTurns: { text: string; at?: string | null }[];
  runId: string;
  active: boolean;
}): ThreadMessageLike[] {
  const { state, goal, priorUserTurns, runId, active } = args;
  const messages: ThreadMessageLike[] = [];
  priorUserTurns.forEach((t, i) => {
    messages.push({ id: `prior-${i}`, role: 'user', content: [{ type: 'text', text: t.text }], createdAt: t.at ? new Date(t.at) : undefined });
  });
  messages.push({ id: 'goal', role: 'user', content: [{ type: 'text', text: goal }] });

  const parts: Part[] = [];
  const runStatus = state.snapshot?.run_status;
  const terminal = Boolean(runStatus && ['completed', 'failed', 'cancelled', 'interrupted'].includes(runStatus));
  const renderedTools = new Set<string>();
  const renderedApprovals = new Set<string>();
  const renderedArtifacts = new Set<string>();
  const renderedReflections = new Set<number>();
  const renderedRouteGroups = new Set<string>();
  const renderedCritics = new Set<string>();
  const renderedQuestions = new Set<string>();
  const renderedNotes = new Set<string>();

  const pushData = (name: string, data: Record<string, unknown>, keySuffix: string, sig = '1') => {
    parts.push(cachedPart(`${runId}|data:${name}:${keySuffix}`, sig, () => ({ type: 'data', name, data })));
  };
  const pushTool = (call: ToolCallState) => {
    const sig = [call.tool, call.paramsSummary, call.status, call.status === 'running' ? '' : call.summary].join('|');
    parts.push(cachedPart(`${runId}|tool:${call.toolCallId}`, sig, () => ({
      type: 'tool-call',
      toolCallId: call.toolCallId,
      toolName: call.tool,
      args: {},
      argsText: call.paramsSummary,
      result: call.status === 'running' ? undefined : (call.summary || ''),
      isError: call.status === 'failed',
    })));
  };
  const routeGroupSig = (groupId: string) => state.routeSwitches
    .filter((r) => r.groupId === groupId)
    .map((r) => `${r.switchId}:${r.outcome}:${r.evidenceCount}`)
    .join(',');
  const pushRouteGroup = (groupId: string) => {
    if (renderedRouteGroups.has(groupId)) return;
    renderedRouteGroups.add(groupId);
    pushData('route-group', { groupId }, groupId, routeGroupSig(groupId));
  };

  const fastPath = isFastPathRun(state);
  // 意图卡恒为对话流首条（intent.identified 是首事件）：快速通道同样呈现。
  let intentPushed = false;
  const pushIntent = () => {
    if (!intentPushed && (state.intentInfo || state.snapshot?.intent_info)) {
      intentPushed = true;
      const info = state.intentInfo ?? state.snapshot?.intent_info;
      pushData('intent', {}, 'intent', info ? `${info.intent}|${info.route}|${info.confidence ?? ''}|${info.source}` : '1');
    }
  };
  pushIntent();
  let planPushed = false;
  const pushPlan = () => {
    // 快速通道不套闭环计划卡；模型计划（plan.updated）与正式计划/草稿同卡位原地更新。
    if (!planPushed && !fastPath && (state.snapshot?.plan || state.planPreview || state.livePlanSteps.length > 0)) {
      planPushed = true;
      const liveSig = state.livePlanSteps.map((s) => `${s.stepId}:${s.status}`).join(',');
      pushData('plan', {}, 'plan', state.snapshot?.plan ? `plan-v${state.snapshot.plan.plan_version}|${liveSig}` : `live:${liveSig}`);
      // 计划期默认假设明示条紧跟计划卡（自动填充·可改）。
      for (const n of state.assumedNotices) {
        if (n.kind === 'plan-default' && !state.dismissedAssumedIds.includes(n.id)) {
          pushData('assumed', { noticeId: n.id }, n.id);
        }
      }
    }
  };
  const renderedAssumed = new Set<string>();
  const renderedGaps = new Set<string>();
  const pushAssumedTimeout = () => {
    for (const n of state.assumedNotices) {
      if ((n.kind === 'clarification-timeout' || n.kind === 'auto-filled') && !renderedAssumed.has(n.id) && !state.dismissedAssumedIds.includes(n.id)) {
        renderedAssumed.add(n.id);
        pushData('assumed', { noticeId: n.id }, n.id);
      }
    }
  };
  let conclusionPushed = false;
  const pushConclusion = () => {
    // 终态时结论收编进完成回执卡，不再并列两张卡；分节增量期（delta 先到）即上屏。
    if (!conclusionPushed && (state.conclusion || state.conclusionSections.length > 0) && !terminal) {
      conclusionPushed = true;
      const sig = state.conclusion ? `emitted:${state.conclusion.text.length}` : `delta:${state.conclusionSections.length}`;
      pushData('conclusion', {}, 'conclusion', sig);
    }
  };
  const pushQuestion = (questionId: string) => {
    if (!renderedQuestions.has(questionId)) {
      renderedQuestions.add(questionId);
      pushData('question', { questionId }, questionId);
    }
  };
  const pushNote = (event: { event_id: string; seq: number; type: string }) => {
    const noteId = noteIdOfEvent(event);
    if (!renderedNotes.has(noteId)) {
      renderedNotes.add(noteId);
      pushData('note', { noteId }, noteId);
    }
  };
  // 流式文本交错定位：按首个 delta 的事件位置插入 part，思考→工具→汇报→回答保持真实顺序。
  const renderedMessages = new Set<string>();
  const pushStreamMessage = (m: StreamingMessage) => {
    if (renderedMessages.has(m.messageId)) return;
    renderedMessages.add(m.messageId);
    if (m.phase === 'reasoning') {
      parts.push(cachedPart(`${runId}|reasoning:${m.messageId}`, `${m.done ? 'done' : 'run'}|${m.text}`, () => ({
        type: 'reasoning', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' },
      })));
    } else if (m.phase === 'commentary') {
      pushData('commentary', { messageId: m.messageId }, m.messageId, `${m.done ? 'done' : 'run'}|${m.text.length}`);
    } else {
      // 定稿回答与结论卡去重：结论权威文本已覆盖回答时不再并列（双方非空才判重）。
      const conclText = state.conclusion?.text.trim() ?? '';
      const dupOfConclusion = Boolean(conclText && m.text.trim()
        && (conclText.includes(m.text.trim()) || m.text.trim().includes(conclText)));
      if (dupOfConclusion) return;
      parts.push(cachedPart(`${runId}|text:${m.messageId}`, `${m.done ? 'done' : 'run'}|${m.text}`, () => ({
        type: 'text', text: m.text, status: m.done ? { type: 'complete' } : { type: 'running' },
      })));
    }
  };

  let currentRouteGroupId = '';
  let evidencePartIndex = -1;
  let evidencePartCount = 0;
  const renderedPlanRounds = new Set<number>();
  const renderedReasoning = new Set<string>();
  let stageSummaryPushed = false;
  const pushStageSummary = () => {
    // 快速通道无规划阶段序列，不渲染阶段摘要卡。
    if (!stageSummaryPushed && !fastPath && state.phaseMilestones.length > 0) {
      stageSummaryPushed = true;
      pushData('stage-summary', {}, 'stage-summary', String(state.phaseMilestones.length));
    }
  };
  for (const event of state.events) {
    const p = event.payload ?? {};
    if (NOTE_EVENT_TYPES.has(event.type)) pushNote(event);
    switch (event.type) {
      case 'intent.identified':
        pushIntent();
        break;
      case 'plan.created':
      case 'plan.revised':
      case 'plan.updated':
      case 'plan.preview':
      case 'plan.step_added':
        pushStageSummary();
        pushPlan();
        break;
      case 'plan.phase':
        pushStageSummary();
        break;
      case 'plan.round': {
        const roundNum = typeof p.round === 'number' ? p.round : (state.planRounds.length ? state.planRounds[state.planRounds.length - 1].round : 1);
        if (!renderedPlanRounds.has(roundNum)) {
          renderedPlanRounds.add(roundNum);
          pushData('plan-round', { round: roundNum }, String(roundNum));
        }
        break;
      }
      case 'reasoning.delta':
      case 'reasoning.completed': {
        const itemId = str(p.item_id) || event.item_id || `reasoning-${event.seq || event.event_id}`;
        if (!renderedReasoning.has(itemId)) {
          renderedReasoning.add(itemId);
          pushData('reasoning-stream', { itemId }, itemId);
        }
        break;
      }
      case 'message.delta': {
        // 以 firstSeq 对齐 reducer 的消息拆分（commentary→answer 拆段），在事件位置插入。
        const started = state.streamingMessages.find((m) => m.firstSeq === event.seq && event.seq > 0)
          ?? state.streamingMessages.find((m) => m.messageId === streamMessageIdOfEvent(event));
        if (started) pushStreamMessage(started);
        break;
      }
      case 'tool.progress': {
        // 参数流占位卡先于 tool.started 时也在事件位置上屏。
        const callId = str(p.tool_call_id);
        const call = callId ? state.toolCalls[callId] : undefined;
        if (call && !renderedTools.has(callId)) {
          renderedTools.add(callId);
          pushTool(call);
        }
        break;
      }
      case 'tool.started': {
        const callId = str(p.tool_call_id) || event.event_id;
        const call = state.toolCalls[callId];
        if (call && !renderedTools.has(callId)) {
          renderedTools.add(callId);
          pushTool(call);
        }
        break;
      }
      case 'agent.completed': {
        const summary = str(p.summary);
        if (summary) {
          parts.push(cachedPart(`${runId}|agent-note:${event.seq || event.event_id}`, `${event.agent_role ?? ''}|${summary}`, () => ({
            type: 'data', name: 'agent-note', data: { role: event.agent_role ?? '', text: summary },
          })));
        }
        break;
      }
      case 'critic.completed': {
        const note = str(p.summary ?? p.verdict_label ?? p.verdict);
        if (note) parts.push(cachedPart(`${runId}|reasoning:critic-${event.seq || event.event_id}`, note, () => ({ type: 'reasoning', text: note })));
        break;
      }
      case 'reflection.round':
      case 'reflection.completed':
      case 'requery':
      case 'requery.started':
      case 'requery.requested':
      case 'requery.completed':
      case 'requery.failed': {
        const roundNum = typeof p.round === 'number' ? p.round : (state.reflections.length ? state.reflections[state.reflections.length - 1].round : 1);
        if (!renderedReflections.has(roundNum)) {
          renderedReflections.add(roundNum);
          pushData('reflection', { round: roundNum }, String(roundNum));
        }
        break;
      }
      case 'route.planned':
      case 'route.switched':
      case 'route.attempted':
      case 'route.exhausted': {
        if (event.type === 'route.planned') currentRouteGroupId = `rg-${event.seq || event.event_id}`;
        const switchId = routeSwitchIdOfEvent(event);
        const sw = state.routeSwitches.find((r) => r.switchId === switchId);
        const groupId = sw?.groupId || currentRouteGroupId || `rg-step-${event.step_id ?? 'main'}`;
        pushRouteGroup(groupId);
        break;
      }
      case 'critic.challenge':
      case 'critic.revision':
      case 'critic.revised': {
        const challengeId = str(p.challenge_id ?? p.id) || event.event_id;
        const targetId = state.criticChallenges.some((c) => c.challengeId === challengeId)
          ? challengeId
          : (state.criticChallenges[state.criticChallenges.length - 1]?.challengeId ?? challengeId);
        if (targetId && !renderedCritics.has(targetId)) {
          renderedCritics.add(targetId);
          pushData('critic', { challengeId: targetId }, targetId);
        }
        break;
      }
      case 'conclusion.delta':
      case 'conclusion.emitted':
      case 'conclusion.created':
      case 'conclusion.ready':
      case 'run.conclusion':
        pushConclusion();
        break;
      case 'run.completed':
        pushConclusion();
        break;
      case 'input.required':
        pushQuestion(questionIdOfEvent(event));
        break;
      case 'clarification.timeout':
      case 'input.auto_filled':
        pushAssumedTimeout();
        break;
      case 'evidence.gap_diagnosed':
      case 'evidence.repair_attempted':
      case 'evidence.repaired':
      case 'evidence.action_required': {
        const gapId = str(p.gap_id ?? p.id) || 'gap-main';
        if (!renderedGaps.has(gapId)) {
          renderedGaps.add(gapId);
          pushData('evidence-gap', { gapId }, gapId);
        }
        break;
      }
      case 'evidence.added': {
        const count = Array.isArray(p.evidence_ids) ? p.evidence_ids.length : 1;
        const lastIsEvidence = evidencePartIndex >= 0 && evidencePartIndex === parts.length - 1;
        if (lastIsEvidence) {
          evidencePartCount += count;
          parts[evidencePartIndex] = cachedPart(
            `${runId}|data:evidence:at-${evidencePartIndex}`, String(evidencePartCount),
            () => ({ type: 'data', name: 'evidence', data: { count: evidencePartCount } }),
          );
        } else {
          evidencePartCount = count;
          evidencePartIndex = parts.length;
          parts.push(cachedPart(
            `${runId}|data:evidence:at-${evidencePartIndex}`, String(evidencePartCount),
            () => ({ type: 'data', name: 'evidence', data: { count: evidencePartCount } }),
          ));
        }
        break;
      }
      case 'approval.required': {
        const approvalRaw = (p.approval && typeof p.approval === 'object' ? p.approval : p) as Record<string, unknown>;
        const approvalId = str(approvalRaw.approval_id ?? approvalRaw.id);
        if (approvalId && !renderedApprovals.has(approvalId)) {
          renderedApprovals.add(approvalId);
          pushData('approval', { approvalId }, approvalId);
        }
        break;
      }
      case 'artifact.created':
      case 'artifact.revised': {
        const artifactRaw = (p.artifact && typeof p.artifact === 'object' ? p.artifact : p) as Record<string, unknown>;
        const artifactId = str(artifactRaw.artifact_id ?? artifactRaw.id);
        const version = typeof artifactRaw.version === 'number' ? artifactRaw.version : 1;
        const artifactKey = `${artifactId}@${version}`;
        if (artifactId && !renderedArtifacts.has(artifactKey)) {
          renderedArtifacts.add(artifactKey);
          pushData('artifact', { artifactId, version }, artifactKey);
        }
        break;
      }
      default:
        break;
    }
  }
  pushIntent();
  pushPlan();
  for (const call of Object.values(state.toolCalls)) {
    if (!renderedTools.has(call.toolCallId)) pushTool(call);
  }
  // 流式文本已按事件顺序交错插入；此处只补事件未覆盖的消息（快照先行/回放窗口外）。
  for (const m of state.streamingMessages) pushStreamMessage(m);
  const coveredApprovals = new Set(parts.filter((p) => p.type === 'data' && p.name === 'approval').map((p) => (p as { data: { approvalId: string } }).data.approvalId));
  for (const approval of state.approvals) {
    if (!coveredApprovals.has(approval.approval_id)) pushData('approval', { approvalId: approval.approval_id }, approval.approval_id);
  }
  const coveredArtifacts = new Set(parts.filter((p) => p.type === 'data' && p.name === 'artifact').map((p) => `${(p as { data: { artifactId: string; version: number } }).data.artifactId}@${(p as { data: { version: number } }).data.version}`));
  for (const artifact of state.artifacts) {
    if (!coveredArtifacts.has(`${artifact.artifact_id}@${artifact.version}`)) {
      pushData('artifact', { artifactId: artifact.artifact_id, version: artifact.version }, `${artifact.artifact_id}@${artifact.version}`);
    }
  }
  for (const r of state.reflections) {
    if (!renderedReflections.has(r.round)) pushData('reflection', { round: r.round }, String(r.round));
  }
  for (const r of state.planRounds) {
    if (!renderedPlanRounds.has(r.round)) pushData('plan-round', { round: r.round }, String(r.round));
  }
  for (const item of state.reasoningItems) {
    if (!renderedReasoning.has(item.itemId)) pushData('reasoning-stream', { itemId: item.itemId }, item.itemId);
  }
  pushStageSummary();
  for (const sw of state.routeSwitches) pushRouteGroup(sw.groupId);
  for (const c of state.criticChallenges) {
    if (!renderedCritics.has(c.challengeId)) pushData('critic', { challengeId: c.challengeId }, c.challengeId);
  }
  for (const n of state.activityNotes) {
    if (!renderedNotes.has(n.id)) {
      renderedNotes.add(n.id);
      pushData('note', { noteId: n.id }, n.id);
    }
  }
  // 提问双通道：事件未覆盖时（快照先到/回放错过）由 pendingQuestion 兜底渲染；已回答条目同样必达。
  for (const a of state.answeredQuestions) pushQuestion(a.questionId);
  if (state.pendingQuestion) pushQuestion(state.pendingQuestion.questionId);
  pushAssumedTimeout(); // 快照 scope.assumed 兜底（事件错过时仍明示）
  for (const g of state.evidenceGaps) {
    if (!renderedGaps.has(g.gapId)) {
      renderedGaps.add(g.gapId);
      pushData('evidence-gap', { gapId: g.gapId }, g.gapId);
    }
  }
  pushConclusion();
  if (Object.keys(state.toolCalls).length > 0 || state.events.length > 0) {
    pushData('activity', {}, 'activity', String(state.events.length));
  }
  if (terminal) {
    pushData('completion', {}, 'completion', runStatus ?? '');
  }

  const status = active
    ? { type: 'running' as const }
    : runStatus === 'failed'
      ? { type: 'incomplete' as const, reason: 'error' as const }
      : runStatus === 'cancelled'
        ? { type: 'incomplete' as const, reason: 'cancelled' as const }
        : { type: 'complete' as const, reason: 'stop' as const };
  messages.push({ id: `run-${runId || 'current'}`, role: 'assistant', content: parts, status });

  for (const s of state.steers) {
    messages.push({
      id: `steer-${s.clientKey || s.steerId}`,
      role: 'user',
      content: [
        { type: 'data', name: 'steer', data: { steerId: s.clientKey || s.steerId } },
        { type: 'text', text: s.text },
      ],
    });
  }
  return messages;
}

// ---------------- Composer（原语 + 三态主按钮） ----------------

