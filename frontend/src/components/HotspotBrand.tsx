import { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, Flame, RefreshCw, Search, Target } from 'lucide-react';
import type { Brand, Hotspot } from '../types';
import { api } from '../api';
import { actionableHotspots, hotspotAction, hotspotRelevance } from '../utils/hotspots';
import BrandPanel from './BrandPanel';
import HotspotList from './HotspotList';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ErrorState, LoadingState, MetricCard, PageShell, SectionCard, fmtDate } from './shared';

export default function HotspotBrand({
  market,
  onSelection,
  onAnalysis,
}: {
  market: string;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  onAnalysis: (question: string) => void;
}) {
  const [hotspots, setHotspots] = useState<Hotspot[]>([]);
  const [brands, setBrands] = useState<Brand[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [view, setView] = useState('daily');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [hotspotResult, brandResult] = await Promise.all([api.hotspots(market, 1, 100), api.brands(market)]);
      setHotspots(hotspotResult.items);
      setBrands(brandResult.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : '热点日报加载失败');
    } finally {
      setLoading(false);
    }
  }, [market]);

  useEffect(() => { void load(); }, [load]);

  const actionable = useMemo(() => actionableHotspots(hotspots), [hotspots]);
  const selectionReady = actionable.filter((item) => hotspotAction(item).action === 'selection');
  const analysisReady = actionable.filter((item) => hotspotAction(item).action === 'analysis');
  const topHotspot = actionable[0];
  const realBrands = brands.filter((brand) => !brand.is_demo).length;

  const exportDaily = () => {
    const lines = [
      `# CommercePilot 热点日报（${fmtDate(new Date().toISOString())}）`,
      '',
      `市场：${market}`,
      `原始热点：${hotspots.length} 条；过滤敏感/重复后可行动：${actionable.length} 条`,
      '',
      '## 可行动条目',
      ...actionable.slice(0, 20).map((item, index) => {
        const action = hotspotAction(item);
        return `${index + 1}. ${item.topic}｜热度 ${Math.round(item.heat)}｜速度 ${item.velocity.toFixed(2)}｜相关性 ${hotspotRelevance(item)}｜建议：${action.label}｜${action.reason}`;
      }),
      '',
      '## 品牌数据说明',
      realBrands ? `真实品牌 ${realBrands} 个。` : '品牌真实数据未接入，当前品牌库为种子数据，不作为经营结论。',
    ];
    const url = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `hotspot-daily-${new Date().toISOString().slice(0, 10)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <PageShell
      title="热点日报"
      description="以日报和可行动条目为中心：先看今天值得投入的信号，再一键进入选品或深度分析。敏感话题与重复条目已过滤。"
      breadcrumb={['CommercePilot', '今日运营', '热点日报']}
      workflow="打开日报看可行动条目（0 步）→ 点“去选品”带入关键词（1 步）→ 在选品页算利润下结论"
      extra={(
        <>
          <Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新日报</Button>
          <Button variant="outline" disabled={!actionable.length} onClick={exportDaily}><Download /> 导出日报</Button>
        </>
      )}
    >
      {loading ? <LoadingState label="正在生成热点日报…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="可行动热点" value={actionable.length} suffix="条" hint={`原始热点 ${hotspots.length} 条，已过滤敏感/重复`} tone="success" icon={<Flame />} />
            <MetricCard title="可直接选品" value={selectionReady.length} suffix="条" hint="相关性与速度达到行动阈值" tone="primary" icon={<Search />} />
            <MetricCard title="需深度分析" value={analysisReady.length} suffix="条" hint="信号值得核实后再投入" icon={<Target />} />
            <MetricCard title="真实品牌" value={realBrands} suffix="个" hint={realBrands ? '可用于竞品观察' : '品牌库仍为种子数据'} tone={realBrands ? 'success' : 'warning'} />
          </div>

          <SectionCard
            title={`今日简报 · ${fmtDate(new Date().toISOString())}`}
            description="结构化日报摘要，不直接堆叠原始新闻列表"
            className="mt-4"
            extra={topHotspot && <Button onClick={() => onSelection(topHotspot.topic, market)}><Search /> 处理最高优先级热点</Button>}
          >
            {topHotspot ? (
              <div className="grid gap-4 lg:grid-cols-3">
                <div className="rounded-lg border border-blue-200 bg-blue-50 p-4 lg:col-span-2">
                  <p className="text-sm font-semibold text-blue-900">最高优先级：{topHotspot.topic}</p>
                  <p className="mt-2 text-sm leading-6 text-blue-800">
                    {hotspotAction(topHotspot).reason} 热度 {Math.round(topHotspot.heat)}，速度 {topHotspot.velocity.toFixed(2)}，商业相关性 {hotspotRelevance(topHotspot)}，证据来源 {topHotspot.source_count} 个。
                  </p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button size="sm" onClick={() => onSelection(topHotspot.topic, market)}>去选品</Button>
                    <Button size="sm" variant="outline" onClick={() => onAnalysis(`${topHotspot.topic} 是否值得进入选品？`)}>深度分析</Button>
                  </div>
                </div>
                <div className="rounded-lg border p-4">
                  <p className="text-sm font-semibold">今日行动分布</p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Badge variant="success">进入选品 {selectionReady.length}</Badge>
                    <Badge variant="info">深度分析 {analysisReady.length}</Badge>
                    <Badge variant="muted">持续观察 {actionable.length - selectionReady.length - analysisReady.length}</Badge>
                  </div>
                  <p className="mt-3 text-sm leading-6 text-muted-foreground">品牌侧：{realBrands ? `已有 ${realBrands} 个真实品牌可观察。` : '真实品牌数据未接入，品牌页仅作流程验证，不生成竞品结论。'}</p>
                </div>
              </div>
            ) : <p className="text-sm text-muted-foreground">暂无可行动热点，请等待数据源刷新或调整市场。</p>}
          </SectionCard>

          <Tabs value={view} onValueChange={setView} className="mt-4">
            <TabsList>
              <TabsTrigger value="daily">可行动条目</TabsTrigger>
              <TabsTrigger value="brand">品牌观察</TabsTrigger>
            </TabsList>
            <TabsContent value="daily">
              <SectionCard title="可行动条目" description="展开行可查看证据链；每行都有明确下一步">
                <HotspotList items={hotspots} onSelection={(keyword) => onSelection(keyword, market)} onAnalysis={onAnalysis} />
              </SectionCard>
            </TabsContent>
            <TabsContent value="brand">
              <SectionCard title="品牌观察" description="品牌 SOV、情感结构、价格带与竞品矩阵">
                <BrandPanel brands={brands} />
              </SectionCard>
            </TabsContent>
          </Tabs>
        </>
      )}
    </PageShell>
  );
}
