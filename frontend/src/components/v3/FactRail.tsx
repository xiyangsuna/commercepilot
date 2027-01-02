import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

export type FactDot = 'done' | 'waiting' | 'danger' | 'none';

const DOT_CLASS: Record<FactDot, string> = {
  done: 'bg-success',
  waiting: 'bg-warning',
  danger: 'bg-primary',
  none: 'bg-ink-3',
};

/**
 * 右侧安静事实列（v3）：句子先行讲事实，状态只用小点，不做卡片墙、不做大数字。
 */
export function FactRail({
  title,
  children,
  className,
}: {
  title: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={className} aria-label={title}>
      <h3 className="text-[15px] font-bold tracking-[-0.01em]">{title}</h3>
      <div className="mt-2">{children}</div>
    </section>
  );
}

export function FactItem({
  dot,
  children,
  className,
}: {
  dot?: FactDot;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('flex gap-2.5 border-t py-3 text-sm leading-relaxed text-muted-foreground first:border-t-0', className)}>
      {dot != null && <span className={cn('mt-[7px] h-[7px] w-[7px] shrink-0 rounded-full', DOT_CLASS[dot])} aria-hidden />}
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
