import { useLiveStatus } from './hooks';
import { LIVE_STATUS_TEXT } from './types';
import { cn } from '@/lib/utils';

/** 实时连接状态指示：连接正常时呼吸绿点，断开时中文提示正在重连。 */
export default function LiveStatusPill({ className }: { className?: string }) {
  const status = useLiveStatus();
  return (
    <span
      className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs text-muted-foreground', className)}
      role="status"
      aria-label={LIVE_STATUS_TEXT[status]}
      data-live-status={status}
    >
      <span className={cn('h-2 w-2 rounded-full', status === 'open' ? 'live-breath bg-emerald-500' : 'bg-amber-500')} />
      {LIVE_STATUS_TEXT[status]}
    </span>
  );
}
