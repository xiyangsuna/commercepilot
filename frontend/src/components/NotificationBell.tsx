// 顶栏通知铃铛（deep2-gap 集成）：未读数与列表走服务端通知中心
// （/api/gap/notifications），已读状态落库，不再用 localStorage。
import { useCallback, useEffect, useRef, useState } from 'react';
import { Bell, CheckCheck } from 'lucide-react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { gapApi, formatShopTime, type GapNotification } from './gap/gapApi';
import { toast } from 'sonner';

const KIND_LABEL: Record<string, string> = {
  alert: '经营告警', approval: '待批准', support: '客服草稿',
  price: '调价提议', export: '导出', system: '系统',
};

export default function NotificationBell({ onNavigate }: { onNavigate: (route: string) => void }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<GapNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const boxRef = useRef<HTMLDivElement>(null);

  const loadCount = useCallback(async () => {
    try {
      const r = await gapApi.unreadCount();
      setUnread(r.unread_count ?? 0);
    } catch { /* 通知接口不可用时静默，不打扰主流程 */ }
  }, []);

  const loadList = useCallback(async () => {
    try {
      const r = await gapApi.notifications();
      setItems(r.items ?? []);
      setUnread(r.unread_count ?? 0);
    } catch { /* 静默 */ }
  }, []);

  useEffect(() => { void loadCount(); }, [loadCount]);
  useEffect(() => {
    if (!open) return;
    void loadList();
    const onDoc = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open, loadList]);

  const markAll = async () => {
    try {
      await gapApi.markAllRead();
      setItems((prev) => prev.map((n) => ({ ...n, read: true })));
      setUnread(0);
      toast.success('已全部标记已读');
    } catch {
      toast.error('标记失败，请稍后重试');
    }
  };

  const go = async (n: GapNotification) => {
    if (!n.read) {
      try { await gapApi.markRead(n.id); } catch { /* 已读回写失败不阻断跳转 */ }
      setItems((prev) => prev.map((x) => (x.id === n.id ? { ...x, read: true } : x)));
      setUnread((u) => Math.max(0, u - 1));
    }
    setOpen(false);
    onNavigate('notifications');
  };

  return (
    <div className="relative" ref={boxRef}>
      <Button variant="ghost" size="icon" onClick={() => setOpen((o) => !o)} aria-label="通知中心">
        <Bell />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-medium text-destructive-foreground">
            {unread}
          </span>
        )}
      </Button>
      {open && (
        <div className="absolute right-0 z-40 mt-1 w-[360px] max-w-[calc(100vw-2rem)] rounded-xl border bg-popover shadow-xl">
          <div className="flex items-center justify-between border-b px-4 py-2.5">
            <p className="text-sm font-medium">通知中心</p>
            <Button variant="ghost" size="sm" onClick={() => void markAll()}><CheckCheck /> 全部已读</Button>
          </div>
          <div className="max-h-[380px] overflow-y-auto p-2">
            {items.length === 0 ? (
              <p className="px-2 py-6 text-center text-sm text-muted-foreground">暂无通知。告警、待批准、客服草稿与导出完成会出现在这里。</p>
            ) : items.map((n) => (
              <button key={n.id} onClick={() => void go(n)} className="block w-full rounded-md px-2 py-2 text-left hover:bg-accent">
                <span className="flex items-center gap-2 text-sm font-medium">
                  {!n.read && <span className="h-2 w-2 rounded-full bg-primary" />}
                  {n.title}
                  <Badge variant="secondary" className="text-[11px]">{KIND_LABEL[n.kind] ?? '通知'}</Badge>
                </span>
                {n.body && <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">{n.body}</span>}
                <span className="mt-0.5 block text-[11px] text-muted-foreground">{formatShopTime(n.created_at)}</span>
              </button>
            ))}
          </div>
          <div className="border-t px-4 py-2">
            <Button variant="ghost" size="sm" className="w-full" onClick={() => { setOpen(false); onNavigate('notifications'); }}>
              打开通知中心
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
