import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bot, ChevronDown, ChevronLeft, ChevronRight, CircleAlert, Clock3, Coins, FileOutput,
  GitBranch, History, ListChecks, Pause, Play, Radio, RefreshCw, RotateCcw, StepBack,
  StepForward, Users, Wrench,
} from 'lucide-react';
import { api, friendlyError } from '../api';
import { teamFetch, TeamFetchError } from '../api';
import RunningTasks from './RunningTasks';
import { AGENT_LABELS } from '../types';
import type { RunListItem } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Slider } from '@/components/ui/slider';
import { cn } from '@/lib/utils';
import {
  DescriptionList, EmptyState, ErrorState, LoadingState, MetricCard, PageShell,
  SectionCard, StatusBadge, fmtTime, money,
} from './shared';
import AnalysisStudio from './AnalysisStudio';
import KnowledgePanel from './KnowledgePanel';
import MyRuns from './MyRuns';
import TaskCenter from './taskcenter/TaskCenter';
import OfficePack from './OfficePack';
import { openAdmin } from '../auth';
import { openApprovalsPage, openRunDeepLink, openWorkbenchFilter } from './agentHandoff';
import type { AnalysisSeed } from '../App';

// ============================================================
// Agent 团队中心（domain-team-center-ui）
// 一等域页面：团队总览 / 协作流水线 / 协作图 / 运行回放 /
// 深度分析（既有组件插槽）/ 知识库（既有组件插槽）/ 我的运行（既有组件插槽）。
// 数据来自后端团队接口（/api/team/*）；接口未就绪时真实空状态 + 明示，
// 不造假数据。组件内 fetch 封装（参考 AnalysisStudio 的 chainFetch 写法），
// 错误统一经 friendlyError，原始异常（状态码/路径/堆栈）只进控制台。
// ============================================================

export type TeamTabKey = 'overview' | 'tasks' | 'office' | 'approvals' | 'pipelines' | 'graph' | 'replay' | 'analysis' | 'knowledge' | 'runs';

export interface TeamCenterProps {
  market: string;
  /** 深度分析插槽种子；协调者接线时传入 App 的 analysisSeed。 */
  analysisSeed?: AnalysisSeed;
  onSelection?: (keyword: string, market?: string, budget?: number) => void;
  onListing?: (category: string, market?: string, budget?: number, autoStart?: boolean) => void;
  /** 我的运行插槽「去深度分析」回调；协调者接线时传入 App 的 goAnalysis。 */
  onAnalysis?: (question: string) => void;
  /** 驻场卡跳转时传入：直达对应 Tab。 */
  initialTab?: TeamTabKey;
  /** 驻场卡跳转时传入：自动打开该 Agent 工作台。 */
  initialAgentId?: string;
  /** 直达运行回放并选中该运行。 */
  initialRunId?: string;
  /** 跨域导航（如我的运行「去今日行动」）；协调者接线时传入 navigate。 */
  onNavigate?: (route: string) => void;
  /** 进入统一运行现场（Agent-first 深链）。 */
  onOpenRun?: (runId: string) => void;
}

// 定版降级：本页为辅助页，一级 Tab 只留知识库与办公能力包（数据/工具面）；
// 其余 Tab 为兼容旧入口——功能已迁往工作台或管理端，旧视图保留在迁移面板后，
// 深链（initialTab）继续可用，退役时间表见 docs/module-fusion-review.md。
const PRIMARY_TABS: { key: TeamTabKey; label: string }[] = [
  { key: 'knowledge', label: '知识库' },
  { key: 'office', label: '办公能力包' },
];

// 批 5 O7 归位清单（呈现层已收敛：下列均为「兼容旧入口（已迁移）」，逐项点开为
// MigrationPanel 指明去向，不再承载独立功能）：
// overview 团队总览→Agent 工作台边栏；tasks 任务→工作台；approvals 审批→审批中心；
// pipelines 流水线→工作台；graph 协作图→工作台；replay 回放→工作台 Lab；
// analysis 分析→经营复盘；runs 运行→Agent 运行。结论：全部保留深链、功能已归位，不新增一级导航。
const LEGACY_TABS: { key: TeamTabKey; label: string }[] = [
  { key: 'overview', label: '团队总览' },
  { key: 'tasks', label: '任务中心' },
  { key: 'approvals', label: '待批准集合' },
  { key: 'pipelines', label: '协作流水线' },
  { key: 'graph', label: '协作图' },
  { key: 'replay', label: '运行回放' },
  { key: 'analysis', label: '深度分析' },
  { key: 'runs', label: '我的运行' },
];

/** 迁移面板：说明旧视图的新家并给出直达按钮；旧内容可展开保留（页面保留、不 404）。 */
function MigrationPanel({
  title, description, actions, legacyLabel, defaultOpen = false, children,
}: {
  title: string;
  description: string;
  actions: { label: string; onClick: () => void; primary?: boolean }[];
  legacyLabel?: string;
  /** 分析历史/历史运行等保留面默认展开（深链种子与回填查询不被折叠挡住）。 */
  defaultOpen?: boolean;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-primary/20 bg-primary/3 p-3.5" role="status">
        <p className="text-sm font-medium">{title}已迁移</p>
        <p className="mt-1 text-sm leading-6 text-muted-foreground">{description}</p>
        <div className="mt-2.5 flex flex-wrap gap-2">
          {actions.map((action) => (
            <Button key={action.label} size="sm" variant={action.primary ? 'default' : 'outline'} onClick={action.onClick}>
              {action.label} →
            </Button>
          ))}
          {children && (
            <Button size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
              {open ? '收起旧视图' : (legacyLabel ?? '仍查看旧视图')}
            </Button>
          )}
        </div>
      </div>
      {children && open && children}
    </div>
  );
}

// ---------------- 组件内 fetch 封装（不改 api.ts） ----------------



const isNotReady = (error: unknown): boolean => error instanceof TeamFetchError && error.status === 404;

// ---------------- 归一化工具（防御式，容忍别名字段与缺失） ----------------

type Raw = Record<string, unknown>;
const asRaw = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {});
const asStr = (v: unknown, d = ''): string => (typeof v === 'string' ? v : typeof v === 'number' || typeof v === 'boolean' ? String(v) : d);
const asNumOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const firstNum = (...vs: unknown[]): number | null => { for (const v of vs) { const n = asNumOrNull(v); if (n != null) return n; } return null; };
const firstStr = (...vs: unknown[]): string => { for (const v of vs) { const s = asStr(v); if (s) return s; } return ''; };
const listOf = (raw: Raw, ...keys: string[]): Raw[] => {
  for (const key of keys) {
    if (Array.isArray(raw[key])) return raw[key] as Raw[];
  }
  return [];
};

export const DOMAIN_LABELS: Record<string, string> = {
  today: '今日运营', products: '商品中心', product: '商品中心', selection: '选品决策',
  listing: '上架物料', orders: '交易中心', order: '交易中心', inventory: '库存履约',
  customers: '客户中心', customer: '客户中心', marketing: '营销中心', support: '客服处理',
  hotspots: '市场洞察', hotspot: '市场洞察', market: '市场洞察', review: '数据分析',
  data: '数据分析', analysis: '深度分析', knowledge: '知识库', brand: '品牌分析',
  trend: '趋势分析', report: '经营报告', supervisor: '总控调度', team: 'Agent 团队',
};
const domainLabel = (d: string): string => DOMAIN_LABELS[d] ?? d;

const AGENT_STATUS_META: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted' }> = {
  running: { label: '运行中', variant: 'info' },
  busy: { label: '忙碌中', variant: 'info' },
  working: { label: '工作中', variant: 'info' },
  online: { label: '在岗', variant: 'success' },
  active: { label: '在岗', variant: 'success' },
  idle: { label: '空闲', variant: 'muted' },
  offline: { label: '离线', variant: 'muted' },
  awaiting_approval: { label: '待审批', variant: 'warning' },
  pending_approval: { label: '待审批', variant: 'warning' },
  completed: { label: '已完成', variant: 'success' },
  done: { label: '已完成', variant: 'success' },
  failed: { label: '异常', variant: 'danger' },
  error: { label: '异常', variant: 'danger' },
  blocked: { label: '已阻断', variant: 'danger' },
};
function AgentStatusBadge({ status }: { status: string }) {
  const meta = AGENT_STATUS_META[status] ?? { label: status || '未知', variant: 'muted' as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

function fmtDuration(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60000)}m ${Math.round((ms % 60000) / 1000)}s`;
}

function fmtCost(cny: number | null, usd: number | null): string {
  if (cny != null) return money(cny);
  if (usd != null) return `$${usd.toFixed(4)}`;
  return '—';
}

function payloadText(v: unknown): string {
  if (v == null) return '';
  if (typeof v === 'string') return v;
  try {
    return JSON.stringify(v, null, 2);
  } catch {
    return String(v);
  }
}

// ---------------- 团队总览 ----------------

interface TeamAgent {
  id: string;
  name: string;
  label: string;
  role: string;
  responsibility: string;
  domains: string[];
  status: string;
  todayOutputs: number | null;
  pendingApprovals: number | null;
  currentAction: string;
  lastOutput: string;
  todayCostCny: number | null;
}

interface TeamOverview {
  agents: TeamAgent[];
  onlineAgents: number | null;
  todayCompleted: number | null;
  pendingApprovals: number | null;
  todayCostCny: number | null;
  todayCostUsd: number | null;
}

function normalizeAgent(raw: Raw, idx: number): TeamAgent {
  const name = firstStr(raw.name, raw.agent, raw.agent_name, raw.id, raw.agent_id);
  const domainsRaw = raw.domains ?? raw.responsible_domains ?? raw.domain ?? raw.responsible_domain;
  const domains = Array.isArray(domainsRaw) ? domainsRaw.map((d) => asStr(d)).filter(Boolean) : asStr(domainsRaw) ? [asStr(domainsRaw)] : [];
  const lastOutputRaw = raw.last_output ?? raw.latest_output ?? raw.recent_output;
  const lastOutput = typeof lastOutputRaw === 'string' ? lastOutputRaw : firstStr(asRaw(lastOutputRaw).title, asRaw(lastOutputRaw).summary, asRaw(lastOutputRaw).name);
  return {
    id: firstStr(raw.id, raw.agent_id, name) || `agent-${idx + 1}`,
    name: name || `Agent ${idx + 1}`,
    label: firstStr(raw.label, raw.display_name, raw.title, AGENT_LABELS[name] ?? ''),
    role: firstStr(raw.role, raw.role_name, raw.title),
    responsibility: firstStr(raw.responsibility, raw.duty, raw.description, raw.responsibilities, raw.summary),
    domains,
    // 后端 status 为对象 { state, ... }：取 state，避免把对象渲染成 [object Object]。
    status: firstStr(asRaw(raw.status).state, typeof raw.status === 'string' ? raw.status : '', raw.state, 'idle'),
    todayOutputs: firstNum(raw.today_outputs, raw.outputs_today, raw.today_output_count, raw.output_count_today, raw.today_completed),
    pendingApprovals: firstNum(raw.pending_approvals, raw.pending_count, raw.pending_approval_count, raw.awaiting_approval),
    currentAction: firstStr(raw.current_action, raw.doing, raw.current_task, raw.now_doing),
    lastOutput,
    // 后端 cost_today 为对象 { cost_cny, ... }：取嵌套值。
    todayCostCny: firstNum(raw.today_cost_cny, raw.cost_today_cny, raw.cost_cny, asRaw(raw.cost_today).cost_cny),
  };
}

function normalizeOverview(rawIn: unknown): TeamOverview {
  const raw = asRaw(rawIn);
  const agents = listOf(raw, 'agents', 'items', 'team', 'members').map(normalizeAgent);
  const summary = asRaw(raw.summary ?? raw.totals ?? raw.stats);
  const onlineFromAgents = agents.length ? agents.filter((a) => ['running', 'busy', 'working', 'online', 'active'].includes(a.status)).length : null;
  const pendingFromAgents = agents.length && agents.every((a) => a.pendingApprovals != null)
    ? agents.reduce((sum, a) => sum + (a.pendingApprovals ?? 0), 0)
    : null;
  return {
    agents,
    onlineAgents: firstNum(summary.online_agents, summary.active_agents, summary.on_duty, summary.online, raw.online_agents) ?? onlineFromAgents,
    todayCompleted: firstNum(summary.today_completed, summary.completed_today, summary.today_outputs, summary.completed, raw.today_completed),
    pendingApprovals: firstNum(summary.pending_approvals, summary.pending_approval_count, summary.awaiting_approval, raw.pending_approvals) ?? pendingFromAgents,
    todayCostCny: firstNum(summary.today_cost_cny, summary.cost_today_cny, summary.total_cost_cny, raw.today_cost_cny),
    todayCostUsd: firstNum(summary.today_cost_usd, summary.cost_today_usd, summary.total_cost_usd),
  };
}

interface SupervisorTodo {
  id: string;
  title: string;
  agent: string;
  priority: string;
  status: string;
  createdAt: string;
  detail: string;
}

function normalizeTodos(rawIn: unknown): SupervisorTodo[] {
  const raw = asRaw(rawIn);
  const list = Array.isArray(rawIn) ? (rawIn as Raw[]) : listOf(raw, 'todos', 'items', 'pending');
  return list.map((t, i) => ({
    id: firstStr(t.id, t.todo_id) || `todo-${i + 1}`,
    title: firstStr(t.title, t.summary, t.action, '待办事项'),
    agent: firstStr(t.agent, t.agent_name, t.owner),
    priority: firstStr(t.priority, '中'),
    status: firstStr(t.status, 'pending'),
    createdAt: firstStr(t.created_at, t.ts, t.time),
    detail: firstStr(t.detail, t.description, t.reason),
  }));
}

interface TeamChannel {
  id: string;
  label: string;
  status: string;
  configured: boolean | null;
}

function normalizeChannels(rawIn: unknown): TeamChannel[] {
  const raw = asRaw(rawIn);
  const list = Array.isArray(rawIn) ? (rawIn as Raw[]) : listOf(raw, 'channels', 'items');
  return list.map((c, i) => ({
    id: firstStr(c.id, c.platform, c.name) || `channel-${i + 1}`,
    label: firstStr(c.label, c.name, c.platform, '通知频道'),
    status: firstStr(c.status, c.state, c.configured === true ? 'connected' : 'not_configured'),
    configured: typeof c.configured === 'boolean' ? c.configured : null,
  }));
}

function NotReadyState({ what, onRetry }: { what: string; onRetry: () => void }) {
  return (
    <EmptyState
      title={`${what}暂时不可用`}
      description="该数据暂时不可用，恢复后这里会显示真实数据；当前不会用演示数字填充。"
      action={{ label: '重新加载', onClick: onRetry, icon: <RefreshCw className="h-4 w-4" /> }}
    />
  );
}

interface OverviewData {
  overview: TeamOverview | null;
  todos: SupervisorTodo[] | null;
  channels: TeamChannel[] | null;
  sideNote: string;
  notReady: boolean;
}

/** 总览主拉取；侧栏数据（待办/频道）失败不阻塞总览，降级明示（原口径）。 */
async function fetchTeamOverview(): Promise<OverviewData> {
  let overview: TeamOverview;
  try {
    overview = normalizeOverview(await teamFetch<unknown>('/api/team/overview'));
  } catch (err) {
    if (isNotReady(err)) {
      return { overview: null, todos: null, channels: null, sideNote: '', notReady: true };
    }
    throw err;
  }
  const notes: string[] = [];
  let todos: SupervisorTodo[] | null = null;
  try {
    todos = normalizeTodos(await teamFetch<unknown>('/api/team/supervisor/todos'));
  } catch (err) {
    console.warn('[team] supervisor todos unavailable:', err);
    notes.push(isNotReady(err) ? 'Supervisor 待办汇总暂时不可用' : 'Supervisor 待办暂时加载失败');
  }
  let channels: TeamChannel[] | null = null;
  try {
    channels = normalizeChannels(await teamFetch<unknown>('/api/team/channels'));
  } catch (err) {
    console.warn('[team] channels unavailable:', err);
    notes.push(isNotReady(err) ? '通知频道状态暂时不可用' : '通知频道状态暂时加载失败');
  }
  return { overview, todos, channels, sideNote: notes.join('；'), notReady: false };
}

function OverviewTab({ onOpenWorkbench, onOpenRun }: { onOpenWorkbench: (agent: TeamAgent) => void; onOpenRun?: (runId: string) => void }) {
  const queryClient = useQueryClient();
  const overviewQuery = useQuery({ queryKey: ['team', 'overview'], queryFn: fetchTeamOverview });
  const overview = overviewQuery.data?.overview ?? null;
  const todos = overviewQuery.data?.todos ?? null;
  const channels = overviewQuery.data?.channels ?? null;
  const sideNote = overviewQuery.data?.sideNote ?? '';
  const notReady = overviewQuery.data?.notReady ?? false;
  const loading = overviewQuery.isPending;
  const error = overviewQuery.isError ? friendlyError(overviewQuery.error, '团队总览加载失败，请稍后重试') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['team', 'overview'] });

  if (loading) return <LoadingState label="正在加载团队总览…" variant="cards" />;
  if (notReady) return <NotReadyState what="团队总览" onRetry={() => void load()} />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;
  if (!overview) return null;

  return (
    <div className="space-y-4">
      <RunningTasks onOpenRun={onOpenRun} />
      <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard title="在岗 Agent" value={overview.onlineAgents ?? '—'} suffix={overview.agents.length ? `/ ${overview.agents.length}` : undefined} hint="运行中或在岗状态的 Agent 数" icon={<Users />} />
        <MetricCard title="今日完成" value={overview.todayCompleted ?? '—'} hint="团队今日完成的任务/产出数" icon={<ListChecks />} tone="success" />
        <MetricCard title="待批准" value={overview.pendingApprovals ?? '—'} hint="等待你批准的事项总数" icon={<CircleAlert />} tone={overview.pendingApprovals ? 'warning' : 'default'} />
        <MetricCard title="今日成本" value={fmtCost(overview.todayCostCny, overview.todayCostUsd)} hint="团队今日模型调用成本归集" icon={<Coins />} />
      </div>

      {channels && channels.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="inline-flex items-center gap-1.5 text-muted-foreground"><Radio className="h-4 w-4" /> 通知频道</span>
          {channels.map((channel) => (
            <Badge key={channel.id} variant={channel.status === 'connected' || channel.configured ? 'success' : channel.status === 'failed' ? 'danger' : 'warning'}>
              {channel.label}：{channel.status === 'connected' || channel.configured ? '已连接' : channel.status === 'failed' ? '连接失败' : '待配置'}
            </Badge>
          ))}
        </div>
      )}

      <div className="grid gap-5 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <SectionCard
            title="Agent 团队"
            description="点击任意 Agent 进入其工作台，查看工作记录、产出物、待批准事项与成本归集。"
            extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}
          >
            {overview.agents.length === 0 ? (
              <EmptyState title="暂无 Agent 数据" description="当前没有可展示的 Agent。团队运行产生数据后，这里会逐卡展示每个 Agent 的状态与产出。" compact />
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                {overview.agents.map((agent) => (
                  <Card
                    key={agent.id}
                    className="cursor-pointer transition-shadow hover:shadow-md focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                    role="button"
                    tabIndex={0}
                    aria-label={`打开 ${agent.name} 工作台`}
                    onClick={() => onOpenWorkbench(agent)}
                    onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onOpenWorkbench(agent); } }}
                  >
                    <CardContent className="space-y-2.5 p-4">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-info-subtle text-accent-foreground"><Bot className="h-5 w-5" /></span>
                          <div className="min-w-0">
                            <p className="truncate font-semibold">{agent.label ? `${agent.name} · ${agent.label}` : agent.name}</p>
                            <p className="truncate text-xs text-muted-foreground">{agent.role || '团队成员'}</p>
                          </div>
                        </div>
                        <AgentStatusBadge status={agent.status} />
                      </div>
                      {agent.responsibility && <p className="line-clamp-2 text-sm leading-5 text-muted-foreground">{agent.responsibility}</p>}
                      {agent.domains.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {agent.domains.map((d) => <Badge key={d} variant="secondary">{domainLabel(d)}</Badge>)}
                        </div>
                      )}
                      {agent.currentAction && (
                        <p className="flex items-start gap-1.5 text-xs leading-5 text-accent-foreground"><Clock3 className="mt-0.5 h-3.5 w-3.5 shrink-0" /> 正在：{agent.currentAction}</p>
                      )}
                      <div className="grid grid-cols-3 gap-2 border-t pt-2.5 text-center">
                        <div><p className="text-base font-semibold tabular-nums">{agent.todayOutputs ?? '—'}</p><p className="text-xs text-muted-foreground">今日产出</p></div>
                        <div><p className={cn('text-base font-semibold tabular-nums', agent.pendingApprovals ? 'text-warning' : undefined)}>{agent.pendingApprovals ?? '—'}</p><p className="text-xs text-muted-foreground">待批准</p></div>
                        <div><p className="text-base font-semibold tabular-nums">{agent.todayCostCny != null ? money(agent.todayCostCny) : '—'}</p><p className="text-xs text-muted-foreground">今日成本</p></div>
                      </div>
                      {agent.lastOutput && <p className="truncate text-xs text-muted-foreground">最近产出：{agent.lastOutput}</p>}
                      <p className="text-xs font-medium text-primary">进入工作台 →</p>
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </SectionCard>
        </div>

        <SectionCard title="Supervisor 待办" description="总控汇总的待处理事项；批准动作在对应业务页面完成。">
          {sideNote && (
            <Alert className="mb-3">
              <CircleAlert className="h-4 w-4" />
              <AlertTitle>部分数据暂不可用</AlertTitle>
              <AlertDescription>{sideNote}。总览其余数据不受影响。</AlertDescription>
            </Alert>
          )}
          {todos === null ? (
            <EmptyState title="待办暂不可用" description="待办汇总恢复后，这里会汇总全团队等待你处理的事项。" compact />
          ) : todos.length === 0 ? (
            <EmptyState title="暂无待办" description="当前没有等待处理的团队事项。新的待批准事项产生后会出现在这里。" compact />
          ) : (
            <ul className="space-y-2">
              {todos.map((todo) => (
                <li key={todo.id} className="rounded-xl border p-4">
                  <div className="flex items-start justify-between gap-2">
                    <p className="min-w-0 text-sm font-medium leading-5">{todo.title}</p>
                    <Badge variant={todo.priority === '高' || todo.priority === 'high' ? 'danger' : todo.priority === '低' || todo.priority === 'low' ? 'muted' : 'warning'}>{todo.priority === 'high' ? '高' : todo.priority === 'low' ? '低' : todo.priority}</Badge>
                  </div>
                  {todo.detail && <p className="mt-1 text-xs leading-5 text-muted-foreground">{todo.detail}</p>}
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    {todo.agent && <Badge variant="outline">{AGENT_LABELS[todo.agent] ? `${todo.agent} · ${AGENT_LABELS[todo.agent]}` : todo.agent}</Badge>}
                    <StatusBadge status={todo.status} />
                    {todo.createdAt && <span>{fmtTime(todo.createdAt)}</span>}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </SectionCard>
      </div>
    </div>
  );
}

// ---------------- 单 Agent 工作台抽屉 ----------------

interface WorkRecord { id: string; action: string; status: string; createdAt: string; detail: string; durationMs: number | null }
interface ArtifactItem { id: string; title: string; kind: string; createdAt: string; summary: string }
interface PendingItem { id: string; title: string; kind: string; createdAt: string; detail: string }
interface AgentRunItem { id: string; goal: string; status: string; createdAt: string }
interface CostBucket { label: string; costCny: number | null; costUsd: number | null; calls: number | null }
interface Workbench {
  agent: TeamAgent | null;
  records: WorkRecord[];
  artifacts: ArtifactItem[];
  pending: PendingItem[];
  runs: AgentRunItem[];
  costTotalCny: number | null;
  costTotalUsd: number | null;
  costBuckets: CostBucket[];
}

function normalizeWorkbench(rawIn: unknown, fallback: TeamAgent): Workbench {
  const raw = asRaw(rawIn);
  const agentRaw = asRaw(raw.agent ?? raw.profile);
  const merged = Object.keys(agentRaw).length ? normalizeAgent({ ...fallback, ...agentRaw } as unknown as Raw, 0) : fallback;
  // 工作台档案缺字段时回填总览卡片已知值，不把已知数值丢成「—」。
  const agent: TeamAgent = {
    ...merged,
    id: merged.id || fallback.id,
    name: merged.name || fallback.name,
    label: merged.label || fallback.label,
    role: merged.role || fallback.role,
    responsibility: merged.responsibility || fallback.responsibility,
    domains: merged.domains.length ? merged.domains : fallback.domains,
    todayOutputs: merged.todayOutputs ?? fallback.todayOutputs,
    pendingApprovals: merged.pendingApprovals ?? fallback.pendingApprovals,
    currentAction: merged.currentAction || fallback.currentAction,
    lastOutput: merged.lastOutput || fallback.lastOutput,
    todayCostCny: merged.todayCostCny ?? fallback.todayCostCny,
  };
  const records = listOf(raw, 'work_records', 'records', 'activities', 'work_log', 'history').map((r, i) => ({
    id: firstStr(r.id) || `rec-${i + 1}`,
    action: firstStr(r.action, r.title, r.summary, '工作记录'),
    status: firstStr(r.status, 'completed'),
    createdAt: firstStr(r.created_at, r.ts, r.time, r.finished_at, r.started_at),
    detail: firstStr(r.detail, r.conclusion, r.description, r.evidence),
    durationMs: firstNum(r.duration_ms, r.duration),
  }));
  const artifacts = listOf(raw, 'artifacts', 'outputs', 'deliverables', 'products').map((a, i) => ({
    id: firstStr(a.id, a.artifact_id) || `art-${i + 1}`,
    title: firstStr(a.title, a.name, '产出物'),
    kind: firstStr(a.kind, a.type, a.category),
    createdAt: firstStr(a.created_at, a.ts, a.time),
    summary: firstStr(a.summary, a.detail, a.description, a.markdown, a.content),
  }));
  const pending = listOf(raw, 'pending_approvals', 'pending', 'approvals', 'pending_items').map((p, i) => ({
    id: firstStr(p.id, p.ref_id) || `pen-${i + 1}`,
    title: firstStr(p.title, p.summary, p.action, '待批准事项'),
    kind: firstStr(p.kind, p.type),
    createdAt: firstStr(p.created_at, p.ts, p.time),
    detail: firstStr(p.detail, p.description, p.reason),
  }));
  const runs = listOf(raw, 'runs', 'history_runs', 'recent_runs').map((r, i) => ({
    id: firstStr(r.run_id, r.id) || `run-${i + 1}`,
    goal: firstStr(r.goal, r.title, r.question, '团队运行'),
    status: firstStr(r.status, 'completed'),
    createdAt: firstStr(r.created_at, r.ts),
  }));
  const costsRaw = asRaw(raw.costs ?? raw.cost_summary ?? raw.cost);
  const bucketList = (v: unknown, prefix: string): CostBucket[] => {
    if (Array.isArray(v)) {
      return (v as Raw[]).map((b, i) => ({
        label: firstStr(b.label, b.model, b.date, b.key, b.name) || `${prefix} ${i + 1}`,
        costCny: firstNum(b.cost_cny, b.total_cny, b.cny),
        costUsd: firstNum(b.cost_usd, b.total_usd, b.usd),
        calls: firstNum(b.calls, b.call_count, b.count),
      }));
    }
    if (v && typeof v === 'object') {
      return Object.entries(v as Raw).map(([label, b]) => {
        const bucket = asRaw(b);
        return {
          label,
          costCny: firstNum(bucket.cost_cny, bucket.total_cny),
          costUsd: firstNum(bucket.cost_usd, bucket.total_usd),
          calls: firstNum(bucket.calls, bucket.call_count, bucket.count),
        };
      });
    }
    return [];
  };
  const byModel = bucketList(costsRaw.by_model ?? raw.cost_by_model, '模型');
  const byDay = bucketList(costsRaw.by_day ?? raw.cost_by_day, '日期');
  return {
    agent,
    records,
    artifacts,
    pending,
    runs,
    costTotalCny: firstNum(costsRaw.total_cny, costsRaw.cost_cny, asRaw(costsRaw.total).cost_cny, raw.cost_total_cny, agent.todayCostCny),
    costTotalUsd: firstNum(costsRaw.total_usd, costsRaw.cost_usd, asRaw(costsRaw.total).cost_usd),
    costBuckets: [...byModel, ...byDay],
  };
}

function WorkbenchSection({ title, icon, children }: { title: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><span className="text-muted-foreground [&_svg]:h-4 [&_svg]:w-4">{icon}</span>{title}</h3>
      {children}
    </section>
  );
}

function AgentWorkbench({
  agent,
  open,
  onOpenChange,
  onReplayRun,
}: {
  agent: TeamAgent | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onReplayRun: (runId: string) => void;
}) {
  const [expandedArtifact, setExpandedArtifact] = useState('');
  const queryClient = useQueryClient();

  const benchQuery = useQuery({
    queryKey: ['team', 'workbench', agent?.id],
    queryFn: async (): Promise<{ bench: Workbench | null; notReady: boolean }> => {
      if (!agent) return { bench: null, notReady: false };
      try {
        const raw = await teamFetch<unknown>(`/api/team/agents/${encodeURIComponent(agent.id)}/workbench`);
        return { bench: normalizeWorkbench(raw, agent), notReady: false };
      } catch (err) {
        if (isNotReady(err)) return { bench: null, notReady: true };
        throw err;
      }
    },
    enabled: open && !!agent,
  });
  const bench = benchQuery.data?.bench ?? null;
  const notReady = benchQuery.data?.notReady ?? false;
  const loading = open && !!agent && benchQuery.isPending;
  const error = benchQuery.isError ? friendlyError(benchQuery.error, '工作台加载失败，请稍后重试') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['team', 'workbench'] });

  const shown = bench?.agent ?? agent;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="flex flex-wrap items-center gap-2 pr-8">
            <Bot className="h-5 w-5 text-accent-foreground" />
            {shown ? `${shown.name}${shown.label ? ` · ${shown.label}` : ''} 工作台` : 'Agent 工作台'}
            {shown && <AgentStatusBadge status={shown.status} />}
          </SheetTitle>
          <SheetDescription>
            {shown?.responsibility || '该 Agent 的工作记录、产出物、待批准事项、历史运行与成本归集。'}
          </SheetDescription>
        </SheetHeader>

        <div className="mt-5 space-y-6">
          {shown && (
            <DescriptionList
              columns={2}
              items={[
                { label: '角色', value: shown.role || '团队成员' },
                { label: '负责域', value: shown.domains.length ? shown.domains.map(domainLabel).join('、') : '—' },
                { label: '今日产出', value: shown.todayOutputs ?? '—' },
                { label: '待批准', value: shown.pendingApprovals ?? '—' },
                ...(shown.currentAction ? [{ label: '正在做', value: shown.currentAction, span: true }] : []),
              ]}
            />
          )}

          {loading ? (
            <LoadingState label="正在加载工作台…" variant="list" />
          ) : notReady ? (
            <NotReadyState what="Agent 工作台" onRetry={() => void load()} />
          ) : error ? (
            <ErrorState text={error} onRetry={() => void load()} />
          ) : bench ? (
            <>
              <WorkbenchSection title={`工作记录（${bench.records.length}）`} icon={<History />}>
                {bench.records.length === 0 ? (
                  <EmptyState title="暂无工作记录" description="该 Agent 完成任务后，工作记录会出现在这里。" compact />
                ) : (
                  <ol className="relative space-y-3 border-l pl-4">
                    {bench.records.map((record) => (
                      <li key={record.id} className="relative">
                        <span className="absolute left-[-21px] top-1.5 h-2.5 w-2.5 rounded-full bg-primary" />
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-sm font-medium">{record.action}</p>
                          <StatusBadge status={record.status} />
                          {record.durationMs != null && <span className="text-xs text-muted-foreground">{fmtDuration(record.durationMs)}</span>}
                          {record.createdAt && <span className="text-xs text-muted-foreground">{fmtTime(record.createdAt)}</span>}
                        </div>
                        {record.detail && <p className="mt-1 text-sm leading-6 text-muted-foreground">{record.detail}</p>}
                      </li>
                    ))}
                  </ol>
                )}
              </WorkbenchSection>

              <WorkbenchSection title={`产出物（${bench.artifacts.length}）`} icon={<FileOutput />}>
                {bench.artifacts.length === 0 ? (
                  <EmptyState title="暂无产出物" description="该 Agent 的报告、物料与结论产出会出现在这里。" compact />
                ) : (
                  <ul className="space-y-2">
                    {bench.artifacts.map((artifact) => (
                      <li key={artifact.id} className="rounded-xl border p-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-sm font-medium">{artifact.title}</p>
                          {artifact.kind && <Badge variant="secondary">{artifact.kind}</Badge>}
                          {artifact.createdAt && <span className="text-xs text-muted-foreground">{fmtTime(artifact.createdAt)}</span>}
                          {artifact.summary && (
                            <Button variant="ghost" size="sm" className="ml-auto h-7" onClick={() => setExpandedArtifact(expandedArtifact === artifact.id ? '' : artifact.id)}>
                              {expandedArtifact === artifact.id ? <ChevronDown /> : <ChevronRight />} {expandedArtifact === artifact.id ? '收起' : '查看摘要'}
                            </Button>
                          )}
                        </div>
                        {expandedArtifact === artifact.id && artifact.summary && (
                          <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs leading-5 text-foreground">{artifact.summary}</pre>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </WorkbenchSection>

              <WorkbenchSection title={`待批准事项（${bench.pending.length}）`} icon={<CircleAlert />}>
                {bench.pending.length === 0 ? (
                  <EmptyState title="暂无待批准事项" description="该 Agent 当前没有等待你批准的动作。" compact />
                ) : (
                  <ul className="space-y-2">
                    {bench.pending.map((item) => (
                      <li key={item.id} className="rounded-lg border border-warning-border bg-warning-subtle/60 p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-sm font-medium">{item.title}</p>
                          {item.kind && <Badge variant="warning">{item.kind}</Badge>}
                          {item.createdAt && <span className="text-xs text-muted-foreground">{fmtTime(item.createdAt)}</span>}
                        </div>
                        {item.detail && <p className="mt-1 text-sm leading-6 text-muted-foreground">{item.detail}</p>}
                        <p className="mt-1 text-xs text-muted-foreground">批准或拒绝请到今日行动的待办队列处理。</p>
                      </li>
                    ))}
                  </ul>
                )}
              </WorkbenchSection>

              <WorkbenchSection title={`历史运行（${bench.runs.length}）`} icon={<Play />}>
                {bench.runs.length === 0 ? (
                  <EmptyState title="暂无历史运行" description="该 Agent 参与的团队运行会出现在这里，可点开回放。" compact />
                ) : (
                  <ul className="space-y-2">
                    {bench.runs.map((run) => (
                      <li key={run.id}>
                        <button
                          type="button"
                          className="flex w-full flex-wrap items-center gap-2 rounded-xl border p-4 text-left transition-colors hover:bg-muted"
                          onClick={() => onReplayRun(run.id)}
                        >
                          <span className="min-w-0 flex-1 truncate text-sm font-medium">{run.goal}</span>
                          <StatusBadge status={run.status} />
                          {run.createdAt && <span className="text-xs text-muted-foreground">{fmtTime(run.createdAt)}</span>}
                          <span className="text-xs font-medium text-primary">回放 →</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </WorkbenchSection>

              <WorkbenchSection title="成本归集" icon={<Coins />}>
                {bench.costTotalCny == null && bench.costTotalUsd == null && bench.costBuckets.length === 0 ? (
                  <EmptyState title="暂无成本数据" description="规则模式或未产生模型调用时没有成本归集；产生调用后这里会按模型/日期汇总。" compact />
                ) : (
                  <div className="space-y-2">
                    <DescriptionList items={[{ label: '成本合计', value: fmtCost(bench.costTotalCny, bench.costTotalUsd) }]} columns={1} />
                    {bench.costBuckets.length > 0 && (
                      <div className="overflow-hidden rounded-lg border">
                        <table className="w-full text-sm">
                          <thead><tr className="bg-muted text-left text-xs text-muted-foreground"><th className="px-3 py-2 font-medium">归集维度</th><th className="px-3 py-2 font-medium">成本</th><th className="px-3 py-2 font-medium">调用数</th></tr></thead>
                          <tbody>
                            {bench.costBuckets.map((bucket, i) => (
                              <tr key={`${bucket.label}-${i}`} className="border-t">
                                <td className="px-3 py-2">{bucket.label}</td>
                                <td className="px-3 py-2 tabular-nums">{fmtCost(bucket.costCny, bucket.costUsd)}</td>
                                <td className="px-3 py-2 tabular-nums">{bucket.calls ?? '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}
              </WorkbenchSection>
            </>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  );
}

// ---------------- 协作流水线 ----------------

interface PipelineStep {
  id: string;
  agent: string;
  action: string;
  status: string;
  durationMs: number | null;
  output: string;
  input: string;
  evidence: string;
}
interface TeamPipeline {
  id: string;
  title: string;
  status: string;
  createdAt: string;
  steps: PipelineStep[];
}

function normalizePipelines(rawIn: unknown): TeamPipeline[] {
  const raw = asRaw(rawIn);
  const list = Array.isArray(rawIn) ? (rawIn as Raw[]) : listOf(raw, 'pipelines', 'items', 'chains');
  return list.map((p, pi) => {
    const stepsRaw = listOf(p, 'steps', 'nodes', 'stages');
    return {
      id: firstStr(p.id, p.pipeline_id, p.run_id) || `pipeline-${pi + 1}`,
      title: firstStr(p.title, p.name, p.goal, p.question, `协作流水线 ${pi + 1}`),
      status: firstStr(p.status, 'running'),
      createdAt: firstStr(p.created_at, p.ts, p.started_at),
      steps: stepsRaw.map((s, si) => ({
        id: firstStr(s.id) || `step-${si + 1}`,
        agent: firstStr(s.agent, s.agent_name, s.node, s.name, 'Agent'),
        action: firstStr(s.action, s.label, s.title, s.task, '执行步骤'),
        status: firstStr(s.status, s.state, 'pending'),
        durationMs: firstNum(s.duration_ms, s.duration),
        output: firstStr(s.output_summary, s.conclusion, s.summary, typeof s.output === 'string' ? s.output : ''),
        input: firstStr(s.input_summary, typeof s.input === 'string' ? s.input : ''),
        evidence: firstStr(s.evidence, s.evidence_ref, s.evidence_summary),
      })),
    };
  });
}

const STEP_STATUS_STYLE: Record<string, { card: string; dot: string }> = {
  completed: { card: 'border-success-border bg-success-subtle/60', dot: 'bg-success' },
  done: { card: 'border-success-border bg-success-subtle/60', dot: 'bg-success' },
  success: { card: 'border-success-border bg-success-subtle/60', dot: 'bg-success' },
  running: { card: 'border-info-border bg-info-subtle shadow-sm', dot: 'bg-primary animate-pulse' },
  awaiting_approval: { card: 'border-warning-border bg-warning-subtle', dot: 'bg-warning' },
  pending_approval: { card: 'border-warning-border bg-warning-subtle', dot: 'bg-warning' },
  failed: { card: 'border-danger-border bg-danger-subtle/60', dot: 'bg-destructive' },
  error: { card: 'border-danger-border bg-danger-subtle/60', dot: 'bg-destructive' },
  blocked: { card: 'border-danger-border bg-danger-subtle/60', dot: 'bg-destructive' },
  pending: { card: 'border-border bg-white', dot: 'bg-muted-foreground/40' },
};

function PipelinesTab() {
  const queryClient = useQueryClient();
  const [expanded, setExpanded] = useState('');

  const pipelinesQuery = useQuery({
    queryKey: ['team', 'pipelines'],
    queryFn: async (): Promise<{ pipelines: TeamPipeline[] | null; notReady: boolean }> => {
      try {
        return { pipelines: normalizePipelines(await teamFetch<unknown>('/api/team/pipelines')), notReady: false };
      } catch (err) {
        if (isNotReady(err)) return { pipelines: null, notReady: true };
        throw err;
      }
    },
  });
  const pipelines = pipelinesQuery.data?.pipelines ?? null;
  const notReady = pipelinesQuery.data?.notReady ?? false;
  const loading = pipelinesQuery.isPending;
  const error = pipelinesQuery.isError ? friendlyError(pipelinesQuery.error, '协作流水线加载失败，请稍后重试') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['team', 'pipelines'] });

  if (loading) return <LoadingState label="正在加载协作流水线…" variant="list" />;
  if (notReady) return <NotReadyState what="协作流水线" onRetry={() => void load()} />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <SectionCard
      title="协作流水线"
      description="多 Agent 协作链路：每条流水线从左到右依次执行，节点颜色表示每步状态。"
      extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {!pipelines || pipelines.length === 0 ? (
        <EmptyState title="暂无协作流水线" description="团队运行后，这里会展示每次协作的链路与每步状态。可以先在今日行动发起一次团队运行。" compact />
      ) : (
        <div className="space-y-4">
          {pipelines.map((pipeline) => (
            <div key={pipeline.id} className="rounded-xl border p-4">
              <div className="flex flex-wrap items-center gap-2">
                <GitBranch className="h-4 w-4 text-accent-foreground" />
                <p className="min-w-0 flex-1 truncate font-medium">{pipeline.title}</p>
                <StatusBadge status={pipeline.status} />
                {pipeline.createdAt && <span className="text-xs text-muted-foreground">{fmtTime(pipeline.createdAt)}</span>}
                <Button variant="ghost" size="sm" className="h-7" onClick={() => setExpanded(expanded === pipeline.id ? '' : pipeline.id)}>
                  {expanded === pipeline.id ? <ChevronDown /> : <ChevronRight />} {expanded === pipeline.id ? '收起明细' : '步骤明细'}
                </Button>
              </div>

              {pipeline.steps.length === 0 ? (
                <p className="mt-3 text-sm text-muted-foreground">该流水线暂无步骤记录。</p>
              ) : (
                <div className="mt-3 flex items-stretch gap-0 overflow-x-auto pb-1">
                  {pipeline.steps.map((step, index) => {
                    const style = STEP_STATUS_STYLE[step.status] ?? STEP_STATUS_STYLE.pending;
                    return (
                      <div key={step.id} className="flex shrink-0 items-center">
                        {index > 0 && (
                          <div className="flex w-10 shrink-0 items-center" aria-hidden>
                            <span className={cn('h-0.5 flex-1', step.status === 'pending' ? 'bg-muted' : 'bg-primary/40')} />
                            <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                          </div>
                        )}
                        <div className={cn('w-44 rounded-xl border p-4', style.card)}>
                          <div className="flex items-center gap-2">
                            <span className={cn('h-2.5 w-2.5 shrink-0 rounded-full', style.dot)} />
                            <p className="min-w-0 truncate text-sm font-semibold">{AGENT_LABELS[step.agent] ? `${step.agent} · ${AGENT_LABELS[step.agent]}` : step.agent}</p>
                          </div>
                          <p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">{step.action}</p>
                          <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            <StatusBadge status={step.status} />
                            {step.durationMs != null && <span className="text-xs tabular-nums text-muted-foreground">{fmtDuration(step.durationMs)}</span>}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {expanded === pipeline.id && pipeline.steps.length > 0 && (
                <div className="mt-3 space-y-2 border-t pt-3">
                  {pipeline.steps.map((step, index) => (
                    <div key={step.id} className="rounded-md bg-muted p-3 text-sm">
                      <p className="font-medium">{index + 1}. {step.agent} — {step.action} <span className="ml-1"><StatusBadge status={step.status} /></span></p>
                      {step.input && <p className="mt-1 leading-6 text-muted-foreground">输入：{step.input}</p>}
                      {step.output && <p className="mt-1 leading-6 text-muted-foreground">产出：{step.output}</p>}
                      {step.evidence && <p className="mt-1 leading-6 text-muted-foreground">证据：{step.evidence}</p>}
                      {!step.input && !step.output && !step.evidence && <p className="mt-1 text-muted-foreground">该步未记录输入/产出摘要。</p>}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </SectionCard>
  );
}

// ---------------- 协作图（LangGraph SVG） ----------------

interface GraphNode {
  id: string;
  label: string;
  agent: string;
  status: string;
  responsibility: string;
  lastRun: string;
  x: number | null;
  y: number | null;
}
interface GraphEdge { from: string; to: string; label: string }

function normalizeGraph(rawIn: unknown): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const raw = asRaw(rawIn);
  const graphRaw = asRaw(raw.graph);
  const nodesRaw = listOf(raw, 'nodes').length ? listOf(raw, 'nodes') : listOf(graphRaw, 'nodes');
  const edgesRaw = listOf(raw, 'edges').length ? listOf(raw, 'edges') : listOf(graphRaw, 'edges');
  const nodes = nodesRaw.map((n, i) => {
    const id = firstStr(n.id, n.name, n.agent, n.node) || `node-${i + 1}`;
    const pos = asRaw(n.position ?? n.pos);
    return {
      id,
      label: firstStr(n.label, n.title, n.display_name, AGENT_LABELS[id] ? `${id} · ${AGENT_LABELS[id]}` : id),
      agent: firstStr(n.agent, n.agent_name, id),
      status: firstStr(n.status, n.state, 'idle'),
      responsibility: firstStr(n.responsibility, n.duty, n.description),
      lastRun: firstStr(n.last_run, n.last_run_id, n.recent_run),
      x: firstNum(n.x, pos.x),
      y: firstNum(n.y, pos.y),
    };
  });
  const edges = edgesRaw.map((e) => ({
    from: firstStr(e.from, e.source, e.start, e.source_id),
    to: firstStr(e.to, e.target, e.end, e.target_id),
    label: firstStr(e.label, e.condition, e.name),
  })).filter((e) => e.from && e.to);
  return { nodes, edges };
}

const NODE_W = 168;
const NODE_H = 60;
const NODE_GAP_X = 72;
const NODE_GAP_Y = 36;

function layoutGraph(nodes: GraphNode[], edges: GraphEdge[]): { pos: Map<string, { x: number; y: number }>; width: number; height: number } {
  const pos = new Map<string, { x: number; y: number }>();
  const hasBackendPos = nodes.length > 0 && nodes.every((n) => n.x != null && n.y != null);
  if (hasBackendPos) {
    const minX = Math.min(...nodes.map((n) => n.x ?? 0));
    const minY = Math.min(...nodes.map((n) => n.y ?? 0));
    nodes.forEach((n) => pos.set(n.id, { x: (n.x ?? 0) - minX + 16, y: (n.y ?? 0) - minY + 16 }));
    const width = Math.max(...nodes.map((n) => (pos.get(n.id)?.x ?? 0) + NODE_W)) + 16;
    const height = Math.max(...nodes.map((n) => (pos.get(n.id)?.y ?? 0) + NODE_H)) + 16;
    return { pos, width, height };
  }
  // 无后端坐标：按拓扑分层（最长路径深度），同层纵向排列；环边用迭代上限兜底。
  const depth = new Map<string, number>(nodes.map((n) => [n.id, 0]));
  for (let iter = 0; iter < nodes.length + 2; iter += 1) {
    let changed = false;
    for (const edge of edges) {
      const next = (depth.get(edge.from) ?? 0) + 1;
      if (next > (depth.get(edge.to) ?? 0) && next <= nodes.length) {
        depth.set(edge.to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const layers = new Map<number, GraphNode[]>();
  nodes.forEach((n) => {
    const d = depth.get(n.id) ?? 0;
    layers.set(d, [...(layers.get(d) ?? []), n]);
  });
  let maxLayerSize = 1;
  layers.forEach((layer, d) => {
    maxLayerSize = Math.max(maxLayerSize, layer.length);
    layer.forEach((n, i) => pos.set(n.id, { x: 16 + d * (NODE_W + NODE_GAP_X), y: 16 + i * (NODE_H + NODE_GAP_Y) }));
  });
  const width = 32 + (layers.size ? (Math.max(...layers.keys()) + 1) * (NODE_W + NODE_GAP_X) - NODE_GAP_X : NODE_W);
  const height = 32 + maxLayerSize * (NODE_H + NODE_GAP_Y) - NODE_GAP_Y;
  return { pos, width, height };
}

const GRAPH_NODE_STYLE: Record<string, { fill: string; stroke: string; text: string }> = {
  running: { fill: '#EFECFE', stroke: '#6C5AF1', text: '#6C5AF1' },
  busy: { fill: '#EFECFE', stroke: '#6C5AF1', text: '#6C5AF1' },
  completed: { fill: '#ecfdf3', stroke: '#027a48', text: '#027a48' },
  done: { fill: '#ecfdf3', stroke: '#027a48', text: '#027a48' },
  success: { fill: '#ecfdf3', stroke: '#027a48', text: '#027a48' },
  awaiting_approval: { fill: '#fffaeb', stroke: '#b54708', text: '#b54708' },
  pending_approval: { fill: '#fffaeb', stroke: '#b54708', text: '#b54708' },
  failed: { fill: '#fef3f2', stroke: '#b42318', text: '#b42318' },
  error: { fill: '#fef3f2', stroke: '#b42318', text: '#b42318' },
  blocked: { fill: '#fef3f2', stroke: '#b42318', text: '#b42318' },
  idle: { fill: '#ffffff', stroke: '#D9DBE6', text: '#5B5E75' },
  pending: { fill: '#ffffff', stroke: '#D9DBE6', text: '#5B5E75' },
};

function GraphTab({ onOpenWorkbenchById }: { onOpenWorkbenchById: (agentId: string) => void }) {
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState('');

  const graphQuery = useQuery({
    queryKey: ['team', 'graph'],
    queryFn: async (): Promise<{ graph: { nodes: GraphNode[]; edges: GraphEdge[] } | null; notReady: boolean }> => {
      try {
        return { graph: normalizeGraph(await teamFetch<unknown>('/api/team/graph')), notReady: false };
      } catch (err) {
        if (isNotReady(err)) return { graph: null, notReady: true };
        throw err;
      }
    },
  });
  const graph = graphQuery.data?.graph ?? null;
  const notReady = graphQuery.data?.notReady ?? false;
  const loading = graphQuery.isPending;
  const error = graphQuery.isError ? friendlyError(graphQuery.error, '协作图加载失败，请稍后重试') : '';

  const load = () => queryClient.invalidateQueries({ queryKey: ['team', 'graph'] });

  // 数据到达后默认选中首个节点（与原 load 成功分支一致）。
  useEffect(() => {
    if (graph) setSelectedId((prev) => prev || graph.nodes[0]?.id || '');
  }, [graph]);

  const layout = useMemo(() => (graph ? layoutGraph(graph.nodes, graph.edges) : null), [graph]);
  const selected = graph?.nodes.find((n) => n.id === selectedId) ?? null;

  if (loading) return <LoadingState label="正在加载协作图…" variant="chart" />;
  if (notReady) return <NotReadyState what="协作图" onRetry={() => void load()} />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <SectionCard
      title="协作图（LangGraph）"
      description="团队编排图结构：节点颜色表示当前状态，点击节点查看详情。边上的标注为条件边（如有）。"
      extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}
    >
      {!graph || graph.nodes.length === 0 || !layout ? (
        <EmptyState title="暂无协作图数据" description="当前没有可展示的协作节点。团队产生编排运行后，这里会展示真实的图结构与节点状态。" compact />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-primary" /> 运行中</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-success" /> 已完成</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-warning" /> 待审批</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-destructive" /> 异常</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-muted-foreground/40" /> 空闲/待执行</span>
          </div>

          <div className="overflow-x-auto rounded-lg border bg-muted/50 p-2">
            <svg viewBox={`0 0 ${layout.width} ${layout.height}`} style={{ minWidth: Math.min(layout.width, 960) }} className="block w-full" role="img" aria-label="LangGraph 协作图">
              <defs>
                <marker id="team-graph-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                  <path d="M 0 0 L 10 5 L 0 10 z" fill="#8E90A6" />
                </marker>
              </defs>
              {graph.edges.map((edge, i) => {
                const from = layout.pos.get(edge.from);
                const to = layout.pos.get(edge.to);
                if (!from || !to) return null;
                const x1 = from.x + NODE_W;
                const y1 = from.y + NODE_H / 2;
                const x2 = to.x;
                const y2 = to.y + NODE_H / 2;
                const midX = (x1 + x2) / 2;
                const midY = (y1 + y2) / 2;
                const fromStatus = graph.nodes.find((n) => n.id === edge.from)?.status ?? '';
                const flowing = fromStatus === 'running' || fromStatus === 'busy';
                return (
                  <g key={`${edge.from}-${edge.to}-${i}`}>
                    <path
                      d={`M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`}
                      fill="none"
                      stroke={flowing ? '#6C5AF1' : '#D9DBE6'}
                      strokeWidth={flowing ? 2.5 : 1.5}
                      markerEnd="url(#team-graph-arrow)"
                      className={flowing ? 'edge-flow' : ''}
                    />
                    {edge.label && (
                      <text x={midX} y={midY - 4} textAnchor="middle" fill="#5B5E75" fontSize="10">{edge.label.slice(0, 16)}</text>
                    )}
                  </g>
                );
              })}
              {graph.nodes.map((node) => {
                const p = layout.pos.get(node.id) ?? { x: 16, y: 16 };
                const style = GRAPH_NODE_STYLE[node.status] ?? GRAPH_NODE_STYLE.idle;
                const isSelected = node.id === selectedId;
                const statusLabel = AGENT_STATUS_META[node.status]?.label ?? node.status;
                return (
                  <g
                    key={node.id}
                    role="button"
                    tabIndex={0}
                    aria-label={`节点 ${node.label}，状态 ${statusLabel}`}
                    className="cursor-pointer"
                    onClick={() => setSelectedId(node.id)}
                    onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelectedId(node.id); } }}
                  >
                    <rect
                      x={p.x} y={p.y} width={NODE_W} height={NODE_H} rx={10}
                      fill={style.fill}
                      stroke={isSelected ? '#6C5AF1' : style.stroke}
                      strokeWidth={isSelected ? 3 : 1.8}
                    />
                    <text x={p.x + NODE_W / 2} y={p.y + 24} textAnchor="middle" fill="#17182B" fontSize="12.5" fontWeight="700">
                      {node.label.slice(0, 18)}
                    </text>
                    <text x={p.x + NODE_W / 2} y={p.y + 43} textAnchor="middle" fill={style.text} fontSize="11">
                      {statusLabel}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          {selected && (
            <div className="rounded-xl border p-4">
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-semibold">{selected.label}</p>
                <AgentStatusBadge status={selected.status} />
                <Button variant="outline" size="sm" className="ml-auto" onClick={() => onOpenWorkbenchById(selected.agent || selected.id)}>
                  进入该 Agent 工作台 →
                </Button>
              </div>
              <DescriptionList
                className="mt-3"
                columns={2}
                items={[
                  { label: '节点 / Agent', value: selected.agent || selected.id },
                  { label: '最近运行', value: selected.lastRun || '—' },
                  { label: '职责', value: selected.responsibility || '暂无职责说明', span: true },
                  { label: '出边', value: graph.edges.filter((e) => e.from === selected.id).map((e) => e.label ? `${e.to}（${e.label}）` : e.to).join('、') || '无' },
                  { label: '入边', value: graph.edges.filter((e) => e.to === selected.id).map((e) => e.from).join('、') || '无' },
                ]}
              />
            </div>
          )}
        </div>
      )}
    </SectionCard>
  );
}

// ---------------- 运行回放 ----------------

interface ReplayStep {
  id: string;
  seq: number;
  agent: string;
  action: string;
  type: string;
  status: string;
  tool: string;
  toolStatus: string;
  durationMs: number | null;
  costCny: number | null;
  costUsd: number | null;
  input: string;
  output: string;
  ts: string;
}

function normalizeReplayStep(s: Raw, i: number): ReplayStep {
  const toolRaw = s.tool_call ?? s.tool;
  const toolObj = asRaw(toolRaw);
  const payload = asRaw(s.payload);
  return {
    id: firstStr(s.id) || `step-${i + 1}`,
    seq: firstNum(s.seq, s.sequence, s.index) ?? i + 1,
    agent: firstStr(s.agent, s.agent_name, payload.agent, 'Agent'),
    action: firstStr(s.action, s.title, s.label, s.summary, payload.action, '执行步骤'),
    type: firstStr(s.type, s.event_type, payload.type),
    status: firstStr(s.status, s.state, 'completed'),
    tool: typeof toolRaw === 'string' ? toolRaw : firstStr(toolObj.name, toolObj.tool, s.tool_name, payload.tool),
    toolStatus: firstStr(toolObj.status, toolObj.result, s.tool_status, payload.decision),
    durationMs: firstNum(s.duration_ms, payload.duration_ms, toolObj.duration_ms),
    costCny: firstNum(s.cost_cny, payload.cost_cny, asRaw(s.cost).cost_cny, asRaw(s.usage).cost_cny),
    costUsd: firstNum(s.cost_usd, payload.cost_usd, asRaw(s.cost).cost_usd, asRaw(s.usage).cost_usd),
    input: payloadText(s.input ?? payload.input ?? s.input_summary),
    output: payloadText(s.output ?? payload.output ?? s.conclusion ?? s.detail ?? s.output_summary),
    ts: firstStr(s.ts, s.created_at, s.timestamp, s.time),
  };
}

function normalizeReplay(rawIn: unknown): ReplayStep[] {
  const raw = asRaw(rawIn);
  const list = Array.isArray(rawIn) ? (rawIn as Raw[]) : listOf(raw, 'steps', 'events', 'timeline', 'trace', 'items');
  return list.map(normalizeReplayStep).sort((a, b) => a.seq - b.seq);
}

const EMPTY_RUNS: RunListItem[] = [];
const EMPTY_STEPS: ReplayStep[] = [];

interface ReplayData {
  steps: ReplayStep[];
  stepsError: string;
  fallbackNote: string;
}

/** 回放拉取：接口未就绪（404）时回退运行详情 steps 构造步骤级回放并明示口径（原口径）。 */
async function fetchReplay(id: string): Promise<ReplayData> {
  try {
    const raw = await teamFetch<unknown>(`/api/team/runs/${encodeURIComponent(id)}/replay`);
    const normalized = normalizeReplay(raw);
    if (normalized.length === 0) {
      return { steps: EMPTY_STEPS, stepsError: '', fallbackNote: '该运行暂无步骤记录。' };
    }
    return { steps: normalized, stepsError: '', fallbackNote: '' };
  } catch (err) {
    if (isNotReady(err)) {
      try {
        const detail = await api.runDetail(id);
        return {
          steps: detail.steps.map((s, i) => normalizeReplayStep({
            agent: s.agent, action: s.action, duration_ms: s.duration_ms,
            output: s.conclusion, evidence: s.evidence, status: 'completed', seq: i + 1,
          } as unknown as Raw, i)),
          stepsError: '',
          fallbackNote: '当前为步骤级回放：工具调用与单步成本未记录，显示为「—」。',
        };
      } catch (detailErr) {
        return { steps: EMPTY_STEPS, stepsError: friendlyError(detailErr, '运行详情加载失败，请稍后重试'), fallbackNote: '' };
      }
    }
    return { steps: EMPTY_STEPS, stepsError: friendlyError(err, '运行回放加载失败，请稍后重试'), fallbackNote: '' };
  }
}

function ReplayTab({ initialRunId }: { initialRunId?: string }) {
  const queryClient = useQueryClient();
  const [runId, setRunId] = useState(initialRunId ?? '');
  const [rerunning, setRerunning] = useState(false);
  const [rerunNote, setRerunNote] = useState('');
  const [cursor, setCursor] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const timerRef = useRef<number | null>(null);

  const runsQuery = useQuery({
    queryKey: ['team', 'runs'],
    queryFn: async () => (await api.runs()).items,
  });
  const runs = runsQuery.data ?? EMPTY_RUNS;
  const runsLoading = runsQuery.isPending;
  const runsError = runsQuery.isError ? friendlyError(runsQuery.error, '运行列表加载失败，请稍后重试') : '';

  const loadRuns = () => queryClient.invalidateQueries({ queryKey: ['team', 'runs'] });

  // 运行列表到达后默认选中首个运行（与原 loadRuns 成功分支一致）。
  useEffect(() => {
    if (runsQuery.data) setRunId((prev) => prev || runsQuery.data[0]?.run_id || '');
  }, [runsQuery.data]);

  // 一键重跑：旧同步接口 /api/team/run 已下线，改走 POST /api/agent/tasks 异步受理，
  // 受理后跳转工作台运行现场订阅新任务事件流（思考/工具/计划实时呈现）。
  const rerun = useCallback(async () => {
    const current = runs.find((r) => r.run_id === runId);
    if (!current || rerunning) return;
    setRerunning(true);
    setRerunNote('');
    try {
      const fresh = await api.runTeam(current.goal, 'both');
      setRerunNote(`已按原目标重跑并受理，新运行 ${fresh.run_id.slice(0, 12)}… 状态：${fresh.status}，正在打开运行现场。`);
      openRunDeepLink(fresh.run_id);
    } catch (err) {
      setRerunNote(friendlyError(err, '重跑未成功，请稍后重试'));
    } finally {
      setRerunning(false);
    }
  }, [runs, runId, rerunning]);
  useEffect(() => { if (initialRunId) setRunId(initialRunId); }, [initialRunId]);

  const replayQuery = useQuery({
    queryKey: ['team', 'replay', runId],
    queryFn: () => fetchReplay(runId),
    enabled: !!runId,
  });
  const steps = replayQuery.data?.steps ?? EMPTY_STEPS;
  const stepsError = replayQuery.data?.stepsError ?? '';
  const fallbackNote = replayQuery.data?.fallbackNote ?? '';
  const stepsLoading = !!runId && replayQuery.isPending;

  const loadReplay = (id: string) => {
    if (id) void queryClient.invalidateQueries({ queryKey: ['team', 'replay', id] });
  };

  // 切换运行即重置回放播放态（原 loadReplay 起始分支）；播放定时器本身不动。
  useEffect(() => {
    setPlaying(false);
    setCursor(0);
    setExpanded({});
  }, [runId]);

  useEffect(() => {
    if (!playing) return;
    timerRef.current = window.setInterval(() => {
      setCursor((prev) => {
        if (prev >= steps.length - 1) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 1400);
    return () => { if (timerRef.current) window.clearInterval(timerRef.current); };
  }, [playing, steps.length]);

  const current = steps[cursor] ?? null;
  const cumulative = useMemo(() => {
    const upto = steps.slice(0, cursor + 1);
    const cnyValues = upto.map((s) => s.costCny).filter((v): v is number => v != null);
    const usdValues = upto.map((s) => s.costUsd).filter((v): v is number => v != null);
    const durations = upto.map((s) => s.durationMs).filter((v): v is number => v != null);
    return {
      costCny: cnyValues.length ? cnyValues.reduce((a, b) => a + b, 0) : null,
      costUsd: usdValues.length ? usdValues.reduce((a, b) => a + b, 0) : null,
      durationMs: durations.length ? durations.reduce((a, b) => a + b, 0) : null,
      toolCalls: upto.filter((s) => s.tool).length,
    };
  }, [steps, cursor]);

  const togglePlay = () => {
    if (!playing && cursor >= steps.length - 1) setCursor(0);
    setPlaying((prev) => !prev);
  };

  return (
    <SectionCard
      title="运行回放"
      description="选择一次团队运行，逐步回放每一步的工具调用、耗时与成本；输入/输出可展开查看。"
      extra={<Button variant="outline" size="sm" onClick={() => void loadRuns()}><RefreshCw /> 刷新运行列表</Button>}
    >
      {runsLoading ? (
        <LoadingState label="正在加载运行列表…" variant="list" />
      ) : runsError ? (
        <ErrorState text={runsError} onRetry={() => void loadRuns()} />
      ) : runs.length === 0 ? (
        <EmptyState title="暂无团队运行" description="发起一次团队运行后，这里可以逐步回放它的执行过程。" compact />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="team-replay-run" className="text-sm font-medium">选择运行</label>
            <select
              id="team-replay-run"
              className="h-9 max-w-full flex-1 rounded-md border border-input bg-background px-2 text-sm sm:max-w-md"
              value={runId}
              onChange={(event) => setRunId(event.target.value)}
            >
              {runs.map((run) => (
                <option key={run.run_id} value={run.run_id}>
                  {run.goal.slice(0, 40)} · {run.status} · {fmtTime(run.created_at)}
                </option>
              ))}
            </select>
            <Button variant="outline" size="sm" onClick={() => runId && void loadReplay(runId)} disabled={stepsLoading}>
              <RefreshCw /> 重新加载回放
            </Button>
            <Button variant="outline" size="sm" disabled={!runId || rerunning} onClick={() => void rerun()}>
              <RotateCcw /> {rerunning ? '受理中…' : '一键重跑'}
            </Button>
          </div>

          {rerunNote && (
            <Alert>
              <CircleAlert className="h-4 w-4" />
              <AlertTitle>重跑结果</AlertTitle>
              <AlertDescription>{rerunNote}</AlertDescription>
            </Alert>
          )}

          {fallbackNote && (
            <Alert>
              <CircleAlert className="h-4 w-4" />
              <AlertTitle>回放口径说明</AlertTitle>
              <AlertDescription>{fallbackNote}</AlertDescription>
            </Alert>
          )}

          {stepsLoading ? (
            <LoadingState label="正在加载回放…" variant="list" />
          ) : stepsError ? (
            <ErrorState text={stepsError} onRetry={() => runId && void loadReplay(runId)} />
          ) : steps.length === 0 ? (
            <EmptyState title="该运行暂无回放步骤" description="这次运行没有记录到可回放的步骤。可以换一次运行查看。" compact />
          ) : (
            <>
              <div className="bx-card p-6">
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="sm" onClick={togglePlay}>
                    {playing ? <Pause /> : <Play />} {playing ? '暂停' : cursor >= steps.length - 1 ? '重新播放' : '播放'}
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => { setPlaying(false); setCursor((c) => Math.max(0, c - 1)); }} disabled={cursor <= 0}>
                    <StepBack /> 上一步
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => { setPlaying(false); setCursor((c) => Math.min(steps.length - 1, c + 1)); }} disabled={cursor >= steps.length - 1}>
                    下一步 <StepForward />
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => { setPlaying(false); setCursor(0); }}>
                    <RotateCcw /> 回到开始
                  </Button>
                  <span className="ml-auto text-sm tabular-nums text-muted-foreground">第 {cursor + 1} / {steps.length} 步</span>
                </div>
                <div className="mt-3">
                  <Slider
                    value={[cursor]}
                    min={0}
                    max={Math.max(0, steps.length - 1)}
                    step={1}
                    onValueChange={(values) => { setPlaying(false); setCursor(values[0] ?? 0); }}
                    aria-label="回放进度"
                  />
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2 text-center sm:grid-cols-4">
                  <div className="rounded-md bg-muted px-2 py-2"><p className="text-sm font-semibold tabular-nums">{fmtDuration(cumulative.durationMs)}</p><p className="text-xs text-muted-foreground">累计耗时</p></div>
                  <div className="rounded-md bg-muted px-2 py-2"><p className="text-sm font-semibold tabular-nums">{fmtCost(cumulative.costCny, cumulative.costUsd)}</p><p className="text-xs text-muted-foreground">累计成本</p></div>
                  <div className="rounded-md bg-muted px-2 py-2"><p className="text-sm font-semibold tabular-nums">{cumulative.toolCalls}</p><p className="text-xs text-muted-foreground">工具调用</p></div>
                  <div className="rounded-md bg-muted px-2 py-2"><p className="truncate text-sm font-semibold">{current ? (AGENT_LABELS[current.agent] ? `${current.agent} · ${AGENT_LABELS[current.agent]}` : current.agent) : '—'}</p><p className="text-xs text-muted-foreground">当前 Agent</p></div>
                </div>
              </div>

              <ol className="relative space-y-2 border-l pl-5">
                {steps.map((step, index) => {
                  const state = index < cursor ? 'done' : index === cursor ? 'current' : 'upcoming';
                  const isExpanded = !!expanded[step.id];
                  return (
                    <li key={step.id} className="relative">
                      <span className={cn(
                        'absolute left-[-27px] top-3 h-3 w-3 rounded-full border-2 border-white',
                        state === 'done' ? 'bg-success' : state === 'current' ? 'bg-primary animate-pulse' : 'bg-muted-foreground/40',
                      )} />
                      <div className={cn(
                        'rounded-xl border p-4 transition-colors',
                        state === 'current' ? 'border-info-border bg-info-subtle/70 shadow-sm' : state === 'done' ? 'bg-white' : 'bg-white opacity-70',
                      )}>
                        <button
                          type="button"
                          className="flex w-full flex-wrap items-center gap-2 text-left"
                          onClick={() => { setPlaying(false); setCursor(index); }}
                          aria-label={`跳到第 ${index + 1} 步`}
                        >
                          <span className="text-xs tabular-nums text-muted-foreground">#{step.seq}</span>
                          <Badge variant="secondary">{AGENT_LABELS[step.agent] ? `${step.agent} · ${AGENT_LABELS[step.agent]}` : step.agent}</Badge>
                          <span className="min-w-0 flex-1 text-sm font-medium">{step.action}</span>
                          <StatusBadge status={step.status} />
                          {step.ts && <span className="text-xs text-muted-foreground">{fmtTime(step.ts)}</span>}
                        </button>
                        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                          <span className="inline-flex items-center gap-1"><Clock3 className="h-3.5 w-3.5" /> 耗时 {fmtDuration(step.durationMs)}</span>
                          <span className="inline-flex items-center gap-1"><Coins className="h-3.5 w-3.5" /> 成本 {fmtCost(step.costCny, step.costUsd)}</span>
                          <span className="inline-flex items-center gap-1">
                            <Wrench className="h-3.5 w-3.5" />
                            {step.tool ? <>工具 {step.tool}{step.toolStatus ? ` · ${step.toolStatus}` : ''}</> : '无工具调用记录'}
                          </span>
                          {step.type && <span>类型 {step.type}</span>}
                          {(step.input || step.output) && (
                            <Button variant="ghost" size="sm" className="ml-auto h-6 px-1.5" onClick={() => setExpanded((prev) => ({ ...prev, [step.id]: !prev[step.id] }))}>
                              {isExpanded ? <ChevronDown /> : <ChevronRight />} 输入/输出
                            </Button>
                          )}
                        </div>
                        {isExpanded && (
                          <div className="mt-2 grid gap-2 lg:grid-cols-2">
                            <div>
                              <p className="mb-1 text-xs font-medium text-muted-foreground">输入</p>
                              <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-2.5 text-xs leading-5 text-foreground">{step.input || '（未记录）'}</pre>
                            </div>
                            <div>
                              <p className="mb-1 text-xs font-medium text-muted-foreground">输出</p>
                              <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-2.5 text-xs leading-5 text-foreground">{step.output || '（未记录）'}</pre>
                            </div>
                          </div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ol>
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><ChevronLeft className="h-3.5 w-3.5" /> 点击任意步骤可跳转到该步；播放按每步约 1.4 秒推进。</p>
            </>
          )}
        </div>
      )}
    </SectionCard>
  );
}

// ---------------- 团队中心主页 ----------------

const DEFAULT_ANALYSIS_SEED: AnalysisSeed = { question: '宠物智能喂食器现在入场晚不晚', nonce: 0 };

export default function TeamCenter({
  market,
  analysisSeed,
  onSelection,
  onListing,
  onAnalysis,
  initialTab,
  initialAgentId,
  initialRunId,
  onNavigate,
  onOpenRun,
}: TeamCenterProps) {
  const [tab, setTab] = useState<TeamTabKey>(initialTab ?? (initialRunId ? 'replay' : 'knowledge'));
  const [visitedSlots, setVisitedSlots] = useState<ReadonlySet<TeamTabKey>>(() => new Set());
  const [workbenchAgent, setWorkbenchAgent] = useState<TeamAgent | null>(null);
  const [workbenchOpen, setWorkbenchOpen] = useState(false);
  const [replayRunId, setReplayRunId] = useState(initialRunId ?? '');

  const switchTab = useCallback((next: TeamTabKey) => {
    setTab(next);
    if (next === 'analysis' || next === 'knowledge' || next === 'runs') {
      setVisitedSlots((prev) => (prev.has(next) ? prev : new Set(prev).add(next)));
    }
  }, []);

  const openWorkbench = useCallback((agent: TeamAgent) => {
    setWorkbenchAgent(agent);
    setWorkbenchOpen(true);
  }, []);

  const openWorkbenchById = useCallback((agentId: string) => {
    // 仅有 id 时先以最小信息打开抽屉，工作台接口返回后补齐 Agent 档案。
    openWorkbench({
      id: agentId, name: agentId, label: AGENT_LABELS[agentId] ?? '', role: '', responsibility: '',
      domains: [], status: 'idle', todayOutputs: null, pendingApprovals: null,
      currentAction: '', lastOutput: '', todayCostCny: null,
    });
  }, [openWorkbench]);

  // 驻场卡直达：initialAgentId 变化时自动打开对应工作台。
  const handledInitialAgent = useRef('');
  useEffect(() => {
    if (initialAgentId && handledInitialAgent.current !== initialAgentId) {
      handledInitialAgent.current = initialAgentId;
      openWorkbenchById(initialAgentId);
    }
  }, [initialAgentId, openWorkbenchById]);

  useEffect(() => {
    if (initialTab) switchTab(initialTab);
  }, [initialTab, switchTab]);

  useEffect(() => {
    if (initialRunId) {
      setReplayRunId(initialRunId);
      switchTab('replay');
    }
  }, [initialRunId, switchTab]);

  const replayFromWorkbench = useCallback((runId: string) => {
    setWorkbenchOpen(false);
    setReplayRunId(runId);
    switchTab('replay');
  }, [switchTab]);

  return (
    <PageShell
      title="知识库 · 办公能力"
      kicker="KNOWLEDGE & OFFICE"
      subtitle="辅助页：运营侧知识只读面与办公工具包。团队状态、审批、回放与协作图已并入 Agent 工作台，治理配置在管理后台。"
      description="辅助页：运营侧知识只读面与办公工具包。团队状态、审批、回放与协作图已并入 Agent 工作台，治理配置在管理后台。"
      breadcrumb={['运营端', '辅助', '知识库 · 办公能力']}
      workflow="查知识 → 用办公能力 → 复杂任务进 Agent 工作台"
    >
      <div className="space-y-8">
        <div role="tablist" aria-label="辅助页页签" className="flex max-w-full items-center gap-1 overflow-x-auto rounded-full border bg-card p-1 shadow-xs">
          {PRIMARY_TABS.map((item) => (
            <button
              key={item.key}
              role="tab"
              aria-selected={tab === item.key}
              type="button"
              onClick={() => switchTab(item.key)}
              className={cn(
                'inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3.5 text-sm font-medium transition-all',
                tab === item.key ? 'gradient-primary font-semibold text-white shadow-sm' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-muted-foreground" aria-label="兼容旧入口">
          <span className="shrink-0">兼容旧入口（已迁移）：</span>
          {LEGACY_TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-current={tab === item.key ? 'page' : undefined}
              onClick={() => switchTab(item.key)}
              className={cn(
                'shrink-0 rounded-md border px-2 py-1 transition-colors',
                tab === item.key ? 'border-primary/40 bg-primary/5 text-foreground' : 'hover:text-foreground',
              )}
            >
              {item.label}
            </button>
          ))}
        </div>

        {tab === 'overview' && (
          <MigrationPanel
            title="团队总览"
            description="团队在岗状态与待处理事项已并入 Agent 工作台边栏（状态点 + 待处理角标）；Agent 角色与配置治理在管理后台「数字员工」。"
            actions={[
              { label: '进入工作台', primary: true, onClick: () => openWorkbenchFilter('all') },
              { label: '管理后台 · 数字员工', onClick: () => openAdmin('gov-employees') },
            ]}
            legacyLabel="仍查看旧总览"
          >
            <OverviewTab onOpenWorkbench={openWorkbench} onOpenRun={onOpenRun} />
          </MigrationPanel>
        )}
        {tab === 'tasks' && (
          <MigrationPanel
            title="旧任务中心"
            description="新建任务在工作台 composer；定时任务迁管理后台「自动化任务」（触发产出走统一线程）；技能迁管理后台 Agent 平台注册表；套件转为工作台线程模板（五大闭环建议卡）；连接器与 IM 迁管理后台集成管理。旧任务中心六个子页在迁移完成前保留在下方，退役时间表见融合审查清单。"
            actions={[
              { label: '去工作台新建任务', primary: true, onClick: () => openWorkbenchFilter('all') },
              { label: '管理后台 · 自动化任务', onClick: () => openAdmin('automation') },
              { label: '管理后台 · Agent 平台', onClick: () => openAdmin('platform') },
            ]}
            legacyLabel="仍打开旧任务中心"
          >
            <TaskCenter />
          </MigrationPanel>
        )}
        {tab === 'office' && <OfficePack />}
        {tab === 'approvals' && (
          <MigrationPanel
            title="待批准集合"
            description="日常审批已并入工作台线程内审批（边栏角标提醒）；批量审批与历史待批准队列保留在「待我处理」深链页，本 Tab 不再重复挂载同一队列。"
            actions={[
              { label: '去工作台处理', primary: true, onClick: () => openWorkbenchFilter('waiting') },
              { label: '打开待我处理页（批量/历史）', onClick: () => openApprovalsPage() },
            ]}
          />
        )}
        {tab === 'pipelines' && (
          <MigrationPanel
            title="协作流水线"
            description="流水线执行已并入工作台线程的计划清单（专家执行 + Critic 检查 + 审批门）；流水线与套件的定义治理在管理后台 AI 资产管理。"
            actions={[
              { label: '进入工作台', primary: true, onClick: () => openWorkbenchFilter('all') },
              { label: '管理后台 · AI 资产', onClick: () => openAdmin('gov-assets') },
            ]}
            legacyLabel="仍查看旧流水线"
          >
            <PipelinesTab />
          </MigrationPanel>
        )}
        {tab === 'graph' && (
          <MigrationPanel
            title="协作图"
            description="协作关系图已并入工作台运行现场（计划清单内的协作视图），与具体运行的证据、审批同屏，不再单独成页。"
            actions={[{ label: '进入工作台', primary: true, onClick: () => openWorkbenchFilter('all') }]}
            legacyLabel="仍查看旧协作图"
          >
            <GraphTab onOpenWorkbenchById={openWorkbenchById} />
          </MigrationPanel>
        )}
        {tab === 'replay' && (
          <MigrationPanel
            title="运行回放"
            description="回放已并入工作台运行现场的事件流：打开任一运行即可按事件回看计划、工具证据、审批与回执。"
            actions={[
              ...(replayRunId ? [{ label: '打开该运行现场', primary: true, onClick: () => openRunDeepLink(replayRunId) }] : []),
              { label: '进入工作台', primary: !replayRunId, onClick: () => openWorkbenchFilter('all') },
            ]}
            legacyLabel="仍查看旧回放"
          >
            <ReplayTab initialRunId={replayRunId || undefined} />
          </MigrationPanel>
        )}

        {/* 既有组件插槽：首次访问后保持挂载，切换 Tab 不丢状态 */}
        {visitedSlots.has('analysis') && (
          <div className={tab === 'analysis' ? undefined : 'hidden'}>
            <MigrationPanel
              title="深度分析"
              description="深度分析已融入工作台为线程任务（多专家 + 证据链，结论落成果）；下方保留分析历史与旧分析面，历史结论不丢失。"
              actions={[{ label: '去工作台做深度分析', primary: true, onClick: () => openWorkbenchFilter('all') }]}
              legacyLabel="查看分析历史（旧分析面）"
              defaultOpen
            >
              <AnalysisStudio
                market={market}
                seed={analysisSeed ?? DEFAULT_ANALYSIS_SEED}
                onSelection={onSelection ?? (() => undefined)}
                onListing={onListing ?? (() => undefined)}
              />
            </MigrationPanel>
          </div>
        )}
        {visitedSlots.has('knowledge') && (
          <div className={tab === 'knowledge' ? undefined : 'hidden'}>
            <KnowledgePanel />
          </div>
        )}
        {visitedSlots.has('runs') && (
          <div className={tab === 'runs' ? undefined : 'hidden'}>
            <MigrationPanel
              title="我的运行"
              description="运行列表已并入工作台线程列表（全部/待处理/已交付筛选）；下方保留历史运行与选品结论回填查询。"
              actions={[
                { label: '去工作台看全部线程', primary: true, onClick: () => openWorkbenchFilter('all') },
                { label: '只看已交付成果', onClick: () => openWorkbenchFilter('delivered') },
              ]}
              legacyLabel="查看历史运行（旧列表）"
              defaultOpen
            >
              <MyRuns
                onAnalysis={onAnalysis}
                onGoToday={onNavigate ? () => onNavigate('agent') : undefined}
                onOpenRun={onOpenRun}
              />
            </MigrationPanel>
          </div>
        )}
      </div>

      <AgentWorkbench
        agent={workbenchAgent}
        open={workbenchOpen}
        onOpenChange={setWorkbenchOpen}
        onReplayRun={replayFromWorkbench}
      />
    </PageShell>
  );
}
