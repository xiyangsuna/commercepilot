import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, CornerDownLeft, FileText, Flame, Headphones, LayoutDashboard, Loader2, RefreshCw, Search, ShoppingBag, BarChart3, FlaskConical, X } from 'lucide-react';
import { api } from '../api';
import { reviewCasesResponse } from '../api';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';

/** 与 App.tsx RouteKey 保持一致的路由联合（避免与 App 循环导入）。 */
export type GlobalSearchRoute = 'today' | 'selection' | 'listing' | 'support' | 'hotspots' | 'review' | 'analysis' | 'knowledge';

export interface GlobalSearchProps {
  /** 必需：跳转回调（协调者在 App.tsx 传 navigate）。 */
  onNavigate: (route: GlobalSearchRoute) => void;
  /** 可选：热点/品牌命中时带关键词直达选品（App 的 goSelection）。 */
  onSelection?: (keyword: string) => void;
  /** 可选：分析运行命中时带问题直达深度分析（App 的 goAnalysis）。 */
  onAnalysis?: (question: string) => void;
  /** 当前市场筛选，默认双市场。 */
  market?: string;
}

type GroupKey = 'page' | 'ticket' | 'hotspot' | 'case' | 'material' | 'run' | 'playbook' | 'brand';

interface SearchItem {
  id: string;
  group: GroupKey;
  title: string;
  detail: string;
  badge?: string;
  activate: () => void;
}

const GROUP_META: Record<GroupKey, { label: string; icon: typeof Search }> = {
  page: { label: '页面', icon: LayoutDashboard },
  ticket: { label: '客服工单', icon: Headphones },
  hotspot: { label: '热点', icon: Flame },
  case: { label: '选品结论', icon: ShoppingBag },
  material: { label: '上架物料', icon: FileText },
  run: { label: '分析运行', icon: FlaskConical },
  playbook: { label: '知识库', icon: BookOpen },
  brand: { label: '品牌', icon: BarChart3 },
};

const GROUP_ORDER: GroupKey[] = ['ticket', 'hotspot', 'case', 'material', 'run', 'playbook', 'brand', 'page'];

interface CaseRow {
  id: string;
  question?: string;
  keyword?: string;
  conclusion?: string;
  verdict?: string;
  outcome?: { product?: string | null } | null;
}

/** 聚合拉取的原始数据（条目组装在组件内 useMemo 完成，activate 闭包不进缓存）。 */
interface SearchRawData {
  tickets: Awaited<ReturnType<typeof api.tickets>>['items'];
  hotspots: Awaited<ReturnType<typeof api.hotspots>>['items'];
  cases: CaseRow[];
  runs: Awaited<ReturnType<typeof api.runs>>['items'];
  playbooks: Awaited<ReturnType<typeof api.playbooks>>['items'];
  brands: Awaited<ReturnType<typeof api.brands>>['items'];
  errors: Partial<Record<GroupKey, string>>;
}

const EMPTY_GROUP_ERRORS: Partial<Record<GroupKey, string>> = {};

/** 六组数据源并发拉取，单组失败只标记该组「暂时不可用」，不阻塞其余组（原 settle 口径）。 */
async function fetchSearchRaw(market: string): Promise<SearchRawData> {
  const errors: Partial<Record<GroupKey, string>> = {};
  const settle = async <T,>(group: GroupKey, task: () => Promise<T>, fallback: T): Promise<T> => {
    try {
      return await task();
    } catch {
      errors[group] = '暂时不可用';
      return fallback;
    }
  };
  const [tickets, hotspots, cases, runs, playbooks, brands] = await Promise.all([
    settle('ticket', async () => (await api.tickets()).items, []),
    settle('hotspot', async () => (await api.hotspots(market, 1, 100)).items, []),
    settle('case', async () => {
      const response = await reviewCasesResponse();
      if (!response.ok) throw new Error('暂时不可用');
      const data = (await response.json()) as { items?: CaseRow[] };
      return data.items ?? [];
    }, []),
    settle('run', async () => (await api.runs()).items, []),
    settle('playbook', async () => (await api.playbooks('', '全部', market)).items, []),
    settle('brand', async () => (await api.brands(market)).items, []),
  ]);
  return { tickets, hotspots, cases, runs, playbooks, brands, errors };
}

function scoreOf(item: SearchItem, query: string): number {
  const q = query.toLowerCase();
  const title = item.title.toLowerCase();
  const detail = item.detail.toLowerCase();
  if (title.startsWith(q)) return 3;
  if (title.includes(q)) return 2;
  if (detail.includes(q)) return 1;
  return 0;
}

/**
 * 全局搜索（自包含）：自带触发按钮与 Ctrl/Cmd+K 快捷键，协调者只需在
 * App.tsx 挂载一行并传 onNavigate。数据组件内聚合现有接口：
 * 工单 /api/support/tickets、热点 /api/hotspots、选品结论 /api/review/cases、
 * 分析运行 /api/team/runs、知识库 /api/knowledge/playbooks、品牌 /api/brands；
 * 物料无列表接口，按物料 ID 精确查询 /api/listing/materials/{id}。
 */
export default function GlobalSearch({ onNavigate, onSelection, onAnalysis, market = 'both' }: GlobalSearchProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const [materialCandidate, setMaterialCandidate] = useState('');

  const close = useCallback(() => {
    setOpen(false);
    setQuery('');
    setActiveIndex(0);
  }, []);

  const go = useCallback((route: GlobalSearchRoute) => {
    close();
    onNavigate(route);
  }, [close, onNavigate]);

  const pageItems = useMemo<SearchItem[]>(() => [
    { id: 'page-today', group: 'page', title: '今日行动', detail: '待办队列与经营信号', activate: () => go('today') },
    { id: 'page-selection', group: 'page', title: '选品决策', detail: '五维评分与利润测算', activate: () => go('selection') },
    { id: 'page-listing', group: 'page', title: '上架物料', detail: '标题、卖点与详情生成', activate: () => go('listing') },
    { id: 'page-support', group: 'page', title: '客服处理', detail: '工单审批与批量处理', activate: () => go('support') },
    { id: 'page-hotspots', group: 'page', title: '热点日报', detail: '可行动热点与品牌信号', activate: () => go('hotspots') },
    { id: 'page-review', group: 'page', title: '经营复盘', detail: '命中率、毛利与结论回填', activate: () => go('review') },
    { id: 'page-analysis', group: 'page', title: '深度分析', detail: '证据链与置信度结论', activate: () => go('analysis') },
    { id: 'page-knowledge', group: 'page', title: '知识库', detail: '运营 playbook', activate: () => go('knowledge') },
  ], [go]);

  // 打开面板才拉取聚合数据（原 load 的懒加载口径由 enabled 承接）。
  const aggregateQuery = useQuery({
    queryKey: ['search', 'aggregate', market],
    queryFn: () => fetchSearchRaw(market),
    enabled: open,
  });
  const loading = aggregateQuery.isFetching;
  const loaded = aggregateQuery.data != null;
  const groupErrors = aggregateQuery.data?.errors ?? EMPTY_GROUP_ERRORS;

  const dataItems = useMemo<SearchItem[]>(() => {
    const raw = aggregateQuery.data;
    if (!raw) return [];
    const collected: SearchItem[] = [];
    collected.push(...raw.tickets.map((ticket) => ({
      id: `ticket-${ticket.id}`,
      group: 'ticket' as const,
      title: `${ticket.customer ?? ticket.id} · ${ticket.category}`,
      detail: ticket.text.slice(0, 90),
      badge: ticket.status === 'pending_approval' ? '待批准' : ticket.status === 'approved' ? '已批准' : ticket.status === 'rejected' ? '已拒绝' : ticket.status === 'resolved' || ticket.status === 'closed' ? '已解决' : '工单',
      activate: () => go('support'),
    })));
    collected.push(...raw.hotspots.map((hotspot) => ({
      id: `hotspot-${hotspot.id}`,
      group: 'hotspot' as const,
      title: hotspot.topic,
      detail: `${hotspot.category} · 热度 ${Math.round(hotspot.heat)} · 速度 ${hotspot.velocity.toFixed(2)}`,
      badge: hotspot.is_demo ? '演示' : undefined,
      activate: () => {
        close();
        if (onSelection) onSelection(hotspot.topic);
        else onNavigate('hotspots');
      },
    })));
    collected.push(...raw.cases.map((row) => ({
      id: `case-${row.id}`,
      group: 'case' as const,
      title: row.keyword || row.question || row.id,
      detail: (row.conclusion || row.question || '').slice(0, 90),
      badge: row.verdict,
      activate: () => go('review'),
    })));
    collected.push(...raw.runs.map((run) => ({
      id: `run-${run.run_id}`,
      group: 'run' as const,
      title: run.goal,
      detail: `状态：${run.status === 'awaiting_approval' ? '待审批' : run.status === 'running' ? '运行中' : run.status === 'completed' || run.status === 'done' ? '已完成' : run.status === 'failed' ? '失败' : '运行记录'}${run.engine_mode ? ` · ${run.engine_mode === 'llm' ? '智能分析' : '规则分析'}` : ''}`,
      badge: run.status === 'awaiting_approval' ? '待审批' : undefined,
      activate: () => {
        close();
        if (onAnalysis) onAnalysis(run.goal);
        else onNavigate('analysis');
      },
    })));
    collected.push(...raw.playbooks.map((playbook) => ({
      id: `playbook-${playbook.id}`,
      group: 'playbook' as const,
      title: playbook.title,
      detail: `${playbook.scene} · ${playbook.steps[0] ?? ''}`.slice(0, 90),
      activate: () => go('knowledge'),
    })));
    collected.push(...raw.brands.map((brand) => ({
      id: `brand-${brand.name}`,
      group: 'brand' as const,
      title: brand.name,
      detail: `${brand.category} · 声量 ${brand.volume} · 价格带 ${brand.price_band}`,
      activate: () => {
        close();
        if (onSelection) onSelection(brand.category || brand.name);
        else onNavigate('hotspots');
      },
    })));
    return collected;
  }, [aggregateQuery.data, close, go, onAnalysis, onNavigate, onSelection]);

  // 物料按 ID 精确查询：输入形似物料 ID 时 450ms 防抖后查询单条（防抖为输入节流，非数据轮询）。
  useEffect(() => {
    if (!open) return;
    const candidate = query.trim();
    if (!/^[A-Za-z0-9_-]{6,}$/.test(candidate)) return;
    const timer = window.setTimeout(() => setMaterialCandidate(candidate), 450);
    return () => window.clearTimeout(timer);
  }, [open, query]);

  // 非物料 ID 时静默无结果，不把 404 当错误刷屏（retry 0、错误不渲染）。
  const materialQuery = useQuery({
    queryKey: ['search', 'material', materialCandidate],
    queryFn: () => api.getListingMaterial(materialCandidate),
    enabled: open && materialCandidate.length > 0,
    retry: 0,
  });

  const items = useMemo<SearchItem[]>(() => {
    const material = materialQuery.data;
    if (!material) return dataItems;
    const rest = dataItems.filter((item) => item.id !== `material-${material.material_id}`);
    return [...rest, {
      id: `material-${material.material_id}`,
      group: 'material' as const,
      title: material.title_cn || material.keyword || material.material_id,
      detail: `物料 ${material.material_id} · ${material.target_platform} · 状态 ${material.status}`,
      badge: material.status,
      activate: () => go('listing'),
    }];
  }, [dataItems, materialQuery.data, go]);

  const load = useCallback(() => { void aggregateQuery.refetch(); }, [aggregateQuery]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setOpen((value) => !value);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  useEffect(() => {
    if (!open) return;
    setActiveIndex(0);
    window.setTimeout(() => inputRef.current?.focus(), 30);
  }, [open ]);

  const results = useMemo(() => {
    const q = query.trim();
    const pool = q ? items : [...items.slice(0, 0), ...pageItems];
    const scored = pool
      .map((item) => ({ item, score: q ? scoreOf(item, q) : 1 }))
      .filter(({ score }) => score > 0);
    const byGroup = new Map<GroupKey, SearchItem[]>();
    for (const group of GROUP_ORDER) byGroup.set(group, []);
    scored
      .sort((a, b) => b.score - a.score)
      .forEach(({ item }) => {
        const bucket = byGroup.get(item.group);
        if (bucket && bucket.length < 6) bucket.push(item);
      });
    return GROUP_ORDER
      .map((group) => ({ group, items: byGroup.get(group) ?? [] }))
      .filter(({ items: groupItems }) => groupItems.length > 0);
  }, [items, pageItems, query]);

  const flat = useMemo(() => results.flatMap(({ items: groupItems }) => groupItems), [results]);

  useEffect(() => {
    setActiveIndex((index) => Math.min(index, Math.max(0, flat.length - 1)));
  }, [flat.length]);

  useEffect(() => {
    const active = listRef.current?.querySelector<HTMLElement>(`[data-search-index="${activeIndex}"]`);
    active?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  const onInputKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
    } else if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveIndex((index) => Math.min(index + 1, Math.max(0, flat.length - 1)));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex((index) => Math.max(index - 1, 0));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      flat[activeIndex]?.activate();
    }
  };

  let flatCursor = -1;

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="gap-2"
        onClick={() => setOpen(true)}
        aria-label="全局搜索（Ctrl+K）"
        title="全局搜索（Ctrl+K）"
      >
        <Search />
        <span className="hidden sm:inline">搜索</span>
        <kbd className="hidden rounded border bg-muted px-1 text-[10px] font-medium text-muted-foreground md:inline">Ctrl K</kbd>
      </Button>

      {open && (
        <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 px-3 pt-[8vh] sm:pt-[12vh]" role="dialog" aria-modal="true" aria-label="全局搜索" onClick={close}>
          <div className="w-full max-w-xl overflow-hidden rounded-2xl border bg-popover text-popover-foreground shadow-xl" onClick={(event) => event.stopPropagation()}>
            <div className="flex items-center gap-2 border-b px-4">
              <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
              <Input
                ref={inputRef}
                value={query}
                onChange={(event) => { setQuery(event.target.value); setActiveIndex(0); }}
                onKeyDown={onInputKeyDown}
                placeholder="搜索工单、热点、选品结论、物料 ID…"
                className="h-11 flex-1 border-0 shadow-none focus-visible:ring-0"
                aria-label="全局搜索关键词"
              />
              {loading && <Loader2 className="h-4 w-4 shrink-0 animate-spin text-muted-foreground" />}
              <Button type="button" variant="ghost" size="sm" className="shrink-0" onClick={() => void load()} aria-label="刷新搜索数据">
                <RefreshCw />
              </Button>
              <Button type="button" variant="ghost" size="sm" className="shrink-0" onClick={close} aria-label="关闭搜索">
                <X />
              </Button>
            </div>

            <div ref={listRef} className="max-h-[55vh] overflow-y-auto p-3">
              {loading && !loaded ? (
                <div className="space-y-3 p-2" role="status" aria-label="正在加载搜索数据">
                  <Skeleton className="h-4 w-24" />
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-10 w-4/5" />
                </div>
              ) : results.length ? (
                results.map(({ group, items: groupItems }) => {
                  const Icon = GROUP_META[group].icon;
                  return (
                    <div key={group} className="mb-1">
                      <p className="flex items-center gap-1.5 px-2 pb-1 pt-2 text-xs font-semibold text-muted-foreground">
                        <Icon className="h-3.5 w-3.5" /> {GROUP_META[group].label}
                        {groupErrors[group] && <span className="font-normal text-destructive">（{groupErrors[group]}）</span>}
                      </p>
                      {groupItems.map((item) => {
                        flatCursor += 1;
                        const index = flatCursor;
                        const active = index === activeIndex;
                        return (
                          <button
                            key={item.id}
                            type="button"
                            data-search-index={index}
                            className={cn('flex w-full items-start justify-between gap-3 rounded-xl px-3 py-2.5 text-left', active ? 'bg-accent text-accent-foreground' : 'hover:bg-muted/70')}
                            onMouseEnter={() => setActiveIndex(index)}
                            onClick={() => item.activate()}
                          >
                            <span className="min-w-0">
                              <span className="block truncate text-sm font-medium">{item.title}</span>
                              <span className="mt-0.5 block truncate text-xs text-muted-foreground">{item.detail}</span>
                            </span>
                            {item.badge && <Badge variant="muted" className="shrink-0">{item.badge}</Badge>}
                          </button>
                        );
                      })}
                    </div>
                  );
                })
              ) : (
                <div className="px-3 py-8 text-center">
                  <p className="text-sm font-medium">没有匹配「{query.trim()}」的结果</p>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">
                    可搜索：工单客户/内容、热点话题、选品结论关键词、分析运行目标、知识库标题、品牌名；上架物料请粘贴物料 ID 精确查询。
                  </p>
                  {Object.keys(groupErrors).length > 0 && (
                    <p className="mt-2 text-xs text-destructive">
                      部分数据源暂不可用：{Object.entries(groupErrors).map(([group]) => GROUP_META[group as GroupKey].label).join('、')}
                    </p>
                  )}
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t bg-muted/40 px-4 py-2.5 text-xs text-muted-foreground">
              <span>↑↓ 选择</span>
              <span className="inline-flex items-center gap-1"><CornerDownLeft className="h-3.5 w-3.5" /> 打开</span>
              <span>Esc 关闭</span>
              <span className="ml-auto hidden sm:inline">Ctrl+K 随时唤起</span>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
