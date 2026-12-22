import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { BarChart3, Bell, Bot, Boxes, ClipboardCheck, ClipboardList, FileText, Flame, Headphones, Inbox, LayoutDashboard, Megaphone, Package, RotateCcw, ScrollText, Settings, ShoppingBag, Star, TriangleAlert, Truck, Users } from 'lucide-react';
import ErrorBoundary from './components/ErrorBoundary';
import { PENDING_CHANGED_EVENT, UNAUTHORIZED_EVENT, api, getWorkspace, hasCachedGet, probeHealth } from './api';
import { THREAD_ID_STORAGE_KEY, stashWorkbenchFilter } from './components/agentHandoff';
import { isAdminLike, loadSession, logout, openAdmin, verifySession, type Session } from './auth';
import { normalizeSourceHealth } from './types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import GlobalSearch from './components/GlobalSearch';
import ChannelSwitcher from './components/ChannelSwitcher';
import NotificationBell from './components/NotificationBell';
import AgentEntry from './components/AgentEntry';
import LoginPage from './components/LoginPage';
import { LoadingState } from './components/shared';
import AppShell, { type ShellNavGroup } from './shells/AppShell';
import { LiveStatusPill, useLiveSnapshot } from './live';
import ConnectionSettings from './components/ConnectionSettings';

const Overview = lazy(() => import('./components/Overview'));
const SelectionLab = lazy(() => import('./components/SelectionLab'));
const PipelineWorkbench = lazy(() => import('./components/PipelineWorkbench'));
const SupportDesk = lazy(() => import('./components/SupportDesk'));
const AftersaleCenter = lazy(() => import('./components/AftersaleCenter'));
const HotspotBrand = lazy(() => import('./components/HotspotBrand'));
const BusinessReview = lazy(() => import('./components/BusinessReview'));
const ProductsCenter = lazy(() => import('./components/ProductsCenter'));
const OrdersCenter = lazy(() => import('./components/OrdersCenter'));
const InventoryCenter = lazy(() => import('./components/InventoryCenter'));
const CustomersCenter = lazy(() => import('./components/CustomersCenter'));
const ReviewsCenter = lazy(() => import('./components/ReviewsCenter'));
const MarketingCenter = lazy(() => import('./components/MarketingCenter'));
const AlertsCenter = lazy(() => import('./components/AlertsCenter'));
const TeamCenter = lazy(() => import('./components/TeamCenter'));
// 定版去拥挤：驻场卡（ResidentAgentCard）与今日团队状态条（TeamStatusBar）已退出业务页
// 常驻渲染——等待/成果计数由紧凑融入条（AgentHandoffBar）一行承载，状态详情在工作台。
// 组件文件保留（退役路径见 docs/module-fusion-review.md），此处不再挂载，避免双条叠加。
const AgentWorkspace = lazy(() => import('./components/agent/AgentWorkspace'));
// P1 验收后 Codex 内核工作台为默认入口；旧工作台保留为回退路由。
const CodexWorkbench = lazy(() => import('./codex-workbench'));
const ApprovalsQueue = lazy(() => import('./components/ApprovalsQueue'));
const NotificationsCenter = lazy(() => import('./components/gap/NotificationsCenter'));
const ExportCenter = lazy(() => import('./components/gap/ExportCenter'));
const ImportWizard = lazy(() => import('./components/gap/ImportWizard'));
const ActivityTimeline = lazy(() => import('./components/gap/ActivityTimeline'));

export type RouteKey =
  | 'codex-workbench'
  | 'agent'
  | 'agent-runs'
  | 'agent-approvals'
  | 'agent-results'
  | 'agent-run'
  | 'today'
  | 'selection'
  | 'listing'
  | 'products'
  | 'orders'
  | 'aftersale'
  | 'inventory'
  | 'shipments'
  | 'customers'
  | 'support'
  | 'reviews'
  | 'marketing'
  | 'hotspots'
  | 'alerts'
  | 'review'
  | 'notifications'
  | 'exports'
  | 'imports'
  | 'activity'
  | 'team'
  // 旧路由兼容（重定向到 Agent 团队中心对应 Tab）
  | 'analysis'
  | 'knowledge';

export interface SelectionSeed {
  keyword: string;
  market: string;
  budget: number;
  nonce: number;
}

export interface ListingCandidateSeed {
  name: string;
  category: string;
  price_cny: number | null;
  cost_cny: number | null;
  verdict: string;
  total_score: number | null;
  confidence?: number;
  platforms: string[];
}

export interface ListingSeed {
  category: string;
  market: string;
  budget: number;
  nonce: number;
  autoStart: boolean;
  candidate?: ListingCandidateSeed | null;
}

export interface AnalysisSeed {
  question: string;
  nonce: number;
}

const ROUTE_KEYS: RouteKey[] = [
  'codex-workbench',
  'agent', 'agent-runs', 'agent-approvals', 'agent-results', 'agent-run',
  'today', 'selection', 'listing', 'products', 'orders', 'aftersale',
  'inventory', 'shipments', 'customers', 'support', 'reviews', 'marketing',
  'hotspots', 'alerts', 'review', 'notifications', 'exports', 'imports',
  'activity', 'team',
];

/**
 * 旧路径别名（路由兼容：只加不删，旧链接/书签继续可用）：
 * workspace→工作台、approvals→待我处理深链页（保留）、dashboard→今日待办。
 * 定版重定向（见 legacyRedirectTarget）：任务与运行/成果中心/旧任务中心
 * 不再是独立页面，统一落到工作台线程列表对应筛选。
 */
const ROUTE_ALIASES: Record<string, RouteKey> = {
  workspace: 'agent',
  approvals: 'agent-approvals',
  dashboard: 'today',
};

function hashQueryOf(raw: string): URLSearchParams {
  const qIndex = raw.indexOf('?');
  return new URLSearchParams(qIndex >= 0 ? raw.slice(qIndex + 1) : '');
}

/**
 * 定版兼容重定向：旧独立页 → 工作台线程列表筛选（页面组件保留，导航不再一级露出）。
 * 返回目标 hash（不带 #）；无需重定向时返回 null。
 * - agent-runs / runs / tasks（任务与运行）→ agent?filter=all
 * - agent-results / results（成果中心）→ agent?filter=delivered（保留 domain 查询）
 * - task-center / taskcenter（旧任务中心）→ agent?filter=all（新建任务在工作台 composer；
 *   定时/技能/套件/连接器/IM 的迁移落点见团队中心任务页迁移面板与审查清单）
 */
function legacyRedirectTarget(raw: string): string | null {
  const head = raw.split(/[/?#]/)[0];
  const query = hashQueryOf(raw);
  const domain = query.get('domain') ?? '';
  const withDomain = (base: string) => (domain ? `${base}&domain=${encodeURIComponent(domain)}` : base);
  if (head === 'agent-runs' || head === 'runs' || head === 'tasks') return withDomain('agent?filter=all');
  if (head === 'agent-results' || head === 'results') return withDomain('agent?filter=delivered');
  if (head === 'task-center' || head === 'taskcenter') return 'agent?filter=all';
  return null;
}

/** Hash 路由解析：#/agent/runs/{run_id} 运行深链、#/agent/threads/{thread_id} 线程深链，其余沿用 #route 风格。默认进 Agent 工作台。 */
function parseHashRoute(): { route: RouteKey; runId: string; threadId: string } {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const runMatch = raw.match(/^agent\/runs\/([^/?#]+)/);
  if (runMatch) return { route: 'agent-run', runId: decodeURIComponent(runMatch[1]), threadId: '' };
  const threadMatch = raw.match(/^agent\/threads\/([^/?#]+)/);
  if (threadMatch) return { route: 'agent', runId: '', threadId: decodeURIComponent(threadMatch[1]) };
  const key = raw.split(/[/?#]/)[0] as RouteKey;
  if (key === 'analysis' || key === 'knowledge') return { route: 'team', runId: '', threadId: '' };
  if (legacyRedirectTarget(raw)) return { route: 'agent', runId: '', threadId: '' };
  const aliased = ROUTE_ALIASES[key as string];
  if (aliased) return { route: aliased, runId: '', threadId: '' };
  return { route: ROUTE_KEYS.includes(key) ? key : 'codex-workbench', runId: '', threadId: '' };
}

/** 工作台筛选落地：#agent?filter=&domain= 的筛选存 sessionStorage 供工作台首帧消费，hash 本身亦为真源。 */
function stashFilterFromHash(): void {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const head = raw.split(/[/?#]/)[0];
  if (head !== 'agent') return;
  const query = hashQueryOf(raw);
  stashWorkbenchFilter(query.get('filter') ?? '', query.get('domain') ?? '');
}

/** 线程深链落地：id 存 sessionStorage 供工作台（前端线）消费，hash 本身亦为真源。 */
function stashThreadId(threadId: string): void {
  if (!threadId) return;
  try { sessionStorage.setItem(THREAD_ID_STORAGE_KEY, threadId); } catch { /* 存储不可用时仅靠 hash */ }
}

function formatTime(iso?: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
}

export default function App() {
  const [session, setSession] = useState<Session | null>(() => loadSession());
  const [ready, setReady] = useState(false);
  const [live, setLive] = useState(false);
  const [route, setRoute] = useState<RouteKey>(() => parseHashRoute().route);
  const [activeRunId, setActiveRunId] = useState<string>(() => parseHashRoute().runId);
  const [activeThreadId, setActiveThreadId] = useState<string>(() => parseHashRoute().threadId);
  // 定版：团队中心降级为辅助页，默认落知识库；总览/回放/协作图等旧 Tab 为兼容视图（迁移面板）。
  const [teamTab, setTeamTab] = useState<'overview' | 'tasks' | 'office' | 'approvals' | 'pipelines' | 'graph' | 'replay' | 'analysis' | 'knowledge' | 'runs'>('knowledge');
  const [teamAgentId, setTeamAgentId] = useState<string | undefined>(undefined);
  const [teamNonce, setTeamNonce] = useState(0);
  const [market, setMarket] = useState('both');
  const [, setFreshness] = useState('');
  const [pendingTickets, setPendingTickets] = useState(0);
  const [actionCount, setActionCount] = useState(0);
  // 统一 Agent 等待数（workspace 等待补充+等待批准）：与待我处理页、业务页融入条同源。
  // 导航角标 = actionCount（历史队列：工单/提案/连接器/旧运行）+ agentWaiting（统一 Agent），
  // 与待我处理页两区（统一审批 + 历史待批准）一一对应，不另造队列。
  const [agentWaiting, setAgentWaiting] = useState(0);
  const [selectionSeed, setSelectionSeed] = useState<SelectionSeed>({ keyword: '宠物智能喂食器', market: 'both', budget: 10000, nonce: 0 });
  const [listingSeed, setListingSeed] = useState<ListingSeed>({ category: '宠物智能喂食器', market: 'both', budget: 10000, nonce: 0, autoStart: false });
  const [analysisSeed, setAnalysisSeed] = useState<AnalysisSeed>({ question: '宠物智能喂食器现在入场晚不晚', nonce: 0 });
  const [runsKey, setRunsKey] = useState(0);
  useEffect(() => {
    const onPending = () => setRunsKey((key) => key + 1);
    window.addEventListener(PENDING_CHANGED_EVENT, onPending);
    return () => window.removeEventListener(PENDING_CHANGED_EVENT, onPending);
  }, []);
  const [llmStatus, setLlmStatus] = useState<import('./types').LlmStatus | null>(null);
  const liveSnapshot = useLiveSnapshot();
  useEffect(() => {
    if (!liveSnapshot) return;
    setPendingTickets(liveSnapshot.counts.pending_tickets);
    setActionCount(liveSnapshot.counts.approvals_total + liveSnapshot.agent.awaiting_approval);
  }, [liveSnapshot]);

  // 统一 Agent 等待数刷新：待处理变化事件（runsKey）与路由切换时重拉 workspace。
  useEffect(() => {
    if (!ready || !live) return;
    let cancelled = false;
    void getWorkspace()
      .then((ws) => { if (!cancelled) setAgentWaiting(ws.waiting_input.length + ws.waiting_approval.length); })
      .catch(() => { if (!cancelled) setAgentWaiting(0); });
    return () => { cancelled = true; };
  }, [ready, live, runsKey, route]);

  // 首屏线程深链（#/agent/threads/{id}）与工作台筛选落地；旧独立页首屏即归一到工作台筛选。
  useEffect(() => {
    stashThreadId(parseHashRoute().threadId);
    stashFilterFromHash();
    const raw = window.location.hash.replace(/^#\/?/, '');
    const target = legacyRedirectTarget(raw);
    if (target) window.location.hash = target;
  }, []);

  useEffect(() => {
    // /api/llm/status 为 admin-only：operator 不发请求，徽章回退健康接口口径。
    if (!live || !isAdminLike(session?.user.role)) return;
    let cancelled = false;
    void api.llmStatus()
      .then((status) => { if (!cancelled) setLlmStatus(status); })
      .catch(() => { if (!cancelled) setLlmStatus(null); });
    return () => { cancelled = true; };
  }, [live, session?.user.username, session?.user.role]);

  const connect = useCallback(async () => {
    // 去 Mock：只连接真实后端；未连通时进入真实空状态 + 连接指引。
    // 有本地真实数据缓存时先渲染工作台（毫秒级），探针并行校正连接状态；
    // 无缓存时保持原连接等待态。探针失败且无缓存才进入未连接页。
    const hasCache = hasCachedGet('/api/overview/bootstrap?market=') || hasCachedGet('/api/overview/bootstrap?market=all');
    if (hasCache) {
      setLive(true);
      setReady(true);
    } else {
      setReady(false);
    }
    const ok = await probeHealth();
    setLive(ok);
    setReady(true);
    return ok;
  }, []);

  useEffect(() => {
    if (session) void connect();
  }, [connect, session]);

  // 断线自动重试：服务恢复后自动进入，不让用户对着未连接页干等。
  useEffect(() => {
    if (!session || live) return;
    const timer = window.setInterval(() => { void connect(); }, 10000);
    return () => window.clearInterval(timer);
  }, [connect, live, session]);

  // 登录页空闲预取首屏页面 chunk：输密码的间隙把资源拉好，登录后直接渲染。
  useEffect(() => {
    if (session) return;
    const idle = window.setTimeout(() => {
      void import('./components/Overview');
      void import('./components/SelectionLab');
    }, 800);
    return () => window.clearTimeout(idle);
  }, [session]);

  // 后端会话校验：Cookie 失效（401）时回到登录页；运行中任何接口 401 同样处理。
  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    void verifySession(session).then((verified) => {
      if (!cancelled && verified === null) setSession(null);
    });
    const onUnauthorized = () => setSession(null);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => {
      cancelled = true;
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    };
    // 仅在会话建立时校验一次。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.user.username, session?.source]);

  useEffect(() => {
    if (!ready || !live) return;
    let cancelled = false;
    // 首屏分级：待办计数（工单/运行）立即加载；状态类数据（数据源/连接器/自动化提案）
    // 延迟到首屏渲染后空闲加载，慢连接下不与核心数据抢带宽。
    void (async () => {
      // 聚合接口一次请求拿到待办计数；状态聚合随后空闲加载补齐角标与新鲜度。
      let ticketPending = 0;
      let runPending = 0;
      try {
        const boot = await api.overviewBootstrap(market);
        if (cancelled) return;
        ticketPending = boot.tickets.items.filter((item) => item.status === 'pending_approval').length;
        runPending = boot.runs.items.filter((item) => item.status === 'awaiting_approval').length;
        setPendingTickets(ticketPending);
        setActionCount(ticketPending + runPending);
      } catch {
        return;
      }
      window.setTimeout(() => {
        if (cancelled) return;
        void (async () => {
          try {
            const status = await api.overviewStatus();
            if (cancelled) return;
            if (status.sources) {
              const items = status.sources.items;
              const connected = items.filter((item) => normalizeSourceHealth(item) === 'connected').length;
              const latest = items.map((item) => item.last_success_at ?? item.last_checked).filter(Boolean).sort().pop();
              setFreshness(latest ? `数据源 ${connected}/${items.length} 已连接 · 更新 ${formatTime(latest)}` : `数据源 ${connected}/${items.length} 已连接`);
            }
            const proposalPending = status.proposals.filter((item) => item.status === 'pending').length;
            const connectorPending = status.connectors?.pending_approvals ?? 0;
            setActionCount(ticketPending + runPending + proposalPending + connectorPending);
          } catch {
            // 状态聚合失败时角标保持核心计数，不阻塞使用。
          }
        })();
      }, 1200);
    })();
    return () => { cancelled = true; };
  }, [ready, live, runsKey]);

  const navigate = useCallback((next: RouteKey) => {
    // 旧路由兼容：深度分析/知识库已归入团队中心辅助页（分析为兼容视图，见迁移面板）
    if (next === 'analysis') { setTeamTab('analysis'); setTeamNonce((n) => n + 1); setRoute('team'); window.location.hash = 'team'; return; }
    if (next === 'knowledge') { setTeamTab('knowledge'); setTeamNonce((n) => n + 1); setRoute('team'); window.location.hash = 'team'; return; }
    if (next === 'agent-run') return; // 运行详情只经 goRun 深链进入
    // 定版重定向：任务与运行→全部线程筛选；成果中心→已交付筛选（筛选存 sessionStorage 供工作台消费）。
    if (next === 'agent-runs') {
      stashWorkbenchFilter('all');
      setActiveRunId(''); setActiveThreadId(''); setRoute('agent');
      window.location.hash = 'agent?filter=all';
      return;
    }
    if (next === 'agent-results') {
      stashWorkbenchFilter('delivered');
      setActiveRunId(''); setActiveThreadId(''); setRoute('agent');
      window.location.hash = 'agent?filter=delivered';
      return;
    }
    if (next === 'agent') { setActiveRunId(''); setActiveThreadId(''); stashWorkbenchFilter(''); }
    setRoute(next);
    if (window.location.hash.replace(/^#\/?/, '') !== next) window.location.hash = next;
  }, []);

  /** 进入运行现场：统一 run_id 深链 #/agent/runs/{id}，刷新/分享链接可恢复同一运行。 */
  const goRun = useCallback((runId: string) => {
    if (!runId) return;
    setActiveRunId(runId);
    setRoute('agent-run');
    const target = `/agent/runs/${encodeURIComponent(runId)}`;
    if (window.location.hash !== `#${target}`) window.location.hash = target;
  }, []);

  // 深链缺 run_id 时回到工作台，不停留在空运行页。
  useEffect(() => {
    if (route === 'agent-run' && !activeRunId) navigate('agent');
  }, [route, activeRunId, navigate]);

  // 浏览器后退/手动改 hash/刷新恢复：hash 是路由真源之一。
  useEffect(() => {
    const onHash = () => {
      const raw = window.location.hash.replace(/^#\/?/, '');
      const head = raw.split(/[/?#]/)[0];
      if (head === 'analysis') { setTeamTab('analysis'); setRoute('team'); return; }
      if (head === 'knowledge') { setTeamTab('knowledge'); setRoute('team'); return; }
      // 办公能力包路径：归入团队中心辅助页对应 Tab（模块保留，不删路由）。
      if (head === 'office') { setTeamTab('office'); setTeamNonce((n) => n + 1); setRoute('team'); return; }
      // 定版兼容重定向：旧独立页（任务与运行/成果中心/旧任务中心）→ 工作台线程列表筛选。
      const target = legacyRedirectTarget(raw);
      if (target) {
        setRoute('agent');
        setActiveRunId('');
        setActiveThreadId('');
        window.location.hash = target;
        return;
      }
      const parsed = parseHashRoute();
      setRoute(parsed.route);
      if (parsed.runId) setActiveRunId(parsed.runId);
      else if (parsed.route === 'agent') setActiveRunId('');
      setActiveThreadId(parsed.threadId);
      stashThreadId(parsed.threadId);
      stashFilterFromHash();
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const goTeam = useCallback((agentId?: string) => {
    // 定版：团队中心为辅助页，默认落知识库；指定 Agent 时仍可打开其工作台抽屉。
    setTeamTab('knowledge');
    setTeamAgentId(agentId);
    setTeamNonce((n) => n + 1);
    setRoute('team');
    window.location.hash = 'team';
  }, []);
  void goTeam;

  const goSelection = useCallback((keyword: string, nextMarket = market, budget = 10000) => {
    setMarket(nextMarket);
    setSelectionSeed({ keyword, market: nextMarket, budget, nonce: Date.now() });
    navigate('selection');
  }, [market, navigate]);

  const goListing = useCallback((category: string, nextMarket = market, budget = 10000, autoStart = true, candidate: ListingCandidateSeed | null = null) => {
    setMarket(nextMarket);
    setListingSeed({ category, market: nextMarket, budget, nonce: Date.now(), autoStart, candidate });
    navigate('listing');
  }, [market, navigate]);

  const goAnalysis = useCallback((question: string) => {
    setAnalysisSeed({ question, nonce: Date.now() });
    setTeamTab('analysis');
    setTeamNonce((n) => n + 1);
    setRoute('team');
    window.location.hash = 'team';
  }, []);

  // 定版导航（去拥挤）：工作台为唯一一等入口，待处理角标并到工作台项上；
  // 任务与运行/成果中心并入工作台线程列表筛选，待我处理保留深链页（批量/历史），
  // 三者不再一级露出。九域数据页收敛为单一「业务数据」分组二级页（按商家生命周期排序）。
  // 五大闭环的一等入口（建议卡 + 快捷 chip）在工作台主界面（前端线实现），业务页只留紧凑交接入口。
  const navGroups: ShellNavGroup[] = useMemo(() => [
    {
      label: 'Agent',
      items: [
        { key: 'codex-workbench', label: 'Agent 工作台', icon: Bot, badge: actionCount + agentWaiting },
        { key: 'agent', label: '旧工作台（回退）', icon: Bot },
      ],
    },
    // 业务数据按商家生命周期拆可折叠分组（去拥挤：默认只展开含当前路由的分组）。
    {
      label: '今日运营',
      collapsible: true,
      items: [
        { key: 'today', label: '今日待办', icon: LayoutDashboard },
        { key: 'notifications', label: '通知中心', icon: Bell },
      ],
    },
    {
      label: '商品中心',
      collapsible: true,
      items: [
        { key: 'selection', label: '选品决策', icon: ShoppingBag },
        { key: 'listing', label: '上架物料', icon: FileText },
        { key: 'products', label: '在售商品', icon: Package },
        { key: 'imports', label: '数据导入', icon: FileText },
      ],
    },
    {
      label: '交易中心',
      collapsible: true,
      items: [
        { key: 'orders', label: '订单管理', icon: ClipboardList },
        { key: 'aftersale', label: '售后工单', icon: RotateCcw, badge: pendingTickets },
      ],
    },
    {
      label: '库存履约',
      collapsible: true,
      items: [
        { key: 'inventory', label: '库存台账', icon: Boxes },
        { key: 'shipments', label: '发货记录', icon: Truck },
      ],
    },
    {
      label: '客户中心',
      collapsible: true,
      items: [
        { key: 'customers', label: '客户档案', icon: Users },
        { key: 'reviews', label: '评价管理', icon: Star },
        { key: 'support', label: '客服处理', icon: Headphones, badge: pendingTickets },
      ],
    },
    {
      label: '营销中心',
      collapsible: true,
      items: [
        { key: 'marketing', label: '活动策划', icon: Megaphone },
      ],
    },
    {
      label: '市场洞察',
      collapsible: true,
      items: [
        { key: 'hotspots', label: '热点日报', icon: Flame },
        { key: 'alerts', label: '经营告警', icon: Bell },
      ],
    },
    {
      label: '数据分析',
      collapsible: true,
      items: [
        { key: 'review', label: '经营复盘', icon: BarChart3 },
        { key: 'exports', label: '导出中心', icon: ClipboardList },
        { key: 'activity', label: '操作日志', icon: ScrollText },
      ],
    },
    {
      label: '辅助',
      items: [
        { key: 'team', label: '知识库 · 办公能力', icon: ClipboardCheck },
      ],
    },
  ], [actionCount, agentWaiting, pendingTickets]);

  // 工作台统一边栏的业务数据分组（Agent 组之外全部并入工作台边栏，去双重导航）。
  const businessNavGroups = useMemo(() => navGroups.filter((g) => g.label !== 'Agent'), [navGroups]);
  const isWorkbenchRoute = route === 'agent' || route === 'agent-run' || route === 'agent-runs' || route === 'agent-results';

  if (!session) return <LoginPage variant="operator" onLogin={setSession} />;

  // P1d：Codex 新工作台独立路由全屏渲染（不进 AppShell 三栏嵌套）；旧工作台路由零改动。
  if (route === 'codex-workbench') {
    return (
      <Suspense fallback={<LoadingState label="正在加载 Codex 工作台…" />}>
        <CodexWorkbench userName={session.user.displayName || session.user.username || 'sang'} onExit={() => navigate('agent')} />
      </Suspense>
    );
  }

  // 顶栏技术徽章已按对照调研 P0-2 移除（模型/连接状态归管理后台）；llmStatus 仍供连接判定使用。
  void llmStatus;

  return (
    <AppShell
      title="CommercePilot 运营端"
      subtitle="单商家日常运营闭环"
      navGroups={navGroups}
      route={route}
      onNavigate={(key) => navigate(key as RouteKey)}
      session={session}
      onLogout={() => { void logout().then(() => setSession(null)); }}
      variant={live && ready && isWorkbenchRoute ? 'workbench' : 'default'}
      live={live}
      onRefreshConnection={() => void connect()}
      headerExtra={(
        <>
          <LiveStatusPill className="hidden md:inline-flex" />
          <ChannelSwitcher />
          <GlobalSearch onNavigate={navigate} onSelection={goSelection} onAnalysis={goAnalysis} market={market} />
          <NotificationBell onNavigate={(key) => navigate(key as RouteKey)} />
          {/* 回退入口：默认 Codex 工作台全屏渲染，旧工作台经顶栏可达 */}
          <Button variant="outline" size="sm" onClick={() => navigate('agent')}>
            <Bot /> <span className="hidden sm:inline">旧工作台（回退）</span>
          </Button>
          {isAdminLike(session.user.role) && (
            <Button variant="outline" size="sm" onClick={() => openAdmin('overview')}>
              <Settings /> <span className="hidden sm:inline">管理后台</span>
            </Button>
          )}
        </>
      )}
    >
      {!ready ? (
        <LoadingState label="正在连接服务…" />
      ) : !live ? (
        <div className="page-shell">
          <Card className="mx-auto max-w-3xl">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-xl"><TriangleAlert className="h-5 w-5 text-destructive" /> 后端未连接：真实空状态</CardTitle>
              <CardDescription>尚未连通真实后端，选品、上架、客服、热点、复盘各页均为空状态，不展示任何模拟数据。连接后端后将自动加载真实业务数据。</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <Alert variant="destructive">
                <TriangleAlert className="h-4 w-4" />
                <AlertTitle>当前无法进入业务工作流</AlertTitle>
                <AlertDescription>未连接时不生成选品结论、不处理工单、不展示热点排行，避免把任何样本误当经营数据。已保存的真实数据都在后端，不会丢失。</AlertDescription>
              </Alert>
              <div className="rounded-lg border p-4">
                <ConnectionSettings />
              </div>
              <p className="text-sm text-muted-foreground">系统会每 10 秒自动重试连接；也可以检查网络与后端地址后点重新连接。</p>
              <Button onClick={() => void connect()}>重新连接</Button>
            </CardContent>
          </Card>
        </div>
      ) : (
        <ErrorBoundary key={isWorkbenchRoute ? 'agent' : route} label="运营页面"><div key={isWorkbenchRoute ? 'agent' : route} className={isWorkbenchRoute ? 'flex min-h-0 flex-1 flex-col' : 'live-page-in'}><Suspense fallback={<LoadingState label="正在加载页面…" />}>
          {(route === 'agent' || route === 'agent-runs') && (
            <AgentWorkspace
              initialRunId={activeRunId || undefined}
              initialThreadId={activeThreadId || undefined}
              refreshKey={runsKey}
              onOpenRun={goRun}
              onOpenApprovals={() => navigate('agent-approvals')}
              businessNavGroups={businessNavGroups}
              activeRoute={route}
              onNavigateRoute={(key) => navigate(key as RouteKey)}
            />
          )}
          {route === 'agent-approvals' && (
            <div className="page-shell">
              <h1 className="mb-3 flex items-center gap-2 text-xl font-semibold"><Inbox className="h-5 w-5" /> 待我处理</h1>
              {/* 定版：日常审批已并入工作台（边栏角标 + 线程内审批），本页保留批量审批与历史队列。 */}
              <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-primary/20 bg-primary/[0.03] p-3 text-sm" role="status">
                <p className="min-w-0 flex-1">
                  日常审批已并入 <span className="font-medium">Agent 工作台</span>：边栏角标提醒，批准在线程内完成。
                  本页保留<span className="font-medium">批量审批</span>与<span className="font-medium">历史待批准队列</span>，深链继续可用。
                </p>
                <Button size="sm" onClick={() => { stashWorkbenchFilter('waiting'); setRoute('agent'); window.location.hash = 'agent?filter=waiting'; }}>
                  去工作台处理 →
                </Button>
              </div>
              <ApprovalsQueue onOpenRun={goRun} />
            </div>
          )}
          {/* agent-results 已定版重定向到工作台「已完成」筛选（legacyRedirectTarget），不再渲染独立成果页。 */}
          {route === 'agent-run' && activeRunId && (
            <AgentWorkspace
              initialRunId={activeRunId}
              refreshKey={runsKey}
              onOpenRun={goRun}
              onOpenApprovals={() => navigate('agent-approvals')}
              businessNavGroups={businessNavGroups}
              activeRoute={route}
              onNavigateRoute={(key) => navigate(key as RouteKey)}
            />
          )}
          {route === 'agent-run' && !activeRunId && (
            <div className="page-shell">
              <p className="text-sm text-muted-foreground">链接缺少运行编号，正在回到工作台…</p>
            </div>
          )}
          {route === 'today' && (
            <>
              <Overview
                market={market}
                agentWaiting={agentWaiting}
                onNavigate={navigate}
                onSelection={goSelection}
                onAnalysis={goAnalysis}
                onRunsChanged={() => setRunsKey((key) => key + 1)}
                onOpenAdmin={() => openAdmin('sources')}
              />
            </>
          )}
          {route === 'selection' && (
            <>
              <SelectionLab
                market={market}
                seed={selectionSeed}
                onCreateListing={goListing}
                onAnalysis={goAnalysis}
                onNavigateSources={() => openAdmin('sources')}
                onNavigateCosts={() => openAdmin('costs')}
              />
            </>
          )}
          {route === 'listing' && (
            <>
              <PipelineWorkbench market={market} seed={listingSeed} onSelection={goSelection} onPrefillToProducts={() => navigate('products')} />
            </>
          )}
          {route === 'products' && (
            <>
              <ProductsCenter />
            </>
          )}
          {route === 'orders' && (
            <>
              <OrdersCenter />
            </>
          )}
          {route === 'aftersale' && (
            <>
              <AftersaleCenter onTransferToSupport={() => navigate('support')} />
            </>
          )}
          {route === 'inventory' && (
            <>
              <InventoryCenter initialTab="ledger" />
            </>
          )}
          {route === 'shipments' && (
            <>
              <InventoryCenter initialTab="shipments" />
            </>
          )}
          {route === 'customers' && (
            <>
              <CustomersCenter onOpenSupport={() => navigate('support')} />
            </>
          )}
          {route === 'reviews' && (
            <>
              <ReviewsCenter />
            </>
          )}
          {route === 'support' && (
            <>
              <SupportDesk />
            </>
          )}
          {route === 'marketing' && (
            <>
              <MarketingCenter onNavigate={(r) => navigate(r as RouteKey)} />
            </>
          )}
          {route === 'hotspots' && (
            <>
              <HotspotBrand market={market} onSelection={goSelection} onAnalysis={goAnalysis} />
            </>
          )}
          {route === 'alerts' && (
            <>
              <AlertsCenter />
            </>
          )}
          {route === 'review' && (
            <>
              <BusinessReview
                market={market}
                onNavigate={(next) => { if (next === 'admin') openAdmin('overview'); else navigate(next); }}
                onSelection={goSelection}
                onAnalysis={goAnalysis}
              />
            </>
          )}
          {route === 'notifications' && <NotificationsCenter />}
          {route === 'exports' && <ExportCenter />}
          {route === 'imports' && <ImportWizard />}
          {route === 'activity' && <ActivityTimeline />}
          {route === 'team' && (
            <TeamCenter
              key={teamNonce}
              market={market}
              analysisSeed={analysisSeed}
              initialTab={teamTab}
              initialAgentId={teamAgentId}
              onSelection={goSelection}
              onListing={goListing}
              onAnalysis={goAnalysis}
              onNavigate={(next) => navigate(next as RouteKey)}
              onOpenRun={goRun}
            />
          )}
        </Suspense></div></ErrorBoundary>
      )}
      {/* Agent 区页面自带工作台输入与审批流，浮动入口只在业务页出现，避免双入口。 */}
      {live && !route.startsWith('agent') && <AgentEntry route={route} onOpenRun={goRun} />}
    </AppShell>
  );
}
