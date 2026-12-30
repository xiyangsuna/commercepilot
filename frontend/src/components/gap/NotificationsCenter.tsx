import { useCallback, useEffect, useState } from 'react';
import { Bell, Check, CheckCheck, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import { formatShopTime, friendlyError, gapApi, type GapNotification } from '../../api';

const KIND_LABELS: Record<string, string> = {
  alert: '经营告警', approval: '待审批', support: '客服',
  export: '导出', system: '系统',
};

const SEVERITY_VARIANT: Record<string, 'destructive' | 'secondary' | 'outline'> = {
  high: 'destructive', medium: 'secondary', low: 'outline',
};

/** 通知中心：真实来源物化的未读流（告警/待审批/客服/导出/备份）。 */
export default function NotificationsCenter() {
  const [items, setItems] = useState<GapNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [kind, setKind] = useState('');
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await gapApi.notifications({ unread_only: unreadOnly, kind });
      setItems(data.items);
      setUnread(data.unread_count);
      setNotice(data.notice ?? null);
    } catch (e) {
      setError(friendlyError(e, '通知加载失败，请稍后重试'));
    } finally {
      setLoading(false);
    }
  }, [unreadOnly, kind]);

  useEffect(() => { void load(); }, [load]);

  const markRead = async (id: number) => {
    try {
      await gapApi.markRead(id);
      setItems((prev) => prev.map((i) => (i.id === id ? { ...i, read: true } : i)));
      setUnread((n) => Math.max(0, n - 1));
    } catch (e) {
      toast.error(friendlyError(e));
    }
  };

  const markAll = async () => {
    try {
      const r = await gapApi.markAllRead();
      toast.success(`已标记 ${r.marked} 条为已读`);
      await load();
    } catch (e) {
      toast.error(friendlyError(e));
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <Bell className="h-4 w-4" /> 通知中心
          {unread > 0 && <Badge variant="destructive">{unread} 未读</Badge>}
        </CardTitle>
        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={() => void load()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
          </Button>
          <Button variant="outline" size="sm" onClick={() => void markAll()} disabled={unread === 0}>
            <CheckCheck className="mr-1 h-3.5 w-3.5" /> 全部已读
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        <div className="mb-3 flex flex-wrap gap-2">
          <Button size="sm" variant={kind === '' ? 'default' : 'outline'} onClick={() => setKind('')}>全部</Button>
          {Object.entries(KIND_LABELS).map(([k, label]) => (
            <Button key={k} size="sm" variant={kind === k ? 'default' : 'outline'} onClick={() => setKind(k)}>{label}</Button>
          ))}
          <Button size="sm" variant={unreadOnly ? 'default' : 'outline'} onClick={() => setUnreadOnly((v) => !v)}>仅未读</Button>
        </div>
        {error && (
          <Alert variant="destructive" className="mb-3">
            <AlertTitle>加载失败</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {loading ? (
          <div className="space-y-2">{[1, 2, 3].map((i) => <Skeleton key={i} className="h-14 w-full" />)}</div>
        ) : items.length === 0 ? (
          <EmptyState title="暂无通知" description={notice ?? '当前筛选下没有通知。'} />
        ) : (
          <ul className="divide-y">
            {items.map((n) => (
              <li key={n.id} className={cn('flex items-start gap-3 py-3', !n.read && 'bg-muted/40 -mx-2 px-2 rounded')}>
                <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', n.read ? 'bg-muted-foreground/30' : 'bg-primary')} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{n.title}</span>
                    <Badge variant={SEVERITY_VARIANT[n.severity] ?? 'outline'}>{KIND_LABELS[n.kind] ?? n.kind}</Badge>
                  </div>
                  {n.body && <p className="mt-0.5 text-sm text-muted-foreground">{n.body}</p>}
                  <p className="mt-0.5 text-xs text-muted-foreground">{formatShopTime(n.created_at)}</p>
                </div>
                {!n.read && (
                  <Button variant="ghost" size="sm" onClick={() => void markRead(n.id)}>
                    <Check className="mr-1 h-3.5 w-3.5" /> 标为已读
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
