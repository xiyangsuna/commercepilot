import { friendlyError, probeHealth } from '../api';
import { useEffect, useState } from 'react';
import { Cable, CheckCircle2, LogIn, ShieldCheck, TriangleAlert, UserPlus } from 'lucide-react';
import { AuthRequestError, login, registerStatus, type Session } from '../auth';
import RegisterPage from './RegisterPage';
import ConnectionSettings, { ConnectionBanner } from './ConnectionSettings';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { FormField } from './shared';

export default function LoginPage({
  variant,
  onLogin,
}: {
  variant: 'operator' | 'admin';
  onLogin: (session: Session) => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitError, setSubmitError] = useState('');
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [registerOpen, setRegisterOpen] = useState<boolean | null>(null);
  const [registeredName, setRegisteredName] = useState('');
  const [backendLive, setBackendLive] = useState<boolean | null>(null);
  const [showSettings, setShowSettings] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void probeHealth().then((ok) => { if (!cancelled) setBackendLive(ok); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (variant !== 'operator') return;
    let cancelled = false;
    void registerStatus().then((enabled) => {
      if (!cancelled) setRegisterOpen(enabled);
    });
    return () => { cancelled = true; };
  }, [variant]);

  if (mode === 'register') {
    return (
      <RegisterPage
        onBackToLogin={() => setMode('login')}
        onRegistered={(name) => {
          setUsername(name);
          setPassword('');
          setRegisteredName(name);
          setSubmitError('');
          setErrors({});
          setMode('login');
        }}
      />
    );
  }

  const submit = async () => {
    const nextErrors: Record<string, string> = {};
    if (!username.trim()) nextErrors.username = '请输入用户名';
    if (!password) nextErrors.password = '请输入密码';
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length) return;
    setBusy(true);
    setSubmitError('');
    try {
      const session = await login(username, password);
      onLogin(session);
    } catch (err) {
      // 收到 HTTP 响应即证明后端可达：401 只报凭据错误并纠正连接徽章，
      // 不再同时显示误导性的“后端未连接”横幅。
      if (err instanceof AuthRequestError && err.status) setBackendLive(true);
      else if (err instanceof AuthRequestError) setBackendLive(false);
      setSubmitError(friendlyError(err, '登录失败'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-background px-4 py-10">
      <div aria-hidden className="pointer-events-none absolute -left-32 -top-32 h-96 w-96 rounded-full bg-primary/10 blur-3xl" />
      <div aria-hidden className="pointer-events-none absolute -bottom-40 -right-24 h-96 w-96 rounded-full bg-primary/10 blur-3xl" />
      <Card className="relative w-full max-w-md shadow-lg">
        <CardHeader className="space-y-4">
          <div className="flex items-center gap-3">
            <span className="gradient-primary grid h-11 w-11 shrink-0 place-items-center rounded-xl text-sm font-bold text-white shadow-sm">CP</span>
            <div>
              <p className="bx-kicker">{variant === 'admin' ? 'Admin Console' : 'Operator Console'}</p>
              <CardTitle className="text-display-lg font-bold tracking-tight"><span className="gradient-text">CommercePilot</span> {variant === 'admin' ? '管理后台' : '运营端'}</CardTitle>
              <CardDescription>{variant === 'admin' ? '仅管理员可访问数据源、成本、用户与门禁配置' : '商家日常运营：选品、上架、客服、热点与复盘'}</CardDescription>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant={variant === 'admin' ? 'warning' : 'info'}>{variant === 'admin' ? '管理后台' : '运营端'}</Badge>
            <Badge variant="muted">按账号权限进入</Badge>
            {backendLive === null
              ? <Badge variant="muted">正在检测后端…</Badge>
              : backendLive
                ? <Badge variant="success">后端已连接</Badge>
                : <Badge variant="danger">后端未连接</Badge>}
          </div>
        </CardHeader>
        <CardContent className="space-y-8">
          {backendLive === false && <ConnectionBanner onOpenSettings={() => setShowSettings(true)} />}
          {registeredName && (
            <Alert variant="success">
              <CheckCircle2 className="h-4 w-4" />
              <AlertTitle>注册成功</AlertTitle>
              <AlertDescription>账号 {registeredName} 已开通，请输入密码登录。</AlertDescription>
            </Alert>
          )}
          {submitError && (
            <Alert variant="destructive">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>登录失败</AlertTitle>
              <AlertDescription>{submitError}</AlertDescription>
            </Alert>
          )}
          <form className="space-y-5" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <FormField label="用户名" error={errors.username}>
            <Input value={username} autoComplete="username" onChange={(event) => setUsername(event.target.value)} placeholder="请输入用户名" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <FormField label="密码" error={errors.password}>
            <Input type="password" value={password} autoComplete="current-password" onChange={(event) => setPassword(event.target.value)} placeholder="请输入密码" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <Button type="submit" className="gradient-primary w-full text-white" disabled={busy}>
            <LogIn /> {busy ? '登录中…' : '登录'}
          </Button>
          </form>
          {variant === 'operator' && registerOpen !== false && (
            <Button variant="outline" className="w-full" disabled={busy} onClick={() => { setErrors({}); setSubmitError(''); setMode('register'); }}>
              <UserPlus /> 还没有账号？立即注册
            </Button>
          )}
          {variant === 'operator' && registerOpen === false && (
            <p className="text-center text-xs text-muted-foreground">注册已关闭，请联系管理员开通账号。</p>
          )}
          {variant === 'operator' && registerOpen === null && backendLive === false && (
            <p className="text-center text-xs text-muted-foreground">后端未连接时注册不可用：先完成下方连接设置，连接真实后端后再注册。</p>
          )}
          <Alert variant="info">
            <ShieldCheck className="h-4 w-4" />
            <AlertTitle>账号与注册说明</AlertTitle>
            <AlertDescription>
              本系统只使用真实账号：新用户在运营端点「立即注册」，填写用户名与密码后由真实后端开通运营账号，
              注册成功返回登录页输入密码登录；管理员账号由系统管理员开通，可进入管理后台做配置，运营账号只使用日常运营功能。
              未连接后端时登录与注册均不可用，页面只呈现空状态与连接指引，不提供演示账号、不展示模拟数据。
            </AlertDescription>
          </Alert>
          <div className="bx-card p-5">
            <Button type="button" variant="ghost" size="sm" className="w-full justify-start" onClick={() => setShowSettings((v) => !v)}>
              <Cable /> 连接设置{backendLive === false ? '（后端未连接，请先配置）' : ''}
            </Button>
            {(showSettings || backendLive === false) && (
              <div className="mt-3">
                <ConnectionSettings />
              </div>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
