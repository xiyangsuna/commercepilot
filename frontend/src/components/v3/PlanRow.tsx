import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

export interface PlanStep {
  label: ReactNode;
  note?: ReactNode;
  /** 对外发送步：行内朱红深点标「对外发送」，因为这一步出了门就收不回。 */
  external?: boolean;
  state?: 'done' | 'doing' | 'todo';
}

/**
 * Lab 计划行式呈现（v3）：朱红左边线 + 无外框，替代带边框光晕的计划卡。
 * 步骤编号是真序列（计划本身有先后），不是装饰序号。
 */
export default function PlanRow({
  steps,
  className,
}: {
  steps: PlanStep[];
  className?: string;
}) {
  return (
    <ol className={cn('border-l-[3px] border-primary pl-4', className)}>
      {steps.map((step, i) => (
        <li key={i} className="flex items-baseline gap-2.5 py-1.5 text-sm">
          <span className="tnum shrink-0 text-xs text-ink-3">{i + 1}</span>
          <span className={cn('min-w-0', step.state === 'done' && 'text-muted-foreground')}>
            {step.label}
            {step.external && <span className="ml-2 whitespace-nowrap text-xs font-medium text-seal-deep">对外发送</span>}
            {step.note != null && <span className="mt-0.5 block text-[13px] text-muted-foreground">{step.note}</span>}
          </span>
          {step.state != null && (
            <span className={cn('ml-auto shrink-0 text-xs', step.state === 'done' ? 'text-success' : step.state === 'doing' ? 'text-warning' : 'text-ink-3')}>
              {step.state === 'done' ? '已完成' : step.state === 'doing' ? '进行中' : '未开始'}
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}
