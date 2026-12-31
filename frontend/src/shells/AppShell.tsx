import { useState, type ComponentType, type ReactNode } from 'react';
import { Cable, ChevronDown, ChevronRight, LogOut, Menu, PanelLeft, RefreshCw } from 'lucide-react';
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
  /** 角标语义色（设计 tokens 纪律）：danger=待处理会积压，warning=临期，其余普通计数。 */
  badgeTone?: 'danger' | 'warning';
}

export interface ShellNavGroup {
  label: string;
  items: ShellNavItem[];
  /** 可折叠分组（业务数据分组默认折叠，含当前路由的分组自动展开）。 */
  collapsible?: boolean;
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
  variant = 'default',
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
  /** workbench：无应用级边栏（导航并入工作台统一边栏），主区全高无内边距。 */
  variant?: 'default' | 'workbench';
  children: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [showConnection, setShowConnection] = useState(false);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const workbench = variant === 'workbench';

  const navigate = (key: string) => {
    onNavigate(key);
    setMobileOpen(false);
  };

  const isGroupOpen = (group: ShellNavGroup) => {
    if (!group.collapsible) return true;
    if (group.label in openGroups) return openGroups[group.label];
    return group.items.some((item) => item.key === route);
  };

  const renderNav = (compact: boolean) => (
    <nav className="flex flex-col gap-5 px-4 py-5" aria-label="主导航">
      {navGroups.map((group) => {
        const groupOpen = compact || isGroupOpen(group);
        const groupBadge = group.items.reduce((sum, item) => sum + (item.badge ?? 0), 0);
        return (
        <div key={group.label}>
          {!compact && (group.collapsible ? (
            <button
              type="button"
              onClick={() => setOpenGroups((prev) => ({ ...prev, [group.label]: !groupOpen }))}
              aria-expanded={groupOpen}
              className="flex w-full items-center gap-1.5 rounded-md px-2 pb-2 pt-1 text-kicker font-bold uppercase tracking-[0.12em] text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              {groupOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              <span className="flex-1 text-left">{group.label}</span>
              {groupBadge > 0 && <span className="rounded-full bg-primary px-1.5 py-0.5 text-[11px] font-semibold leading-none text-primary-foreground">{groupBadge}</span>}
            </button>
          ) : (
            <p className="px-2 pb-2 text-kicker font-bold uppercase tracking-[0.12em] text-muted-foreground">{group.label}</p>
          ))}
          {groupOpen && (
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
                    'flex h-10 w-full items-center gap-2 rounded-xl px-3 text-sm font-medium transition-colors',
                    active ? 'bg-sidebar-accent text-sidebar-primary' : 'text-sidebar-foreground/70 hover:bg-muted hover:text-sidebar-foreground',
                    compact && 'justify-center px-0',
                  )}
                >
                  {/* 当前项标记：6px 紫圆点，槽位恒定预留 14px，切换时文字不跳动（换肤规范 4.1） */}
                  {!compact && (
                    <span className="flex w-[14px] shrink-0 items-center justify-center" aria-hidden>
                      {active && <span className="h-1.5 w-1.5 rounded-full bg-sidebar-primary" />}
                    </span>
                  )}
                  <Icon className="h-4 w-4 shrink-0" />
                  {!compact && <span className="flex-1 text-left">{item.label}</span>}
                  {!compact && !!item.badge && item.badge > 0 && (
                    <span key={item.badge} className={cn('live-badge-pop rounded-full px-1.5 py-0.5 text-[11px] font-semibold leading-none text-white', item.badgeTone === 'danger' ? 'bg-destructive' : item.badgeTone === 'warning' ? 'bg-warning' : 'bg-primary')}>{item.badge}</span>
                  )}
                </button>
              );
            })}
          </div>
          )}
        </div>
        );
      })}
    </nav>
  );

  const logo = (compact: boolean) => (
    <div className={cn('flex h-16 items-center gap-3 border-b px-5', compact && 'justify-center px-2')}>
      <span className="gradient-primary grid h-9 w-9 shrink-0 place-items-center rounded-xl text-sm font-bold text-white shadow-sm">CP</span>
      {!compact && (
        <span className="min-w-0">
          <span className="block truncate text-card-title font-semibold leading-tight">{title}</span>
          <span className="block truncate text-xs text-muted-foreground">{subtitle}</span>
        </span>
      )}
    </div>
  );

  return (
    <div className={cn('bg-background', workbench ? 'flex h-screen flex-col overflow-hidden' : 'min-h-screen')}>
      {!workbench && (
      <aside className={cn('fixed inset-y-0 left-0 z-40 hidden border-r bg-sidebar text-sidebar-foreground transition-[width] lg:flex lg:flex-col', collapsed ? 'w-[72px]' : 'w-60')}>
        {logo(collapsed)}
        <ScrollArea className="flex-1">{renderNav(collapsed)}</ScrollArea>
        <div className="border-t p-4">
          {!collapsed ? (
            <div className="rounded-2xl bg-accent/70 p-4">
              <p className="flex items-center gap-2.5 text-sm font-medium">
                {/* 头像：圆角方形浅紫底 + 深紫首字，右下状态点（规范 4.8） */}
                <span className="relative grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent text-sm font-semibold text-accent-foreground">
                  {(session.user.displayName || session.user.username || '?').slice(0, 1)}
                  <span className={cn('absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white', live ? 'bg-success' : 'bg-destructive')} />
                </span>
                <span className="min-w-0 flex-1 truncate">{session.user.displayName}</span>
                <Badge variant={session.user.role === 'admin' ? 'warning' : 'info'}>{session.user.role}</Badge>
              </p>
              <p className="mt-2 text-xs text-muted-foreground">{session.user.username}{live ? '' : ' · 后端未连接'}</p>
              {sidebarFooter}
            </div>
          ) : (
            <span className={cn('mx-auto block h-2.5 w-2.5 rounded-full', live ? 'bg-success' : 'bg-destructive')} />
          )}
        </div>
      </aside>
      )}

      {!workbench && (
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-[280px] p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>导航</SheetTitle>
          </SheetHeader>
          {logo(false)}
          <ScrollArea className="h-[calc(100vh-56px)]">{renderNav(false)}</ScrollArea>
        </SheetContent>
      </Sheet>
      )}

      <div className={cn('min-w-0 transition-[padding]', workbench ? 'flex min-h-0 flex-1 flex-col' : cn('min-h-screen', collapsed ? 'lg:pl-[72px]' : 'lg:pl-60'))}>
        <header className={cn('z-30 flex min-h-16 flex-wrap items-center gap-x-3 gap-y-2 border-b bg-sidebar/95 px-4 py-2 backdrop-blur-sm lg:px-6', !workbench && 'sticky top-0')}>
          {workbench && (
            <span className="flex items-center gap-2.5">
              <span className="gradient-primary grid h-9 w-9 shrink-0 place-items-center rounded-xl text-sm font-bold text-white shadow-sm">CP</span>
              <span className="hidden min-w-0 sm:block">
                <span className="block truncate text-card-title font-semibold leading-tight">{title}</span>
                <span className="block truncate text-xs text-muted-foreground">{subtitle}</span>
              </span>
            </span>
          )}
          {!workbench && (
            <>
              <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setMobileOpen(true)} aria-label="打开导航">
                <Menu />
              </Button>
              <Button variant="ghost" size="icon" className="hidden lg:inline-flex" onClick={() => setCollapsed((value) => !value)} aria-label="折叠导航">
                <PanelLeft />
              </Button>
            </>
          )}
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

        <main className={cn('min-w-0', workbench ? 'flex min-h-0 flex-1 flex-col' : 'p-6 lg:p-8')}>
          {!live && <ConnectionBanner onOpenSettings={() => setShowConnection(true)} />}
          {showConnection && (
            <div className={cn('rounded-2xl border p-5', workbench ? 'm-4 mb-0' : 'mb-4')}>
              <ConnectionSettings />
            </div>
          )}
          {children}
          {!workbench && (
            <>
              <Separator className="mt-8" />
              <footer className="py-4 text-center text-xs text-muted-foreground">
                CommercePilot · 运营端与管理后台双入口 · 数据来源、审批状态与结论边界以页面标注为准
              </footer>
            </>
          )}
        </main>
      </div>
    </div>
  );
}
