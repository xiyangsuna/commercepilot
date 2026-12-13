import { useState } from 'react';
import { LogIn, ShieldCheck, TriangleAlert } from 'lucide-react';
import { login, MOCK_ACCOUNTS, type Session } from '../auth';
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
      setSubmitError(err instanceof Error ? err.message : '登录失败');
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
            <Badge variant={variant === 'admin' ? 'warning' : 'info'}>{variant === 'admin' ? 'Admin 入口' : 'Operator 入口'}</Badge>
            <Badge variant="muted">角色守卫已启用</Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {submitError && (
            <Alert variant="destructive">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>登录失败</AlertTitle>
              <AlertDescription>{submitError}</AlertDescription>
            </Alert>
          )}
          <FormField label="用户名" error={errors.username}>
            <Input value={username} autoComplete="username" onChange={(event) => setUsername(event.target.value)} placeholder="请输入用户名" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <FormField label="密码" error={errors.password}>
            <Input type="password" value={password} autoComplete="current-password" onChange={(event) => setPassword(event.target.value)} placeholder="请输入密码" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <Button className="w-full" disabled={busy} onClick={() => void submit()}>
            <LogIn /> {busy ? '登录中…' : '登录'}
          </Button>
          <Alert variant="info">
            <ShieldCheck className="h-4 w-4" />
            <AlertTitle>真实后端登录</AlertTitle>
            <AlertDescription>
              登录走后端 <code>POST /api/auth/login</code>（Cookie 会话，角色由后端返回）。初始管理员由后端环境变量 ADMIN_USERNAME / ADMIN_PASSWORD 引导创建。
              仅当登录接口 404 或后端不可达时才回退本地契约 Mock 联调（界面会标注 Mock 来源），离线联调账号：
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
