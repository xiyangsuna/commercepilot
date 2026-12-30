import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { Inbox, Settings, TriangleAlert } from 'lucide-react';
import ErrorBoundary from './components/ErrorBoundary';
import { PENDING_CHANGED_EVENT, UNAUTHORIZED_EVENT, api, createAgentTask, getWorkspace, hasCachedGet, probeHealth } from './api';
import { isAdminLike, loadSession, logout, openAdmin, verifySession, type Session } from './auth';
import { normalizeSourceHealth } from './types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import GlobalSearch from './components/GlobalSearch';
import ChannelSwitcher from './components/ChannelSwitcher';
import NotificationBell from './components/NotificationBell';
import LoginPage from './components/LoginPage';
import { LoadingState } from './components/shared';
import AppShell from './shells/AppShell';
import { buildNavGroups, parseHashRoute, stashFilterFromHash, stashThreadId, type AnalysisSeed, type ListingCandidateSeed, type ListingSeed, type RouteKey, type SelectionSeed } from './shells/navigation';
export type { AnalysisSeed, ListingCandidateSeed, ListingSeed, RouteKey, SelectionSeed } from './shells/navigation';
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
const WorkbenchHome = lazy(() => import('./components/WorkbenchHome'));
const LoopCenter = lazy(() => import('./components/LoopCenter'));
const NotificationsCenter = lazy(() => import('./components/gap/NotificationsCenter'));
const ExportCenter = lazy(() => import('./components/gap/ExportCenter'));
const ImportWizard = lazy(() => import('./components/gap/ImportWizard'));
const ActivityTimeline = lazy(() => import('./components/gap/ActivityTimeline'));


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
    if (raw && raw.split(/[/?#]/)[0] !== 'codex-workbench') window.location.hash = 'codex-workbench';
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
    // P1e：旧工作台下线——agent 系与业务模块路由统一落新工作台（模块经事件/暂存打开）。
    if (next === 'agent' || next === 'agent-runs' || next === 'agent-results') {
      setActiveRunId(''); setActiveThreadId('');
      setRoute('codex-workbench');
      window.location.hash = 'codex-workbench';
      window.dispatchEvent(new CustomEvent('cw-open-module', { detail: null }));
      return;
    }
    if (next !== 'codex-workbench') {
      try { sessionStorage.setItem('cw-module', next); } catch { /* 忽略 */ }
      setRoute('codex-workbench');
      window.location.hash = 'codex-workbench';
      window.dispatchEvent(new CustomEvent('cw-open-module', { detail: next }));
      return;
    }
    setRoute(next);
    if (window.location.hash.replace(/^#\/?/, '') !== next) window.location.hash = next;
  }, []);

  /** 进入运行现场：统一 run_id 深链 #/agent/runs/{id}，刷新/分享链接可恢复同一运行。 */
  const goRun = useCallback((runId: string) => {
    if (!runId) return;
    try { sessionStorage.setItem('cw-open-run', runId); } catch { /* 忽略 */ }
    setRoute('codex-workbench');
    window.location.hash = 'codex-workbench';
    window.dispatchEvent(new CustomEvent('cw-open-run', { detail: runId }));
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
      if (head === 'analysis') setTeamTab('analysis');
      if (head === 'knowledge' || head === 'office') { setTeamTab(head === 'office' ? 'office' : 'knowledge'); setTeamNonce((n) => n + 1); }
      const parsed = parseHashRoute();
      setRoute(parsed.route);
      const mod = (() => { try { return sessionStorage.getItem('cw-module'); } catch { return null; } })();
      if (mod) window.dispatchEvent(new CustomEvent('cw-open-module', { detail: mod }));
      const openRun = (() => { try { return sessionStorage.getItem('cw-open-run'); } catch { return null; } })();
      if (openRun) window.dispatchEvent(new CustomEvent('cw-open-run', { detail: openRun }));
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

  // D12 热点链交接：日报页点选热点 → 以 loop_internal 交接建选品 Run
  // （输入快照带热点关键词），再进入选品页；日报页内不直接生成选品
  // 草稿。交接建 Run 失败不挡导航（选品页仍可手动发起），只静默降级。
  const goSelectionFromHotspot = useCallback((keyword: string, nextMarket = market, budget = 10000) => {
    void createAgentTask({
      instruction: `基于热点日报点选的热点「${keyword}」做选品分析：先给出市场与利润测算，再决定是否形成选品草稿。`,
      trigger_source: 'loop_internal',
      context: { domain: 'selection', resource_ids: [], time_range: null, selection: { market: nextMarket, keyword } },
      constraints: { allow_external_send: false, allow_purchase: false, allow_listing: false, forbidden_actions: ['external_send', 'purchase'] },
      budget: { max_steps: 12, max_tool_calls: 40, max_credits: 3, max_wall_seconds: 300 },
      expected_artifacts: ['selection_decision'],
    }).catch(() => undefined);
    goSelection(keyword, nextMarket, budget);
  }, [market, goSelection]);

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
  // 任务与运行/成果中心并入工作台线程列表筛选，待我处理保留深链页（批量/历史）。
  // 九域数据页收敛为单一「业务数据」分组二级页（按商家生命周期排序）。
  // 五大闭环的一等入口（建议卡 + 快捷 chip）在工作台主界面（前端线实现），业务页只留紧凑交接入口。
  // 阶段 A（2026-12-30 重构）：导航分组定义已抽到 shells/navigation.ts 的 buildNavGroups，
  // 并在其首位新增「工作台」组（工作台首页 / 待我处理 / 真实闭环）——待我处理由深链页提为一级入口，
  // 其余分组与角标口径不变。
  const navGroups = useMemo(
    () => buildNavGroups({ actionCount, agentWaiting, pendingTickets }),
    [actionCount, agentWaiting, pendingTickets],
  );

  // 工作台统一边栏的业务数据分组（Agent 组之外全部并入工作台边栏，去双重导航）。
  const businessNavGroups = useMemo(() => navGroups.filter((g) => g.label !== 'Agent'), [navGroups]);
  const isWorkbenchRoute = route === 'agent' || route === 'agent-run' || route === 'agent-runs' || route === 'agent-results';

  // P1e：旧业务模块页渲染函数——新工作台模块态与兼容壳路由共用同一份组件树，零复制。
  const renderModulePage = (key: RouteKey) => (
    <>
          {key === 'home' && (
            <WorkbenchHome
              actionCount={actionCount}
              agentWaiting={agentWaiting}
              pendingTickets={pendingTickets}
              onNavigate={navigate}
            />
          )}
          {key === 'loop-center' && <LoopCenter />}
          {key === 'agent-approvals' && (
            <div className="page-shell">
              {/* 批 2 定版：审批中心为一级页面（逐项审批主入口），计数与导航角标、
                  工作台首页待我处理卡同源（actionCount + agentWaiting）。 */}
              <h1 className="mb-1 flex items-center gap-2 text-xl font-semibold">
                <Inbox className="h-5 w-5" /> 审批中心
                <span className="tnum rounded-full bg-destructive px-2 py-0.5 text-xs font-semibold text-white">{actionCount + agentWaiting}</span>
              </h1>
              <p className="mb-4 text-[13px] text-muted-foreground">
                待审批 {actionCount + agentWaiting} · 审批模式：逐项审批（写动作先落草稿，批准后才对外执行；同一草稿带版本校验，内容变化后批准自动失效）
              </p>
              <ApprovalsQueue onOpenRun={goRun} />
            </div>
          )}
          {/* agent-results 已定版重定向到工作台「已完成」筛选（legacyRedirectTarget），不再渲染独立成果页。 */}
          {key === 'agent-run' && activeRunId && (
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
          {key === 'agent-run' && !activeRunId && (
            <div className="page-shell">
              <p className="text-sm text-muted-foreground">链接缺少运行编号，正在回到工作台…</p>
            </div>
          )}
          {key === 'today' && (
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
          {key === 'selection' && (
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
          {key === 'listing' && (
            <>
              <PipelineWorkbench market={market} seed={listingSeed} onSelection={goSelection} onPrefillToProducts={() => navigate('products')} />
            </>
          )}
          {key === 'products' && (
            <>
              <ProductsCenter />
            </>
          )}
          {key === 'orders' && (
            <>
              <OrdersCenter />
            </>
          )}
          {key === 'aftersale' && (
            <>
              <AftersaleCenter onTransferToSupport={() => navigate('support')} />
            </>
          )}
          {key === 'inventory' && (
            <>
              <InventoryCenter initialTab="ledger" />
            </>
          )}
          {key === 'shipments' && (
            <>
              <InventoryCenter initialTab="shipments" />
            </>
          )}
          {key === 'customers' && (
            <>
              <CustomersCenter onOpenSupport={() => navigate('support')} />
            </>
          )}
          {key === 'reviews' && (
            <>
              <ReviewsCenter />
            </>
          )}
          {key === 'support' && (
            <>
              <SupportDesk />
            </>
          )}
          {key === 'marketing' && (
            <>
              <MarketingCenter onNavigate={(r) => navigate(r as RouteKey)} />
            </>
          )}
          {key === 'hotspots' && (
            <>
              <HotspotBrand market={market} onSelection={goSelectionFromHotspot} onAnalysis={goAnalysis} />
            </>
          )}
          {key === 'alerts' && (
            <>
              <AlertsCenter />
            </>
          )}
          {key === 'review' && (
            <>
              <BusinessReview
                market={market}
                onNavigate={(next) => { if (next === 'admin') openAdmin('overview'); else navigate(next); }}
                onSelection={goSelection}
                onAnalysis={goAnalysis}
              />
            </>
          )}
          {key === 'notifications' && <NotificationsCenter />}
          {key === 'exports' && <ExportCenter />}
          {key === 'imports' && <ImportWizard />}
          {key === 'activity' && <ActivityTimeline />}
          {key === 'team' && (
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
    </>
  );

  if (!session) return <LoginPage variant="operator" onLogin={setSession} />;

  // P1d：Codex 新工作台独立路由全屏渲染（不进 AppShell 三栏嵌套）；旧工作台路由零改动。
  if (route === 'codex-workbench') {
    return (
      <Suspense fallback={<LoadingState label="正在加载 Codex 工作台…" />}>
        <CodexWorkbench
          variant="operator"
          userName={session.user.displayName || session.user.username || 'sang'}
          headerExtra={<NotificationBell onNavigate={(key) => navigate(key as RouteKey)} />}
          modules={businessNavGroups.map((g) => ({ label: g.label, items: g.items.map((it) => ({ key: it.key, label: it.label, badge: it.badge, badgeTone: it.badgeTone })) }))}
          renderModule={(key) => (
            <ErrorBoundary key={key} label="业务模块">
              <Suspense fallback={<LoadingState label="正在加载模块…" />}>
                <div className="page-shell">{renderModulePage(key as RouteKey)}</div>
              </Suspense>
            </ErrorBoundary>
          )}
        />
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
          {renderModulePage(route)}
        </Suspense></div></ErrorBoundary>
      )}
      {/* Agent 区页面自带工作台输入与审批流，浮动入口只在业务页出现，避免双入口。 */}
    </AppShell>
  );
}
