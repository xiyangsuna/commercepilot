import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { MousePointerClick, X } from 'lucide-react';
import type { Hotspot } from '../types';
import { hotspotRelevance } from '../utils/hotspots';
import { Button } from '@/components/ui/button';
import { EmptyState, ProvenanceBadge, SectionCard } from './shared';

export interface CategoryStat {
  category: string;
  count: number;
  avgHeat: number;
}

export interface OverviewChartsProps {
  categoryStats: CategoryStat[];
  drillCategory: string | null;
  drillHotspots: Hotspot[];
  onDrill: (category: string | null) => void;
  onSelection: (keyword: string) => void;
  onAnalysis: (question: string) => void;
  onNavigateHotspots: () => void;
  onRefresh: () => void;
}

/**
 * Overview 热点类目分布图 + 类目下钻明细。
 * 独立成文件并由 Overview 以 React.lazy 加载：recharts 分包不进首屏关键路径，
 * KPI 与行动队列先渲染，图表随后流式加载（Suspense 骨架占位）。
 */
export default function OverviewCharts({
  categoryStats,
  drillCategory,
  drillHotspots,
  onDrill,
  onSelection,
  onAnalysis,
  onNavigateHotspots,
  onRefresh,
}: OverviewChartsProps) {
  return (
    <SectionCard
      title="热点类目分布"
      description="按热点池类目聚合条数；点击类目柱下钻到该类目热点明细"
      extra={drillCategory
        ? <Button variant="outline" size="sm" onClick={() => onDrill(null)}><X /> 清除下钻：{drillCategory}</Button>
        : <span className="inline-flex items-center gap-1 text-xs text-muted-foreground"><MousePointerClick className="h-3.5 w-3.5" /> 点击柱体下钻</span>}
    >
      {categoryStats.length ? (
        <div className="grid gap-4 xl:grid-cols-3">
          <div className="min-w-0 xl:col-span-2">
            <ResponsiveContainer width="100%" height={230}>
              <BarChart data={categoryStats} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                <CartesianGrid stroke="#eaecf0" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="category" tick={{ fill: '#667085', fontSize: 11 }} interval={0} angle={-18} textAnchor="end" height={44} />
                <YAxis allowDecimals={false} tick={{ fill: '#667085', fontSize: 11 }} />
                <Tooltip
                  contentStyle={{ background: '#ffffff', border: '1px solid #eaecf0', color: '#101828' }}
                  formatter={(value, name) => [value, name === 'count' ? '热点条数' : name]}
                  labelFormatter={(label) => `类目：${label}（点击下钻）`}
                />
                <Bar
                  dataKey="count"
                  name="count"
                  radius={[4, 4, 0, 0]}
                  isAnimationActive
                  animationDuration={650}
                  animationEasing="ease-out"
                  cursor="pointer"
                  onClick={(data) => {
                    const category = (data as { category?: string } | undefined)?.category;
                    if (category) onDrill(category);
                  }}
                >
                  {categoryStats.map((entry) => (
                    <Cell key={entry.category} fill={drillCategory === entry.category ? '#175cd3' : '#84adff'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {categoryStats.map((entry) => (
                <Button
                  key={entry.category}
                  variant={drillCategory === entry.category ? 'default' : 'outline'}
                  size="sm"
                  onClick={() => onDrill(drillCategory === entry.category ? null : entry.category)}
                >
                  {entry.category} · {entry.count} 条
                </Button>
              ))}
            </div>
          </div>
          <div className="min-w-0">
            {drillCategory ? (
              <>
                <p className="text-sm font-semibold">{drillCategory} 明细（{drillHotspots.length} 条）</p>
                {drillHotspots.length ? (
                  <ul className="mt-2 max-h-[280px] divide-y overflow-y-auto pr-1">
                    {drillHotspots.map((hotspot) => (
                      <li key={hotspot.id} className="py-2.5">
                        <p className="text-sm font-medium leading-5">{hotspot.topic} <ProvenanceBadge item={hotspot} /></p>
                        <p className="mt-1 text-xs text-muted-foreground">热度 {Math.round(hotspot.heat)} · 速度 {hotspot.velocity.toFixed(2)} · 相关性 {hotspotRelevance(hotspot)}</p>
                        <div className="mt-1 flex gap-1">
                          <Button variant="link" size="sm" className="h-auto px-0" onClick={() => onSelection(hotspot.topic)}>去选品</Button>
                          <Button variant="link" size="sm" className="h-auto px-0" onClick={() => onAnalysis(`${hotspot.topic} 是否值得进入选品？`)}>深度分析</Button>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : <EmptyState compact text={`类目「${drillCategory}」暂无热点明细`} action={{ label: '清除下钻', onClick: () => onDrill(null), variant: 'outline' }} />}
              </>
            ) : (
              <EmptyState
                compact
                title="尚未下钻"
                description="点击左侧类目柱（或下方类目按钮），这里展示该类目的热点明细，可继续去选品或深度分析。"
                action={{ label: '打开热点日报', onClick: onNavigateHotspots }}
              />
            )}
          </div>
        </div>
      ) : (
        <EmptyState
          title="暂无热点类目数据"
          description="热点池为空时无法聚合类目分布；可先打开热点日报查看数据源状态，或刷新今日行动。"
          action={{ label: '打开热点日报', onClick: onNavigateHotspots }}
          secondaryAction={{ label: '刷新待办', onClick: onRefresh }}
        />
      )}
    </SectionCard>
  );
}
