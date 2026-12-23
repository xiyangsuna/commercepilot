// 单运行状态 reducer（方案 §5.4）：快照 + 事件按 seq 合并。
// 快照是状态真源；事件只做增量推进，seq 不单调的事件一律忽略，
// 避免乱序/重放把状态倒退。步骤与工具状态由事件派生，不猜测。
import {
  normalizeAgentApproval, normalizeAgentArtifact, normalizePlan, parseIntentInfo,
  type AgentApproval, type AgentArtifact, type AgentEvidence,
  type BudgetUsed, type IntentInfo, type RunEvent, type RunSnapshot,
} from '../../types';
import { normalizeStreamMode, streamModeOf } from '../streamMode';
import {
  parseClaim, parseConfidence, parseGapItems, parseReceipt, parseRiskItems,
  parseStepIds, parseToolResultRefs, splitStableTail,
  type ConfidenceLevel, type GapItem, type ReceiptData, type RiskItem,
} from './conclusionContract';

export type StepRunState = 'pending' | 'running' | 'completed' | 'failed' | 'skipped' | 'waiting' | 'degraded';

export interface ToolCallState {
  toolCallId: string;
  tool: string;
  stepId: string | null;
  status: 'running' | 'succeeded' | 'failed' | 'unknown';
  startedAt: string | null;
  finishedAt: string | null;
  summary: string;
  evidenceIds: string[];
  /** 参数摘要（等宽展示，截断）；后端未给时为空，不编造。 */
  paramsSummary: string;
  /** 副作用类别（read/draft/commit），后端事件或计划步骤给出时才有。 */
  sideEffect: string;
  /** 耗时毫秒：后端 duration_ms 优先，否则由 started/finished 事件时间差派生；未知为 null。 */
  durationMs: number | null;
  /** 证据摘要（tool.finished 的 evidence_summary/result_summary）；后端未给时为空。 */
  evidenceSummary: string;
  /** 后端人话摘要（tool.* 事件 human_summary/display_name）；缺失时为空，前端按工具名映射。 */
  humanSummary: string;
  /** 运行中阶段文案（tool.progress 的 progress_label/phase 派生）；无则为空。 */
  progressLabel: string;
  /** 证据产出规模（evidence_summary.count）；未知为 null，不编造。 */
  evidenceCount: number | null;
  /** 证据来源（evidence_summary.sources）；无则为空。 */
  evidenceSources: string[];
  /** 浏览器帧数量（tool.progress/tool.completed 的 frames）；无则为 0。 */
  framesCount: number;
  /** 工具已运行秒数（tool.progress 的 elapsed_s 周期上报）；未知为 null。 */
  elapsedS: number | null;
  /** 网关重试次数（tool.retry 的 attempt）；无重试为 0。 */
  retryCount: number;
  /** 最近一次重试原因（tool.retry 的 reason）；无则为空。 */
  lastRetryReason: string;
  /** 结构化错误分类（tool.failed 的 error_kind，12 类）；无失败为空。 */
  errorKind: string;
  /** 同参重试是否有意义（tool.failed 的 retryable）；未知为 null。 */
  retryable: boolean | null;
  /** 建议动作（tool.failed 的 suggested_action）；无则为空。 */
  suggestedAction: string;
  /** 同能力替代工具（tool.failed 的 fallback_tools）。 */
  fallbackTools: string[];
  /** 已与 route.* 联动：失败后路线引擎已接管（同步骤 route 事件到达）。 */
  routeLinked: boolean;
  /** 路线联动人话（route 事件 human_summary/标题派生）；无则为空。 */
  routeLabel: string;
  /** 工具参数流式文本（tool.progress 的 partial_args_text 累积）；原始 JSON 只进展开详情。 */
  partialArgsText: string;
  /** 工具决定来源（tool.* 的 decider_source：model/heuristic/route）；后端未给为空，不编造。 */
  deciderSource: string;
}

/** 提问选项（后端 input.required 的结构化 options：label/value/action；推荐项由后端标记或按超时假设派生）。 */
export interface QuestionOption {
  label: string;
  description: string;
  /** 后端选项值（如 全店 / provide_cost / conclude）。 */
  value: string;
  /** 后端动作（reply 回复继续 / conclude 按证据不足收尾）。 */
  action: string;
  /** 推荐项（后端 recommended 标记优先；否则与超时假设匹配者；再否则首项）。 */
  recommended: boolean;
  /** 需要用户补充输入才能作答（如补充成本/关键词/shop_id）。 */
  needsInput: boolean;
}

/** 待答问题（双通道：input.required 事件或快照 waiting_input 派生，任一到达都渲染）。 */
export interface PendingQuestion {
  questionId: string;
  question: string;
  header: string;
  /** 补充上下文（其余澄清条目、缺失项等真实文本）。 */
  context: string[];
  options: QuestionOption[];
  multiSelect: boolean;
  allowFreeText: boolean;
  /** 超时默认假设（后端给出才有；前端只展示不代替作答）。 */
  defaultAssumption: string;
  /** 超时截止时刻（后端 deadline_at；无则为空）。 */
  deadlineAt: string;
  /** 超时动作：assume_and_continue 按推荐值继续 / conclude_insufficient 按证据不足收尾。 */
  timeoutAction: string;
  /** 后端已按推荐值自动推进（auto_filled=true）：卡片为可改入口，不阻塞执行。 */
  autoFilled: boolean;
  autoFillValue: string;
  autoFillReason: string;
  askedAt: string;
  source: 'event' | 'snapshot';
}

/**
 * 证据缺口状态卡（16:05 A）：证据不足不是红色死胡同——
 * 补查中（自动修复：缺因+修复动作+已用秒数）→ 已补到（标注来源）→ 待你一步（仅用户侧缺项行动卡）。
 * 数据来自后端 evidence.gap_diagnosed / repair_attempted / repaired / action_required（防御式消费）。
 */
export interface EvidenceGap {
  gapId: string;
  status: 'repairing' | 'repaired' | 'action_required';
  /** 缺什么（人话条目）。 */
  missing: string[];
  /** 为什么缺（后端 cause/reason）。 */
  cause: string;
  /** 正在做的修复动作。 */
  repairAction: string;
  /** 已尝试清单（repair_attempted 累积）。 */
  attempts: string[];
  startedAt: string;
  /** 补到来源（repaired 时）。 */
  repairedSource: string;
  /** 待你一步的动作类型：config 去配置 / cost_input 填成本 / bounded_conclusion 有界结论。 */
  actionKind: string;
  /** 管理端目标路由 key（costs/shop-settings/gov-open/llm…），缺失时前端按缺项分类。 */
  configTarget: string;
  /** 后端行动卡入口（entry_app/entry_route/entry_label）。 */
  entryApp: string;
  entryRoute: string;
  entryLabel: string;
  /** 后端快捷填写字段（secret 类型不在卡内收集，改走配置入口）。 */
  quickFill: { field: string; label: string; type: string }[];
  /** 后端行动卡选项（推荐置顶由后端给出）。 */
  backendOptions: QuestionOption[];
}

/** 自动填充提示（计划期默认假设 scope.assumptions / 澄清超时 clarification.timeout）。 */
export interface AssumedNotice {
  id: string;
  kind: 'plan-default' | 'clarification-timeout' | 'auto-filled';
  /** 明示文案（如「时间范围默认近 7 天」「超时未回复将按全店范围继续巡检」）。 */
  label: string;
  /** 关联问题（超时类才有）。 */
  question: string;
  at: string;
}

/** 已回答问题（答后固化为结果条目，保留问题与答复）。 */
export interface AnsweredQuestion {
  questionId: string;
  question: string;
  answer: string;
  at: string;
  /** 超时自动按推荐值继续（非用户作答，前端明示且可改）。 */
  autoAssumed?: boolean;
}

/** 反思轮次（reflection.round）：本轮反思摘要 + 补查决定，全部来自事件字段。 */
export interface ReflectionRound {
  round: number;
  summary: string;
  decision: string;
  requeryQuery: string;
  requeryStatus: 'none' | 'requested' | 'completed' | 'failed';
  requerySummary: string;
  at: string;
  /** 中途推理结构化引用：判定所依证据（based_on_evidence_ids）。 */
  basedOnEvidenceIds: string[];
  /** 工具产出引用映射：tool_call_id → evidence_ids（tool_result_refs）。 */
  toolResultRefs: Record<string, string[]>;
}

/** 规划轮次（plan.round）：本轮规划理由 + 结构化证据引用，思考链中途引用呈现。 */
export interface PlanRound {
  round: number;
  label: string;
  detail: string;
  basedOnEvidenceIds: string[];
  toolResultRefs: Record<string, string[]>;
  at: string;
  seq: number;
}

/**
 * 流式推理条目（reasoning.delta/completed）：双区渲染——
 * stableText 为已闭合句子（锁定不跳变），tailText 为未闭合尾部（可变）；
 * completed 时 text 为权威全文且全部进稳定区。
 */
export interface ReasoningItem {
  itemId: string;
  round: number;
  text: string;
  stableText: string;
  tailText: string;
  done: boolean;
  at: string;
  seq: number;
}

/** 计划聚合步（plan.updated 完整步骤状态表）：计划卡原地更新通道。 */
export interface LivePlanStep {
  stepId: string;
  title: string;
  status: StepRunState;
}

/** Critic 质疑（critic.challenge / critic.revision）：质疑与修正状态来自事件。 */
export interface CriticChallenge {
  challengeId: string;
  target: string;
  issue: string;
  severity: string;
  status: 'open' | 'revised';
  revision: string;
  at: string;
}

/** 结论（conclusion 事件或 run.completed 载荷）：文本 + 证据引用，缺证据时明示。 */
export interface RunConclusion {
  text: string;
  evidenceIds: string[];
  confidence: string;
  /** 整单置信度等级（契约 confidence.level）；后端未给为 null，不编造。 */
  confidenceLevel: ConfidenceLevel | null;
  /** 整单判定依据清单（confidence.basis）。 */
  confidenceBasis: string[];
  /** 结论质量：verified 完整 / partial 降级（不呈现为失败）。 */
  quality: 'verified' | 'partial' | '';
  /** 结论状态：concluded / awaiting_approval（blocked 仅约束/安全拦截，旧值透传）。 */
  status: string;
  /** 结论缺口节（gap items）。 */
  gaps: GapItem[];
  /** 结论风险节（Critic 风险标注）。 */
  risks: RiskItem[];
}

/** 流式文本消息（message.delta 累积；无流式时保持为空，走等待计时）。 */
export interface StreamingMessage {
  messageId: string;
  role: string;
  text: string;
  done: boolean;
  firstSeq: number;
  /** 后端 phase 标记：commentary 中途汇报（弱化）/ answer 定稿回答（突出，兼容旧 final）/ reasoning 思考摘要；无标记为空。 */
  phase: 'commentary' | 'reasoning' | 'final' | 'answer' | '';
}

/** steer 插话标记：本地乐观条目先以 pending 呈现，事件到达后转 received/applied/rejected。 */
export interface SteerMark {
  steerId: string;
  text: string;
  status: 'pending' | 'received' | 'applied' | 'rejected';
  at: string;
  clientKey: string;
  /** 预计生效点（后端回执 applies_at_step/step_title）；无则前端诚实写「将在当前步结束后吸收」。 */
  appliesAt: string;
  /** 被拒绝原因（后端回执给出才有）。 */
  rejectReason: string;
}

/**
 * 路线切换（route.* 事件派生，v22 路线引擎契约，backend/app/agent_routes.py）：
 * 单路阻断时 Agent 在路线预算内切换到替代路线继续执行。事件四类：
 * route.planned（候选路线全集）→ route.switched（换路决策）→
 * route.attempted（尝试结果）→ route.exhausted（穷尽收尾）。
 * 同一 route_id 的 switched/attempted 更新同一条目；人话呈现由
 * toolHuman.humanRouteSwitchText 派生（优先后端 human_summary）。
 */
export interface PlannedRoute {
  routeId: string;
  kind: string;
  kindLabel: string;
  title: string;
  score: number | null;
  gainLabel: string;
}

export interface RouteSwitch {
  switchId: string;
  eventType: string;
  stepId: string | null;
  kind: string;
  kindLabel: string;
  fromRoute: string;
  toRoute: string;
  title: string;
  reason: string;
  humanSummary: string;
  gainLabel: string;
  score: number | null;
  /** pending|repaired|evidence_added|unavailable|not_found|evidence_rejected|failed|exhausted|planned */
  outcome: string;
  attempt: number;
  evidenceCount: number;
  routeCount: number;
  routesTried: string[];
  attemptsTotal: number;
  at: string;
  seq: number;
  /** 路线组键（route.planned 批次）：同组尝试聚合为一张可展开卡，避免同簇刷屏。 */
  groupId: string;
}

/** 会话授权（session_grant.* 事件派生；权威列表以 grants API 为准）。 */
export interface SessionGrantState {
  toolName: string;
  scope: string;
  status: 'active' | 'revoked';
  usedCount: number;
  at: string;
}

export interface StepState {
  stepId: string;
  status: StepRunState;
  role: string | null;
  summary: string;
  toolCallIds: string[];
}

/** 最新阶段（message.status 心跳 / plan.phase 里程碑）：状态行文案真源。 */
export interface LatestPhase {
  phase: string;
  label: string;
  /** 后端上报的本阶段已耗时秒数（elapsed_s）；未知为 null。 */
  elapsedS: number | null;
  at: string;
  /** 本地到达时刻 ms：状态行以单时钟在此基础上递增秒数，不只靠事件驱动。 */
  atMs: number;
}

/** 规划里程碑（plan.phase）：真实阶段播报序列，供状态行/计划区呈现。 */
export interface PhaseMilestone {
  phase: string;
  label: string;
  /** 阶段内容摘要（确定性状态：已读证据数/比对对象等，后端 summary 或计数派生）。 */
  detail: string;
  at: string;
  seq: number;
}

/** 计划草稿步（plan.preview / plan.step_added）：确定性骨架，明示草稿不冒充正式计划。 */
export interface PreviewStep {
  stepId: string;
  title: string;
  agentRole: string;
}

export interface PlanPreview {
  steps: PreviewStep[];
  draft: boolean;
  note: string;
  total: number;
}

/** 结论分节（conclusion.delta 逐节追加，conclusion.emitted 权威覆盖）。 */
export interface ConclusionSection {
  index: number;
  text: string;
  evidenceIds: string[];
  /** section_kind：claim 主张 / gap 缺口节 / risk 风险节（旧 kind 透传）。 */
  kind: string;
  at: string;
  /** 主张级置信度等级（claim.level）；无为 null。 */
  level: ConfidenceLevel | null;
  /** 主张级判定依据（claim.level_basis），含假设明示来源。 */
  levelBasis: string[];
  /** gap 节条目（kind=gap 时）。 */
  gaps: GapItem[];
  /** risk 节条目（kind=risk 时）。 */
  risks: RiskItem[];
}

/** 轻量活动条目（decider/memory/tool 路由修复等）：不丢弃、推进新鲜度、供时间线呈现。 */
export interface ActivityNote {
  id: string;
  kind: string;
  label: string;
  detail: string;
  at: string;
  seq: number;
}

/** 最新信号（反思/Critic/路线/看门狗/重试/结论/阶段）：状态行阶段文案派生源。 */
export interface LatestSignal {
  kind: 'reflection' | 'critic' | 'route' | 'watchdog' | 'retry' | 'conclusion' | 'phase' | 'decider';
  label: string;
  atMs: number;
}

export interface HandoffEdge {
  from: string;
  to: string;
  at: string;
  summary: string;
  stepId: string | null;
}

export interface Delegation {
  role: string;
  stepId: string | null;
  status: 'delegated' | 'running' | 'completed';
  summary: string;
  at: string;
}

export interface RunViewState {
  snapshot: RunSnapshot | null;
  events: RunEvent[];
  /** 已见 event_id 集合（O(1) 去重，替代 events.some 全扫）；只增不减，随 reset 清空。 */
  eventIds: Set<string>;
  lastSeq: number;
  steps: Record<string, StepState>;
  toolCalls: Record<string, ToolCallState>;
  delegations: Delegation[];
  handoffs: HandoffEdge[];
  approvals: AgentApproval[];
  artifacts: AgentArtifact[];
  evidence: AgentEvidence[];
  evidenceTotal: number;
  budgetUsed: BudgetUsed;
  currentRole: string | null;
  blockingReason: string | null;
  clarificationQuestion: string | null;
  /** 结构化待答问题（事件/快照双通道）；null 表示当前没有待答问题。 */
  pendingQuestion: PendingQuestion | null;
  /** 证据缺口状态卡（补查中/已补到/待你一步）。 */
  evidenceGaps: EvidenceGap[];
  /** 自动填充提示条（计划默认假设 + 澄清超时），用户可改、可关闭。 */
  assumedNotices: AssumedNotice[];
  dismissedAssumedIds: string[];
  /** 已回答问题条目（固化展示，不随状态推进丢失）。 */
  answeredQuestions: AnsweredQuestion[];
  /** 重规划增量标记：stepId → 新增/已修改/重跑（由新旧计划 diff 或后端 diff 派生）。 */
  planChanges: Record<string, 'added' | 'modified' | 'rerun'>;
  /** 最近一次重规划说明（版本 + 增量摘要 + 人话修订原因），供计划卡内联标注。 */
  lastPlanDiff: { version: number; added: number; modified: number; rerun: number; reason: string; humanSummary: string } | null;
  /** plan.updated 聚合步骤状态表（完整表原地更新，含 degraded）。 */
  livePlanSteps: LivePlanStep[];
  livePlanVersion: number;
  /** 最近一次 plan.updated 的增量标记：stepId → 新增/改题/状态变化（模型改计划时原地高亮）。 */
  livePlanChanges: Record<string, 'added' | 'modified' | 'status'>;
  /** 最近一次 plan.updated 被移除的步骤（计划卡以删除线呈现，不静默消失）。 */
  livePlanRemoved: { stepId: string; title: string }[];
  /** 执行模式（model_loop/plan_fallback/fast_path…）：快照 config 与事件 execution_mode 双通道，事件优先。 */
  executionMode: string;
  /** 本轮模型（run.started/快照 model 双通道）；空表示后端未下发，不冒充。 */
  runModel: string;
  /** 本轮模型提供商（同上双通道）。 */
  runProvider: string;
  /** 本轮流式档位归一值（stream_full/stream_text/staged）；空表示待下发。 */
  streamMode: string;
  /** 意图识别结果（intent.identified 首事件 / 快照双通道）；null 表示尚未识别。 */
  intentInfo: IntentInfo | null;
  /** 快速通道显式信号（execution_mode=fast_path 或 fast_path/intent 标记）；结构推断见 isFastPathRun。 */
  fastPath: boolean;
  /** 流式推理条目（reasoning.delta/completed，双区渲染）。 */
  reasoningItems: ReasoningItem[];
  /** 规划轮次（plan.round 结构化引用）。 */
  planRounds: PlanRound[];
  /** 完成回执四段（run.completed/conclusion.emitted 的 receipt）；无为 null，前端按状态派生。 */
  receipt: ReceiptData | null;
  /** 最近事件到达时刻（本地时钟 ms），供状态行计算「距上次动态」新鲜度。 */
  lastEventAtMs: number | null;
  /** 首个事件时刻（ISO），供状态行计算本轮总耗时。 */
  firstEventAt: string | null;
  /** 结论缺失项（run.completed 的 missing_items；证据不足时明示还缺什么）。 */
  missingItems: string[];
  criticNotes: string[];
  replanNotes: string[];
  /** 规划理由摘要（plan.created/revised 的 rationale；快照计划自带时亦可）。 */
  planRationale: string;
  reflections: ReflectionRound[];
  criticChallenges: CriticChallenge[];
  conclusion: RunConclusion | null;
  /** 模型请求等待起点（无 token 流时展示已等待秒数）；工具执行中为 null。 */
  modelWaitSince: number | null;
  planConfirmed: boolean;
  streamingMessages: StreamingMessage[];
  steers: SteerMark[];
  grants: SessionGrantState[];
  /** 路线切换条目（route.* 事件派生，按 seq 顺序；执行流人话呈现）。 */
  routeSwitches: RouteSwitch[];
  /** route.planned 的候选路线全集（供切换条目解析路线标题/评分）。 */
  routePlan: PlannedRoute[];
  /** 最新阶段（message.status / plan.phase）：状态行阶段文案+已等待秒数真源。 */
  latestPhase: LatestPhase | null;
  /** 规划里程碑序列（plan.phase）。 */
  phaseMilestones: PhaseMilestone[];
  /** 计划草稿预览（plan.preview/step_added）；plan.created 到达后清空并由正式计划权威替换。 */
  planPreview: PlanPreview | null;
  /** 结论分节（conclusion.delta 增量；conclusion.emitted 后为权威 claims 分节）。 */
  conclusionSections: ConclusionSection[];
  /** 看门狗状态文案（watchdog.triggered/recovered）；空表示未触发。 */
  watchdogNote: string;
  watchdogStatus: '' | 'triggered' | 'recovered';
  /** 轻量活动条目（decider/memory/tool 路由与修复等），保留最近 60 条。 */
  activityNotes: ActivityNote[];
  /** 最新信号（状态行反思/Critic/路线阶段文案派生）。 */
  latestSignal: LatestSignal | null;
}

export const initialRunState: RunViewState = {
  snapshot: null,
  events: [],
  eventIds: new Set<string>(),
  lastSeq: 0,
  steps: {},
  toolCalls: {},
  delegations: [],
  handoffs: [],
  approvals: [],
  artifacts: [],
  evidence: [],
  evidenceTotal: 0,
  budgetUsed: {},
  currentRole: null,
  blockingReason: null,
  clarificationQuestion: null,
  pendingQuestion: null,
  evidenceGaps: [],
  assumedNotices: [],
  dismissedAssumedIds: [],
  answeredQuestions: [],
  planChanges: {},
  lastPlanDiff: null,
  livePlanSteps: [],
  livePlanVersion: 0,
  livePlanChanges: {},
  livePlanRemoved: [],
  executionMode: '',
  runModel: '',
  runProvider: '',
  streamMode: '',
  intentInfo: null,
  fastPath: false,
  reasoningItems: [],
  planRounds: [],
  receipt: null,
  lastEventAtMs: null,
  firstEventAt: null,
  missingItems: [],
  criticNotes: [],
  replanNotes: [],
  planRationale: '',
  reflections: [],
  criticChallenges: [],
  conclusion: null,
  modelWaitSince: null,
  planConfirmed: false,
  streamingMessages: [],
  steers: [],
  grants: [],
  routeSwitches: [],
  routePlan: [],
  latestPhase: null,
  phaseMilestones: [],
  planPreview: null,
  conclusionSections: [],
  watchdogNote: '',
  watchdogStatus: '',
  activityNotes: [],
  latestSignal: null,
};

export type RunAction =
  | { type: 'snapshot'; snapshot: RunSnapshot }
  | { type: 'event'; event: RunEvent }
  /** 帧内批量事件（client rAF 合并后微任务收拢）：一次 dispatch 折叠应用，渲染一帧一次。 */
  | { type: 'events'; events: RunEvent[] }
  /** 本地乐观中断：点击即置 cancelling，后端快照/事件到达后对齐。 */
  | { type: 'localCancel' }
  | { type: 'evidence'; items: AgentEvidence[]; total: number }
  | { type: 'artifacts'; items: AgentArtifact[] }
  | { type: 'localSteer'; text: string; clientKey: string }
  | { type: 'localAnswer'; text: string }
  | { type: 'dismissAssumed'; id: string }
  | { type: 'expireQuestion' }
  | { type: 'reset' };

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));
const strArr = (v: unknown): string[] => (Array.isArray(v) ? v.map(str).filter(Boolean) : []);

/**
 * 提问解析（Claude Code AskUserQuestion 结构对齐：question/header/options[{label,description}]/multiSelect，
 * Other 自由文本恒可用）。后端现状：input.required 载荷为 {clarifications: string[], missing_items?}，
 * 后端线将补结构化 options/question_id；此处防御式兼容两种形态，缺选项时不编造。
 */
export function parseQuestionOptions(raw: unknown): QuestionOption[] {
  if (!Array.isArray(raw)) return [];
  const out: QuestionOption[] = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.trim()) {
      out.push({ label: item.trim(), description: '', value: item.trim(), action: 'reply', recommended: false, needsInput: false });
    } else if (item && typeof item === 'object') {
      const o = item as Record<string, unknown>;
      const label = str(o.label ?? o.text).trim() || str(o.value).trim();
      if (!label) continue;
      const value = str(o.value).trim();
      const action = str(o.action).trim() || 'reply';
      const needsInput = o.needs_input === true || o.needsInput === true
        || value.startsWith('provide_') || value === 'shop_id'
        || (action === 'reply' && /补充|指定|填写/.test(label));
      out.push({
        label,
        description: str(o.description ?? o.detail).trim(),
        value,
        action,
        recommended: o.recommended === true || o.is_recommended === true,
        needsInput,
      });
    }
  }
  return out;
}

/** 推荐项派生：后端显式标记 > recommended_value 匹配 > 与超时假设值匹配 > 首项。 */
function markRecommended(options: QuestionOption[], assumption: unknown, recommendedValue?: string): QuestionOption[] {
  if (!options.length) return options;
  if (options.some((o) => o.recommended)) return options;
  if (recommendedValue) {
    const vi = options.findIndex((o) => o.value === recommendedValue);
    if (vi >= 0) return options.map((o, i) => (i === vi ? { ...o, recommended: true } : o));
  }
  const assumptionValues = new Set<string>();
  if (assumption && typeof assumption === 'object') {
    for (const v of Object.values(assumption as Record<string, unknown>)) {
      if (typeof v === 'string') assumptionValues.add(v);
    }
  }
  const matchIdx = options.findIndex((o) => o.value && assumptionValues.has(o.value));
  const recIdx = matchIdx >= 0 ? matchIdx : 0;
  return options.map((o, i) => (i === recIdx ? { ...o, recommended: true } : o));
}

/** 推荐值人话标签：机器 value（如 continue）不直出，优先推荐选项的 label。 */
export function recommendedLabelOf(q: PendingQuestion): string {
  const rec = q.options.find((o) => o.recommended);
  if (rec) return rec.label;
  const v = q.autoFillValue.trim();
  if (v && /[一-鿿]/.test(v)) return v;
  return '按现有信息继续';
}

/** 后端未给选项时的前端默认选项（镜像后端确定性 spec 的兜底口径：补充继续 / 证据不足收尾）。 */
function defaultQuestionOptions(): QuestionOption[] {
  return [
    { label: '补充上述信息后继续', description: '在下方填写补充内容，Agent 按补充继续', value: 'provide_info', action: 'reply', recommended: true, needsInput: true },
    { label: '按现有证据出降级结论', description: '不补充，按现有证据给出带置信度的结论并明示缺口', value: 'conclude', action: 'conclude', recommended: false, needsInput: false },
  ];
}

/** missing_items 条目人话化：后端形态为 {item, hint} 对象或字符串，禁止 "[object Object]" 直出。 */
export function missingTextOf(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.trim()) out.push(item.trim());
    else if (item && typeof item === 'object') {
      const o = item as Record<string, unknown>;
      const name = str(o.item ?? o.name ?? o.label ?? o.field).trim();
      const hint = str(o.hint ?? o.detail ?? o.reason).trim();
      const text = name && hint ? `${name}：${hint}` : name || hint;
      if (text) out.push(text);
    }
  }
  return out;
}

export function parsePendingQuestion(
  payload: Record<string, unknown>,
  fallbackId: string,
  at: string,
  source: 'event' | 'snapshot',
): PendingQuestion | null {
  // 后端快照形态：{question, clarifications, questions: [{id, text, options}], options}
  const questionsRaw = Array.isArray(payload.questions) ? payload.questions : [];
  const firstQ = (questionsRaw[0] && typeof questionsRaw[0] === 'object' ? questionsRaw[0] : {}) as Record<string, unknown>;
  const clarificationsRaw = Array.isArray(payload.clarifications) ? payload.clarifications : [];
  const clarificationTexts: string[] = [];
  let optionsFromClarifications: QuestionOption[] = [];
  for (const c of clarificationsRaw) {
    if (typeof c === 'string' && c.trim()) clarificationTexts.push(c.trim());
    else if (c && typeof c === 'object') {
      const o = c as Record<string, unknown>;
      const t = str(o.question ?? o.text ?? o.prompt).trim();
      if (t) clarificationTexts.push(t);
      if (!optionsFromClarifications.length) optionsFromClarifications = parseQuestionOptions(o.options);
    }
  }
  const question = str(payload.question ?? payload.prompt).trim() || str(firstQ.text ?? firstQ.question).trim() || clarificationTexts[0] || str(payload.summary).trim();
  if (!question) return null;
  const options = parseQuestionOptions(payload.options);
  const context: string[] = [];
  for (const t of clarificationTexts.slice(1)) context.push(t);
  for (const m of missingTextOf(payload.missing_items ?? payload.missing)) context.push(`还缺：${m}`);
  // context 可能是对象（后端契约 {kind, goal, completed_steps, plan_version}）或字符串。
  const ctxRaw = payload.context;
  if (typeof ctxRaw === 'string' && ctxRaw.trim()) context.unshift(ctxRaw.trim());
  else if (ctxRaw && typeof ctxRaw === 'object') {
    const co = ctxRaw as Record<string, unknown>;
    const doneSteps = Array.isArray(co.completed_steps) ? co.completed_steps.length : 0;
    if (doneSteps > 0) context.push(`已完成 ${doneSteps} 步，回答后从断点继续`);
  }
  const detailText = str(payload.detail).trim();
  if (detailText) context.unshift(detailText);
  return {
    questionId: str(payload.question_id ?? payload.id ?? firstQ.id) || fallbackId,
    question,
    header: str(payload.header).trim(),
    context,
    options: (() => {
      const merged = options.length ? options
        : (parseQuestionOptions(firstQ.options).length ? parseQuestionOptions(firstQ.options) : optionsFromClarifications);
      return merged.length ? markRecommended(merged, payload.assumption, str(payload.recommended_value).trim() || undefined) : defaultQuestionOptions();
    })(),
    multiSelect: payload.multi_select === true || payload.multiSelect === true,
    allowFreeText: payload.allow_free_text !== false,
    defaultAssumption: str(payload.default_assumption ?? payload.timeout_default ?? payload.default ?? firstQ.default_assumption).trim(),
    deadlineAt: str(payload.deadline_at).trim(),
    timeoutAction: str(payload.timeout_action).trim(),
    autoFilled: payload.auto_filled === true,
    autoFillValue: str((payload.auto_fill as Record<string, unknown> | undefined)?.value ?? payload.recommended_value).trim(),
    autoFillReason: str((payload.auto_fill as Record<string, unknown> | undefined)?.reason).trim(),
    askedAt: str(payload.asked_at).trim() || at,
    source,
  };
}

/** input.required 事件的问题 ID 派生（reducer 与 buildMessages 共用，保证去重一致）。 */
export function questionIdOfEvent(event: RunEvent): string {
  const p = event.payload ?? {};
  const firstQ = Array.isArray(p.questions) && p.questions[0] && typeof p.questions[0] === 'object'
    ? (p.questions[0] as Record<string, unknown>)
    : {};
  return str(p.question_id ?? p.id ?? firstQ.id) || `q-${event.seq || event.event_id}`;
}

/** route.* 事件的条目 ID 派生（reducer 与 buildMessages 共用，保证去重一致）。 */
export function routeSwitchIdOfEvent(event: RunEvent): string {
  const p = event.payload ?? {};
  if (event.type === 'route.planned') return `planned-${event.seq || event.event_id}`;
  if (event.type === 'route.exhausted') return `exhausted-${event.seq || event.event_id}`;
  return str(p.route_id ?? p.to_route ?? p.switch_id) || `route-${event.seq || event.event_id}`;
}

const GENERIC_QUESTION_PREFIX = 'Agent 需要你补充信息后才能继续';
export function isGenericQuestion(text: string): boolean {
  return text.startsWith(GENERIC_QUESTION_PREFIX);
}

/**
 * 已回答条目合并：同一等待回合可能经快照兜底（通用文案）与事件（真实问题）双通道到达，
 * 合并为一条——问题文本取真实版，答复取非空版，避免两张已回答卡。
 */
export function upsertAnswered(list: AnsweredQuestion[], entry: AnsweredQuestion): AnsweredQuestion[] {
  const idx = list.findIndex((a) => a.questionId === entry.questionId
    || (entry.answer && a.answer === entry.answer && (isGenericQuestion(a.question) || isGenericQuestion(entry.question)))
    || a.question === entry.question);
  if (idx < 0) return [...list, entry];
  const prev = list[idx];
  const merged: AnsweredQuestion = {
    questionId: isGenericQuestion(prev.question) && !isGenericQuestion(entry.question) ? entry.questionId : prev.questionId,
    question: isGenericQuestion(prev.question) && !isGenericQuestion(entry.question) ? entry.question : prev.question,
    answer: prev.answer || entry.answer,
    at: prev.at || entry.at,
  };
  const copy = [...list];
  copy[idx] = merged;
  return copy;
}

function upsertArtifact(list: AgentArtifact[], next: AgentArtifact): AgentArtifact[] {
  const idx = list.findIndex((a) => a.artifact_id === next.artifact_id && a.version === next.version);
  if (idx >= 0) {
    const copy = [...list];
    copy[idx] = { ...copy[idx], ...next };
    return copy;
  }
  return [...list, next];
}

function upsertApproval(list: AgentApproval[], next: AgentApproval): AgentApproval[] {
  if (!next.approval_id) return list;
  const idx = list.findIndex((a) => a.approval_id === next.approval_id);
  if (idx >= 0) {
    const copy = [...list];
    copy[idx] = { ...copy[idx], ...next };
    return copy;
  }
  return [...list, next];
}

function patchStep(state: RunViewState, stepId: string | null, patch: Partial<StepState>): Record<string, StepState> {
  if (!stepId) return state.steps;
  const prev = state.steps[stepId] ?? { stepId, status: 'pending' as StepRunState, role: null, summary: '', toolCallIds: [] };
  return { ...state.steps, [stepId]: { ...prev, ...patch } };
}

function applySnapshot(state: RunViewState, snapshot: RunSnapshot): RunViewState {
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

/** 后端人话摘要字段（后端线在 tool.* 事件补 human_summary；兼容 display_name/human_title）。 */
function humanSummaryOf(p: Record<string, unknown>): string {
  return str(p.human_summary ?? p.display_name ?? p.human_title).trim();
}

/** evidence_summary 防御式解析：后端现状为 {count, sources, note} 对象，字符串形态亦兼容。 */
function evidenceSummaryOf(p: Record<string, unknown>): { text: string; count: number | null; sources: string[] } {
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
function repairActionLabel(action: string, note: string): string {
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
function gapPatchOf(p: Record<string, unknown>, at: string): Partial<EvidenceGap> & { gapId: string } {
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

function upsertGap(gaps: EvidenceGap[], patch: Partial<EvidenceGap> & { gapId: string }, status: EvidenceGap['status'], at: string): EvidenceGap[] {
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

function paramsSummaryOf(p: Record<string, unknown>): string {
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

const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** 快速通道执行模式值（后端 execution_mode；兼容别名，契约缺口见交卷报告）。 */
const FAST_PATH_MODES = new Set(['fast_path', 'fast', 'quick', 'direct', 'direct_answer', 'chat', 'chitchat', 'smalltalk']);
const FAST_PATH_INTENTS = new Set(['chat', 'chitchat', 'smalltalk', 'capability', 'capabilities', 'greeting', 'faq']);

/** 从事件/快照载荷提取执行模式与快速通道信号（防御式多字段兼容）。 */
function modeSignalOf(p: Record<string, unknown>): { mode: string; fast: boolean } {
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
function modelSignalOf(p: Record<string, unknown>): { model: string; provider: string; streamMode: string } {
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
function deciderSourceOf(p: Record<string, unknown>): string {
  return str(p.decider_source ?? p.decider ?? p.decision_source).trim().toLowerCase();
}

/**
 * partial_args_text 合并：后端可能发增量片段（SDK input_json_delta）或累积全文。
 * 新文本以已累积文本为前缀 → 视为累积全文替换；否则按增量拼接。两种口径都正确收敛。
 */
function mergePartialArgs(prev: string, incoming: string): string {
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
function stepRunStateOf(raw: string): StepRunState {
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
function phaseDetailOf(p: Record<string, unknown>): string {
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
function phaseLabelOf(p: Record<string, unknown>): { phase: string; label: string } {
  const phase = str(p.phase).trim();
  const label = str(p.label ?? p.note ?? p.phase_label).trim() || PHASE_LABELS[phase] || phase;
  return { phase, label };
}

function pushActivityNote(state: RunViewState, note: ActivityNote): ActivityNote[] {
  if (state.activityNotes.some((n) => n.id === note.id)) return state.activityNotes;
  const list = [...state.activityNotes, note];
  return list.length > 60 ? list.slice(list.length - 60) : list;
}

function applyEvent(state: RunViewState, event: RunEvent): RunViewState {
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
