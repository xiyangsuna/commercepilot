// 工作台统一边栏（去拥挤改造）：新建任务 + 搜索 + 线程筛选（全部/运行中/待批准/已完成）
// + 线程列表（今天/昨天/更早）+ 业务数据可折叠分组 + 底部待我处理/管理后台/用户区。
// 应用级导航并入本边栏，不再与 AppShell 双重导航；筛选吸收「任务与运行」「成果中心」职责。
// 键盘：列表内 ↑/↓ 移动焦点，Cmd+K 由父级处理。
import { useMemo, useRef, useState, type ComponentType } from 'react';
import { ChevronDown, ChevronRight, Inbox, Loader2, Plus, RefreshCw, Search, Settings } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import { RUN_STATUS_LABELS, type RunStatus } from '../../types';
import { domainLabel } from './statusMeta';
import type { AgentThread } from '../../api';

export type ThreadFilter = 'all' | 'running' | 'approval' | 'done';

export interface ThreadFilterCounts {
  all: number;
  running: number;
  approval: number;
  done: number;
}

export interface SidebarNavItem {
  key: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  badge?: number;
}

export interface SidebarNavGroup {
  label: string;
  items: SidebarNavItem[];
}

const FILTER_TABS: { key: ThreadFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'running', label: '运行中' },
  { key: 'approval', label: '待批准' },
  { key: 'done', label: '已完成' },
];

const FILTER_EMPTY_TEXT: Record<ThreadFilter, string> = {
  all: '暂无任务。在下方输入框交代第一件事，任务会出现在这里。',
  running: '暂无运行中的任务。新建任务后，执行进度会实时出现在这里。',
  approval: '暂无等待你批准的任务。需要批准时，任务会停在这里等你处理。',
  done: '暂无已完成的任务。任务交付后，成果可在成果抽屉中查看。',
};

function statusDot(status: RunStatus): { cls: string; label: string } {
  if (status === 'running' || status === 'planning' || status === 'queued') return { cls: 'bg-primary live-breath', label: RUN_STATUS_LABELS[status] };
  if (status === 'waiting_input' || status === 'waiting_approval' || status === 'paused' || status === 'pausing') return { cls: 'bg-warning', label: RUN_STATUS_LABELS[status] };
  if (status === 'failed' || status === 'interrupted') return { cls: 'bg-destructive', label: RUN_STATUS_LABELS[status] };
  if (status === 'completed') return { cls: 'bg-success', label: RUN_STATUS_LABELS[status] };
  return { cls: 'bg-muted-foreground/40', label: RUN_STATUS_LABELS[status] };
}

/** 账号区状态点色（换肤规范 4.8）：由既有连接文案推导呈现，不改数据流——
 *  含「断开」且未提重连=异常红、断开重连中/本轮结束=警示琥珀、其余（实时/已连接）=在线绿。 */
function connectionDotCls(label: string): string {
  if (label.includes('断开') && !label.includes('重连')) return 'bg-destructive';
  if (label.includes('断开') || label.includes('重连') || label.includes('结束')) return 'bg-warning';
  return 'bg-success';
}

function dayGroup(ts: string | null): '今天' | '昨天' | '更早' {
  if (!ts) return '更早';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '更早';
  const now = new Date();
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diffDays = Math.round((startOf(now) - startOf(d)) / 86400000);
  if (diffDays <= 0) return '今天';
  if (diffDays === 1) return '昨天';
  return '更早';
}

function fmtTime(ts: string | null): string {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  const group = dayGroup(ts);
  if (group === '今天') return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
  if (group === '昨天') return '昨天';
  return d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
}

export default function ThreadSidebar({
  threads, activeThreadId, loading, error, derivedNote,
  filter, filterCounts, onFilterChange, domainFilterLabel, onClearDomainFilter,
  businessNavGroups, activeRoute, onNavigateRoute, onOpenLegacyApprovals,
  userLabel, modelLabel, connectionLabel, onSelect, onNew, onRetry, onOpenAdmin,
}: {
  threads: AgentThread[];
  activeThreadId: string;
  loading: boolean;
  error: string;
  derivedNote: boolean;
  filter: ThreadFilter;
  filterCounts: ThreadFilterCounts;
  onFilterChange: (filter: ThreadFilter) => void;
  domainFilterLabel?: string;
  onClearDomainFilter?: () => void;
  businessNavGroups?: SidebarNavGroup[];
  activeRoute?: string;
  onNavigateRoute?: (key: string) => void;
  onOpenLegacyApprovals?: () => void;
  userLabel: string;
  modelLabel: string;
  connectionLabel: string;
  onSelect: (thread: AgentThread) => void;
  onNew: () => void;
  onRetry: () => void;
  onOpenAdmin?: () => void;
}) {
  const [query, setQuery] = useState('');
  const [businessOpen, setBusinessOpen] = useState(true);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const listRef = useRef<HTMLDivElement>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const sorted = [...threads].sort((a, b) => String(b.updatedAt ?? '').localeCompare(String(a.updatedAt ?? '')));
    if (!q) return sorted;
    return sorted.filter((t) => t.title.toLowerCase().includes(q) || domainLabel(t.domain).includes(q));
  }, [threads, query]);

  const groups = useMemo(() => {
    const map: Record<string, AgentThread[]> = { '今天': [], '昨天': [], '更早': [] };
    for (const t of filtered) map[dayGroup(t.updatedAt)].push(t);
    return (['今天', '昨天', '更早'] as const).filter((g) => map[g].length > 0).map((g) => ({ label: g, items: map[g] }));
  }, [filtered]);

  const onListKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>('[data-thread-item]');
    if (!buttons?.length) return;
    const idx = [...buttons].findIndex((b) => b === document.activeElement);
    if (idx < 0) return;
    e.preventDefault();
    const next = e.key === 'ArrowDown' ? Math.min(idx + 1, buttons.length - 1) : Math.max(idx - 1, 0);
    buttons[next].focus();
  };

  const isGroupOpen = (group: SidebarNavGroup) => {
    if (group.label in openGroups) return openGroups[group.label];
    return group.items.some((item) => item.key === activeRoute);
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-sidebar text-sidebar-foreground">
      <div className="space-y-3 px-4 pt-4">
        <Button className="h-11 w-full justify-start rounded-xl" onClick={onNew} aria-keyshortcuts="Meta+K Control+K">
          <Plus /> 新建任务
          <kbd className="ml-auto rounded bg-primary-foreground/20 px-1.5 py-0.5 text-[10px] font-normal">⌘K</kbd>
        </Button>
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索任务…"
            aria-label="搜索任务线程"
            className="h-10 rounded-xl bg-background pl-9 text-sm"
          />
        </div>
        <div className="grid grid-cols-4 gap-1 rounded-full bg-muted/60 p-1" role="tablist" aria-label="任务筛选">
          {FILTER_TABS.map((tab) => {
            const count = filterCounts[tab.key];
            const selected = filter === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => onFilterChange(tab.key)}
                className={cn(
                  'flex items-center justify-center gap-1 rounded-full px-1 py-1.5 text-xs font-medium transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                  selected ? 'gradient-primary text-white shadow-sm' : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {tab.label}
                {tab.key === 'approval' && count > 0 ? (
                  <span className="rounded-full bg-warning px-1 py-px text-[10px] font-semibold leading-none text-warning-foreground">{count}</span>
                ) : count > 0 ? (
                  <span className={cn('text-[10px] tabular-nums', selected ? 'text-white/85' : 'text-muted-foreground')}>{count}</span>
                ) : null}
              </button>
            );
          })}
        </div>
        {domainFilterLabel && (
          <p className="flex items-center gap-1.5 rounded-md border border-warning-border bg-warning-subtle px-2 py-1.5 text-[11px] leading-4 text-warning-foreground-deep" role="status">
            <span className="min-w-0 flex-1 truncate">只看「{domainFilterLabel}」域的待处理任务</span>
            {onClearDomainFilter && (
              <button type="button" className="shrink-0 font-medium underline-offset-2 hover:underline" onClick={onClearDomainFilter}>清除</button>
            )}
          </p>
        )}
        {filter === 'done' && (
          <p className="px-1 text-[11px] leading-4 text-muted-foreground">点选已完成任务会自动打开成果抽屉，查看报告、草稿与回执。</p>
        )}
        {filter === 'approval' && onOpenLegacyApprovals && (
          <button
            type="button"
            onClick={onOpenLegacyApprovals}
            className="w-full rounded-md border bg-background px-2 py-1.5 text-left text-[11px] leading-4 text-muted-foreground transition-colors hover:bg-muted/60 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            历史待批准队列（工单 / 提案等旧队列）→
          </button>
        )}
        {derivedNote && (
          <p className="rounded-md border border-warning-border bg-warning-subtle px-2 py-1.5 text-[11px] leading-4 text-warning-foreground-deep" role="status">
            线程服务尚未就绪，当前按真实运行列表展示；线程接口上线后自动切换。
          </p>
        )}
      </div>

      <div ref={listRef} className="min-h-[160px] flex-1 overflow-y-auto px-3 py-3" onKeyDown={onListKeyDown}>
        {loading && !threads.length ? (
          <div className="space-y-2 px-2 py-3" role="status" aria-label="正在加载任务">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="flex items-start gap-2">
                <Skeleton className="mt-1.5 h-2 w-2 rounded-full" />
                <div className="flex-1 space-y-1.5">
                  <Skeleton className="h-3.5 w-4/5" />
                  <Skeleton className="h-3 w-2/5" />
                </div>
              </div>
            ))}
            <p className="flex items-center gap-2 pt-1 text-xs text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> 正在加载任务…</p>
          </div>
        ) : error ? (
          <div className="px-2 py-3 text-sm" role="alert">
            <p className="text-destructive">{error}</p>
            <p className="mt-1 text-muted-foreground">任务列表暂时不可用，新建任务仍可尝试；已有运行不会丢失。</p>
            <Button size="sm" variant="outline" className="mt-2" onClick={onRetry}><RefreshCw /> 重试</Button>
          </div>
        ) : !filtered.length ? (
          <p className="px-2 py-3 text-sm leading-6 text-muted-foreground">
            {query ? '没有匹配的任务，换个关键词试试。' : FILTER_EMPTY_TEXT[filter]}
          </p>
        ) : (
          groups.map((group) => (
            <section key={group.label} aria-label={`${group.label}的任务`} className="mb-3">
              <h3 className="sticky top-0 z-10 bg-sidebar px-2 pb-1.5 pt-2 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{group.label}</h3>
              <ul className="space-y-0.5">
                {group.items.map((thread) => {
                  const dot = statusDot(thread.status);
                  const active = thread.threadId === activeThreadId;
                  return (
                    <li key={thread.threadId}>
                      <button
                        type="button"
                        data-thread-item
                        onClick={() => onSelect(thread)}
                        aria-current={active ? 'true' : undefined}
                        aria-label={`${thread.title}，${dot.label}`}
                        className={cn(
                          'group flex w-full items-start gap-2.5 rounded-xl px-3 py-2.5 text-left transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                          active ? 'bg-sidebar-accent text-sidebar-accent-foreground shadow-xs' : 'hover:bg-muted/70',
                        )}
                      >
                        {(thread.status === 'running' || thread.status === 'planning')
                          ? <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-primary" aria-hidden />
                          : <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', dot.cls)} aria-hidden />}
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium leading-5">{thread.title}</span>
                          <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                            <span>{dot.label}</span>
                            {thread.domain && <span>· {domainLabel(thread.domain)}</span>}
                            {thread.turnCount > 1 && <span>· {thread.turnCount} 轮</span>}
                          </span>
                        </span>
                        <span className="shrink-0 pt-0.5 text-[11px] tabular-nums text-muted-foreground">{fmtTime(thread.updatedAt)}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))
        )}
      </div>

      {businessNavGroups && businessNavGroups.length > 0 && onNavigateRoute && (
        <nav className="max-h-[42%] shrink-0 overflow-y-auto border-t px-3 py-3" aria-label="业务数据">
          <button
            type="button"
            onClick={() => setBusinessOpen((o) => !o)}
            aria-expanded={businessOpen}
            className="flex w-full items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground hover:bg-muted/70 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            {businessOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            业务数据
          </button>
          {businessOpen && businessNavGroups.map((group) => {
            const open = isGroupOpen(group);
            return (
              <div key={group.label}>
                <button
                  type="button"
                  onClick={() => setOpenGroups((prev) => ({ ...prev, [group.label]: !open }))}
                  aria-expanded={open}
                  className="flex h-10 w-full items-center gap-1.5 rounded-xl px-3 text-sm font-medium hover:bg-muted/70 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {open ? <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" /> : <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />}
                  <span className="flex-1 text-left">{group.label}</span>
                  {group.items.reduce((sum, item) => sum + (item.badge ?? 0), 0) > 0 && (
                    <span className="rounded-full bg-primary px-1.5 py-0.5 text-[11px] font-semibold leading-none text-primary-foreground">
                      {group.items.reduce((sum, item) => sum + (item.badge ?? 0), 0)}
                    </span>
                  )}
                </button>
                {open && (
                  <ul className="mb-2 mt-1 space-y-1 pl-4">
                    {group.items.map((item) => {
                      const Icon = item.icon;
                      const active = item.key === activeRoute;
                      return (
                        <li key={item.key}>
                          <button
                            type="button"
                            onClick={() => onNavigateRoute(item.key)}
                            aria-current={active ? 'page' : undefined}
                            className={cn(
                              'flex h-10 w-full items-center gap-2 rounded-xl px-3 text-sm transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                              active ? 'bg-sidebar-accent font-medium text-sidebar-primary' : 'text-sidebar-foreground/70 hover:bg-muted/70 hover:text-sidebar-foreground',
                            )}
                          >
                            {/* 当前项标记：6px 紫圆点，14px 槽位恒定预留（换肤规范 4.1） */}
                            <span className="flex w-[14px] shrink-0 items-center justify-center" aria-hidden>
                              {active && <span className="h-1.5 w-1.5 rounded-full bg-sidebar-primary" />}
                            </span>
                            <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                            <span className="flex-1 text-left">{item.label}</span>
                            {!!item.badge && item.badge > 0 && (
                              <span className="rounded-full bg-primary px-1.5 py-0.5 text-[11px] font-semibold leading-none text-primary-foreground">{item.badge}</span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            );
          })}
        </nav>
      )}

      <div className="border-t p-4 pt-3">
        <button
          type="button"
          onClick={() => onFilterChange('approval')}
          aria-current={filter === 'approval' ? 'true' : undefined}
          className={cn(
            'mb-2 flex h-10 w-full items-center gap-2 rounded-xl px-3 text-sm transition-colors hover:bg-muted/70 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
            filter === 'approval' && 'bg-sidebar-accent font-medium',
          )}
        >
          <Inbox className="h-4 w-4 text-muted-foreground" /> 待我处理
          {filterCounts.approval > 0 && <span className="ml-auto rounded-full bg-warning px-1.5 py-0.5 text-[11px] font-semibold leading-none text-warning-foreground">{filterCounts.approval}</span>}
        </button>
        <div className="flex items-center gap-2.5 rounded-2xl bg-accent/70 p-3">
          {/* 头像：圆角方形浅紫底 + 深紫首字（换肤规范 4.8），右下角状态点带 2px 白描边 */}
          <span className="relative shrink-0">
            <span className="grid h-9 w-9 place-items-center rounded-lg bg-accent text-xs font-bold text-accent-foreground" aria-hidden>
              {userLabel.slice(0, 2) || '我'}
            </span>
            <span className={cn('absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white', connectionDotCls(connectionLabel))} aria-hidden />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium leading-4">{userLabel || '运营账号'}</span>
            <span className="block truncate text-[11px] text-muted-foreground">{modelLabel} · {connectionLabel}</span>
          </span>
          {onOpenAdmin && (
            <Button variant="ghost" size="icon" className="h-8 w-8" onClick={onOpenAdmin} aria-label="打开管理后台" title="管理后台">
              <Settings className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
