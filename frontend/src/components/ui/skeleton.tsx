import { cn } from '@/lib/utils';

function Skeleton({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return <div aria-hidden="true" className={cn('animate-pulse rounded-md bg-primary/10', className)} {...props} />;
}

/** 多行文本骨架：最后一行收窄，模拟真实段落。 */
function SkeletonText({ lines = 3, className }: { lines?: number; className?: string }) {
  return (
    <div className={cn('space-y-2', className)}>
      {Array.from({ length: lines }).map((_, index) => (
        <Skeleton key={index} className={cn('h-3.5', index === lines - 1 ? 'w-2/3' : 'w-full')} />
      ))}
    </div>
  );
}

/** 单张 KPI 卡骨架：标题行 + 大数字 + 提示行，与 MetricCard 形状一致。 */
function KpiSkeleton({ className }: { className?: string }) {
  return (
    <div className={cn('rounded-lg border bg-card p-4', className)}>
      <div className="flex items-center justify-between gap-3">
        <Skeleton className="h-3.5 w-20" />
        <Skeleton className="h-4 w-4 rounded" />
      </div>
      <Skeleton className="mt-3 h-7 w-16" />
      <Skeleton className="mt-3 h-3 w-3/4" />
    </div>
  );
}

/** KPI 卡组骨架（默认 4 张，响应式堆叠与真实栅格一致）。 */
function KpiGridSkeleton({ count = 4, className }: { count?: number; className?: string }) {
  return (
    <div className={cn('grid gap-4 sm:grid-cols-2 xl:grid-cols-4', className)}>
      {Array.from({ length: count }).map((_, index) => (
        <KpiSkeleton key={index} />
      ))}
    </div>
  );
}

/** 表格骨架：工具栏 + 表头 + 若干行，行高与 DataTable 接近。 */
function TableSkeleton({ rows = 6, columns = 4, className }: { rows?: number; columns?: number; className?: string }) {
  return (
    <div className={cn('space-y-3', className)}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Skeleton className="h-9 w-full max-w-[260px]" />
        <Skeleton className="h-4 w-24" />
      </div>
      <div className="overflow-hidden rounded-lg border bg-card">
        <div className="grid gap-3 border-b bg-slate-50 px-3 py-2.5" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
          {Array.from({ length: columns }).map((_, index) => (
            <Skeleton key={index} className="h-3.5 w-2/3" />
          ))}
        </div>
        {Array.from({ length: rows }).map((_, row) => (
          <div key={row} className="grid gap-3 border-b px-3 py-3 last:border-b-0" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
            {Array.from({ length: columns }).map((_, col) => (
              <Skeleton key={col} className={cn('h-3.5', col === 0 ? 'w-5/6' : 'w-3/5')} />
            ))}
          </div>
        ))}
      </div>
      <div className="flex items-center justify-between">
        <Skeleton className="h-3.5 w-20" />
        <Skeleton className="h-8 w-40" />
      </div>
    </div>
  );
}

/** 列表骨架：头像/标题/副标题行，适用于热点、工单等列表区。 */
function ListSkeleton({ rows = 5, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn('divide-y', className)}>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="flex items-start justify-between gap-3 py-3">
          <div className="min-w-0 flex-1 space-y-2">
            <Skeleton className="h-4 w-3/5" />
            <Skeleton className="h-3 w-4/5" />
          </div>
          <Skeleton className="h-7 w-16 shrink-0" />
        </div>
      ))}
    </div>
  );
}

/** 图表骨架：标题行 + 柱状占位 + 轴线，慢连接下先占住图表高度避免跳动。 */
function ChartSkeleton({ height = 240, className }: { height?: number; className?: string }) {
  const bars = [42, 68, 55, 82, 60, 74, 48, 90, 64, 52, 78, 58];
  return (
    <div className={className}>
      <div className="flex items-end gap-2 border-b px-1" style={{ height }}>
        {bars.map((value, index) => (
          <Skeleton key={index} className="flex-1 rounded-b-none" style={{ height: `${value}%` }} />
        ))}
      </div>
      <div className="mt-2 flex justify-between">
        <Skeleton className="h-3 w-12" />
        <Skeleton className="h-3 w-12" />
        <Skeleton className="h-3 w-12" />
      </div>
    </div>
  );
}

/** 卡片区骨架：标题 + 文本行，适用于 SectionCard 内容区。 */
function CardSkeleton({ lines = 4, className }: { lines?: number; className?: string }) {
  return (
    <div className={cn('rounded-lg border bg-card p-4', className)}>
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="mt-2 h-3 w-1/2" />
      <SkeletonText lines={lines} className="mt-4" />
    </div>
  );
}

/** 整页骨架：页头 + KPI 组 + 主区双栏，Suspense/首屏兜底用。 */
function PageSkeleton({ className }: { className?: string }) {
  return (
    <div className={cn('space-y-4', className)}>
      <div className="space-y-2">
        <Skeleton className="h-3 w-40" />
        <Skeleton className="h-7 w-56" />
        <Skeleton className="h-4 w-full max-w-xl" />
      </div>
      <KpiGridSkeleton />
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <TableSkeleton rows={5} />
        </div>
        <CardSkeleton lines={5} />
      </div>
    </div>
  );
}

export { Skeleton, SkeletonText, KpiSkeleton, KpiGridSkeleton, TableSkeleton, ListSkeleton, ChartSkeleton, CardSkeleton, PageSkeleton };
