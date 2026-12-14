import { useState, type ComponentType, type ReactNode } from 'react';
import { Cable, LogOut, Menu, PanelLeft, RefreshCw } from 'lucide-react';
import type { Session } from '../auth';
import ConnectionSettings, { ConnectionBanner } from '../components/ConnectionSettings';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Separator } from '@/components/ui/separator';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';

export interface ShellNavItem {
  key: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  badge?: number;
}

export interface ShellNavGroup {
  label: string;
  items: ShellNavItem[];
}

export default function AppShell({
  title,
  subtitle,
  navGroups,
  route,
  onNavigate,
  session,
  onLogout,
  live,
  onRefreshConnection,
  headerExtra,
  sidebarFooter,
  children,
}: {
  title: string;
  subtitle: string;
  navGroups: ShellNavGroup[];
  route: string;
  onNavigate: (key: string) => void;
  session: Session;
  onLogout: () => void;
  live: boolean;
  onRefreshConnection: () => void;
  headerExtra?: ReactNode;
  sidebarFooter?: ReactNode;
  children: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [showConnection, setShowConnection] = useState(false);

  const navigate = (key: string) => {
    onNavigate(key);
    setMobileOpen(false);
  };

  const renderNav = (compact: boolean) => (
    <nav className="flex flex-col gap-4 px-3 py-4" aria-label="主导航">
      {navGroups.map((group) => (
        <div key={group.label}>
          {!compact && <p className="px-2 pb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{group.label}</p>}
          <div className="space-y-1">
            {group.items.map((item) => {
              const Icon = item.icon;
              const active = route === item.key;
              return (
                <button
                  key={item.key}
                  type="button"
                  title={item.label}
                  onClick={() => navigate(item.key)}
                  className={cn(
                    'flex h-9 w-full items-center gap-3 rounded-md px-2.5 text-sm font-medium transition-colors',
                    active ? 'bg-sidebar-accent text-sidebar-accent-foreground' : 'text-sidebar-foreground hover:bg-muted hover:text-foreground',
                    compact && 'justify-center px-0',
                  )}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {!compact && <span className="flex-1 text-left">{item.label}</span>}
                  {!compact && !!item.badge && item.badge > 0 && (
                    <span key={item.badge} className="live-badge-pop rounded-full bg-primary px-1.5 py-0.5 text-[11px] font-semibold leading-none text-primary-foreground">{item.badge}</span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </nav>
  );

  const logo = (compact: boolean) => (
    <div className={cn('flex h-14 items-center gap-3 border-b px-4', compact && 'justify-center px-2')}>
      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-md bg-primary text-sm font-bold text-primary-foreground">CP</span>
      {!compact && (
        <span className="min-w-0">
          <span className="block truncate text-[15px] font-semibold leading-tight">{title}</span>
          <span className="block truncate text-xs text-muted-foreground">{subtitle}</span>
        </span>
      )}
    </div>
  );

  return (
    <div className="min-h-screen bg-background">
      <aside className={cn('fixed inset-y-0 left-0 z-40 hidden border-r bg-sidebar text-sidebar-foreground transition-[width] lg:flex lg:flex-col', collapsed ? 'w-[72px]' : 'w-60')}>
        {logo(collapsed)}
        <ScrollArea className="flex-1">{renderNav(collapsed)}</ScrollArea>
        <div className="border-t p-3">
          {!collapsed ? (
            <div className="rounded-lg bg-muted/70 p-3">
              <p className="flex items-center gap-2 text-sm font-medium">
                <span className={cn('h-2 w-2 rounded-full', live ? 'bg-emerald-500' : 'bg-red-500')} />
                {session.user.displayName}
                <Badge variant={session.user.role === 'admin' ? 'warning' : 'info'}>{session.user.role}</Badge>
              </p>
              <p className="mt-1 text-xs text-muted-foreground">{session.user.username}{live ? '' : ' · 后端未连接'}</p>
              {sidebarFooter}
            </div>
          ) : (
            <span className={cn('mx-auto block h-2.5 w-2.5 rounded-full', live ? 'bg-emerald-500' : 'bg-red-500')} />
          )}
        </div>
      </aside>

      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-[280px] p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>导航</SheetTitle>
          </SheetHeader>
          {logo(false)}
          <ScrollArea className="h-[calc(100vh-56px)]">{renderNav(false)}</ScrollArea>
        </SheetContent>
      </Sheet>

      <div className={cn('min-h-screen min-w-0 transition-[padding]', collapsed ? 'lg:pl-[72px]' : 'lg:pl-60')}>
        <header className="sticky top-0 z-30 flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 border-b bg-background/95 px-4 py-2 backdrop-blur lg:px-6">
          <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setMobileOpen(true)} aria-label="打开导航">
            <Menu />
          </Button>
          <Button variant="ghost" size="icon" className="hidden lg:inline-flex" onClick={() => setCollapsed((value) => !value)} aria-label="折叠导航">
            <PanelLeft />
          </Button>
          {headerExtra}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {!live && <Badge variant="danger" className="whitespace-nowrap">后端未连接</Badge>}
            <Badge variant={session.user.role === 'admin' ? 'warning' : 'info'} className="whitespace-nowrap"><span className="hidden sm:inline">{session.user.displayName} · </span>{session.user.role}</Badge>
            <Button variant="outline" size="sm" onClick={() => setShowConnection((v) => !v)} aria-label="连接设置">
              <Cable /> <span className="hidden sm:inline">连接设置</span>
            </Button>
            {!live && (
              <Button variant="outline" size="sm" onClick={onRefreshConnection}>
                <RefreshCw /> <span className="hidden sm:inline">重新连接</span>
              </Button>
            )}
            <Button variant="ghost" size="sm" onClick={onLogout}>
              <LogOut /> <span className="hidden sm:inline">退出</span>
            </Button>
          </div>
        </header>

        <main className="min-w-0 p-4 lg:p-6">
          {!live && <ConnectionBanner onOpenSettings={() => setShowConnection(true)} />}
          {showConnection && (
            <div className="mb-4 rounded-lg border p-4">
              <ConnectionSettings />
            </div>
          )}
          {children}
          <Separator className="mt-8" />
          <footer className="py-4 text-center text-xs text-muted-foreground">
            CommercePilot · 运营端与管理后台双入口 · 数据来源、审批状态与结论边界以页面标注为准
          </footer>
        </main>
      </div>
    </div>
  );
}
