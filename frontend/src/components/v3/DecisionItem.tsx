import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import SealStamp, { type SealChar } from './SealStamp';

export interface DecisionResult {
  seal: SealChar;
  /** 结论句，与当初的按钮同名对应（如「批准发送」→「已批准，草稿已发送」）。 */
  text: string;
}

/**
 * 决策队列条目（v3）：发丝线分行，不用卡片。
 * 结构 = 类目 + 标题 + 等待时长 / 草稿块（DocDraft）/ 依据行 / 决策按钮组；
 * 处理后整条收成一行结论 + 落印（result 非空时渲染，actions 被结论行取代）。
 */
export default function DecisionItem({
  kind,
  title,
  waitLabel,
  draft,
  basis,
  actions,
  result,
  onUndo,
  className,
}: {
  kind: string;
  title: ReactNode;
  waitLabel?: string;
  draft?: ReactNode;
  basis?: ReactNode;
  actions?: ReactNode;
  result?: DecisionResult | null;
  onUndo?: () => void;
  className?: string;
}) {
  if (result) {
    return (
      <article className={cn('relative flex items-center gap-3 border-t py-4 first:border-t-0', className)}>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm text-muted-foreground">
            <span className="mr-2 text-xs text-ink-3">{kind}</span>
            {result.text}
          </p>
        </div>
        <SealStamp char={result.seal} />
        {onUndo && (
          <button type="button" onClick={onUndo} className="shrink-0 text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">
            撤销
          </button>
        )}
      </article>
    );
  }
  return (
    <article className={cn('relative border-t py-5 first:border-t-0', className)}>
      <div className="flex items-baseline gap-2.5 pr-2">
        <span className="shrink-0 whitespace-nowrap text-xs text-ink-3">{kind}</span>
        <h3 className="min-w-0 text-[15.5px] font-semibold leading-snug tracking-[-0.005em]">{title}</h3>
        {waitLabel != null && <span className="tnum ml-auto shrink-0 whitespace-nowrap text-xs text-ink-3">{waitLabel}</span>}
      </div>
      {draft != null && <div className="mt-3">{draft}</div>}
      {basis != null && <p className="mt-2.5 text-[13px] text-muted-foreground">依据：{basis}</p>}
      {actions != null && <div className="mt-3.5 flex flex-wrap items-center gap-2">{actions}</div>}
    </article>
  );
}
