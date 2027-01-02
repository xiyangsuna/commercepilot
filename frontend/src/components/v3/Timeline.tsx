import { cn } from '@/lib/utils';

export type TimelineNodeState = 'done' | 'action' | 'todo';

export interface TimelineNode {
  label: string;
  /** 真实时间点（如「第 0 天」「发出后第 7 天」），不是装饰序号。 */
  timeLabel: string;
  desc?: string;
  state: TimelineNodeState;
  onClick?: () => void;
}

const DOT_CLASS: Record<TimelineNodeState, string> = {
  done: 'border-success bg-success',
  /* 需要用户动手的节点：朱红描边 + 朱红芯，全页朱红只落在这里 */
  action: 'border-primary bg-primary shadow-[0_0_0_3px_hsl(var(--danger-subtle))]',
  todo: 'border-input bg-card',
};

/**
 * 闭环五节点时间线（v3）：入场只把线画出来一次（300ms），之后静止；
 * 动效纪律下不逐个节点错峰入场。
 */
export default function Timeline({
  nodes,
  className,
}: {
  nodes: TimelineNode[];
  className?: string;
}) {
  return (
    <div className={cn('relative', className)}>
      {/* 轨道：底线 + 一次画出的进度线（scaleX 只动 transform） */}
      <div className="absolute left-0 right-0 top-[7px] h-px bg-border" aria-hidden />
      <div
        className="absolute left-0 right-0 top-[7px] h-px origin-left bg-muted-foreground/50 [animation:timeline-draw_300ms_var(--ease-out)_both]"
        aria-hidden
      />
      <ol className="relative grid auto-cols-fr grid-flow-col">
        {nodes.map((node, i) => {
          const inner = (
            <>
              <span className={cn('h-[15px] w-[15px] rounded-full border-2', DOT_CLASS[node.state])} aria-hidden />
              <span className="mt-3 text-[15px] font-semibold">{node.label}</span>
              <span className="tnum mt-0.5 text-xs text-ink-3">{node.timeLabel}</span>
              {node.desc != null && <span className="mt-1 max-w-[22ch] text-[13px] leading-relaxed text-muted-foreground">{node.desc}</span>}
              {node.state === 'action' && <span className="mt-1 text-[13px] font-medium text-seal-deep">需要你处理</span>}
            </>
          );
          return (
            <li key={i} className="min-w-0">
              {node.onClick ? (
                <button type="button" onClick={node.onClick} className="flex w-full flex-col items-start text-left">
                  {inner}
                </button>
              ) : (
                <div className="flex flex-col items-start">{inner}</div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
