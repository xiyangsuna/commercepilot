import { cn } from '@/lib/utils';

export interface FilterTab {
  key: string;
  label: string;
  /** 真实待处理数（编码真实信息，不是装饰数字）。 */
  count?: number;
}

/**
 * 筛选页签（v3）：下划线式，选中 = 墨色字 + 朱红下划线，计数跟随。
 * 切换时由调用方给内容区加 anim-swapin 回应。
 */
export default function FilterTabs({
  tabs,
  value,
  onChange,
  className,
}: {
  tabs: FilterTab[];
  value: string;
  onChange: (key: string) => void;
  className?: string;
}) {
  return (
    <div className={cn('flex flex-wrap gap-1 border-b', className)} role="tablist">
      {tabs.map((tab) => {
        const active = tab.key === value;
        return (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={active}
            aria-pressed={active}
            onClick={() => onChange(tab.key)}
            className={cn(
              '-mb-px border-b-2 px-3 pb-2.5 pt-1.5 text-[13.5px] transition-colors',
              active ? 'border-primary font-semibold text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {tab.label}
            {tab.count != null && (
              <span className={cn('tnum ml-1 text-xs', active ? 'text-seal-deep' : 'text-ink-3')}>{tab.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
