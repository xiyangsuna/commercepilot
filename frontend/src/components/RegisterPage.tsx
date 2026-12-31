import { friendlyError, probeHealth } from '../api';
import { useEffect, useState } from 'react';
import { ArrowLeft, Check, TriangleAlert, UserPlus } from 'lucide-react';
import { register } from '../auth';
import ConnectionSettings, { ConnectionBanner } from './ConnectionSettings';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { FormField } from './shared';

const WEAK_PASSWORDS = new Set([
  'password', 'password123', '12345678', '123456789', 'qwerty123',
  'abc123456', 'administrator', 'letmein123', '11111111', '00000000',
]);

function passwordChecks(password: string, username: string) {
  return [
    { label: '8–128 位', ok: password.length >= 8 && password.length <= 128 },
    { label: '同时包含字母和数字', ok: /[A-Za-z]/.test(password) && /\d/.test(password) },
    { label: '不与用户名相同、非常见弱口令', ok: !!password && password.toLowerCase() !== username.trim().toLowerCase() && !WEAK_PASSWORDS.has(password.toLowerCase()) },
  ];
}

export default function RegisterPage({
  onRegistered,
  onBackToLogin,
}: {
  onRegistered: (username: string) => void;
  onBackToLogin: () => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitError, setSubmitError] = useState('');
  const [busy, setBusy] = useState(false);
  const [backendLive, setBackendLive] = useState<boolean | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const checks = passwordChecks(password, username);

  useEffect(() => {
    let cancelled = false;
    void probeHealth().then((ok) => { if (!cancelled) setBackendLive(ok); });
    return () => { cancelled = true; };
  }, []);

  const submit = async () => {
    const nextErrors: Record<string, string> = {};
    const name = username.trim();
    if (!name) nextErrors.username = '请输入用户名';
    else if (!/^[A-Za-z0-9_.\-]{3,64}$/.test(name)) nextErrors.username = '用户名需为 3–64 位字母、数字、下划线、点或连字符';
    if (!password) nextErrors.password = '请输入密码';
    else if (checks.some((c) => !c.ok)) nextErrors.password = '密码不符合下方强度要求';
    if (!confirm) nextErrors.confirm = '请再次输入密码';
    else if (confirm !== password) nextErrors.confirm = '两次输入的密码不一致';
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length) return;
    setBusy(true);
    setSubmitError('');
    try {
      const result = await register(name, password, confirm);
      onRegistered(result.username);
    } catch (err) {
      setSubmitError(friendlyError(err, '注册失败，请稍后重试'));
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
              <p className="bx-kicker">Create Account</p>
              <CardTitle className="text-display-lg font-bold tracking-tight">注册 <span className="gradient-text">CommercePilot</span> 账号</CardTitle>
              <CardDescription>账号由真实后端开通：注册后为运营账号，可使用选品、上架、客服、热点与复盘功能</CardDescription>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant="info">运营端</Badge>
            <Badge variant="muted">注册后自动开通</Badge>
            {backendLive === null
              ? <Badge variant="muted">正在检测后端…</Badge>
              : backendLive
                ? <Badge variant="success">后端已连接</Badge>
                : <Badge variant="danger">后端未连接</Badge>}
          </div>
        </CardHeader>
        <CardContent className="space-y-8">
          {backendLive === false && <ConnectionBanner onOpenSettings={() => setShowSettings(true)} />}
          {(showSettings || backendLive === false) && (
            <div className="bx-card p-5">
              <ConnectionSettings compact />
            </div>
          )}
          {submitError && (
            <Alert variant="destructive">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>注册失败</AlertTitle>
              <AlertDescription>
                {submitError}
                <span className="mt-2 flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" className="bg-background" onClick={onBackToLogin}>已有账号？去登录</Button>
                </span>
              </AlertDescription>
            </Alert>
          )}
          <form className="space-y-5" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <FormField label="用户名" error={errors.username}>
            <Input value={username} autoComplete="username" onChange={(event) => setUsername(event.target.value)} placeholder="3–64 位字母、数字、下划线、点或连字符" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <FormField label="密码" error={errors.password}>
            <Input type="password" value={password} autoComplete="new-password" onChange={(event) => setPassword(event.target.value)} placeholder="请输入密码" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <ul className="space-y-1 text-xs">
            {checks.map((check) => (
              <li key={check.label} className={`flex items-center gap-1.5 ${check.ok ? 'text-success' : 'text-muted-foreground'}`}>
                <Check className="h-3.5 w-3.5" /> {check.label}
              </li>
            ))}
          </ul>
          <FormField label="确认密码" error={errors.confirm}>
            <Input type="password" value={confirm} autoComplete="new-password" onChange={(event) => setConfirm(event.target.value)} placeholder="请再次输入密码" onKeyDown={(event) => { if (event.key === 'Enter') void submit(); }} />
          </FormField>
          <Button type="submit" className="gradient-primary w-full text-white" disabled={busy}>
            <UserPlus /> {busy ? '注册中…' : '注册'}
          </Button>
          </form>
          <Button variant="ghost" className="w-full" disabled={busy} onClick={onBackToLogin}>
            <ArrowLeft /> 返回登录
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
