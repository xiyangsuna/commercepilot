// 由 runReducer.ts 按 action 域机械拆分而来（逐字搬运，行为等价）；公共入口仍为 ./runReducer。
import { type AgentApproval, type AgentArtifact, type AgentEvidence, type BudgetUsed, type IntentInfo, type RunEvent, type RunSnapshot } from '../../types';
import { type ConfidenceLevel, type GapItem, type ReceiptData, type RiskItem } from './conclusionContract';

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

