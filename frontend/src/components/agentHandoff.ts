// 业务页 → Agent 工作台交接层（Codex 式工作台融合，审查见 docs/module-fusion-review.md）。
// 职责：
// 1) 结构化上下文建线程：优先 POST /api/agent/threads（后端线契约，Thread=Task、
//    Turn=Run，请求体与 /api/agent/tasks 同口径 + title）；后端未上线时（404/405）
//    回退 createAgentTask，行为与既有 AgentEntry 一致，不造假线程。
// 2) 域作用域汇总：待我处理计数与已交付成果全部来自 getWorkspace（与待我处理页、
//    成果中心、导航角标同一数据源），按业务域过滤展示，不新造队列。
// 3) 深链：运行 #/agent/runs/{id}、线程 #/agent/threads/{id}（App 解析，线程 id
//    另存 sessionStorage 供工作台消费）。
import {
  ApiError, PENDING_CHANGED_EVENT, UNAUTHORIZED_EVENT, createAgentTask,
  friendlyError, getApiBase, getWorkspace, listArtifacts, newIdempotencyKey,
} from '../api';
import type { AgentArtifact, AgentRunListItem } from '../types';

export interface HandoffContext {
  /** 业务域 key（与运行 domain 口径一致：selection/products/orders/...）。 */
  domain: string;
  /** 域中文名（展示用）。 */
  domainLabel: string;
  /** 来源路由 key（selection/products/support/...），写入 context.selection.route。 */
  route: string;
  /** 当前选中对象 ID（商品/工单/候选/订单等），结构化传递，不拼进指令文本。 */
  resourceIds?: string[];
  /** 当前筛选/参数快照（结构化对象，写入 context.selection）。 */
  selection?: Record<string, unknown>;
  /** 给人看的上下文摘要（如「已选 3 个商品 · 待审调价 2 条」）。 */
  contextSummary?: string;
  /** 时间窗天数（默认 7）。 */
  timeRangeDays?: number;
}

export interface HandoffPreset {
  label: string;
  instruction: string;
  artifacts: string[];
  /** 线程标题种子（threads 接口 title 字段；回退 tasks 时忽略）。 */
  title?: string;
}

export interface HandoffResult {
  runId: string;
  threadId: string;
  taskId: string;
  /** 实际走的创建通道：threads（新契约）或 tasks（回退）。 */
  via: 'threads' | 'tasks';
}

/** 业务域 → 可接受的运行 domain 集合（与 ResidentAgentCard 驻场口径一致，单一真源）。 */
export const DOMAIN_MATCH: Record<string, string[]> = {
  selection: ['selection', 'products'],
  listing: ['listing', 'selection'],
  products: ['products', 'selection'],
  orders: ['orders', 'aftersale'],
  aftersale: ['orders', 'aftersale'],
  inventory: ['inventory', 'orders'],
  shipments: ['inventory', 'orders'],
  customers: ['customers', 'support'],
  reviews: ['customers', 'support'],
  support: ['support', 'customers'],
  marketing: ['marketing'],
  hotspots: ['market', 'hotspots'],
  alerts: ['market', 'hotspots'],
  review: ['review'],
  today: ['general', 'orders', 'inventory', 'selection', 'products', 'support', 'marketing', 'review', 'market'],
};

/** 无 domain 的历史运行按「可能相关」计入（与驻场卡既有口径一致，避免过渡期漏报）。 */
export function runMatchesDomain(runDomain: string | undefined | null, pageDomain: string): boolean {
  if (!runDomain) return true;
  const match = DOMAIN_MATCH[pageDomain] ?? [pageDomain];
  return match.includes(runDomain);
}

/** 业务域 → 成果回落时优先展示的产物类型（成果中心同口径的 kind 集合）。 */
export const ARTIFACT_KINDS_BY_DOMAIN: Record<string, string[]> = {
  selection: ['selection_report', 'disposition_plan'],
  listing: ['listing_draft', 'selection_report'],
  products: ['disposition_plan', 'listing_draft'],
  orders: ['anomaly_report', 'disposition_plan'],
  aftersale: ['support_draft', 'disposition_plan'],
  inventory: ['replenishment_plan', 'anomaly_report'],
  shipments: ['anomaly_report', 'disposition_plan'],
  customers: ['support_draft', 'review_report'],
  reviews: ['support_draft', 'review_report'],
  support: ['support_draft'],
  marketing: ['disposition_plan', 'review_report'],
  hotspots: ['review_report', 'anomaly_report'],
  alerts: ['anomaly_report', 'disposition_plan'],
  review: ['review_report'],
};

export const ARTIFACT_KIND_LABELS: Record<string, string> = {
  anomaly_report: '异常报告',
  disposition_plan: '处置方案',
  support_draft: '客服草稿',
  replenishment_plan: '补货建议',
  selection_report: '选品结论',
  listing_draft: '物料草稿',
  review_report: '复盘报告',
};

export function artifactKindLabel(kind: string): string {
  return ARTIFACT_KIND_LABELS[kind] ?? kind;
}

/**
 * 各业务域默认线程任务模板（五大闭环 + 高频巡检）。
 * 指令统一约束：先产出草稿/方案、批准前不对外执行（与 constraints 双保险）。
 */
export const HANDOFF_PRESETS: Record<string, HandoffPreset[]> = {
  selection: [
    { label: '判断入场机会', instruction: '基于真实价格与成本依据判断当前选品方向是否值得进入，给出结论与证据；证据不足时明确说缺什么，不要用模拟数据补齐。', artifacts: ['selection_report'], title: '选品入场判断' },
    { label: '对比当前候选', instruction: '对比当前筛选下的候选商品（价格、成本口径、样本量、利润空间），排出优先级并说明取舍理由。', artifacts: ['selection_report'], title: '候选对比' },
  ],
  listing: [
    { label: '生成物料草稿', instruction: '生成上架物料草稿（标题、卖点、详情结构与定价依据），先不要上架；缺成本或资质条件时明确标注。', artifacts: ['listing_draft'], title: '上架物料草稿' },
  ],
  products: [
    { label: '价格巡检', instruction: '巡检在售商品价格与竞品变化，给出调价建议（先生成提议，不要直接改价），标注每条建议的证据与毛利影响。', artifacts: ['disposition_plan'], title: '价格巡检' },
    { label: '处理待审调价', instruction: '逐条核对当前待审调价提议的证据与毛利影响，给出批准/驳回建议与理由；不要直接改价。', artifacts: ['disposition_plan'], title: '调价提议核对' },
  ],
  orders: [
    { label: '巡检订单异常', instruction: '巡检最近 7 天订单异常，优先处理影响发货的问题，给我可执行方案；先不要给客户发消息。', artifacts: ['anomaly_report', 'disposition_plan'], title: '订单异常巡检' },
  ],
  aftersale: [
    { label: '梳理售后积压', instruction: '梳理当前售后工单积压，按金额与时效排序，给出每单的处置建议与话术草稿；先不要发送。', artifacts: ['support_draft', 'disposition_plan'], title: '售后积压梳理' },
  ],
  inventory: [
    { label: '生成补货建议', instruction: '根据库存与近期销量生成补货建议，标注缺货风险与可售天数；先不要下采购单。', artifacts: ['replenishment_plan'], title: '补货建议' },
  ],
  shipments: [
    { label: '巡检发货异常', instruction: '巡检发货记录异常（超时未揽收、物流停滞），按影响排序给出处置方案；先不要给客户发消息。', artifacts: ['anomaly_report', 'disposition_plan'], title: '发货异常巡检' },
  ],
  customers: [
    { label: '识别高风险客户', instruction: '基于订单与售后记录识别高风险/高价值客户，给出分层跟进建议与话术草稿；先不要发送。', artifacts: ['disposition_plan'], title: '客户分层跟进' },
  ],
  reviews: [
    { label: '差评归因与回复草稿', instruction: '归因近期差评（商品/物流/服务），按商品汇总问题并生成回复草稿；先不要发送。', artifacts: ['support_draft', 'review_report'], title: '差评归因' },
  ],
  support: [
    { label: '梳理待处理工单', instruction: '梳理待处理客服工单，按紧急程度排序并生成回复草稿；先不要发送，超时工单优先。', artifacts: ['support_draft'], title: '工单梳理' },
    { label: '为当前工单拟回复', instruction: '针对当前选中的客服工单，结合订单与政策依据生成回复草稿并标注依据；先不要发送。', artifacts: ['support_draft'], title: '工单回复草稿' },
  ],
  marketing: [
    { label: '活动复盘与优化', instruction: '复盘当前活动效果（曝光、转化、毛利影响），给出优化方案与预算建议；先不要发布或改价。', artifacts: ['disposition_plan', 'review_report'], title: '活动复盘' },
  ],
  hotspots: [
    { label: '热点简报', instruction: '汇总近期热点并判断与我们品类的相关性，给出可跟进的机会清单与证据；敏感话题直接跳过。', artifacts: ['review_report'], title: '热点简报' },
    { label: '热点转选品清单', instruction: '把当前可行动热点转成选品候选清单，标注每个候选的信号强度与待核实项。', artifacts: ['selection_report'], title: '热点转选品' },
  ],
  alerts: [
    { label: '扫描经营告警', instruction: '扫描经营告警并按影响排序，给出处置建议与责任归属。', artifacts: ['anomaly_report', 'disposition_plan'], title: '告警扫描' },
  ],
  review: [
    { label: '本周复盘', instruction: '复盘最近 7 天经营情况：指出异常与机会，给出下周可执行动作清单，每条标注依据。', artifacts: ['review_report'], title: '本周经营复盘' },
    { label: '生成下周动作清单', instruction: '基于最近 7 天经营数据生成下周动作清单（选品/价格/客服/库存），按预期收益排序。', artifacts: ['review_report', 'disposition_plan'], title: '下周动作清单' },
  ],
  today: [
    { label: '今日经营巡检', instruction: '巡检今日经营异常（订单、库存、客服、价格），按影响排序给我可执行方案；先不要对外执行。', artifacts: ['anomaly_report', 'disposition_plan'], title: '今日经营巡检' },
  ],
};

export function presetsForDomain(domain: string): HandoffPreset[] {
  return HANDOFF_PRESETS[domain] ?? [];
}

// ---------------- 深链 ----------------

export const THREAD_ID_STORAGE_KEY = 'cp:agent-thread-id';

export function openRunDeepLink(runId: string): void {
  if (!runId) return;
  const target = `#/agent/runs/${encodeURIComponent(runId)}`;
  if (window.location.hash !== target) window.location.hash = target;
}

/** 线程深链：App 解析 #/agent/threads/{id} 进工作台；id 同步存 sessionStorage 供工作台消费。 */
export function openThreadDeepLink(threadId: string): void {
  if (!threadId) return;
  try { sessionStorage.setItem(THREAD_ID_STORAGE_KEY, threadId); } catch { /* 存储不可用时仅靠 hash */ }
  const target = `#/agent/threads/${encodeURIComponent(threadId)}`;
  if (window.location.hash !== target) window.location.hash = target;
}

export function openRouteDeepLink(route: string, query?: Record<string, string>): void {
  const qs = query && Object.keys(query).length
    ? `?${new URLSearchParams(query).toString()}`
    : '';
  const target = `#${route}${qs}`;
  if (window.location.hash !== target) window.location.hash = target;
}

/** 从当前 hash 读取查询参数（如 #agent-approvals?domain=support）。 */
export function hashQueryParam(name: string): string {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const qIndex = raw.indexOf('?');
  if (qIndex < 0) return '';
  return new URLSearchParams(raw.slice(qIndex + 1)).get(name) ?? '';
}

// ---------------- 工作台线程列表筛选（定版：成果/运行/待处理并入线程列表） ----------------

/**
 * 工作台线程列表筛选契约（定版执行，见 docs/module-fusion-review.md）：
 * - `all`：全部线程/运行（原「任务与运行」页并入）；
 * - `waiting`：等待补充 + 等待批准（原「待我处理」日常审批并入边栏角标 + 线程内审批；
 *   批量审批与历史队列仍在 #agent-approvals 深链页）；
 * - `delivered`：已交付成果（原「成果中心」并入，成果在线程内预览/下载）。
 * 深链形如 `#agent?filter=delivered&domain=selection`；hash 为真源，
 * 另存 sessionStorage 供工作台（前端线）首帧消费，与线程深链同一机制。
 */
export type WorkbenchListFilter = 'all' | 'waiting' | 'delivered';

export const WORKBENCH_FILTER_STORAGE_KEY = 'cp:agent-list-filter';
export const WORKBENCH_FILTER_DOMAIN_STORAGE_KEY = 'cp:agent-list-filter-domain';

export function stashWorkbenchFilter(filter: string, domain = ''): void {
  try {
    if (filter) sessionStorage.setItem(WORKBENCH_FILTER_STORAGE_KEY, filter);
    else sessionStorage.removeItem(WORKBENCH_FILTER_STORAGE_KEY);
    if (domain) sessionStorage.setItem(WORKBENCH_FILTER_DOMAIN_STORAGE_KEY, domain);
    else sessionStorage.removeItem(WORKBENCH_FILTER_DOMAIN_STORAGE_KEY);
  } catch { /* 存储不可用时仅靠 hash */ }
}

/** 跳工作台并带线程列表筛选（可带业务域），供融入条/旧页重定向统一调用。 */
export function openWorkbenchFilter(filter: WorkbenchListFilter, domain?: string): void {
  stashWorkbenchFilter(filter, domain ?? '');
  const query: Record<string, string> = { filter };
  if (domain) query.domain = domain;
  openRouteDeepLink('agent', query);
}

/** 待我处理深链页（批量审批 + 历史队列保留面）：日常审批已并入工作台，本页为二级保留。 */
export function openApprovalsPage(domain?: string): void {
  openRouteDeepLink('agent-approvals', domain ? { domain } : undefined);
}

// ---------------- 建线程 ----------------

async function readErrorText(response: Response): Promise<string> {
  try {
    const data = (await response.json()) as Record<string, unknown>;
    const detail = data.detail ?? data.message ?? data.error;
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (detail && typeof detail === 'object') {
      const msg = (detail as Record<string, unknown>).message;
      if (typeof msg === 'string' && msg.trim()) return msg;
    }
  } catch { /* 非 JSON 错误体走状态文案 */ }
  return `请求失败（${response.status}）`;
}

/**
 * threads 通道：POST /api/agent/threads（CreateThreadRequest）。
 * 返回 null 表示后端尚未上线该端点（404/405/501），调用方回退 tasks 通道；
 * 其余错误（校验/权限/服务异常）如实抛出，不静默降级掩盖问题。
 */
async function createViaThreads(body: Record<string, unknown>): Promise<HandoffResult | null> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 20000);
  try {
    const response = await fetch(`${getApiBase()}/api/agent/threads`, {
      method: 'POST',
      body: JSON.stringify(body),
      signal: ctrl.signal,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
    });
    if (response.status === 404 || response.status === 405 || response.status === 501) return null;
    if (!response.ok) {
      if (response.status === 401) {
        try { window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT)); } catch { /* 忽略 */ }
      }
      throw new ApiError(await readErrorText(response), response.status);
    }
    const raw = (await response.json()) as Record<string, unknown>;
    const runId = String(raw.run_id ?? '');
    const threadId = String(raw.thread_id ?? raw.task_id ?? '');
    const taskId = String(raw.task_id ?? raw.thread_id ?? '');
    if (!runId && !threadId) throw new ApiError('线程受理回执缺少运行编号');
    return { runId, threadId, taskId, via: 'threads' };
  } catch (error) {
    if (error instanceof ApiError) throw error;
    // 网络层失败（后端未起/连接重置）：与 tasks 通道同等对待，交给回退通道再试一次并如实报错。
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 带结构化上下文建线程（首轮）。约束默认全关对外执行：
 * 不发消息、不采购、不上架——与 AgentEntry 既有口径一致，批准前零副作用。
 */
export async function createThreadHandoff(
  ctx: HandoffContext,
  instruction: string,
  artifacts: string[],
  title?: string,
): Promise<HandoffResult> {
  const days = ctx.timeRangeDays && ctx.timeRangeDays > 0 ? ctx.timeRangeDays : 7;
  const body = {
    instruction,
    ...(title ? { title } : {}),
    context: {
      domain: ctx.domain,
      resource_ids: ctx.resourceIds ?? [],
      time_range: { kind: 'last_days', days },
      selection: { route: ctx.route, ...(ctx.selection ?? {}) },
    },
    constraints: {
      allow_external_send: false,
      allow_purchase: false,
      allow_listing: false,
      forbidden_actions: ['external_send', 'purchase', 'listing_publish'],
    },
    budget: { max_steps: 12, max_wall_seconds: 300, max_credits: 3, max_tool_calls: 40 },
    expected_artifacts: artifacts,
    idempotency_key: newIdempotencyKey(),
  };
  const viaThreads = await createViaThreads(body);
  if (viaThreads) return viaThreads;
  const created = await createAgentTask({
    instruction,
    context: body.context,
    constraints: body.constraints,
    budget: body.budget,
    expected_artifacts: artifacts,
    idempotency_key: body.idempotency_key,
  });
  if (!created.run_id) throw new ApiError('任务受理回执缺少运行编号');
  return { runId: created.run_id, threadId: created.task_id, taskId: created.task_id, via: 'tasks' };
}

/** 交接后跳转：有 run 进运行现场（线程首轮现场），只有 thread 进工作台线程视图。 */
export function openHandoffResult(result: HandoffResult): void {
  if (result.runId) openRunDeepLink(result.runId);
  else if (result.threadId) openThreadDeepLink(result.threadId);
  else openRouteDeepLink('agent');
}

// ---------------- 域作用域汇总（待我处理 + 成果回落，同源） ----------------

export interface DomainArtifactEntry {
  runId: string;
  goal: string;
  artifact: AgentArtifact;
}

export interface DomainAgentSummary {
  /** 本域等待补充的运行（workspace.waiting_input 域过滤）。 */
  waitingInput: AgentRunListItem[];
  /** 本域等待批准的运行（workspace.waiting_approval 域过滤）。 */
  waitingApproval: AgentRunListItem[];
  /** 本域已交付运行（workspace.delivered 域过滤）。 */
  delivered: AgentRunListItem[];
  /** 本域最近成果（delivered 运行的产物，按域 kind 优先过滤）。 */
  artifacts: DomainArtifactEntry[];
  /** 全局等待数（不分域，与导航角标的 Agent 部分同口径）。 */
  globalWaiting: number;
}

export async function loadDomainAgentSummary(domain: string): Promise<DomainAgentSummary> {
  const ws = await getWorkspace();
  const scoped = (items: AgentRunListItem[]) => items.filter((item) => runMatchesDomain(item.domain, domain));
  const delivered = scoped(ws.delivered);
  const kinds = ARTIFACT_KINDS_BY_DOMAIN[domain] ?? [];
  const artifacts: DomainArtifactEntry[] = [];
  for (const run of delivered.slice(0, 6)) {
    try {
      const result = await listArtifacts(run.run_id);
      for (const artifact of result.items) {
        if (!kinds.length || kinds.includes(artifact.kind)) {
          artifacts.push({ runId: run.run_id, goal: run.goal, artifact });
        }
      }
    } catch {
      // 单个运行产物拉取失败不阻塞其余成果（与成果中心同口径）。
    }
  }
  // 域 kind 过滤后为空但确有交付产物时，回退展示全部 kind，避免「有成果却看不见」。
  if (!artifacts.length && kinds.length && delivered.length) {
    for (const run of delivered.slice(0, 3)) {
      try {
        const result = await listArtifacts(run.run_id);
        for (const artifact of result.items) artifacts.push({ runId: run.run_id, goal: run.goal, artifact });
      } catch { /* 同上 */ }
    }
  }
  artifacts.sort((a, b) => String(b.artifact.updated_at ?? b.artifact.created_at ?? '').localeCompare(String(a.artifact.updated_at ?? a.artifact.created_at ?? '')));
  return {
    waitingInput: scoped(ws.waiting_input),
    waitingApproval: scoped(ws.waiting_approval),
    delivered,
    artifacts: artifacts.slice(0, 6),
    globalWaiting: ws.waiting_input.length + ws.waiting_approval.length,
  };
}

export function handoffErrorText(error: unknown): string {
  return friendlyError(error, 'Agent 服务暂不可用，请稍后重试');
}

export { PENDING_CHANGED_EVENT };
