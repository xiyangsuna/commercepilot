// 由 runReducer.ts 按 action 域机械拆分而来（逐字搬运，行为等价）；公共入口仍为 ./runReducer。
import { type RunEvent } from '../../types';
import { normalizeStreamMode, streamModeOf } from '../streamMode';
import { type StepRunState, type EvidenceGap, type ActivityNote, type RunViewState } from './runState';
import { str, strArr } from './runParseUtils';
import { parseQuestionOptions, missingTextOf } from './runQuestions';

/** 后端人话摘要字段（后端线在 tool.* 事件补 human_summary；兼容 display_name/human_title）。 */
export function humanSummaryOf(p: Record<string, unknown>): string {
  return str(p.human_summary ?? p.display_name ?? p.human_title).trim();
}

/** evidence_summary 防御式解析：后端现状为 {count, sources, note} 对象，字符串形态亦兼容。 */
export function evidenceSummaryOf(p: Record<string, unknown>): { text: string; count: number | null; sources: string[] } {
  const raw = p.evidence_summary ?? p.result_summary;
  if (typeof raw === 'string') return { text: raw.trim(), count: null, sources: [] };
  if (raw && typeof raw === 'object') {
    const o = raw as Record<string, unknown>;
    const count = typeof o.count === 'number' ? o.count : null;
    const sources = strArr(o.sources);
    const note = str(o.note ?? o.summary).trim();
    return { text: note, count, sources };
  }
  return { text: '', count: null, sources: [] };
}

/** 后端修复动作 id → 人话（agent_evidence_repair._GAP_ACTIONS）。 */
const REPAIR_ACTION_LABELS: Record<string, string> = {
  merchant_memory_or_default_cost: '查商家记忆/商家成本配置自动填充成本',
  expand_query: '扩大查询范围重试',
  switch_source_retry: '切换数据源重试',
  refresh_cache_retry: '刷新缓存重试',
  crawl4ai_public_extract: '公开页抽取补查',
};
export function repairActionLabel(action: string, note: string): string {
  if (note) {
    // 后端 note 可能内嵌工具 id（如 search_hotspots）：替换为已知人话名，未知 snake 词保留（属后端文案）。
    return note.replace(/\b(search_hotspots|selection_analyze|domestic_price_search)\b/g, (m) => ({
      search_hotspots: '热点查询', selection_analyze: '选品分析', domestic_price_search: '国内价格查询',
    } as Record<string, string>)[m] ?? m);
  }
  if (REPAIR_ACTION_LABELS[action]) return REPAIR_ACTION_LABELS[action];
  // 未知机器动作 id 不直出：人话兜底（详情在执行详情时间线可查原始事件）。
  return /^[a-z][a-z0-9_]*$/.test(action) ? '自动补查重试' : action;
}

/** 证据缺口事件防御式解析（对齐后端契约：gaps、repair_plan、gap_kind、action、note、entry 字段、quick_fill_fields、options）。 */
export function gapPatchOf(p: Record<string, unknown>, at: string): Partial<EvidenceGap> & { gapId: string } {
  const gapsArr = Array.isArray(p.gaps) ? (p.gaps as Record<string, unknown>[]) : [];
  const gapItems = gapsArr.map((g) => str(g.item).trim()).filter(Boolean);
  const missing = missingTextOf(p.missing_items ?? p.missing);
  const single = str(p.missing_item ?? p.item).trim();
  const repairPlan = Array.isArray(p.repair_plan)
    ? (p.repair_plan as unknown[]).map((a) => repairActionLabel(str(a), '')).filter(Boolean)
    : [];
  const action = str(p.action).trim();
  const note = str(p.note).trim();
  const repairAttempts = Array.isArray(p.repair_attempts)
    ? (p.repair_attempts as Record<string, unknown>[]).map((a) => repairActionLabel(str(a.action), str(a.note))).filter(Boolean)
    : [];
  const quickFill = Array.isArray(p.quick_fill_fields)
    ? (p.quick_fill_fields as Record<string, unknown>[]).map((f) => ({
      field: str(f.field), label: str(f.label) || str(f.field), type: str(f.type) || 'text',
    })).filter((f) => f.field)
    : [];
  return {
    gapId: str(p.gap_id ?? p.id).trim() || 'gap-main',
    missing: missing.length ? missing : (gapItems.length ? gapItems : (single ? [single] : [])),
    cause: str(p.why ?? p.cause ?? p.reason).trim() || str(gapsArr[0]?.why).trim(),
    repairAction: action ? repairActionLabel(action, note) : (repairPlan[0] ?? ''),
    attempts: repairAttempts.length ? repairAttempts : repairPlan,
    repairedSource: note || str(p.cost_source ?? p.source).trim(),
    actionKind: str(p.action_kind ?? p.gap_kind).trim(),
    configTarget: str(p.entry_route ?? p.config_target).trim(),
    entryApp: str(p.entry_app).trim(),
    entryRoute: str(p.entry_route).trim(),
    entryLabel: str(p.entry_label).trim(),
    quickFill,
    backendOptions: parseQuestionOptions(p.options),
    startedAt: str(p.started_at).trim() || at,
  };
}

export function upsertGap(gaps: EvidenceGap[], patch: Partial<EvidenceGap> & { gapId: string }, status: EvidenceGap['status'], at: string): EvidenceGap[] {
  const idx = gaps.findIndex((g) => g.gapId === patch.gapId);
  if (idx < 0) {
    return [...gaps, {
      gapId: patch.gapId,
      status,
      missing: patch.missing ?? [],
      cause: patch.cause ?? '',
      repairAction: patch.repairAction ?? '',
      attempts: patch.attempts?.length ? patch.attempts : (patch.repairAction ? [patch.repairAction] : []),
      startedAt: patch.startedAt || at,
      repairedSource: patch.repairedSource ?? '',
      actionKind: patch.actionKind ?? '',
      configTarget: patch.configTarget ?? '',
      entryApp: patch.entryApp ?? '',
      entryRoute: patch.entryRoute ?? '',
      entryLabel: patch.entryLabel ?? '',
      quickFill: patch.quickFill ?? [],
      backendOptions: patch.backendOptions ?? [],
    }];
  }
  const prev = gaps[idx];
  const attempts = [...prev.attempts];
  for (const a of [...(patch.attempts ?? []), patch.repairAction ?? '']) {
    if (a && !attempts.includes(a)) attempts.push(a);
  }
  const next = [...gaps];
  next[idx] = {
    ...prev,
    status,
    missing: patch.missing?.length ? patch.missing : prev.missing,
    cause: patch.cause || prev.cause,
    repairAction: patch.repairAction || prev.repairAction,
    attempts,
    repairedSource: patch.repairedSource || prev.repairedSource,
    actionKind: patch.actionKind || prev.actionKind,
    configTarget: patch.configTarget || prev.configTarget,
    entryApp: patch.entryApp || prev.entryApp,
    entryRoute: patch.entryRoute || prev.entryRoute,
    entryLabel: patch.entryLabel || prev.entryLabel,
    quickFill: patch.quickFill?.length ? patch.quickFill : prev.quickFill,
    backendOptions: patch.backendOptions?.length ? patch.backendOptions : prev.backendOptions,
  };
  return next;
}

export function paramsSummaryOf(p: Record<string, unknown>): string {
  const direct = str(p.params_summary ?? p.args_summary ?? p.input_summary);
  if (direct) return direct.slice(0, 600);
  const raw = p.params ?? p.args ?? p.arguments ?? p.input;
  if (raw == null) return '';
  try {
    const text = typeof raw === 'string' ? raw : JSON.stringify(raw);
    return text.length > 600 ? `${text.slice(0, 600)}…` : text;
  } catch {
    return '';
  }
}

export const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** 快速通道执行模式值（后端 execution_mode；兼容别名，契约缺口见交卷报告）。 */
const FAST_PATH_MODES = new Set(['fast_path', 'fast', 'quick', 'direct', 'direct_answer', 'chat', 'chitchat', 'smalltalk']);
const FAST_PATH_INTENTS = new Set(['chat', 'chitchat', 'smalltalk', 'capability', 'capabilities', 'greeting', 'faq']);

/** 从事件/快照载荷提取执行模式与快速通道信号（防御式多字段兼容）。 */
export function modeSignalOf(p: Record<string, unknown>): { mode: string; fast: boolean } {
  const mode = str(p.execution_mode ?? p.exec_mode).trim().toLowerCase();
  const intent = str(p.intent ?? p.intent_kind).trim().toLowerCase();
  const route = str(p.route ?? p.routing).trim().toLowerCase();
  const fast = FAST_PATH_MODES.has(mode)
    || p.fast_path === true || p.fastpath === true || p.quick === true
    || FAST_PATH_INTENTS.has(intent)
    || route === 'fast_path' || route === 'fast' || route === 'direct';
  return { mode, fast };
}

/** 从事件/快照载荷提取模型与流式档位（run.started/快照 config 双通道，防御式）。 */
export function modelSignalOf(p: Record<string, unknown>): { model: string; provider: string; streamMode: string } {
  const containers: Record<string, unknown>[] = [p];
  for (const key of ['config_snapshot', 'config', 'model_info', 'llm', 'conclusion', 'receipt']) {
    const nested = p[key];
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      containers.push(nested as Record<string, unknown>);
    }
  }
  let model = '';
  let provider = '';
  let streamMode = '';
  for (const c of containers) {
    if (!model) model = str(c.model ?? c.model_id ?? c.model_name).trim();
    if (!provider) provider = str(c.provider ?? c.provider_id).trim();
    if (!streamMode) streamMode = streamModeOf(c);
  }
  return { model, provider, streamMode };
}

/** 工具决定来源（decider_source：model/heuristic/route；兼容 decider/source 别名）。 */
export function deciderSourceOf(p: Record<string, unknown>): string {
  return str(p.decider_source ?? p.decider ?? p.decision_source).trim().toLowerCase();
}

/**
 * partial_args_text 合并：后端可能发增量片段（SDK input_json_delta）或累积全文。
 * 新文本以已累积文本为前缀 → 视为累积全文替换；否则按增量拼接。两种口径都正确收敛。
 */
export function mergePartialArgs(prev: string, incoming: string): string {
  if (!incoming) return prev;
  if (!prev) return incoming;
  if (incoming.startsWith(prev)) return incoming;
  if (prev.startsWith(incoming)) return prev;
  return prev + incoming;
}

/** message.delta 的消息 ID 派生（reducer 与 buildMessages 共用，保证交错定位一致）。 */
export function streamMessageIdOfEvent(event: RunEvent): string {
  const p = event.payload ?? {};
  return str(p.item_id) || event.item_id || str(p.message_id) || `stream-${event.step_id ?? 'main'}`;
}

/** 是否规划回退模式（模型流式不可用走规划路径）：回执须诚实标注。 */
export function isPlanFallbackRun(state: RunViewState): boolean {
  return state.executionMode === 'plan_fallback';
}

/** 本轮流式档位（事件/快照双通道归一值；空表示后端未下发）。 */
export function runStreamMode(state: RunViewState): string {
  return state.streamMode
    || normalizeStreamMode(state.snapshot?.config_snapshot?.stream_mode ?? state.snapshot?.stream_mode ?? '');
}

/** 本轮模型展示名（provider / model；未下发返回空）。 */
export function runModelLabel(state: RunViewState): string {
  const model = state.runModel || state.snapshot?.config_snapshot?.model || state.snapshot?.model || '';
  const provider = state.runProvider || state.snapshot?.config_snapshot?.provider || state.snapshot?.provider || '';
  if (!model) return '';
  return provider ? `${provider} / ${model}` : model;
}

/**
 * 是否快速通道（闲聊/能力问答模型直答）：显式信号优先；
 * 结构推断兜底——全程无计划步、无工具调用且已有定稿回答（终态或回答已完成时才推断，
 * 避免正常运行早期误判）。快速通道不渲染闭环计划卡，回执标注快速通道。
 */
export function isFastPathRun(state: RunViewState): boolean {
  if (state.fastPath) return true;
  // 意图识别已明确完整分析时，不再用结构推断误判快速通道。
  if (state.intentInfo?.route === 'full_loop') return false;
  const hasPlan = state.livePlanSteps.length > 0 || (state.snapshot?.plan?.steps.length ?? 0) > 0 || state.planPreview != null;
  if (hasPlan || Object.keys(state.toolCalls).length > 0) return false;
  const answer = state.streamingMessages.find((m) => (m.phase === 'answer' || m.phase === 'final' || m.phase === '') && m.text.trim());
  if (!answer) return false;
  const terminal = state.snapshot != null && ['completed', 'failed', 'cancelled', 'interrupted'].includes(state.snapshot.run_status);
  return terminal || answer.done || state.conclusion != null;
}

/** 计划步状态归一（plan.updated status，含 degraded 降级步；未知值诚实落 pending）。 */
export function stepRunStateOf(raw: string): StepRunState {
  const s = raw.trim().toLowerCase();
  if (s === 'running' || s === 'in_progress' || s === 'inprogress') return 'running';
  if (s === 'completed' || s === 'done' || s === 'succeeded') return 'completed';
  if (s === 'failed' || s === 'error') return 'failed';
  if (s === 'skipped') return 'skipped';
  if (s === 'waiting' || s === 'blocked') return 'waiting';
  if (s === 'degraded') return 'degraded';
  return 'pending';
}

/** 阶段内容摘要（plan.phase 确定性状态内容：后端 summary 优先，计数派生兜底，不编造推理）。 */
export function phaseDetailOf(p: Record<string, unknown>): string {
  const direct = str(p.summary ?? p.detail ?? p.content_summary).trim();
  if (direct) return direct;
  const bits: string[] = [];
  const evCount = numOrNull(p.evidence_count ?? p.read_count ?? p.evidence_read);
  if (evCount != null) bits.push(`已读 ${evCount} 条证据`);
  const comparing = str(p.comparing ?? p.target ?? p.focus).trim();
  if (comparing) bits.push(`正在比对${comparing}`);
  const stepLabel = str(p.step_title ?? p.current_step_label).trim();
  if (stepLabel) bits.push(`当前步：${stepLabel}`);
  return bits.join('，');
}

/** 阶段机器名 → 人话（后端 label 优先；label 缺失时按 phase 映射，不编造进度）。 */
const PHASE_LABELS: Record<string, string> = {
  understanding: '正在理解目标', planning: '模型规划中', validating: '正在校验计划',
  repairing: '正在修复计划', executing: '执行中', reflecting: '反思中',
  critic: 'Critic 审查中', concluding: '正在生成结论', waiting: '等待模型返回',
};
export function phaseLabelOf(p: Record<string, unknown>): { phase: string; label: string } {
  const phase = str(p.phase).trim();
  const label = str(p.label ?? p.note ?? p.phase_label).trim() || PHASE_LABELS[phase] || phase;
  return { phase, label };
}

export function pushActivityNote(state: RunViewState, note: ActivityNote): ActivityNote[] {
  if (state.activityNotes.some((n) => n.id === note.id)) return state.activityNotes;
  const list = [...state.activityNotes, note];
  return list.length > 60 ? list.slice(list.length - 60) : list;
}

