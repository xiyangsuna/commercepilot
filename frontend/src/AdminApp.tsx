import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { Bot, Coins, Database, History, LayoutDashboard, Lock, ScrollText, ServerCog, ShieldCheck, Sparkles, Users } from 'lucide-react';
import { API_BASE, UNAUTHORIZED_EVENT, api, probeHealth } from './api';
import type { LlmStatus } from './types';
import { clearSession, loadSession, logout, openOperator, verifySession, type Session } from './auth';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import LoginPage from './components/LoginPage';
import { DescriptionList, LoadingState } from './components/shared';
import AppShell, { type ShellNavGroup } from './shells/AppShell';

const SourcesPanel = lazy(() => import('./components/SourcesPanel'));
const EvalPanel = lazy(() => import('./components/EvalPanel'));
const AutomationPanel = lazy(() => import('./components/AutomationPanel'));
const RunsPanel = lazy(() => import('./components/RunsPanel'));
const AdminPages = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.AdminOverview })));
const MerchantCosts = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.MerchantCosts })));
const UsersRoles = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.UsersRoles })));
const AuditLog = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.AuditLog })));
const SystemHealth = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.SystemHealth })));
const LlmConfig = lazy(() => import('./components/admin/AdminPages').then((module) => ({ default: module.LlmConfig })));

type AdminRoute = 'overview' | 'sources' | 'costs' | 'users' | 'audit' | 'automation' | 'eval' | 'runs' | 'system' | 'llm';

const ADMIN_ROUTES: AdminRoute[] = ['overview', 'sources', 'costs', 'users', 'audit', 'automation', 'eval', 'runs', 'system', 'llm'];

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
  const [llmStatus, setLlmStatus] = useState<LlmStatus | null>(null);

  useEffect(() => {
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
    if (session?.user.role === 'admin') void connect();
  }, [connect, session]);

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

  const navGroups: ShellNavGroup[] = useMemo(() => [
    {
      label: '管理概览',
      items: [{ key: 'overview', label: '管理概览', icon: LayoutDashboard }],
    },
    {
      label: '配置中心',
      items: [
        { key: 'sources', label: '数据源与连接器', icon: Database },
        { key: 'costs', label: '商家成本配置', icon: Coins },
        { key: 'llm', label: 'LLM 配置状态', icon: Sparkles },
      ],
    },
    {
      label: '治理与门禁',
      items: [
        { key: 'users', label: '用户与角色', icon: Users },
        { key: 'audit', label: '审计日志', icon: ScrollText },
        { key: 'automation', label: '自动化任务', icon: Bot },
        { key: 'eval', label: '评估与发布门禁', icon: ShieldCheck },
        { key: 'runs', label: '运行记录', icon: History },
      ],
    },
    {
      label: '系统',
      items: [{ key: 'system', label: '系统健康与备份', icon: ServerCog }],
    },
  ], []);

  if (!session) return <LoginPage variant="admin" onLogin={setSession} />;

  if (session.user.role !== 'admin') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4 py-10">
        <Card className="w-full max-w-lg">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-xl"><Lock className="h-5 w-5 text-destructive" /> 无权访问管理后台</CardTitle>
            <CardDescription>管理后台仅限 admin 角色。当前账号为 {session.user.displayName}（{session.user.role}），路由守卫已拒绝访问。</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Alert variant="destructive">
              <Lock className="h-4 w-4" />
              <AlertTitle>403 · 角色不匹配</AlertTitle>
              <AlertDescription>数据源 Key、成本配置、用户角色、审计与发布门禁属于管理员治理范围，运营账号不能进入。</AlertDescription>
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

  return (
    <AppShell
      title="管理后台"
      subtitle="CommercePilot 配置与治理"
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
        <LoadingState label="正在连接 CommercePilot 后端…" />
      ) : !live ? (
        <div className="page-shell">
          <Card className="mx-auto max-w-3xl">
            <CardHeader>
              <CardTitle className="text-xl">后端未连接</CardTitle>
              <CardDescription>管理后台不会展示本地样本配置状态。请启动后端后重新连接。</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <DescriptionList columns={1} items={[
                { label: '当前 API 地址', value: API_BASE },
                { label: '检查项', value: '后端进程、端口占用、VITE_API_BASE 配置与 CORS' },
              ]} />
              <Button onClick={() => void connect()}>重新连接</Button>
            </CardContent>
          </Card>
        </div>
      ) : (
        <Suspense fallback={<LoadingState label="正在加载管理页面…" />}>
          {route === 'overview' && <AdminPages onNavigate={(next) => navigate(next as AdminRoute)} />}
          {route === 'sources' && <SourcesPanel />}
          {route === 'costs' && <MerchantCosts />}
          {route === 'users' && <UsersRoles />}
          {route === 'audit' && <AuditLog />}
          {route === 'automation' && <AutomationPanel />}
          {route === 'eval' && <EvalPanel />}
          {route === 'runs' && <RunsPanel refreshKey={runsKey} onAnalysis={() => openOperator()} />}
          {route === 'system' && <SystemHealth />}
          {route === 'llm' && <LlmConfig />}
        </Suspense>
      )}
    </AppShell>
  );
}
