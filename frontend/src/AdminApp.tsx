import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BarChart3, BookOpen, Bot, Building2, Coins, Cpu, Database, FlaskConical, Globe, History, LayoutDashboard, Lock, MessageSquareText, MonitorSmartphone, Palette, PlugZap, ScrollText, ServerCog, ShieldCheck, Sparkles, Store, UserRoundSearch, Users, Wallet } from 'lucide-react';
import ErrorBoundary from './components/ErrorBoundary';
import { UNAUTHORIZED_EVENT, api, probeHealth } from './api';
import type { LlmStatus } from './types';
import { clearSession, isAdminLike, loadSession, logout, openOperator, verifySession, type Session } from './auth';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import LoginPage from './components/LoginPage';
import { DescriptionList, LoadingState } from './components/shared';
import AppShell, { type ShellNavGroup } from './shells/AppShell';
import ConnectionSettings from './components/ConnectionSettings';

const SourcesPanel = lazy(() => import('./components/SourcesPanel'));
const ShopSettings = lazy(() => import('./components/gap/ShopSettings'));
const BackupCenter = lazy(() => import('./components/gap/BackupCenter'));
const EvalPanel = lazy(() => import('./components/EvalPanel'));
const AutomationPanel = lazy(() => import('./components/AutomationPanel'));
const RunsPanel = lazy(() => import('./components/RunsPanel'));
const AdminPages = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.AdminOverview })));
const MerchantCosts = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.MerchantCosts })));
const UsersRoles = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.UsersRoles })));
const SystemHealth = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.SystemHealth })));
const LlmConfig = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.LlmConfig })));
const PolicyAdmin = lazy(() => import('./components/admin/PolicyAdmin'));
const AgentPlatform = lazy(() => import('./components/admin/AgentPlatform'));
// 运行控制台 Lab（批 1 定版）：完整 Run 控制台（事件流/trace/工具调用/成本）
// 只在管理端以管理员 Lab 形态出现；运营端对话只保留「问 Agent」侧抽屉。
const CodexLab = lazy(() => import('./components/lab'));
const KnowledgeAdmin = lazy(() => import('./components/admin/KnowledgeAdmin'));
const ChannelsAdmin = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.ChannelsAdmin })));
// 治理控制台（deep2-governance）：模型管理归位 L 线组件，治理新页面在 components/governance/
const ModelProvidersAdmin = lazy(() => import('./components/ModelProvidersAdmin'));
const GovMetricsStrip = lazy(() => import('./components/governance/GovOverview').then((module) => ({ default: module.GovMetricsStrip })));
const GovUserDetail = lazy(() => import('./components/governance/UserDetail'));
const GovPersonalization = lazy(() => import('./components/governance/Personalization'));
const GovOrg = lazy(() => import('./components/governance/OrgAdmin'));
const GovSecurity = lazy(() => import('./components/governance/SecurityAdmin'));
const GovTerminals = lazy(() => import('./components/governance/TerminalsAdmin'));
const GovEmployees = lazy(() => import('./components/governance/EmployeesAdmin'));
const GovAssets = lazy(() => import('./components/governance/AssetsAdmin'));
const GovPublish = lazy(() => import('./components/governance/PublishAdmin'));
const GovUsage = lazy(() => import('./components/governance/UsageAdmin'));
const GovStats = lazy(() => import('./components/governance/StatsAdmin'));
const GovAudit = lazy(() => import('./components/governance/AuditAdmin'));
const GovOpenPlatform = lazy(() => import('./components/governance/OpenPlatformAdmin'));
const GovIntegrations = lazy(() => import('./components/governance/IntegrationsAdmin'));
// 版本化中心（deep2-versioning）与连接器配置面（deep2-notify / deep2-pm）
const VersionCenter = lazy(() => import('./components/VersionCenter'));
const NotifyConnectors = lazy(() => import('./components/ConnectorsAdmin'));
const PmConnectors = lazy(() => import('./components/PmConnectorsAdmin'));
// 自我更新治理（线 B）：GitHub 侦察/提案审批/集成记录
const SelfUpdateAdmin = lazy(() => import('./components/admin/SelfUpdateAdmin'));
// M2 决策记忆治理：decision_records + 商家记忆可查可删可纠正
const DecisionMemoryAdmin = lazy(() => import('./components/admin/DecisionMemoryAdmin'));

type AdminRoute = 'overview' | 'sources' | 'costs' | 'users' | 'audit' | 'automation' | 'eval' | 'runs' | 'system' | 'llm' | 'policies' | 'platform' | 'knowledge' | 'channels' | 'shop-settings' | 'backups' | 'models' | 'gov-user-detail' | 'gov-personal' | 'gov-org' | 'gov-security' | 'gov-terminals' | 'gov-employees' | 'gov-assets' | 'gov-publish' | 'gov-usage' | 'gov-stats' | 'gov-open' | 'gov-integrations' | 'versions' | 'notify-connectors' | 'pm-connectors' | 'self-update' | 'decision-memory' | 'lab';

const ADMIN_ROUTES: AdminRoute[] = ['overview', 'sources', 'costs', 'users', 'audit', 'automation', 'eval', 'runs', 'system', 'llm', 'policies', 'platform', 'knowledge', 'channels', 'shop-settings', 'backups', 'models', 'gov-user-detail', 'gov-personal', 'gov-org', 'gov-security', 'gov-terminals', 'gov-employees', 'gov-assets', 'gov-publish', 'gov-usage', 'gov-stats', 'gov-open', 'gov-integrations', 'versions', 'notify-connectors', 'pm-connectors', 'self-update', 'decision-memory', 'lab'];

function initialRoute(): AdminRoute {
  const hash = window.location.hash.replace('#', '') as AdminRoute;
  return ADMIN_ROUTES.includes(hash) ? hash : 'overview';
}

export default function AdminApp() {
  const [session, setSession] = useState<Session | null>(() => loadSession());
  const [ready, setReady] = useState(false);
  const [live, setLive] = useState(false);
  const [route, setRoute] = useState<AdminRoute>(() => initialRoute());
  const [runsKey] = useState(0);

  // 批 6：仅数据拉取部分改 react-query（LLM 状态徽标）；会话校验 effect 与
  // 10s 连接重试 effect 一行不动。原口径：未连通/非管理员不拉取，失败静默给 null。
  const llmStatusQuery = useQuery({
    queryKey: ['admin', 'llm-status', session?.user.username ?? '', session?.user.role ?? ''],
    queryFn: () => api.llmStatus(),
    enabled: live && isAdminLike(session?.user.role),
  });
  const llmStatus: LlmStatus | null = llmStatusQuery.data ?? null;

  const connect = useCallback(async () => {
    // 去 Mock：只连接真实后端；未连通时进入真实空状态 + 连接指引。
    setReady(false);
    const ok = await probeHealth();
    setLive(ok);
    setReady(true);
    return ok;
  }, []);

  useEffect(() => {
    if (isAdminLike(session?.user.role)) void connect();
  }, [connect, session]);

  // 断线自动重试：服务恢复后自动进入管理后台。
  useEffect(() => {
    if (!isAdminLike(session?.user.role) || live) return;
    const timer = window.setInterval(() => { void connect(); }, 10000);
    return () => window.clearInterval(timer);
  }, [connect, live, session]);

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

  const navigate = useCallback((next: AdminRoute) => {
    setRoute(next);
    window.location.hash = next;
  }, []);

  // 浏览器后退/手动改 hash 时同步路由。
  useEffect(() => {
    const onHash = () => {
      const hash = window.location.hash.replace('#', '') as AdminRoute;
      if (ADMIN_ROUTES.includes(hash)) setRoute(hash);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  // 治理控制台菜单（deep2-governance）：按参考菜单六分组，既有页面归位不重写。
  const navGroups: ShellNavGroup[] = useMemo(() => [
    {
      label: '工作台',
      items: [{ key: 'overview', label: '管理概览', icon: LayoutDashboard }],
    },
    {
      label: '用户与体验',
      items: [
        { key: 'users', label: '用户管理', icon: Users },
        { key: 'gov-user-detail', label: '用户详情', icon: UserRoundSearch },
        { key: 'gov-personal', label: '个性化配置', icon: Palette },
      ],
    },
    {
      label: '组织与安全',
      items: [
        { key: 'gov-org', label: '组织管理', icon: Building2 },
        { key: 'gov-security', label: '安全管控', icon: ShieldCheck },
        { key: 'gov-terminals', label: '用户终端', icon: MonitorSmartphone },
      ],
    },
    {
      label: 'AI 管理',
      items: [
        { key: 'models', label: '模型管理', icon: Cpu },
        { key: 'gov-employees', label: '数字员工', icon: Bot },
        { key: 'gov-assets', label: 'AI 资产管理', icon: Sparkles },
        { key: 'versions', label: '版本中心', icon: History },
        { key: 'platform', label: 'Agent 平台', icon: Bot },
        { key: 'lab', label: '运行控制台 Lab', icon: FlaskConical },
        { key: 'knowledge', label: '知识库管理', icon: BookOpen },
        { key: 'eval', label: '评估与发布门禁', icon: ShieldCheck },
        { key: 'decision-memory', label: '决策与记忆', icon: BookOpen },
        { key: 'llm', label: 'LLM 配置状态', icon: Sparkles },
      ],
    },
    {
      label: '数据与运营',
      items: [
        { key: 'gov-usage', label: '订阅与用量', icon: Wallet },
        { key: 'gov-stats', label: '数据统计', icon: BarChart3 },
        { key: 'audit', label: '日志审计', icon: ScrollText },
        { key: 'gov-publish', label: '网页发布', icon: Globe },
        { key: 'costs', label: '商家成本配置', icon: Coins },
        { key: 'policies', label: '客服政策库', icon: MessageSquareText },
        { key: 'shop-settings', label: '店铺设置', icon: Store },
        { key: 'automation', label: '自动化任务', icon: Bot },
        { key: 'runs', label: '运行记录', icon: History },
        { key: 'system', label: '系统健康与备份', icon: ServerCog },
        { key: 'backups', label: '备份与恢复', icon: ServerCog },
      ],
    },
    {
      label: '开放与集成',
      items: [
        { key: 'gov-open', label: '开放平台', icon: Globe },
        { key: 'self-update', label: '自我更新', icon: Sparkles },
        { key: 'gov-integrations', label: '集成管理', icon: PlugZap },
        { key: 'notify-connectors', label: '通知连接器', icon: PlugZap },
        { key: 'pm-connectors', label: '项目连接器', icon: PlugZap },
        { key: 'sources', label: '数据源与连接器', icon: Database },
        { key: 'channels', label: '店铺与渠道', icon: Store },
      ],
    },
  ], []);

  if (!session) return <LoginPage variant="admin" onLogin={setSession} />;

  if (!isAdminLike(session.user.role)) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4 py-10">
        <Card className="w-full max-w-lg">
          <CardHeader>
            <p className="text-xs font-medium text-ink-3">管理后台</p>
            <CardTitle className="flex items-center gap-2 text-display font-bold"><Lock className="h-5 w-5 text-destructive" /> 无权访问管理后台</CardTitle>
            <CardDescription>管理后台仅限管理员（admin/owner）角色。当前账号为 {session.user.displayName}（{session.user.role}），路由守卫已拒绝访问。</CardDescription>
          </CardHeader>
          <CardContent className="space-y-8">
            <Alert variant="destructive">
              <Lock className="h-4 w-4" />
              <AlertTitle>403 · 角色不匹配</AlertTitle>
              <AlertDescription>数据源密钥、成本配置、用户角色、审计与发布门禁属于管理员治理范围，运营账号不能进入。</AlertDescription>
            </Alert>
            <DescriptionList columns={1} items={[
              { label: '当前账号', value: session.user.username },
              { label: '当前角色', value: <Badge variant="info">{session.user.role}</Badge> },
              { label: '可访问入口', value: '运营端（选品、上架、客服、热点、复盘、深度分析）' },
            ]} />
            <div className="flex flex-wrap gap-2">
              <Button onClick={openOperator}>返回运营端</Button>
              <Button variant="outline" onClick={() => { clearSession(); setSession(null); }}>切换管理员账号</Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  // 运行控制台 Lab：全屏接管（控制台自带边栏/顶栏），左下角浮动返回管理概览。
  // 运营端运行深链（#/agent/runs/{id}）也落到这里：runId 经 sessionStorage
  // 暂存（cw-open-run）由控制台首帧消费定位。
  if (route === 'lab' && ready && live) {
    return (
      <div className="relative">
        <button
          type="button"
          onClick={() => navigate('overview')}
          className="fixed bottom-4 left-4 z-90 rounded-full bg-foreground px-4 py-2.5 text-[13px] font-medium text-white shadow-lg"
        >
          ← 返回管理概览
        </button>
        <Suspense fallback={<LoadingState label="正在加载运行控制台…" />}>
          <CodexLab userName={session.user.displayName || session.user.username || 'admin'} />
        </Suspense>
      </div>
    );
  }

  return (
    <AppShell
      title="管理后台 · 治理控制台"
      subtitle="CommercePilot 治理平面（单商家轻量）"
      navGroups={navGroups}
      route={route}
      onNavigate={(key) => navigate(key as AdminRoute)}
      session={session}
      onLogout={() => { void logout().then(() => setSession(null)); }}
      live={live}
      onRefreshConnection={() => void connect()}
      headerExtra={(
        <>
          <Badge variant="warning" className="whitespace-nowrap">Admin</Badge>
          {llmStatus && (
            <Badge variant={llmStatus.enabled ? 'success' : 'warning'} className="hidden whitespace-nowrap md:inline-flex">
              {llmStatus.mode_label}{llmStatus.enabled ? ` · ${llmStatus.provider ?? ''} / ${llmStatus.model ?? ''}` : ''}
            </Badge>
          )}
          <Button variant="outline" size="sm" onClick={openOperator}>打开运营端</Button>
        </>
      )}
      sidebarFooter={<p className="mt-2 text-xs leading-5 text-muted-foreground">管理后台独立入口：/admin.html。运营端在 /，双入口共享设计系统与 API 层。</p>}
    >
      {!ready ? (
        <LoadingState label="正在连接服务…" />
      ) : !live ? (
        <div className="page-shell">
          <Card className="mx-auto max-w-3xl">
            <CardHeader>
              <p className="text-xs font-medium text-ink-3">管理后台</p>
              <CardTitle className="text-display font-bold">后端未连接：真实空状态</CardTitle>
              <CardDescription>尚未连通真实后端，管理后台不展示任何模拟配置状态。连接后端后将自动加载真实配置与治理数据。</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="rounded-lg border bg-card p-6">
                <ConnectionSettings />
              </div>
              <p className="text-sm text-muted-foreground">系统会每 10 秒自动重试连接，恢复后自动进入管理后台。</p>
              <Button onClick={() => void connect()}>重新连接</Button>
            </CardContent>
          </Card>
        </div>
      ) : (
        <ErrorBoundary key={route} label="管理页面"><Suspense fallback={<LoadingState label="正在加载管理页面…" />}>
          {route === 'overview' && (<><GovMetricsStrip onNavigate={(next) => navigate(next as AdminRoute)} /><AdminPages onNavigate={(next) => navigate(next as AdminRoute)} /></>)}
          {route === 'sources' && <SourcesPanel />}
          {route === 'costs' && <MerchantCosts />}
          {route === 'policies' && <PolicyAdmin />}
          {route === 'platform' && <AgentPlatform />}
          {route === 'lab' && <p className="text-sm text-muted-foreground">正在打开运行控制台 Lab…</p>}
          {route === 'knowledge' && <KnowledgeAdmin />}
          {route === 'channels' && <ChannelsAdmin />}
          {route === 'users' && <UsersRoles />}
          {route === 'audit' && <GovAudit />}
          {route === 'automation' && <AutomationPanel />}
          {route === 'eval' && <EvalPanel />}
          {route === 'runs' && <RunsPanel refreshKey={runsKey} onAnalysis={() => openOperator()} />}
          {route === 'system' && <SystemHealth />}
          {route === 'shop-settings' && <ShopSettings />}
          {route === 'backups' && <BackupCenter />}
          {route === 'llm' && <LlmConfig />}
          {route === 'models' && <ModelProvidersAdmin />}
          {route === 'gov-user-detail' && <GovUserDetail />}
          {route === 'gov-personal' && <GovPersonalization />}
          {route === 'gov-org' && <GovOrg />}
          {route === 'gov-security' && <GovSecurity />}
          {route === 'gov-terminals' && <GovTerminals />}
          {route === 'gov-employees' && <GovEmployees />}
          {route === 'gov-assets' && <GovAssets />}
          {route === 'gov-publish' && <GovPublish />}
          {route === 'gov-usage' && <GovUsage />}
          {route === 'gov-stats' && <GovStats />}
          {route === 'gov-open' && <GovOpenPlatform />}
          {route === 'gov-integrations' && <GovIntegrations onNavigate={(next) => navigate(next as AdminRoute)} />}
          {route === 'versions' && <VersionCenter />}
          {route === 'notify-connectors' && <NotifyConnectors />}
          {route === 'pm-connectors' && <PmConnectors />}
          {route === 'self-update' && <SelfUpdateAdmin />}
          {route === 'decision-memory' && <DecisionMemoryAdmin />}
        </Suspense></ErrorBoundary>
      )}
    </AppShell>
  );
}
