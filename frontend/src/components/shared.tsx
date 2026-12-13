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
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Inbox, RefreshCw, Search, TriangleAlert } from 'lucide-react';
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
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import type { Provenance } from '../types';
import { provenanceOf } from '../types';

export { toast };

export function PageShell({
  title,
  description,
  breadcrumb,
  workflow,
  extra,
  children,
}: {
  title: string;
  description: string;
  breadcrumb: string[];
  workflow: string;
  extra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="page-shell">
      <div className="mb-5 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <nav aria-label="面包屑" className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
            {breadcrumb.map((item, index) => (
              <Fragment key={`${item}-${index}`}>
                {index > 0 && <ChevronRight className="h-3.5 w-3.5" />}
                <span className={index === breadcrumb.length - 1 ? 'font-medium text-foreground' : undefined}>{item}</span>
              </Fragment>
            ))}
          </nav>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight">{title}</h1>
          <p className="mt-1 max-w-3xl text-sm leading-6 text-muted-foreground">{description}</p>
          <div className="mt-3 inline-flex max-w-full items-center gap-2 rounded-md border border-blue-200 bg-blue-50 px-2.5 py-1.5 text-xs leading-5 text-blue-800">
            <span className="shrink-0 font-semibold">核心流程</span>
            <span>{workflow}</span>
          </div>
        </div>
        {extra && <div className="flex flex-wrap items-center gap-2">{extra}</div>}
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
      <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0 pb-3">
        <div className="min-w-0">
          <CardTitle className="text-[15px]">{title}</CardTitle>
          {description && <CardDescription className="mt-1 text-xs leading-5">{description}</CardDescription>}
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
}: {
  title: string;
  value: ReactNode;
  suffix?: string;
  hint?: string;
  icon?: ReactNode;
  tone?: 'default' | 'success' | 'warning' | 'danger' | 'primary';
}) {
  const toneClass = {
    default: 'text-foreground',
    success: 'text-emerald-600',
    warning: 'text-amber-600',
    danger: 'text-red-600',
    primary: 'text-primary',
  }[tone];
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground">{title}</p>
          {icon && <span className="text-muted-foreground [&_svg]:h-4 [&_svg]:w-4">{icon}</span>}
        </div>
        <p className={cn('mt-2 text-[26px] font-semibold leading-none tabular-nums', toneClass)}>
          {value}
          {suffix && <span className="ml-1 text-sm font-medium text-muted-foreground">{suffix}</span>}
        </p>
        {hint && <p className="mt-2 text-xs leading-5 text-muted-foreground">{hint}</p>}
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
          <dd className="mt-1 break-words font-medium">{item.value}</dd>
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
    <div className={cn('inline-flex h-9 items-center rounded-lg bg-muted p-1 text-muted-foreground', className)}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          onClick={() => onChange(option.value)}
          className={cn(
            'inline-flex h-7 items-center justify-center whitespace-nowrap rounded-md px-3 text-sm font-medium transition-all',
            value === option.value ? 'bg-background text-foreground shadow' : 'hover:text-foreground',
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
  demo: { label: '种子数据', variant: 'muted' },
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
    needs_key: { label: '待 Key', variant: 'warning' },
    needs_config: { label: '待配置', variant: 'warning' },
    not_configured: { label: '未配置', variant: 'muted' },
    unavailable: { label: '不可用', variant: 'danger' },
    degraded: { label: '已降级', variant: 'warning' },
  };
  const item = map[status] ?? { label: status || '未知', variant: 'muted' as const };
  return <Badge variant={item.variant}>{item.label}</Badge>;
}

export function EmptyState({ text, action }: { text: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-4 py-10 text-center">
      <Inbox className="h-8 w-8 text-muted-foreground" />
      <p className="mt-3 max-w-md text-sm text-muted-foreground">{text}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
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

export function LoadingState({ label = '正在加载真实数据…' }: { label?: string }) {
  return (
    <div role="status" aria-label={label} className="space-y-3">
      <Skeleton className="h-9 w-1/3" />
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-24 w-full" />
      <p className="text-center text-sm text-muted-foreground">{label}</p>
    </div>
  );
}

export function SkeletonState({ label = '正在加载真实数据…' }: { label?: string }) {
  return <LoadingState label={label} />;
}

export function ScoreBar({ value }: { value: number; color?: string; height?: number }) {
  const percentValue = Math.max(0, Math.min(100, value > 1 ? value : value * 100));
  const indicator = percentValue >= 72 ? 'bg-emerald-500' : percentValue >= 62 ? 'bg-blue-500' : percentValue >= 45 ? 'bg-amber-500' : 'bg-red-500';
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
              <div className="relative">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input placeholder={searchPlaceholder} value={globalFilter} onChange={(event) => setGlobalFilter(event.target.value)} className="w-[260px] pl-8" />
              </div>
            )}
            {toolbar}
          </div>
          {enableSelection && <p className="text-sm text-muted-foreground">已选 {selectedCount} 条</p>}
        </div>
      )}

      <div className="enterprise-table-wrap">
        <Table style={{ minWidth: effectiveColumns.reduce((sum, column) => sum + (column.size ?? 150), 0) }}>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id}>
                {headerGroup.headers.map((header) => (
                  <TableHead key={header.id} style={{ width: header.getSize() !== 150 ? header.getSize() : undefined }}>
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
                    <TableCell key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</TableCell>
                  ))}
                </TableRow>
                {renderExpanded && row.getIsExpanded() && (
                  <TableRow>
                    <TableCell colSpan={row.getVisibleCells().length} className="bg-slate-50/70">
                      {renderExpanded(row.original)}
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            )) : (
              <TableRow>
                <TableCell colSpan={effectiveColumns.length} className="h-24 text-center text-muted-foreground">{emptyText}</TableCell>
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
