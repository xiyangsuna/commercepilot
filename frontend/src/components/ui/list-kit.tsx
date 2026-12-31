// 列表页五件套共享组件（真实产品对照 P1-8）：
// 保存视图页签（带计数）/ 列选择器（持久化）/ 批量操作栏 / URL 同步筛选 / 空状态三态。
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Columns3, X } from 'lucide-react';
import { Button } from './button';
import { Badge } from './badge';
import { Checkbox } from './checkbox';
import { EmptyState } from './empty-state';
import { cn } from '@/lib/utils';

export interface SavedView {
  key: string;
  label: string;
  count?: number | null;
  tone?: 'default' | 'warning' | 'danger';
}

export function SavedViewTabs({ views, active, onChange }: {
  views: SavedView[];
  active: string;
  onChange: (key: string) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1 border-b" role="tablist" aria-label="保存视图">
      {views.map((v) => (
        <button
          key={v.key}
          role="tab"
          aria-selected={active === v.key}
          onClick={() => onChange(v.key)}
          className={cn(
            'inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm transition-colors',
            active === v.key
              ? 'border-primary font-medium text-foreground'
              : 'border-transparent text-muted-foreground hover:text-foreground',
          )}
        >
          {v.label}
          {v.count != null && (
            <Badge variant={v.tone === 'danger' ? 'danger' : v.tone === 'warning' ? 'warning' : 'secondary'} className="px-1.5 py-0 text-[11px]">
              {v.count}
            </Badge>
          )}
        </button>
      ))}
    </div>
  );
}

export interface ColumnDef {
  key: string;
  label: string;
  locked?: boolean;
}

export function useColumnVisibility(storageKey: string, columns: ColumnDef[]) {
  const [hidden, setHidden] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(`cp-cols-${storageKey}`);
      return raw ? (JSON.parse(raw) as string[]) : [];
    } catch {
      return [];
    }
  });
  const toggle = useCallback((key: string) => {
    setHidden((prev) => {
      const next = prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key];
      try { localStorage.setItem(`cp-cols-${storageKey}`, JSON.stringify(next)); } catch { /* ignore */ }
      return next;
    });
  }, [storageKey]);
  const visible = useCallback((key: string) => !hidden.includes(key), [hidden]);
  return { hidden, toggle, visible, columns };
}

export function ColumnPicker({ columns, hidden, onToggle }: {
  columns: ColumnDef[];
  hidden: string[];
  onToggle: (key: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <Button variant="outline" size="sm" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <Columns3 /> 列
      </Button>
      {open && (
        <div className="absolute right-0 z-30 mt-1 w-48 rounded-md border bg-popover p-2 shadow-md">
          {columns.map((c) => (
            <label key={c.key} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent">
              <Checkbox
                checked={!hidden.includes(c.key)}
                disabled={c.locked}
                onCheckedChange={() => onToggle(c.key)}
              />
              {c.label}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

export function BatchBar({ count, onClear, children }: {
  count: number;
  onClear: () => void;
  children: React.ReactNode;
}) {
  if (!count) return null;
  return (
    <div className="sticky bottom-3 z-20 mx-auto flex w-fit flex-wrap items-center gap-2 rounded-full border bg-popover px-4 py-2 shadow-lg" role="toolbar" aria-label="批量操作">
      <span className="text-sm font-medium">已选 {count} 项</span>
      {children}
      <Button variant="ghost" size="sm" onClick={onClear}><X /> 取消选择</Button>
    </div>
  );
}

/** URL 同步筛选：把筛选状态写入 hash 查询串（#/route?k=v），返回保持状态。 */
export function useUrlFilters<T extends Record<string, string>>(defaults: T) {
  const parse = useCallback((): T => {
    const hash = window.location.hash;
    const q = hash.includes('?') ? hash.split('?')[1] : '';
    const params = new URLSearchParams(q);
    const out = { ...defaults };
    (Object.keys(defaults) as (keyof T)[]).forEach((k) => {
      const v = params.get(String(k));
      if (v != null) out[k] = v as T[keyof T];
    });
    return out;
  }, [defaults]);
  const [filters, setFiltersState] = useState<T>(parse);
  useEffect(() => {
    const onHash = () => setFiltersState(parse());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [parse]);
  const setFilters = useCallback((patch: Partial<T>) => {
    setFiltersState((prev) => {
      const next = { ...prev, ...patch };
      const hash = window.location.hash;
      const base = hash.split('?')[0];
      const params = new URLSearchParams();
      Object.entries(next).forEach(([k, v]) => {
        if (v && v !== defaults[k as keyof T]) params.set(k, v);
      });
      const qs = params.toString();
      history.replaceState(null, '', qs ? `${base}?${qs}` : base);
      return next;
    });
  }, [defaults]);
  const clearFilters = useCallback(() => setFilters({ ...defaults }), [defaults, setFilters]);
  const hasActive = useMemo(
    () => Object.entries(filters).some(([k, v]) => v !== defaults[k as keyof T]),
    [filters, defaults],
  );
  return { filters, setFilters, clearFilters, hasActive };
}

export type EmptyKind = 'no-data' | 'no-result' | 'no-permission';

export function ListEmptyState({ kind, noun, onCreate, onImport, onClearFilters }: {
  kind: EmptyKind;
  noun: string;
  onCreate?: () => void;
  onImport?: () => void;
  onClearFilters?: () => void;
}) {
  if (kind === 'no-permission') {
    return (
      <EmptyState
        title="当前账号无权查看"
        description="该列表需要更高权限；如需开通请联系管理员调整角色。"
      />
    );
  }
  if (kind === 'no-result') {
    return (
      <EmptyState
        title={`没有符合筛选条件的${noun}`}
        description="试试放宽筛选条件或清除搜索词。"
        action={onClearFilters ? <Button variant="outline" onClick={onClearFilters}>清除筛选</Button> : undefined}
      />
    );
  }
  return (
    <EmptyState
      title={`还没有${noun}`}
      description="导入平台导出表或手工新建后，这里会显示真实数据。"
      action={(
        <div className="flex gap-2">
          {onImport && <Button onClick={onImport}>导入数据</Button>}
          {onCreate && <Button variant="outline" onClick={onCreate}>手工新建</Button>}
        </div>
      )}
    />
  );
}

/** 页头：标题+总量计数+主操作+溢出菜单（P0-1）。 */
export function PageHeader({ title, total, totalLabel, actions, overflow }: {
  title: string;
  total?: number | null;
  totalLabel?: string;
  actions?: React.ReactNode;
  overflow?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-baseline gap-3">
        <h1 className="text-display font-bold tracking-tight">{title}</h1>
        {total != null && (
          <span className="text-body text-muted-foreground">{totalLabel ?? '共'} {total}</span>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {actions}
        {overflow}
      </div>
    </div>
  );
}
