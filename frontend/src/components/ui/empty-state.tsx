import type { ComponentType, ReactNode } from 'react';
import { Inbox } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';

export interface EmptyStateAction {
  label: string;
  onClick: () => void;
  variant?: 'default' | 'outline' | 'secondary' | 'ghost' | 'dashed';
  icon?: ReactNode;
}

export interface EmptyStateProps {
  /** 主标题；不传时用 description/text 作为正文（兼容旧用法）。 */
  title?: string;
  description?: string;
  /** 兼容旧版 EmptyState 的 text prop。 */
  text?: string;
  icon?: ComponentType<{ className?: string }>;
  /** 主下一步动作（如「去选品」「导入工单」）。 */
  action?: EmptyStateAction | ReactNode;
  /** 次动作（如「查看全部」）。 */
  secondaryAction?: EmptyStateAction;
  className?: string;
  compact?: boolean;
}

function isActionObject(value: EmptyStateAction | ReactNode): value is EmptyStateAction {
  return !!value && typeof value === 'object' && 'label' in (value as EmptyStateAction) && 'onClick' in (value as EmptyStateAction);
}

/**
 * 空状态引导：无数据时给出下一步动作，而非只有一句话。
 * action 可传动作对象（渲染为按钮）或任意 ReactNode（兼容旧调用）。
 */
function EmptyState({ title, description, text, icon: Icon = Inbox, action, secondaryAction, className, compact = false }: EmptyStateProps) {
  const body = description ?? text;
  return (
    <div className={cn('flex flex-col items-center justify-center rounded-xl border border-dashed px-4 text-center', compact ? 'py-6' : 'py-10', className)}>
      <span className={cn('grid place-items-center bg-accent', compact ? 'h-11 w-11 rounded-lg' : 'h-12 w-12 rounded-xl')}>
        <Icon className={cn('text-primary', compact ? 'h-5 w-5' : 'h-6 w-6')} />
      </span>
      {title && <p className={cn('mt-3 text-foreground', compact ? 'text-sm font-semibold' : 'text-h2 font-bold')}>{title}</p>}
      {body && <p className={cn('max-w-md text-caption text-muted-foreground', title ? 'mt-1' : 'mt-3')}>{body}</p>}
      {(action || secondaryAction) && (
        <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
          {action && (isActionObject(action)
            ? (
              <Button variant={action.variant ?? 'default'} size="sm" onClick={action.onClick}>
                {action.icon} {action.label}
              </Button>
            )
            : action)}
          {secondaryAction && (
            <Button variant={secondaryAction.variant ?? 'dashed'} size="sm" onClick={secondaryAction.onClick}>
              {secondaryAction.icon} {secondaryAction.label}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

export { EmptyState };
