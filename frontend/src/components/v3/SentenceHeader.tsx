import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * 句子标题页头（v3）：整句同色标题 + 一句导语。
 * 纪律：无 kicker/眉题、无单字变色或加粗短语、无大数字 hero；强调靠措辞本身。
 */
export default function SentenceHeader({
  title,
  lede,
  actions,
  className,
}: {
  title: string;
  lede?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn('flex flex-wrap items-start gap-4', className)}>
      <div className="min-w-0 flex-1">
        <h1 className="text-balance text-display-lg font-bold leading-tight tracking-[-0.02em] text-foreground">{title}</h1>
        {lede != null && <p className="mt-2.5 max-w-[62ch] text-body text-muted-foreground [text-wrap:pretty]">{lede}</p>}
      </div>
      {actions != null && <div className="flex shrink-0 flex-wrap items-center gap-2 pt-1">{actions}</div>}
    </header>
  );
}
