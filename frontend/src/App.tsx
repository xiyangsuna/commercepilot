import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { BarChart3, BookOpen, FileText, Flame, Headphones, LayoutDashboard, Settings, ShoppingBag, FlaskConical, TriangleAlert } from 'lucide-react';
import { API_BASE, UNAUTHORIZED_EVENT, api, healthInfo, probeHealth } from './api';
import { loadSession, logout, openAdmin, verifySession, type Session } from './auth';
import { executorInfoOf, normalizeSourceHealth } from './types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import LoginPage from './components/LoginPage';
import { DescriptionList, LoadingState, SegmentedControl } from './components/shared';
import AppShell, { type ShellNavGroup } from './shells/AppShell';

const Overview = lazy(() => import('./components/Overview'));
const SelectionLab = lazy(() => import('./components/SelectionLab'));
const PipelineWorkbench = lazy(() => import('./components/PipelineWorkbench'));
const SupportDesk = lazy(() => import('./components/SupportDesk'));
const HotspotBrand = lazy(() => import('./components/HotspotBrand'));
const BusinessReview = lazy(() => import('./components/BusinessReview'));
const AnalysisStudio = lazy(() => import('./components/AnalysisStudio'));
const KnowledgePanel = lazy(() => import('./components/KnowledgePanel'));

export type RouteKey =
  | 'today'
  | 'selection'
  | 'listing'
  | 'support'
  | 'hotspots'
  | 'review'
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
  const [route, setRoute] = useState<RouteKey>('today');
  const [market, setMarket] = useState('both');
  const [freshness, setFreshness] = useState('');
  const [pendingTickets, setPendingTickets] = useState(0);
  const [actionCount, setActionCount] = useState(0);
  const [selectionSeed, setSelectionSeed] = useState<SelectionSeed>({ keyword: '宠物智能喂食器', market: 'both', budget: 10000, nonce: 0 });
  const [listingSeed, setListingSeed] = useState<ListingSeed>({ category: '宠物智能喂食器', market: 'both', budget: 10000, nonce: 0, autoStart: false });
  const [analysisSeed, setAnalysisSeed] = useState<AnalysisSeed>({ question: '宠物智能喂食器现在入场晚不晚', nonce: 0 });
  const [runsKey, setRunsKey] = useState(0);
  const [llmStatus, setLlmStatus] = useState<import('./types').LlmStatus | null>(null);

  useEffect(() => {
    // /api/llm/status 为 admin-only：operator 不发请求，徽章回退健康接口口径。
    if (!live || session?.user.role !== 'admin') return;
    let cancelled = false;
    void api.llmStatus()
      .then((status) => { if (!cancelled) setLlmStatus(status); })
      .catch(() => { if (!cancelled) setLlmStatus(null); });
    return () => { cancelled = true; };
  }, [live, session?.user.username, session?.user.role]);

  const connect = useCallback(async () => {
    setReady(false);
    const ok = await probeHealth();
    setLive(ok);
    setReady(true);
    return ok;
  }, []);

  useEffect(() => {
    if (session) void connect();
  }, [connect, session]);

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
      const [ticketsResult, runsResult] = await Promise.allSettled([api.tickets(), api.runs()]);
      if (cancelled) return;
      const ticketPending = ticketsResult.status === 'fulfilled' ? ticketsResult.value.items.filter((item) => item.status === 'pending_approval').length : 0;
      const runPending = runsResult.status === 'fulfilled' ? runsResult.value.items.filter((item) => item.status === 'awaiting_approval').length : 0;
      setPendingTickets(ticketPending);
      setActionCount(ticketPending + runPending);
      const isAdmin = session?.user.role === 'admin';
      window.setTimeout(() => {
        if (cancelled) return;
        void (async () => {
          const [sourcesResult, proposalsResult, connectorsResult] = await Promise.allSettled([
            // 数据源/连接器状态接口仅 admin 可用，operator 不发请求避免无谓 403。
            isAdmin ? api.sources() : Promise.reject(new Error('operator 无数据源管理权限')),
            api.automationProposals(),
            isAdmin ? api.connectorsStatus() : Promise.reject(new Error('operator 无连接器管理权限')),
          ]);
          if (cancelled) return;
          if (sourcesResult.status === 'fulfilled') {
            const items = sourcesResult.value.items;
            const connected = items.filter((item) => normalizeSourceHealth(item) === 'connected').length;
            const latest = items.map((item) => item.last_success_at ?? item.last_checked).filter(Boolean).sort().pop();
            setFreshness(latest ? `数据源 ${connected}/${items.length} 已连接 · 更新 ${formatTime(latest)}` : `数据源 ${connected}/${items.length} 已连接`);
          }
          const proposalPending = proposalsResult.status === 'fulfilled' ? proposalsResult.value.filter((item) => item.status === 'pending').length : 0;
          const connectorPending = connectorsResult.status === 'fulfilled' ? connectorsResult.value.pending_approvals : 0;
          setActionCount(ticketPending + runPending + proposalPending + connectorPending);
        })();
      }, 1200);
    })();
    return () => { cancelled = true; };
  }, [ready, live, runsKey]);

  const navigate = useCallback((next: RouteKey) => setRoute(next), []);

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
    navigate('analysis');
  }, [navigate]);

  const navGroups: ShellNavGroup[] = useMemo(() => [
    {
      label: '今日运营',
      items: [
        { key: 'today', label: '今日行动', icon: LayoutDashboard, badge: actionCount },
        { key: 'selection', label: '选品决策', icon: ShoppingBag },
        { key: 'listing', label: '上架物料', icon: FileText },
        { key: 'support', label: '客服处理', icon: Headphones, badge: pendingTickets },
        { key: 'hotspots', label: '热点日报', icon: Flame },
        { key: 'review', label: '经营复盘', icon: BarChart3 },
      ],
    },
    {
      label: '智能支撑',
      items: [
        { key: 'analysis', label: '深度分析', icon: FlaskConical },
        { key: 'knowledge', label: '知识库', icon: BookOpen },
      ],
    },
  ], [actionCount, pendingTickets]);

  if (!session) return <LoginPage variant="operator" onLogin={setSession} />;

  const execInfo = live ? executorInfoOf(healthInfo) : null;
  // 顶栏模式徽章以 /api/llm/status 为准（admin 可读）；operator 403 时回退健康接口口径。
  const engineLabel = llmStatus
    ? llmStatus.mode_label
    : healthInfo?.engine_mode === 'llm-assisted' ? 'LLM 增强' : '规则模式（未配置 LLM）';
  const llmDetail = llmStatus?.enabled ? `${llmStatus.provider ?? ''} / ${llmStatus.model ?? ''}` : '';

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
          <SegmentedControl
            value={market}
            onChange={setMarket}
            options={[{ value: 'both', label: '双市场' }, { value: 'domestic', label: '国内' }, { value: 'cross_border', label: '跨境' }]}
          />
          {live && <Badge variant={llmStatus?.enabled ? 'success' : 'warning'} className="hidden md:inline-flex">{engineLabel}</Badge>}
          {llmDetail && <Badge variant="secondary" className="hidden xl:inline-flex">{llmDetail}</Badge>}
          {!llmStatus && execInfo && <Badge variant="outline" className="hidden xl:inline-flex">执行器：{execInfo.executor}</Badge>}
          {freshness && <span className="hidden text-xs text-muted-foreground 2xl:block">{freshness}</span>}
          {session.user.role === 'admin' && (
            <Button variant="outline" size="sm" onClick={() => openAdmin('overview')}>
              <Settings /> <span className="hidden sm:inline">管理后台</span>
            </Button>
          )}
        </>
      )}
      sidebarFooter={<p className="mt-2 text-xs leading-5 text-muted-foreground">核心闭环：选品 → 上架 → 客服 → 热点 → 复盘。数据源、成本与门禁配置在管理后台。</p>}
    >
      {!ready ? (
        <LoadingState label="正在连接 CommercePilot 后端…" />
      ) : !live ? (
        <div className="page-shell">
          <Card className="mx-auto max-w-3xl">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-xl"><TriangleAlert className="h-5 w-5 text-destructive" /> 后端未连接</CardTitle>
              <CardDescription>企业运营台不会展示本地样本数据。请先启动后端服务，连接成功后将自动加载真实业务数据。</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <Alert variant="destructive">
                <TriangleAlert className="h-4 w-4" />
                <AlertTitle>当前无法进入业务工作流</AlertTitle>
                <AlertDescription>未连接时不生成选品结论、不处理工单、不展示热点排行，避免把样本误当经营数据。</AlertDescription>
              </Alert>
              <DescriptionList
                columns={1}
                items={[
                  { label: '当前 API 地址', value: API_BASE },
                  { label: '检查项', value: '后端进程、端口占用、VITE_API_BASE 配置、浏览器网络与 CORS' },
                  { label: '恢复方式', value: '启动后端后点击右上角“刷新连接”；若仍失败，请检查后端日志中的启动错误' },
                ]}
              />
              <Button onClick={() => void connect()}>重新连接</Button>
            </CardContent>
          </Card>
        </div>
      ) : (
        <Suspense fallback={<LoadingState label="正在加载页面…" />}>
          {route === 'today' && (
            <Overview
              market={market}
              onNavigate={navigate}
              onSelection={goSelection}
              onAnalysis={goAnalysis}
              onRunsChanged={() => setRunsKey((key) => key + 1)}
              onOpenAdmin={() => openAdmin('sources')}
            />
          )}
          {route === 'selection' && (
            <SelectionLab
              market={market}
              seed={selectionSeed}
              onCreateListing={goListing}
              onAnalysis={goAnalysis}
              onNavigateSources={() => openAdmin('sources')}
              onNavigateCosts={() => openAdmin('costs')}
            />
          )}
          {route === 'listing' && <PipelineWorkbench market={market} seed={listingSeed} onSelection={goSelection} />}
          {route === 'support' && <SupportDesk />}
          {route === 'hotspots' && <HotspotBrand market={market} onSelection={goSelection} onAnalysis={goAnalysis} />}
          {route === 'review' && (
            <BusinessReview
              market={market}
              onNavigate={(next) => { if (next === 'admin') openAdmin('overview'); else navigate(next); }}
              onSelection={goSelection}
              onAnalysis={goAnalysis}
            />
          )}
          {route === 'analysis' && <AnalysisStudio market={market} seed={analysisSeed} onSelection={goSelection} onListing={goListing} />}
          {route === 'knowledge' && <KnowledgePanel />}
        </Suspense>
      )}
    </AppShell>
  );
}
