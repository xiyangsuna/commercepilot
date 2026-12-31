import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  flexRender,
  getCoreRowModel,
  getExpandedRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type ExpandedState,
  type RowSelectionState,
  type SortingState,
} from '@tanstack/react-table';
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, RefreshCw, Search, TriangleAlert } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Progress } from '@/components/ui/progress';
import { ChartSkeleton, KpiGridSkeleton, ListSkeleton, PageSkeleton, Skeleton, TableSkeleton } from '@/components/ui/skeleton';
import { EmptyState as UiEmptyState, type EmptyStateAction } from '@/components/ui/empty-state';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import type { Provenance } from '../types';
import { provenanceOf } from '../types';
import AnimatedNumber from './AnimatedNumber';

export { toast };

export function PageShell({
  title,
  kicker,
  subtitle,
  breadcrumb,
  extra,
  children,
}: {
  title: string;
  /** 页头英文 kicker（全大写紫色小字，banxian 页头规格）；不传则不渲染。 */
  kicker?: string;
  /** 页头副标题（标题下一行说明）；不传则不渲染（description 入参仍仅作兼容）。 */
  subtitle?: string;
  description: string;
  breadcrumb: string[];
  workflow: string;
  extra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="page-shell">
      <div className="mb-8 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <nav aria-label="面包屑" className="flex flex-wrap items-center gap-1 text-caption text-muted-foreground">
            {breadcrumb.map((item, index) => (
              <Fragment key={`${item}-${index}`}>
                {index > 0 && <ChevronRight className="h-3.5 w-3.5" />}
                <span className={index === breadcrumb.length - 1 ? 'font-medium text-foreground' : undefined}>{item}</span>
              </Fragment>
            ))}
          </nav>
          {kicker && <p className="bx-kicker mt-5">{kicker}</p>}
          <h1 className={cn('text-display font-bold tracking-tight', kicker ? 'mt-2' : 'mt-3')}>{title}</h1>
          {subtitle && <p className="mt-2 max-w-2xl text-body text-muted-foreground">{subtitle}</p>}
        </div>
        {extra && <div className="flex flex-wrap items-center gap-2 lg:pt-6">{extra}</div>}
      </div>
      {children}
    </div>
  );
}

export function SectionCard({
  title,
  description,
  extra,
  children,
  className,
  contentClassName,
}: {
  title: ReactNode;
  description?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
  contentClassName?: string;
}) {
  return (
    <Card className={cn('h-full', className)}>
      <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0 pb-4">
        <div className="min-w-0">
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription className="mt-1.5 text-caption">{description}</CardDescription>}
        </div>
        {extra && <div className="flex shrink-0 flex-wrap items-center gap-2">{extra}</div>}
      </CardHeader>
      <CardContent className={contentClassName}>{children}</CardContent>
    </Card>
  );
}

export function MetricCard({
  title,
  value,
  suffix,
  hint,
  icon,
  tone = 'default',
  onClick,
  actionLabel,
  caliber,
  source,
  asOf,
  noData = false,
  emptyAction,
}: {
  title: string;
  value: ReactNode;
  suffix?: string;
  hint?: string;
  icon?: ReactNode;
  tone?: 'default' | 'success' | 'warning' | 'danger' | 'primary';
  /** 传入后整卡可点击下钻（键盘可达），hint 末尾追加 actionLabel 提示。 */
  onClick?: () => void;
  actionLabel?: string;
  /** 统计口径（如「今日订单金额合计，含退款中」），小字标注。 */
  caliber?: string;
  /** 数据来源（导入/手工/接口，如「订单导入数据」），小字标注。 */
  source?: string;
  /** 数据截至时间（已格式化的文本），小字标注。 */
  asOf?: string;
  /** 无真实数据：显示「暂无数据」而非 0 装饰，配合 emptyAction 给下一步。 */
  noData?: boolean;
  emptyAction?: { label: string; onClick: () => void };
}) {
  const toneClass = {
    default: 'text-foreground',
    success: 'text-success',
    warning: 'text-warning',
    danger: 'text-destructive',
    primary: 'text-primary',
  }[tone];
  return (
    <Card
      className={onClick ? 'cursor-pointer transition-all duration-200 hover:-translate-y-0.5 hover:shadow-lg focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring' : undefined}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      aria-label={onClick ? `${title}：${actionLabel ?? '查看明细'}` : undefined}
      onKeyDown={onClick ? (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onClick(); } } : undefined}
    >
      {/* 套餐式卡片（banxian 组织）：卡名行 + 图标托 → 大数字焦点 → 分隔线 → 说明/口径/动作 */}
      <CardContent className="p-6">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm font-medium text-muted-foreground">{title}</p>
          {icon && <span className="bx-icon-tile h-10 w-10 [&_svg]:h-5 [&_svg]:w-5">{icon}</span>}
        </div>
        {noData ? (
          <p className="mt-3 text-kpi font-extrabold leading-none text-muted-foreground">暂无数据</p>
        ) : (
          <p className={cn('mt-3 break-all text-kpi font-extrabold tabular-nums', toneClass)}>
            {/* deep2-dynamic：数值型 KPI 滚动动画（reduced-motion 直达），文本值原样渲染。 */}
            {typeof value === 'number'
              ? <AnimatedNumber value={value} decimals={Number.isInteger(value) ? 0 : 2} />
              : value}
            {suffix && <span className="ml-1 text-sm font-medium text-muted-foreground">{suffix}</span>}
          </p>
        )}
        {(hint || caliber || source || asOf || noData || onClick) && (
          <div className="mt-4 border-t pt-3">
            {hint && <p className="text-xs leading-5 text-muted-foreground">{hint}</p>}
            {(caliber || source || asOf) && (
              <p className="mt-1.5 text-[11px] leading-4 text-muted-foreground/80">
                {[caliber && `口径：${caliber}`, source && `来源：${source}`, asOf && `截至 ${asOf}`].filter(Boolean).join(' · ')}
              </p>
            )}
            {noData && emptyAction ? (
              <button
                type="button"
                className="mt-2 text-xs font-medium text-primary hover:underline"
                onClick={(event) => { event.stopPropagation(); emptyAction.onClick(); }}
              >
                {emptyAction.label} →
              </button>
            ) : onClick ? (
              <p className="mt-2 text-xs font-medium text-primary">{actionLabel ?? '查看明细'} →</p>
            ) : null}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function DescriptionList({ items, columns = 2, className }: { items: { label: string; value: ReactNode; span?: boolean }[]; columns?: 1 | 2 | 3 | 4; className?: string }) {
  const gridClass = { 1: 'sm:grid-cols-1', 2: 'sm:grid-cols-2', 3: 'sm:grid-cols-3', 4: 'sm:grid-cols-4' }[columns];
  return (
    <dl className={cn('grid grid-cols-1 gap-px overflow-hidden rounded-lg border bg-border text-sm', gridClass, className)}>
      {items.map((item) => (
        <div key={item.label} className={cn('bg-card px-3 py-2.5', item.span && 'sm:col-span-full')}>
          <dt className="text-xs text-muted-foreground">{item.label}</dt>
          <dd className="mt-1 wrap-break-word font-medium">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function FormField({ label, error, hint, children, className }: { label: string; error?: string; hint?: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn('space-y-2', className)}>
      <Label>{label}</Label>
      {children}
      {hint && !error && <p className="text-xs text-muted-foreground">{hint}</p>}
      {error && <p className="text-xs font-medium text-destructive">{error}</p>}
    </div>
  );
}

export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  className,
}: {
  value: T;
  onChange: (value: T) => void;
  options: { value: T; label: string }[];
  className?: string;
}) {
  return (
    <div className={cn('inline-flex h-10 max-w-full items-center gap-1 overflow-x-auto rounded-full border bg-card p-1 shadow-xs', className)}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          onClick={() => onChange(option.value)}
          className={cn(
            'inline-flex h-8 items-center justify-center whitespace-nowrap rounded-full px-3.5 text-sm font-medium transition-all',
            value === option.value ? 'text-white shadow-sm [background-image:var(--gradient-primary)]' : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export const PROVENANCE_META: Record<Provenance, { label: string; variant: 'success' | 'muted' | 'warning' }> = {
  real: { label: '真实数据', variant: 'success' },
  demo: { label: '演示数据', variant: 'muted' },
  fallback: { label: '回退数据', variant: 'warning' },
};

export function ProvenanceBadge({ kind, item }: { kind?: Provenance; item?: { is_demo?: boolean; fallback_demo?: boolean; provenance?: unknown } }) {
  const normalized: Provenance = kind ?? (item ? provenanceOf(item as { is_demo?: boolean; fallback_demo?: boolean; provenance?: string }) : 'demo');
  const meta = PROVENANCE_META[normalized];
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function MarketBadge({ m }: { m: string }) {
  const map: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'muted' }> = {
    cross_border: { label: '跨境', variant: 'info' },
    domestic: { label: '国内', variant: 'success' },
    both: { label: '双市场', variant: 'warning' },
  };
  const item = map[m] ?? { label: m, variant: 'muted' as const };
  return <Badge variant={item.variant}>{item.label}</Badge>;
}

export function StatusBadge({ status }: { status: string }) {
  const map: Record<string, { label: string; variant: 'success' | 'warning' | 'danger' | 'info' | 'muted' }> = {
    pending_approval: { label: '待批准', variant: 'warning' },
    pending: { label: '待处理', variant: 'warning' },
    approved: { label: '已批准', variant: 'success' },
    rejected: { label: '已拒绝', variant: 'danger' },
    completed: { label: '已完成', variant: 'success' },
    done: { label: '已完成', variant: 'success' },
    running: { label: '运行中', variant: 'info' },
    awaiting_approval: { label: '待审批', variant: 'warning' },
    blocked: { label: '已阻断', variant: 'danger' },
    gate_blocked: { label: '门禁拦截', variant: 'danger' },
    success: { label: '成功', variant: 'success' },
    succeeded: { label: '成功', variant: 'success' },
    ok: { label: '成功', variant: 'success' },
    failed: { label: '失败', variant: 'danger' },
    error: { label: '失败', variant: 'danger' },
    draft: { label: '草稿', variant: 'muted' },
    go: { label: 'GO', variant: 'success' },
    watch: { label: 'WATCH', variant: 'warning' },
    no_go: { label: 'NO-GO', variant: 'danger' },
    insufficient_data: { label: '数据不足', variant: 'warning' },
    connected: { label: '已连接', variant: 'success' },
    needs_key: { label: '待配置密钥', variant: 'warning' },
    needs_config: { label: '待配置', variant: 'warning' },
    not_configured: { label: '未配置', variant: 'muted' },
    unavailable: { label: '不可用', variant: 'danger' },
    degraded: { label: '已降级', variant: 'warning' },
    pending_send: { label: '待发送', variant: 'info' },
    sent: { label: '已发送', variant: 'success' },
    resolved: { label: '已解决', variant: 'success' },
    upcoming: { label: '未到达', variant: 'muted' },
    blocked_by_critic: { label: '门禁拦截', variant: 'danger' },
    mock_demo: { label: '演示生成', variant: 'muted' },
    open: { label: '进行中', variant: 'info' },
    closed: { label: '已关闭', variant: 'muted' },
    active: { label: '生效中', variant: 'success' },
    expired: { label: '已过期', variant: 'muted' },
    published: { label: '已发布', variant: 'success' },
    verified_true: { label: '已命中', variant: 'success' },
    verified_false: { label: '未命中', variant: 'danger' },
    insufficient_evidence: { label: '部分核验（降级）', variant: 'warning' },
    skipped: { label: '已跳过', variant: 'muted' },
    queued: { label: '排队中', variant: 'muted' },
    paused: { label: '已暂停', variant: 'muted' },
    enabled: { label: '已启用', variant: 'success' },
    disabled: { label: '已停用', variant: 'muted' },
  };
  const item = map[status] ?? { label: status || '未知', variant: 'muted' as const };
  return <Badge variant={item.variant}>{item.label}</Badge>;
}

export type { EmptyStateAction };

/**
 * 空状态引导（委托 ui/empty-state）：旧调用 { text, action?: ReactNode } 完全兼容；
 * 新调用可传 title 与动作对象，给出下一步按钮（如无工单→查看全部、无结论→去选品）。
 */
export function EmptyState({
  text,
  title,
  description,
  action,
  secondaryAction,
  compact,
}: {
  text?: string;
  title?: string;
  description?: string;
  action?: EmptyStateAction | ReactNode;
  secondaryAction?: EmptyStateAction;
  compact?: boolean;
}) {
  return <UiEmptyState text={text} title={title} description={description} action={action} secondaryAction={secondaryAction} compact={compact} />;
}

export function Empty({ text }: { text: string }) {
  return <EmptyState text={text} />;
}

export function ErrorState({ text, onRetry, title = '数据加载失败' }: { text: string; onRetry?: () => void; title?: string }) {
  return (
    <Alert variant="destructive">
      <TriangleAlert className="h-4 w-4" />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>
        <p>{text}</p>
        {onRetry && (
          <Button variant="outline" size="sm" className="mt-3 bg-background" onClick={onRetry}>
            <RefreshCw /> 重新加载
          </Button>
        )}
      </AlertDescription>
    </Alert>
  );
}

export function ErrorBox({ text }: { text: string }) {
  return <ErrorState text={text} />;
}

export type LoadingVariant = 'page' | 'kpi' | 'table' | 'chart' | 'list' | 'cards';

/**
 * 加载骨架：variant 决定占位形状（与目标布局接近，慢连接下先出骨架而非转圈）。
 * 默认 page 为整页骨架，Suspense 兜底与各页首屏直接受益。
 */
export function LoadingState({ label = '正在加载真实数据…', variant = 'page', onRetry, onCancel, slowHintMs = 8000, timeoutMs = 45000 }: {
  label?: string;
  variant?: LoadingVariant;
  /** 超时兜底：给出重试入口（不传则只显示提示）。 */
  onRetry?: () => void;
  /** 超时兜底：给出取消入口。 */
  onCancel?: () => void;
  slowHintMs?: number;
  timeoutMs?: number;
}) {
  // perf-2026-12-14：骨架屏带真实耗时；慢时明示仍在查询，超时给重试/取消，
  // 绝不无限转圈让用户猜。
  const [elapsedMs, setElapsedMs] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => setElapsedMs(Date.now() - started), 500);
    return () => window.clearInterval(timer);
  }, []);
  const seconds = Math.floor(elapsedMs / 1000);
  const timedOut = elapsedMs >= timeoutMs;
  const slow = elapsedMs >= slowHintMs;
  return (
    <div role="status" aria-label={label} aria-busy="true" className="space-y-3">
      {variant === 'page' && <PageSkeleton />}
      {variant === 'kpi' && <KpiGridSkeleton />}
      {variant === 'table' && <TableSkeleton />}
      {variant === 'chart' && <ChartSkeleton />}
      {variant === 'list' && <ListSkeleton />}
      {variant === 'cards' && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      )}
      <p className="text-center text-sm text-muted-foreground">
        {label}
        {seconds >= 2 ? `（已等待 ${seconds} 秒）` : ''}
      </p>
      {timedOut ? (
        <div className="mx-auto max-w-md space-y-2 rounded-md border border-warning-border bg-warning-subtle p-3 text-center text-sm text-warning-foreground-deep">
          <p>查询时间较长，真实数据源可能繁忙。可以继续等待，或取消后重试；已查到的缓存结果会在重试时优先返回。</p>
          <div className="flex justify-center gap-2">
            {onRetry ? <Button size="sm" onClick={onRetry}>重试查询</Button> : null}
            {onCancel ? <Button size="sm" variant="outline" onClick={onCancel}>取消</Button> : null}
          </div>
        </div>
      ) : slow ? (
        <p className="text-center text-xs text-muted-foreground">真实源响应较慢，正在并行查询多个数据源，请稍候…</p>
      ) : null}
    </div>
  );
}

export function SkeletonState({ label = '正在加载真实数据…', variant }: { label?: string; variant?: LoadingVariant }) {
  return <LoadingState label={label} variant={variant} />;
}

export function ScoreBar({ value }: { value: number; color?: string; height?: number }) {
  const percentValue = Math.max(0, Math.min(100, value > 1 ? value : value * 100));
  const indicator = percentValue >= 72 ? 'bg-success' : percentValue >= 62 ? 'bg-primary' : percentValue >= 45 ? 'bg-warning' : 'bg-destructive';
  return <Progress value={percentValue} indicatorClassName={indicator} className="h-1.5" />;
}

export function fmtTime(ts?: string | null): string {
  if (!ts) return '—';
  const date = new Date(ts);
  return Number.isNaN(date.getTime()) ? ts : date.toLocaleString('zh-CN', { hour12: false });
}

export function fmtDate(ts?: string | null): string {
  if (!ts) return '—';
  const date = new Date(ts);
  return Number.isNaN(date.getTime()) ? ts : date.toLocaleDateString('zh-CN');
}

export function money(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return `¥${v.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}`;
}

export function percent(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

export interface DataTableProps<TData> {
  columns: ColumnDef<TData, unknown>[];
  data: TData[];
  getRowId?: (row: TData, index: number) => string;
  searchPlaceholder?: string;
  enableSearch?: boolean;
  enableSelection?: boolean;
  selectedIds?: string[];
  onSelectionChange?: (ids: string[], rows: TData[]) => void;
  toolbar?: ReactNode;
  pageSize?: number;
  emptyText?: string;
  onRowClick?: (row: TData) => void;
  rowClassName?: (row: TData) => string | undefined;
  renderExpanded?: (row: TData) => ReactNode;
  totalLabel?: string;
}

export function DataTable<TData>({
  columns,
  data,
  getRowId,
  searchPlaceholder = '搜索…',
  enableSearch = true,
  enableSelection = false,
  selectedIds,
  onSelectionChange,
  toolbar,
  pageSize: initialPageSize = 10,
  emptyText = '暂无数据',
  onRowClick,
  rowClassName,
  renderExpanded,
  totalLabel = '条记录',
}: DataTableProps<TData>) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [globalFilter, setGlobalFilter] = useState('');
  const [rowSelection, setRowSelection] = useState<RowSelectionState>({});
  const [expanded, setExpanded] = useState<ExpandedState>({});
  const [pagination, setPagination] = useState({ pageIndex: 0, pageSize: initialPageSize });
  const selectedIdsKey = selectedIds ? selectedIds.join('|') : '';

  useEffect(() => {
    if (!selectedIds) return;
    setRowSelection(Object.fromEntries(selectedIds.map((id) => [id, true])));
    // selectedIdsKey 是受控选择同步触发器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedIdsKey]);

  const effectiveColumns = useMemo<ColumnDef<TData, unknown>[]>(() => {
    const leading: ColumnDef<TData, unknown>[] = [];
    if (enableSelection) {
      leading.push({
        id: 'select',
        header: ({ table }) => (
          <Checkbox
            checked={table.getIsAllPageRowsSelected() || (table.getIsSomePageRowsSelected() && 'indeterminate')}
            onCheckedChange={(value) => table.toggleAllPageRowsSelected(!!value)}
            aria-label="全选本页"
          />
        ),
        cell: ({ row }) => <Checkbox checked={row.getIsSelected()} onCheckedChange={(value) => row.toggleSelected(!!value)} aria-label="选择行" onClick={(event) => event.stopPropagation()} />,
        enableSorting: false,
        enableHiding: false,
        size: 40,
      });
    }
    if (renderExpanded) {
      leading.push({
        id: 'expander',
        header: '',
        cell: ({ row }) => (
          <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={(event) => { event.stopPropagation(); row.toggleExpanded(); }} aria-label="展开详情">
            {row.getIsExpanded() ? <ChevronRight className="h-4 w-4 rotate-90" /> : <ChevronRight className="h-4 w-4" />}
          </Button>
        ),
        enableSorting: false,
        size: 40,
      });
    }
    return [...leading, ...columns];
  }, [columns, enableSelection, renderExpanded]);

  const table = useReactTable({
    data,
    columns: effectiveColumns,
    state: { sorting, globalFilter, rowSelection, expanded, pagination },
    onSortingChange: setSorting,
    onGlobalFilterChange: setGlobalFilter,
    onRowSelectionChange: (updater) => {
      setRowSelection((current) => {
        const next = typeof updater === 'function' ? updater(current) : updater;
        if (onSelectionChange) {
          const ids = Object.keys(next).filter((id) => next[id]);
          const rows = data.filter((row, index) => ids.includes(getRowId ? getRowId(row, index) : String(index)));
          window.setTimeout(() => onSelectionChange(ids, rows), 0);
        }
        return next;
      });
    },
    onExpandedChange: setExpanded,
    onPaginationChange: setPagination,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    getExpandedRowModel: getExpandedRowModel(),
    getRowId: getRowId ? (row, index) => getRowId(row, index) : undefined,
    enableRowSelection: enableSelection,
  });

  const selectedCount = selectedIds ? selectedIds.length : table.getFilteredSelectedRowModel().rows.length;

  return (
    <div className="space-y-3">
      {(enableSearch || toolbar) && (
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap items-center gap-2">
            {enableSearch && (
              <div className="relative w-full max-w-[260px]">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input placeholder={searchPlaceholder} value={globalFilter} onChange={(event) => setGlobalFilter(event.target.value)} className="w-full pl-8" />
              </div>
            )}
            {toolbar}
          </div>
          {enableSelection && <p className="text-sm text-muted-foreground">已选 {selectedCount} 条</p>}
        </div>
      )}

      <div className="enterprise-table-wrap">
        <Table style={{ minWidth: effectiveColumns.filter((column) => !String((column.meta as { className?: string } | undefined)?.className ?? '').includes('hidden')).reduce((sum, column) => sum + (column.size ?? 150), 0) }}>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id}>
                {headerGroup.headers.map((header) => (
                  <TableHead key={header.id} className={(header.column.columnDef.meta as { className?: string } | undefined)?.className} style={{ width: header.getSize() !== 150 ? header.getSize() : undefined }}>
                    {header.isPlaceholder ? null : header.column.getCanSort() ? (
                      <button type="button" className="inline-flex items-center gap-1 font-semibold hover:text-foreground" onClick={header.column.getToggleSortingHandler()}>
                        {flexRender(header.column.columnDef.header, header.getContext())}
                        {header.column.getIsSorted() === 'asc' ? <ArrowUp className="h-3.5 w-3.5" /> : header.column.getIsSorted() === 'desc' ? <ArrowDown className="h-3.5 w-3.5" /> : <ArrowUpDown className="h-3.5 w-3.5 opacity-50" />}
                      </button>
                    ) : flexRender(header.column.columnDef.header, header.getContext())}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows.length ? table.getRowModel().rows.map((row) => (
              <Fragment key={row.id}>
                <TableRow
                  data-state={row.getIsSelected() ? 'selected' : undefined}
                  className={cn(onRowClick && 'cursor-pointer', rowClassName?.(row.original))}
                  onClick={() => onRowClick?.(row.original)}
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell key={cell.id} className={(cell.column.columnDef.meta as { className?: string } | undefined)?.className}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</TableCell>
                  ))}
                </TableRow>
                {renderExpanded && row.getIsExpanded() && (
                  <TableRow>
                    <TableCell colSpan={row.getVisibleCells().length} className="bg-accent/50">
                      {renderExpanded(row.original)}
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            )) : (
              <TableRow>
                <TableCell colSpan={effectiveColumns.length} className="h-24 text-center text-muted-foreground">
                  {globalFilter ? (
                    <span className="inline-flex flex-wrap items-center justify-center gap-2">
                      没有符合搜索条件的记录
                      <Button variant="outline" size="sm" onClick={() => setGlobalFilter('')}>清除搜索</Button>
                    </span>
                  ) : emptyText}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <div className="flex flex-col gap-3 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
        <p>共 {table.getFilteredRowModel().rows.length} {totalLabel}</p>
        <div className="flex flex-wrap items-center gap-2">
          <span>每页</span>
          <select
            className="h-8 rounded-md border border-input bg-background px-2 text-sm text-foreground"
            value={pagination.pageSize}
            onChange={(event) => table.setPageSize(Number(event.target.value))}
          >
            {[5, 8, 10, 20, 50].map((size) => <option key={size} value={size}>{size}</option>)}
          </select>
          <span>第 {pagination.pageIndex + 1} / {Math.max(1, table.getPageCount())} 页</span>
          <Button variant="outline" size="sm" onClick={() => table.setPageIndex(0)} disabled={!table.getCanPreviousPage()}><ChevronsLeft /> 首页</Button>
          <Button variant="outline" size="sm" onClick={() => table.previousPage()} disabled={!table.getCanPreviousPage()}><ChevronLeft /> 上一页</Button>
          <Button variant="outline" size="sm" onClick={() => table.nextPage()} disabled={!table.getCanNextPage()}>下一页 <ChevronRight /></Button>
          <Button variant="outline" size="sm" onClick={() => table.setPageIndex(table.getPageCount() - 1)} disabled={!table.getCanNextPage()}>末页 <ChevronsRight /></Button>
        </div>
      </div>
    </div>
  );
}
