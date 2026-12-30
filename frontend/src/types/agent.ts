// types 领域模块：agent（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import { asStr } from './shared';
import type { Raw } from './shared';

// ============================================================
// Agent-first 统一契约（镜像 backend/app/agent_dto.py 与方案 §7/§9）
// 四类状态分离：运行 / 结果质量 / 批准 / 业务执行，互不冒充。
// ============================================================
export type RunStatus =
  | 'queued' | 'planning' | 'running' | 'waiting_input' | 'waiting_approval'
  | 'pausing' | 'paused' | 'cancelling' | 'cancelled' | 'completed'
  | 'failed' | 'interrupted';

export type ResultQuality = 'verified' | 'partial' | 'insufficient_evidence' | 'not_applicable';

export type ApprovalStatus = 'not_required' | 'pending' | 'approved' | 'rejected' | 'expired';

export type ExecutionStatus = 'not_requested' | 'pending' | 'running' | 'succeeded' | 'failed' | 'unknown';

export type SideEffect = 'read' | 'draft' | 'commit';

export type RunCommand = 'pause' | 'resume' | 'cancel' | 'retry';

export type ApprovalDecision = 'approve' | 'reject' | 'edit';

export const TERMINAL_RUN_STATUSES: RunStatus[] = ['cancelled', 'completed', 'failed'];

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  queued: '排队中', planning: '规划中', running: '执行中',
  waiting_input: '等待补充', waiting_approval: '等待批准',
  pausing: '暂停中', paused: '已暂停', cancelling: '取消中',
  cancelled: '已取消', completed: '已完成', failed: '失败', interrupted: '已中断',
};

export const RESULT_QUALITY_LABELS: Record<ResultQuality, string> = {
  verified: '证据已核验', partial: '部分核验（降级结论）', insufficient_evidence: '部分核验（降级结论）', not_applicable: '不适用',
};

export const APPROVAL_STATUS_LABELS: Record<ApprovalStatus, string> = {
  not_required: '无需批准', pending: '待批准', approved: '已批准', rejected: '已驳回', expired: '已过期',
};

export const EXECUTION_STATUS_LABELS: Record<ExecutionStatus, string> = {
  not_requested: '未执行', pending: '待执行', running: '执行中', succeeded: '已执行', failed: '执行失败', unknown: '结果未知',
};

export const SIDE_EFFECT_LABELS: Record<SideEffect, string> = {
  read: '只读查询', draft: '生成草稿', commit: '写入业务',
};

export interface BudgetSpec {
  max_steps: number;
  max_wall_seconds: number;
  max_credits: number;
  max_tool_calls?: number;
}

export interface BudgetUsed {
  steps_used?: number;
  tool_calls_used?: number;
  credits_used?: number | null;
  wall_seconds_used?: number;
  cost_cny?: number | null;
}

export interface AgentTaskContext {
  domain: string;
  shop_id?: string | null;
  resource_ids: string[];
  time_range?: { kind: string; days?: number; from?: string; to?: string } | null;
  selection?: Record<string, unknown> | null;
}

export interface AgentTaskConstraints {
  allow_external_send: boolean;
  allow_purchase: boolean;
  allow_listing: boolean;
  forbidden_actions: string[];
  llm_only?: boolean;
}

export interface CreateAgentTaskRequest {
  instruction: string;
  // 触发源登记（D10）：page/schedule/api/ask_agent/loop_internal；
  // 缺省由 createAgentTask 按页面来源登记为 page，链间交接须显式传 loop_internal。
  trigger_source?: 'page' | 'schedule' | 'api' | 'ask_agent' | 'loop_internal';
  context: AgentTaskContext;
  constraints: AgentTaskConstraints;
  budget: BudgetSpec;
  expected_artifacts: string[];
  suite_id?: string | null;
  idempotency_key?: string;
}

export interface CreateAgentTaskResponse {
  task_id: string;
  run_id: string;
  status: RunStatus;
  version: number;
  next_action: string;
}

export interface PlanStep {
  step_id: string;
  title: string;
  agent_role: string;
  depends_on: string[];
  allowed_tools: string[];
  expected_output: string;
  required_evidence: string[];
  side_effect: SideEffect;
  approval_required: boolean;
  resource_ids: string[];
  budget_allocation?: Record<string, unknown> | null;
  /** 步骤理由摘要（后端 plan.created rationale 链路字段；缺失时不编造）。 */
  rationale?: string;
}

export interface AgentPlan {
  goal: string;
  success_criteria: string[];
  scope: Record<string, unknown>;
  constraints: Record<string, unknown>;
  unknowns: string[];
  clarifications: string[];
  plan_version: number;
  steps: PlanStep[];
  /** 规划理由摘要（后端 plan.created 带 rationale 时呈现）。 */
  rationale?: string;
}

/** 意图识别结果（intent.identified 事件 / 快照 intent 字段双通道）。 */

export interface IntentInfo {
  /** 后端原始意图 token（核查用）。 */
  intent: string;
  /** 中文类别名（选品/客服/热点/复盘/上架/闲聊/能力问答/其他…）。 */
  label: string;
  /** 置信度 0–1；后端未给数值时为 null（用 confidenceText 兜底）。 */
  confidence: number | null;
  confidenceText: string;
  rationale: string;
  route: 'fast_path' | 'full_loop';
  source: 'model' | 'rule' | '';
}

const INTENT_LABELS: Record<string, string> = {
  selection: '选品', product_selection: '选品', select: '选品',
  support: '客服', customer_service: '客服', service: '客服', ticket: '客服',
  hotspot: '热点', hotspots: '热点', trend: '热点', trends: '热点',
  review: '复盘', business_review: '复盘', retrospective: '复盘', analysis_review: '复盘',
  listing: '上架', product_listing: '上架', list_product: '上架',
  chat: '闲聊', chitchat: '闲聊', smalltalk: '闲聊', greeting: '闲聊', casual: '闲聊',
  capability: '能力问答', capabilities: '能力问答', faq: '能力问答', help: '能力问答',
  orders: '订单', order: '订单', inventory: '库存', stock: '库存',
  marketing: '营销', campaign: '营销', aftersale: '售后', after_sale: '售后',
  customers: '客户', customer: '客户', products: '商品', product: '商品',
  market: '市场洞察', market_insight: '市场洞察', analysis: '深度分析',
  general: '其他', other: '其他', unknown: '其他',
};

const FAST_INTENTS = new Set(['chat', 'chitchat', 'smalltalk', 'greeting', 'casual', 'capability', 'capabilities', 'faq', 'help']);

/** 意图 token → 中文类别名；中文直传，未知 token 归「其他」（原始 token 保留核查）。 */

export function intentLabelOf(raw: unknown): string {
  const s = String(raw ?? '').trim();
  if (!s) return '其他';
  if (/[\u4e00-\u9fff]/.test(s)) return s;
  return INTENT_LABELS[s.toLowerCase().replace(/[-\s]+/g, '_')] ?? '其他';
}

/** 置信度展示：数值转百分比；字符串等级原样；缺失明示未下发。 */

export function formatIntentConfidence(info: IntentInfo | null | undefined): string {
  if (!info) return '';
  if (info.confidence != null) return `置信度 ${Math.round(info.confidence * 100)}%`;
  if (info.confidenceText) return `置信度 ${info.confidenceText}`;
  return '置信度未下发';
}

/** 防御式解析 intent.identified 载荷（字段别名兼容；解析不出意图返回 null）。 */

export function parseIntentInfo(rawIn: unknown): IntentInfo | null {
  if (!rawIn || typeof rawIn !== 'object') return null;
  const r = rawIn as Raw;
  const nested = (r.intent_info && typeof r.intent_info === 'object' ? r.intent_info
    : r.intent && typeof r.intent === 'object' ? r.intent : null) as Raw | null;
  const src: Raw = nested ?? r;
  const intent = asStr(src.intent ?? src.intent_kind ?? src.category ?? src.kind).trim();
  if (!intent) return null;
  const confRaw = src.confidence ?? src.confidence_score ?? src.score;
  let confidence: number | null = null;
  let confidenceText = '';
  if (typeof confRaw === 'number' && Number.isFinite(confRaw)) {
    confidence = confRaw > 1 ? Math.min(confRaw, 100) / 100 : Math.max(0, confRaw);
  } else if (typeof confRaw === 'string' && confRaw.trim()) {
    const num = Number(confRaw.replace('%', ''));
    if (Number.isFinite(num)) confidence = num > 1 ? Math.min(num, 100) / 100 : Math.max(0, num);
    else confidenceText = confRaw.trim();
  }
  const routeRaw = asStr(src.route ?? src.routing ?? src.path).trim().toLowerCase();
  const route: IntentInfo['route'] = ['fast_path', 'fast', 'quick', 'direct', 'direct_answer'].includes(routeRaw)
    ? 'fast_path'
    : ['full_loop', 'full', 'loop', 'analysis', 'deep', 'full_analysis'].includes(routeRaw)
      ? 'full_loop'
      : FAST_INTENTS.has(intent.toLowerCase()) ? 'fast_path' : 'full_loop';
  const sourceRaw = asStr(src.source ?? src.identified_by ?? src.method).trim().toLowerCase();
  const source: IntentInfo['source'] = ['rule', 'rules', 'rule_engine', 'heuristic', 'keyword'].includes(sourceRaw)
    ? 'rule'
    : ['model', 'llm', 'ai'].includes(sourceRaw) ? 'model' : '';
  return {
    intent,
    label: intentLabelOf(src.intent_label ?? src.label ?? intent),
    confidence,
    confidenceText,
    rationale: asStr(src.rationale ?? src.reason ?? src.explanation).trim(),
    route,
    source,
  };
}

export interface RunEvent {
  schema_version: number;
  event_id: string;
  seq: number;
  task_id: string;
  run_id: string;
  attempt_id: string;
  step_id: string | null;
  agent_role: string | null;
  type: string;
  occurred_at: string;
  /** 丝滑度契约：item 关联键（tool/plan/conclusion 事件带 item_id），前端按 item 原地更新渲染。 */
  item_id: string | null;
  payload: Record<string, unknown>;
}

export const RUN_EVENT_LABELS: Record<string, string> = {
  'intent.identified': '意图识别',
  'run.queued': '任务已受理', 'run.started': '开始执行', 'run.completed': '运行完成',
  'run.failed': '运行失败', 'run.paused': '已暂停', 'run.cancelled': '已取消',
  'run.interrupted': '运行中断', 'run.degraded': '已降级执行',
  'input.required': '需要补充信息', 'input.received': '已收到补充',
  'plan.created': '计划已生成', 'plan.confirmed': '计划已确认', 'plan.revised': '计划已调整',
  'agent.delegated': '已委派专家', 'agent.started': '专家开始工作',
  'agent.completed': '专家完成子任务', 'agent.handoff': '专家交接',
  'tool.started': '工具开始执行', 'tool.completed': '工具执行完成',
  'tool.failed': '工具执行失败', 'tool.outcome_unknown': '工具结果未知',
  'evidence.added': '新增证据', 'critic.completed': '审查完成',
  'reflection.round': '本轮反思', 'reflection.completed': '反思完成',
  'requery': '补查', 'requery.requested': '发起补查', 'requery.completed': '补查完成', 'requery.failed': '补查失败',
  'critic.challenge': 'Critic 质疑', 'critic.revision': '质疑已修正', 'critic.revised': '质疑已修正',
  'conclusion.created': '结论已生成', 'conclusion.ready': '结论已生成', 'run.conclusion': '结论已生成',
  'approval.required': '需要批准', 'approval.decided': '批准已处理', 'approval.expired': '批准已过期',
  'artifact.created': '成果已生成', 'artifact.revised': '成果已修订',
  'action.receipt': '业务回执', 'budget.updated': '预算更新',
  'route.planned': '已规划替代路线', 'route.switched': '已切换路线继续',
  'route.attempted': '替代路线尝试结果', 'route.exhausted': '替代路线已用尽',
  // 丝滑度契约新增事件（无名帧全量接收，type 在载荷内）。
  'message.status': '状态心跳', 'message.delta': '流式文本', 'message.completed': '消息完成',
  'plan.phase': '规划阶段', 'plan.preview': '计划草稿', 'plan.step_added': '计划步已生成', 'plan.round': '规划轮次',
  'plan.updated': '计划状态更新', 'reasoning.delta': '思考摘要生成中', 'reasoning.completed': '思考摘要完成',
  'conclusion.delta': '结论生成中', 'conclusion.emitted': '结论已生成',
  'tool.progress': '工具进度', 'tool.retry': '工具重试', 'tool.routed': '工具路由',
  'tool.args_repaired': '参数已修复', 'tool.result_compressed': '结果已压缩',
  'tool.budget_allocated': '工具预算分配', 'tool.parallel_started': '工具并行启动', 'tool.cancelled': '工具已取消',
  'watchdog.triggered': '看门狗触发', 'watchdog.recovered': '看门狗已恢复',
  'decider.decision': '决策', 'memory.recalled': '记忆召回', 'memory.conflict': '记忆冲突', 'memory.sedimented': '记忆沉淀',
  'requery.started': '发起补查', 'assumption.verified': '假设已核验',
  'approval.timeout': '批准已超时', 'run.heartbeat': '运行心跳',
  'steer.received': '插话已接收', 'steer.applied': '插话已生效', 'steer.rejected': '插话已拒绝',
  'evidence.gap_diagnosed': '证据缺口已诊断', 'evidence.repair_attempted': '证据补查尝试',
  'evidence.repaired': '证据已补齐', 'evidence.action_required': '证据待你一步',
  'input.auto_filled': '已自动填充', 'clarification.timeout': '澄清超时自动继续',
  'step.blocked': '步骤受阻', 'step.skipped': '步骤已跳过',
  // 思考链连贯性/证据门禁降级新增事件（后端契约 EVENT_CONTRACT_ALL）
  'step.degraded': '步骤降级执行',
};

/**
 * 前端事件注册表（思考链连贯性 2.5）：全部已登记运行事件类型。
 * SSE 为无名帧全量接收（live/client 单 message 监听），注册表完整性由
 * 本表 + reducer case + 时间线标签三处对齐保证；新事件先登记于此再消费。
 */

export const RUN_EVENT_TYPES: string[] = Object.keys(RUN_EVENT_LABELS);
