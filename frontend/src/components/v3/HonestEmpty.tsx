import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * 诚实空态（v3）：说清现状为什么空、数据缺口在哪，并给下一步方向。
 * 不用假装没事的空白页，也不拿推测补数据。
 */
export default function HonestEmpty({
  title,
  children,
  action,
  className,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('py-10', className)}>
      <p className="text-[15px] font-semibold">{title}</p>
      {children != null && <div className="mt-2 max-w-[62ch] text-sm leading-relaxed text-muted-foreground">{children}</div>}
      {action != null && <div className="mt-4">{action}</div>}
    </div>
  );
}
