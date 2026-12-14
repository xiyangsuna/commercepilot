import { useEffect, useState } from 'react';
import { Cable, CheckCircle2, PlugZap, RotateCcw, TriangleAlert } from 'lucide-react';
import { apiBaseSource, getApiBase, probeHealth, setApiBase, testApiBase } from '../api';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

const SOURCE_LABEL: Record<ReturnType<typeof apiBaseSource>, string> = {
  runtime: '部署方运行时注入',
  saved: '本机连接设置',
  build: '构建期配置',
  'same-origin': '同源（经反代访问 /api）',
};

/**
 * 连接设置（enterprise-pg-demock B 线）：展示版连接真实后端的入口。
 * 填写后端地址 → 测试连接 → 保存并刷新，全站改走真实 API；
 * 未连接时界面只呈现真实空状态，不展示任何模拟数据。
 */
export default function ConnectionSettings({ compact = false }: { compact?: boolean }) {
  const [value, setValue] = useState(() => getApiBase());
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [live, setLive] = useState<boolean | null>(null);
  const source = apiBaseSource();
  const currentBase = getApiBase();

  useEffect(() => {
    let cancelled = false;
    void probeHealth().then((ok) => { if (!cancelled) setLive(ok); });
    return () => { cancelled = true; };
  }, []);

  const onTest = async () => {
    setTesting(true);
    setResult(null);
    try {
      setResult(await testApiBase(value));
    } finally {
      setTesting(false);
    }
  };

  const onSave = () => {
    setApiBase(value);
    window.location.reload();
  };

  const onClear = () => {
    setApiBase('');
    window.location.reload();
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex items-center gap-1.5 text-sm font-medium"><Cable className="h-4 w-4" /> 连接设置</span>
        {live === null
          ? <Badge variant="muted">正在检测后端…</Badge>
          : live
            ? <Badge variant="success">后端已连接</Badge>
            : <Badge variant="danger">后端未连接</Badge>}
        <Badge variant="muted">当前基址来源：{SOURCE_LABEL[source]}</Badge>
      </div>
      <p className="text-xs leading-5 text-muted-foreground">
        当前后端地址：{currentBase || '同源 /api'}。静态展示版（如 GitHub Pages）需在此填写真实后端地址后保存；
        跨域访问时请确保后端已把本站来源加入 CORS 白名单（CORS_ALLOW_ORIGINS）。未连接时各业务页为空状态，不会展示模拟数据。
      </p>
      <label className="block space-y-1.5">
        <span className="text-xs font-medium text-muted-foreground">后端地址（留空 = 同源 /api）</span>
        <Input
          value={value}
          onChange={(event) => setValue(event.target.value)}
          placeholder="例如 https://your-backend.example.com（本地后端填其实际访问地址）"
          autoComplete="off"
          spellCheck={false}
        />
      </label>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" disabled={testing} onClick={() => void onTest()}>
          <PlugZap /> {testing ? '测试中…' : '测试连接'}
        </Button>
        <Button type="button" size="sm" onClick={onSave}>保存并刷新</Button>
        <Button type="button" variant="ghost" size="sm" onClick={onClear}>
          <RotateCcw /> 清除设置
        </Button>
      </div>
      {result && (
        <Alert variant={result.ok ? 'success' : 'destructive'}>
          {result.ok ? <CheckCircle2 className="h-4 w-4" /> : <TriangleAlert className="h-4 w-4" />}
          <AlertTitle>{result.ok ? '连接可用' : '连接不可用'}</AlertTitle>
          <AlertDescription>{result.message}{result.ok ? '。点击「保存并刷新」后全站将连接该后端。' : ''}</AlertDescription>
        </Alert>
      )}
      {!compact && live === false && (
        <Alert variant="info">
          <Cable className="h-4 w-4" />
          <AlertTitle>连接指引</AlertTitle>
          <AlertDescription>
            1）先启动 CommercePilot 后端（本地运行默认监听 8000 端口，或使用你的部署地址）；
            2）在上方填写后端地址并「测试连接」；3）保存并刷新后注册或登录真实账号。
            连接前选品、上架、客服、热点、复盘各页均为空状态，不生成结论、不展示排行。
          </AlertDescription>
        </Alert>
      )}
    </div>
  );
}

/** 未连接横幅：全站统一口径——真实空状态 + 连接指引，不编造数据。 */
export function ConnectionBanner({ onOpenSettings }: { onOpenSettings?: () => void }) {
  const base = getApiBase();
  return (
    <Alert variant="warning" className="mb-4">
      <TriangleAlert className="h-4 w-4" />
      <AlertTitle>后端未连接：当前为真实空状态</AlertTitle>
      <AlertDescription>
        尚未连通后端（{base || '同源 /api'}），选品、上架、客服、热点、复盘等页面不展示任何模拟数据，也不生成经营结论。
        请在连接设置中填写真实后端地址并确认服务已启动。
        {onOpenSettings && (
          <span className="mt-2 flex">
            <Button type="button" variant="outline" size="sm" className="bg-background" onClick={onOpenSettings}>
              <Cable /> 打开连接设置
            </Button>
          </span>
        )}
      </AlertDescription>
    </Alert>
  );
}
