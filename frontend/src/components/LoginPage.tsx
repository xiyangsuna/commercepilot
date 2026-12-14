import { friendlyError } from '../api';
import { useEffect, useState } from 'react';
import { CheckCircle2, LogIn, ShieldCheck, TriangleAlert, UserPlus } from 'lucide-react';
import { login, MOCK_ACCOUNTS, registerStatus, type Session } from '../auth';
import RegisterPage from './RegisterPage';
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
      setSubmitError(friendlyError(err, '登录失败'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4 py-10">
      <Card className="w-full max-w-md">
        <CardHeader className="space-y-3">
          <div className="flex items-center gap-3">
            <span className="grid h-10 w-10 place-items-center rounded-md bg-primary text-sm font-bold text-primary-foreground">CP</span>
            <div>
              <CardTitle className="text-xl">CommercePilot {variant === 'admin' ? '管理后台' : '运营端'}</CardTitle>
              <CardDescription>{variant === 'admin' ? '仅管理员可访问数据源、成本、用户与门禁配置' : '商家日常运营：选品、上架、客服、热点与复盘'}</CardDescription>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant={variant === 'admin' ? 'warning' : 'info'}>{variant === 'admin' ? '管理后台' : '运营端'}</Badge>
            <Badge variant="muted">按账号权限进入</Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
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
          <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <FormField label="用户名" error={errors.username}>
            <Input value={username} autoComplete="username" onChange={(event) => setUsername(event.target.value)} placeholder="请输入用户名" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <FormField label="密码" error={errors.password}>
            <Input type="password" value={password} autoComplete="current-password" onChange={(event) => setPassword(event.target.value)} placeholder="请输入密码" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <Button type="submit" className="w-full" disabled={busy}>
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
          <Alert variant="info">
            <ShieldCheck className="h-4 w-4" />
            <AlertTitle>账号说明</AlertTitle>
            <AlertDescription>
              使用你的账号登录：新用户可在运营端自助注册，管理员账号可以进入管理后台做配置，运营账号只使用日常运营功能。
              如果服务暂时连不上，可以先用下面的演示账号看看界面（演示模式下的数据不会保存）：
              <span className="mt-2 flex flex-wrap gap-2">
                {MOCK_ACCOUNTS.map((account) => (
                  <Button key={account.username} variant="outline" size="sm" className="bg-background" onClick={() => { setUsername(account.username); setPassword(account.password); }}>
                    {account.label}：{account.username}
                  </Button>
                ))}
              </span>
            </AlertDescription>
          </Alert>
        </CardContent>
      </Card>
    </div>
  );
}
