import type { ReactNode, TextareaHTMLAttributes } from 'react';
import { cn } from '@/lib/utils';

/**
 * 宋体草稿块（v3）：待批草稿排成「等你盖章的文件」——宋体、宽行高、浅底无框。
 * 文档感从产品主题长出来（批准 = 盖章），不是装饰。
 */
export function DocDraft({
  label,
  children,
  className,
}: {
  /** 草稿块内的功能说明（如「AI 草稿，你批准后才发出」），是内容不是眉题。 */
  label?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('max-w-[74ch] rounded-lg bg-muted px-[17px] py-[15px]', className)}>
      {label != null && <p className="mb-1.5 font-sans text-xs text-ink-3">{label}</p>}
      <div className="font-doc text-[14.5px] leading-[1.85] text-foreground">{children}</div>
    </div>
  );
}

/** 改稿编辑态：与 DocDraft 同字体同底色，改完仍是一份文件。 */
export function DocDraftEditor({
  label,
  className,
  ...props
}: { label?: string } & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <div className={cn('max-w-[74ch] rounded-lg bg-muted px-[17px] py-[15px]', className)}>
      {label != null && <p className="mb-1.5 font-sans text-xs text-ink-3">{label}</p>}
      <textarea
        {...props}
        className="w-full resize-y bg-transparent font-doc text-[14.5px] leading-[1.85] text-foreground outline-none placeholder:text-ink-3"
        rows={props.rows ?? 4}
      />
    </div>
  );
}
