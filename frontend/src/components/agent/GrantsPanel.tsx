// 会话授权管理（右栏「授权」）：本线程已授权工具列表 + 撤销。
// 权威数据来自 grants API；session_grant.* 事件触发父级刷新。
// 接口未就绪时诚实空状态，不展示模拟授权。
import { useCallback, useEffect, useState } from 'react';
import { KeyRound, Loader2, RefreshCw, ShieldCheck, ShieldOff } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { friendlyError } from '../../api';
import { fmtDateTime } from './statusMeta';
import { isThreadApiUnavailable, listGrants, revokeGrant, type SessionGrant } from './threadApi';
import { toast } from '../shared';

export default function GrantsPanel({ threadId, refreshKey }: { threadId: string; refreshKey?: number }) {
  const [grants, setGrants] = useState<SessionGrant[]>([]);
  const [loading, setLoading] = useState(true);
  const [unavailable, setUnavailable] = useState(false);
  const [error, setError] = useState('');
  const [revoking, setRevoking] = useState('');

  const load = useCallback(async () => {
    if (!threadId) { setGrants([]); setLoading(false); return; }
    setLoading(true);
    setError('');
    try {
      setGrants(await listGrants(threadId));
      setUnavailable(false);
    } catch (err) {
      if (isThreadApiUnavailable(err)) {
        setUnavailable(true);
        setGrants([]);
      } else {
        setError(friendlyError(err, '授权列表加载失败'));
      }
    } finally {
      setLoading(false);
    }
  }, [threadId]);

  useEffect(() => { void load(); }, [load, refreshKey]);

  const revoke = async (toolName: string) => {
    setRevoking(toolName);
    try {
      await revokeGrant(threadId, toolName);
      toast.success(`已撤销工具 ${toolName} 的本线程授权，后续同类动作将重新逐次批准`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '撤销失败，请稍后重试'));
    } finally {
      setRevoking('');
    }
  };

  const active = grants.filter((g) => g.status !== 'revoked');
  const revoked = grants.filter((g) => g.status === 'revoked');

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-1.5 text-sm font-medium"><KeyRound className="h-4 w-4" /> 本线程授权 {active.length}</p>
        <Button variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? 'animate-spin' : ''} /> 刷新
        </Button>
      </div>
      <p className="text-xs leading-5 text-muted-foreground">
        授权只对本线程有效：已授权工具的同类动作不再逐次询问，撤销后立即恢复逐次批准。授权不扩大动作范围，每次执行仍回传回执。
      </p>
      {loading && !grants.length ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> 正在加载授权…</p>
      ) : unavailable ? (
        <EmptyState title="会话授权服务尚未就绪" description="授权接口上线前，所有写动作都会逐次请你批准，不会静默放行。" compact />
      ) : error ? (
        <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm" role="alert">
          <p className="text-destructive">{error}</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void load()}>重试</Button>
        </div>
      ) : !grants.length ? (
        <EmptyState title="暂无会话授权" description="批准动作时选择「本线程同类工具」范围后，授权会出现在这里，可随时撤销。" compact />
      ) : (
        <>
          <ul className="space-y-2">
            {active.map((g) => (
              <li key={g.toolName} className="rounded-lg border p-3 text-sm">
                <p className="flex flex-wrap items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-emerald-600" />
                  <span className="font-mono text-[13px] font-medium">{g.toolName}</span>
                  <Badge variant="success" className="text-[11px]">已授权</Badge>
                  {g.usedCount != null && <span className="text-xs text-muted-foreground">已使用 {g.usedCount} 次</span>}
                </p>
                <p className="mt-1 flex flex-wrap gap-x-3 text-[11px] text-muted-foreground">
                  {g.scope && <span>范围：{g.scope}</span>}
                  {g.grantedAt && <span>授权：{fmtDateTime(g.grantedAt)}</span>}
                  {g.expiresAt && <span>有效期至：{fmtDateTime(g.expiresAt)}</span>}
                </p>
                <Button size="sm" variant="outline" className="mt-2" disabled={revoking === g.toolName} onClick={() => void revoke(g.toolName)}>
                  <ShieldOff /> {revoking === g.toolName ? '撤销中…' : '撤销授权'}
                </Button>
              </li>
            ))}
          </ul>
          {revoked.length > 0 && (
            <p className="text-xs text-muted-foreground">已撤销：{revoked.map((g) => g.toolName).join('、')}</p>
          )}
        </>
      )}
    </div>
  );
}
