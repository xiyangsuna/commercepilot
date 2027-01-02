import { cn } from '@/lib/utils';

export type SealChar = '准' | '改' | '驳';

/**
 * 落印（v3 全页唯一的视觉高潮）：决定做出的瞬间，印章 240ms 砸落定格在 −8°。
 * 准/改 = 朱红，驳 = 灰。只在决定成功后渲染（失败回滚不落印，由调用方控制）。
 */
export default function SealStamp({
  char,
  className,
  animate = true,
}: {
  char: SealChar;
  className?: string;
  animate?: boolean;
}) {
  const rejected = char === '驳';
  return (
    <span
      aria-hidden
      className={cn(
        'pointer-events-none grid h-10 w-10 shrink-0 select-none place-items-center rounded-[4px] border-2 font-doc text-lg font-bold',
        rejected ? 'border-muted-foreground/60 text-muted-foreground' : 'border-primary text-primary',
        animate && 'anim-stampin',
        className,
      )}
      style={animate ? undefined : { transform: 'rotate(-8deg)' }}
    >
      {char}
    </span>
  );
}
