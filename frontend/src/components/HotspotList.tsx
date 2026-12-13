import { useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { ExternalLink, FlaskConical, Search } from 'lucide-react';
import type { Hotspot } from '../types';
import { actionableHotspots, hotspotAction, hotspotRelevance } from '../utils/hotspots';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DataTable, EmptyState, MarketBadge, ProvenanceBadge, ScoreBar } from './shared';

export default function HotspotList({
  items,
  onSelection,
  onAnalysis,
}: {
  items: Hotspot[];
  onSelection: (keyword: string) => void;
  onAnalysis: (question: string) => void;
}) {
  const [actionFilter, setActionFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const actionable = useMemo(() => actionableHotspots(items), [items]);
  const categories = useMemo(() => [...new Set(actionable.map((item) => item.category))].sort(), [actionable]);
  const filtered = useMemo(() => actionable.filter((item) => {
    if (actionFilter !== 'all' && hotspotAction(item).action !== actionFilter) return false;
    if (categoryFilter !== 'all' && item.category !== categoryFilter) return false;
    return true;
  }), [actionFilter, actionable, categoryFilter]);
  const maxHeat = Math.max(1, ...actionable.map((item) => item.heat));

  const columns: ColumnDef<Hotspot, unknown>[] = [
    {
      accessorKey: 'topic',
      header: '热点话题',
      size: 300,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.topic}</span>
          <span className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
            <span>{row.original.category}</span>
            <MarketBadge m={row.original.market} />
            <ProvenanceBadge item={row.original} />
            {row.original.brands.slice(0, 3).map((brand) => <Badge key={brand} variant="outline">{brand}</Badge>)}
          </span>
        </span>
      ),
    },
    {
      id: 'relevance',
      accessorFn: (row) => hotspotRelevance(row),
      header: '商业相关性',
      size: 130,
      cell: ({ row }) => (
        <span className="block min-w-[92px]">
          <span className="font-semibold tabular-nums">{hotspotRelevance(row.original)}</span>
          <span className="mt-1 block"><ScoreBar value={hotspotRelevance(row.original)} /></span>
        </span>
      ),
    },
    {
      accessorKey: 'heat',
      header: '热度',
      size: 130,
      cell: ({ row }) => (
        <span className="block min-w-[92px]">
          <span className="font-semibold tabular-nums">{Math.round(row.original.heat)}</span>
          <span className="mt-1 block"><ScoreBar value={(row.original.heat / maxHeat) * 100} /></span>
        </span>
      ),
    },
    { accessorKey: 'velocity', header: '速度', size: 90, cell: ({ row }) => row.original.velocity.toFixed(2) },
    {
      accessorKey: 'corroboration_score',
      header: '佐证',
      size: 110,
      cell: ({ row }) => (
        <span>
          <span className="block tabular-nums">{(row.original.corroboration_score * 100).toFixed(0)}%</span>
          <span className="text-xs text-muted-foreground">{row.original.source_count} 个来源</span>
        </span>
      ),
    },
    {
      id: 'recommendation',
      header: '建议动作',
      size: 170,
      enableSorting: false,
      cell: ({ row }) => {
        const action = hotspotAction(row.original);
        return (
          <span>
            <Badge variant={action.action === 'selection' ? 'success' : action.action === 'analysis' ? 'info' : 'muted'}>{action.label}</Badge>
            <span className="mt-1 block text-xs leading-5 text-muted-foreground">{action.reason}</span>
          </span>
        );
      },
    },
    {
      id: 'actions',
      header: '操作',
      size: 210,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={(event) => { event.stopPropagation(); onSelection(row.original.topic); }}><Search /> 去选品</Button>
          <Button size="sm" variant="outline" onClick={(event) => { event.stopPropagation(); onAnalysis(`${row.original.topic} 是否值得进入选品？`); }}><FlaskConical /> 分析</Button>
        </div>
      ),
    },
  ];

  if (!actionable.length) return <EmptyState text="暂无可行动热点；已过滤敏感话题、重复条目与非真实数据" />;

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Select value={actionFilter} onValueChange={setActionFilter}>
          <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部动作</SelectItem>
            <SelectItem value="selection">进入选品</SelectItem>
            <SelectItem value="analysis">深度分析</SelectItem>
            <SelectItem value="watch">持续观察</SelectItem>
          </SelectContent>
        </Select>
        <Select value={categoryFilter} onValueChange={setCategoryFilter}>
          <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部类目</SelectItem>
            {categories.map((category) => <SelectItem key={category} value={category}>{category}</SelectItem>)}
          </SelectContent>
        </Select>
        <span className="text-sm text-muted-foreground">原始 {items.length} 条，过滤后可行动 {actionable.length} 条</span>
      </div>
      <DataTable
        columns={columns}
        data={filtered}
        getRowId={(row) => row.id}
        searchPlaceholder="搜索话题/品牌/类目…"
        pageSize={10}
        totalLabel="条热点"
        renderExpanded={(hotspot) => (
          <div className="space-y-3">
            <p className="text-sm font-medium">证据链（{hotspot.evidence.length} 条）</p>
            {hotspot.evidence.length ? (
              <ul className="space-y-2">
                {hotspot.evidence.map((evidence, index) => (
                  <li key={`${evidence.title}-${index}`} className="rounded-md border bg-card p-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="secondary">{evidence.source}</Badge>
                      <ProvenanceBadge item={evidence} />
                      {evidence.url && evidence.url !== '#' ? (
                        <a className="inline-flex items-center gap-1 font-medium text-primary underline-offset-4 hover:underline" href={evidence.url} target="_blank" rel="noreferrer">{evidence.title} <ExternalLink className="h-3.5 w-3.5" /></a>
                      ) : <span className="font-medium">{evidence.title}</span>}
                    </div>
                    {evidence.excerpt && <p className="mt-2 leading-6 text-muted-foreground">{evidence.excerpt}</p>}
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted-foreground">后端未返回证据明细，请以热度与佐证分数为初步信号，先做深度分析再投入选品。</p>}
          </div>
        )}
      />
    </div>
  );
}
