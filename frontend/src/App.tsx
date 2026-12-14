import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { BarChart3, Bell, Bot, Boxes, ClipboardList, FileText, Flame, Headphones, LayoutDashboard, Megaphone, Package, RotateCcw, ScrollText, Settings, ShoppingBag, Star, TriangleAlert, Truck, Users } from 'lucide-react';
import ErrorBoundary from './components/ErrorBoundary';
import { PENDING_CHANGED_EVENT, UNAUTHORIZED_EVENT, api, hasCachedGet, probeHealth } from './api';
import { isAdminLike, loadSession, logout, openAdmin, verifySession, type Session } from './auth';
import { normalizeSourceHealth } from './types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import GlobalSearch from './components/GlobalSearch';
import ChannelSwitcher from './components/ChannelSwitcher';
import NotificationBell from './components/NotificationBell';
import AgentEntry from './components/AgentEntry';
import LoginPage from './components/LoginPage';
import { LoadingState } from './components/shared';
import AppShell, { type ShellNavGroup } from './shells/AppShell';
import { LiveStatusPill, liveClient, useLiveSnapshot } from './live';
import { isMockSession } from './mock';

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
const ResidentAgentCard = lazy(() => import('./components/ResidentAgentCard'));
const TeamStatusBar = lazy(() => import('./components/TeamStatusBar'));
const NotificationsCenter = lazy(() => import('./components/gap/NotificationsCenter'));
const ExportCenter = lazy(() => import('./components/gap/ExportCenter'));
const ImportWizard = lazy(() => import('./components/gap/ImportWizard'));
const ActivityTimeline = lazy(() => import('./components/gap/ActivityTimeline'));

export type RouteKey =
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

function formatTime(iso?: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
}

export default function App() {
  const [session, setSession] = useState<Session | null>(() => loadSession());
  const [ready, setReady] = useState(false);
  const [live, setLive] = useState(false);
  const [route, setRoute] = useState<RouteKey>(() => {
    const hash = window.location.hash.replace('#', '') as RouteKey;
    return ['today','selection','listing','products','orders','aftersale','inventory','shipments','customers','support','reviews','marketing','hotspots','alerts','review','notifications','exports','imports','activity','team'].includes(hash) ? hash : 'today';
  });
  const [teamTab, setTeamTab] = useState<'overview' | 'pipelines' | 'graph' | 'replay' | 'analysis' | 'knowledge' | 'runs'>('overview');
  const [teamAgentId, setTeamAgentId] = useState<string | undefined>(undefined);
  const [teamNonce, setTeamNonce] = useState(0);
  const [market, setMarket] = useState('both');
  const [, setFreshness] = useState('');
  const [pendingTickets, setPendingTickets] = useState(0);
  const [actionCount, setActionCount] = useState(0);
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
    if (isMockSession()) {
      liveClient.stop();
      setLive(true);
      setReady(true);
      return true;
    }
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
    // 旧路由兼容：深度分析/知识库已归入 Agent 团队中心
    if (next === 'analysis') { setTeamTab('analysis'); setTeamNonce((n) => n + 1); setRoute('team'); window.location.hash = 'team'; return; }
    if (next === 'knowledge') { setTeamTab('knowledge'); setTeamNonce((n) => n + 1); setRoute('team'); window.location.hash = 'team'; return; }
    setRoute(next);
    if (window.location.hash.replace('#', '') !== next) window.location.hash = next;
  }, []);

  // 浏览器后退/手动改 hash/刷新恢复：hash 是路由真源之一。
  useEffect(() => {
    const onHash = () => {
      const hash = window.location.hash.replace('#', '') as RouteKey;
      if (hash === 'analysis') { setTeamTab('analysis'); setRoute('team'); return; }
      if (hash === 'knowledge') { setTeamTab('knowledge'); setRoute('team'); return; }
      if (['today','selection','listing','products','orders','aftersale','inventory','shipments','customers','support','reviews','marketing','hotspots','alerts','review','notifications','exports','imports','activity','team'].includes(hash)) setRoute(hash);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const goTeam = useCallback((agentId?: string) => {
    setTeamTab('overview');
    setTeamAgentId(agentId);
    setTeamNonce((n) => n + 1);
    setRoute('team');
    window.location.hash = 'team';
  }, []);

  // 驻场卡跳转：route='team' 进工作台，其余按 route 跳对应业务域页（R-C 接线要求）。
  const goResident = useCallback((route: string, agentId?: string) => {
    if (route === 'team') goTeam(agentId);
    else navigate(route as RouteKey);
  }, [goTeam, navigate]);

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

  const navGroups: ShellNavGroup[] = useMemo(() => [
    {
      label: '今日运营',
      items: [
        { key: 'today', label: '今日待办', icon: LayoutDashboard, badge: actionCount },
        { key: 'notifications', label: '通知中心', icon: Bell },
      ],
    },
    {
      label: '商品中心',
      items: [
        { key: 'selection', label: '选品决策', icon: ShoppingBag },
        { key: 'listing', label: '上架物料', icon: FileText },
        { key: 'products', label: '在售商品', icon: Package },
        { key: 'imports', label: '数据导入', icon: FileText },
      ],
    },
    {
      label: '交易中心',
      items: [
        { key: 'orders', label: '订单管理', icon: ClipboardList },
        { key: 'aftersale', label: '售后工单', icon: RotateCcw, badge: pendingTickets },
      ],
    },
    {
      label: '库存履约',
      items: [
        { key: 'inventory', label: '库存台账', icon: Boxes },
        { key: 'shipments', label: '发货记录', icon: Truck },
      ],
    },
    {
      label: '客户中心',
      items: [
        { key: 'customers', label: '客户档案', icon: Users },
        { key: 'reviews', label: '评价管理', icon: Star },
        { key: 'support', label: '客服处理', icon: Headphones, badge: pendingTickets },
      ],
    },
    {
      label: '营销中心',
      items: [
        { key: 'marketing', label: '活动策划', icon: Megaphone },
      ],
    },
    {
      label: '市场洞察',
      items: [
        { key: 'hotspots', label: '热点日报', icon: Flame },
        { key: 'alerts', label: '经营告警', icon: Bell },
      ],
    },
    {
      label: '数据分析',
      items: [
        { key: 'review', label: '经营复盘', icon: BarChart3 },
        { key: 'exports', label: '导出中心', icon: ClipboardList },
        { key: 'activity', label: '操作日志', icon: ScrollText },
      ],
    },
    {
      label: 'Agent 团队中心',
      items: [
        { key: 'team', label: 'Agent 团队', icon: Bot },
      ],
    },
  ], [actionCount, pendingTickets]);

  if (!session) return <LoginPage variant="operator" onLogin={setSession} />;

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
      live={live}
      onRefreshConnection={() => void connect()}
      headerExtra={(
        <>
          {session.source === 'contract-mock' ? <Badge variant="warning" className="whitespace-nowrap">演示数据（Mock）· 实时静态</Badge> : <LiveStatusPill className="hidden md:inline-flex" />}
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
              <CardTitle className="flex items-center gap-2 text-xl"><TriangleAlert className="h-5 w-5 text-destructive" /> 服务未连接</CardTitle>
              <CardDescription>企业运营台不会展示本地样本数据。服务恢复后将自动加载真实业务数据；如长时间未恢复，请联系管理员检查服务状态。</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <Alert variant="destructive">
                <TriangleAlert className="h-4 w-4" />
                <AlertTitle>当前无法进入业务工作流</AlertTitle>
                <AlertDescription>未连接时不生成选品结论、不处理工单、不展示热点排行，避免把样本误当经营数据。</AlertDescription>
              </Alert>
              <p className="text-sm text-muted-foreground">服务暂时连不上，系统会每 10 秒自动重试。你的数据都保存在服务器上，不会丢失；也可以先检查一下网络，再点重新连接。</p>
              <Button onClick={() => void connect()}>重新连接</Button>
            </CardContent>
          </Card>
        </div>
      ) : (
        <ErrorBoundary key={route} label="运营页面"><div key={route} className="live-page-in"><Suspense fallback={<LoadingState label="正在加载页面…" />}>
          {route === 'today' && (
            <>
              <TeamStatusBar onNavigate={() => goTeam()} className="mb-4" />
              <Overview
                market={market}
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
              <ResidentAgentCard domain="selection" onNavigate={goResident} className="mb-4" />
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
              <ResidentAgentCard domain="listing" onNavigate={goResident} className="mb-4" />
              <PipelineWorkbench market={market} seed={listingSeed} onSelection={goSelection} onPrefillToProducts={() => navigate('products')} />
            </>
          )}
          {route === 'products' && (
            <>
              <ResidentAgentCard domain="products" onNavigate={goResident} className="mb-4" />
              <ProductsCenter />
            </>
          )}
          {route === 'orders' && (
            <>
              <ResidentAgentCard domain="orders" onNavigate={goResident} className="mb-4" />
              <OrdersCenter />
            </>
          )}
          {route === 'aftersale' && (
            <>
              <ResidentAgentCard domain="orders" onNavigate={goResident} className="mb-4" />
              <AftersaleCenter onTransferToSupport={() => navigate('support')} />
            </>
          )}
          {route === 'inventory' && (
            <>
              <ResidentAgentCard domain="inventory" onNavigate={goResident} className="mb-4" />
              <InventoryCenter initialTab="ledger" />
            </>
          )}
          {route === 'shipments' && (
            <>
              <ResidentAgentCard domain="inventory" onNavigate={goResident} className="mb-4" />
              <InventoryCenter initialTab="shipments" />
            </>
          )}
          {route === 'customers' && (
            <>
              <ResidentAgentCard domain="customers" onNavigate={goResident} className="mb-4" />
              <CustomersCenter onOpenSupport={() => navigate('support')} />
            </>
          )}
          {route === 'reviews' && (
            <>
              <ResidentAgentCard domain="customers" onNavigate={goResident} className="mb-4" />
              <ReviewsCenter />
            </>
          )}
          {route === 'support' && (
            <>
              <ResidentAgentCard domain="support" onNavigate={goResident} className="mb-4" />
              <SupportDesk />
            </>
          )}
          {route === 'marketing' && (
            <>
              <ResidentAgentCard domain="marketing" onNavigate={goResident} className="mb-4" />
              <MarketingCenter onNavigate={(r) => navigate(r as RouteKey)} />
            </>
          )}
          {route === 'hotspots' && (
            <>
              <ResidentAgentCard domain="hotspots" onNavigate={goResident} className="mb-4" />
              <HotspotBrand market={market} onSelection={goSelection} onAnalysis={goAnalysis} />
            </>
          )}
          {route === 'alerts' && (
            <>
              <ResidentAgentCard domain="hotspots" onNavigate={goResident} className="mb-4" />
              <AlertsCenter />
            </>
          )}
          {route === 'review' && (
            <>
              <ResidentAgentCard domain="review" onNavigate={goResident} className="mb-4" />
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
            />
          )}
        </Suspense></div></ErrorBoundary>
      )}
      {live && <AgentEntry route={route} onAnalysis={goAnalysis} />}
    </AppShell>
  );
}
