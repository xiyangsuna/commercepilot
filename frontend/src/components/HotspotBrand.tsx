import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Flame, RefreshCw, Search, Target } from 'lucide-react';
import type { Brand, Hotspot } from '../types';
import { api, friendlyError } from '../api';
import { hotspotDeepFetch } from '../api';
import { actionableHotspots, hotspotAction, hotspotRelevance } from '../utils/hotspots';
import BrandPanel from './BrandPanel';
import HotspotList from './HotspotList';
import WorkshopShell from './workshop/WorkshopShell';
import { Badge } from '@/components/ui/badge';
import AgentHandoffBar from './AgentHandoffBar';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { EmptyState, ErrorState, LoadingState, MetricCard, PageShell, SectionCard, fmtDate } from './shared';
import { useLiveEvent } from '../live/hooks';


// ---- 模块 D 深度接口（组件内 fetch 封装，不改 api.ts） ----

interface ExplainedHotspot {
  topic: string; category?: string; heat: number; velocity: number;
  explanation?: { summary: string; reasons: { type: string; label: string }[] };
  analysis_params?: { keyword: string; market: string };
}
interface TopicItem { platform_label: string; angle: string; title_angle: string; hook: string; outline: string[] }

const EMPTY_EXPLAINED: ExplainedHotspot[] = [];
const EMPTY_HOTSPOTS: Hotspot[] = [];
const EMPTY_BRANDS: Brand[] = [];

function DeepHotspotPanel({ onSelection }: { onSelection: (keyword: string, market?: string) => void }) {
  const queryClient = useQueryClient();
  const [topics, setTopics] = useState<Record<string, TopicItem[]>>({});
  const [topicMode, setTopicMode] = useState('');
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');

  // 批 6：挂载拉取迁 useQuery；失败口径与原 load() 一致（仅提示，不影响热点列表）。
  const explainedQuery = useQuery({
    queryKey: ['hotspot', 'deep-explained'],
    queryFn: async () => (await hotspotDeepFetch<{ items: ExplainedHotspot[] }>('/api/hotspots/deep/explained?limit=6')).items,
  });
  const items = explainedQuery.data ?? EMPTY_EXPLAINED;
  const explainedFailed = explainedQuery.isError;
  useEffect(() => {
    if (explainedFailed) setNote('命中解释暂时不可用，不影响热点列表与选品带入。');
  }, [explainedFailed]);

  const seed = async (item: ExplainedHotspot) => {
    setBusy(`seed-${item.topic}`);
    try {
      const kw = item.analysis_params?.keyword ?? item.topic;
      await hotspotDeepFetch('/api/hotspots/deep/seed', { method: 'POST', body: JSON.stringify({ topic: item.topic, keyword: kw, market: item.analysis_params?.market ?? 'domestic', source: 'hotspot_brand', explanation: item.explanation?.summary ?? '' }) });
      onSelection(kw, item.analysis_params?.market ?? 'domestic');
    } catch { onSelection(item.topic); } finally { setBusy(''); }
  };
  const genTopics = async (item: ExplainedHotspot) => {
    setBusy(`topics-${item.topic}`);
    try {
      const r = await hotspotDeepFetch<{ mode: string; mode_note: string; topics: TopicItem[] }>('/api/hotspots/deep/topics', { method: 'POST', body: JSON.stringify({ topic: item.topic, category: item.category ?? '', heat: item.heat, velocity: item.velocity }) });
      setTopics((prev) => ({ ...prev, [item.topic]: r.topics }));
      setTopicMode(r.mode_note);
    } catch { setNote('选题生成失败'); } finally { setBusy(''); }
  };
  const act = async (item: ExplainedHotspot, action: string) => {
    setBusy(`${action}-${item.topic}`);
    try {
      await hotspotDeepFetch('/api/hotspots/deep/card-action', { method: 'POST', body: JSON.stringify({ action, topic: item.topic, keyword: item.analysis_params?.keyword ?? item.topic, source: 'hotspot_brand' }) });
      setNote(action === 'ignore' ? `已忽略「${item.topic}」` : `已把「${item.analysis_params?.keyword ?? item.topic}」加入 watchlist`);
      if (action === 'ignore') {
        queryClient.setQueryData<ExplainedHotspot[]>(['hotspot', 'deep-explained'], (prev) => (prev ?? EMPTY_EXPLAINED).filter((x) => x.topic !== item.topic));
      }
    } catch { setNote('动作记录失败'); } finally { setBusy(''); }
  };

  if (!items.length && !note) return null;
  return (
    <SectionCard title="命中解释与一键动作" description="每条热点标注为什么推给你；一键带入选品会记录带入事件，选题含小红书/抖音角度" className="mt-8">
      {note && <p className="mb-3 text-sm text-muted-foreground">{note}</p>}
      <div className="space-y-3">
        {items.map((item) => (
          <div key={item.topic} className="rounded-xl border p-4">
            <p className="text-sm font-medium">{item.topic} <span className="text-xs text-muted-foreground">热度 {Math.round(item.heat)} · 速度 {item.velocity.toFixed(2)}</span></p>
            <p className="mt-1 text-sm text-muted-foreground">为什么推给你：{item.explanation?.summary ?? '—'}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button size="sm" disabled={busy === `seed-${item.topic}`} onClick={() => void seed(item)}>一键带入选品</Button>
              <Button size="sm" variant="outline" disabled={busy === `topics-${item.topic}`} onClick={() => void genTopics(item)}>生成内容选题</Button>
              <Button size="sm" variant="outline" disabled={busy === `add_watchlist-${item.topic}`} onClick={() => void act(item, 'add_watchlist')}>加 watchlist</Button>
              <Button size="sm" variant="ghost" disabled={busy === `ignore-${item.topic}`} onClick={() => void act(item, 'ignore')}>忽略</Button>
            </div>
            {topics[item.topic] && (
              <div className="mt-3 space-y-2">
                <p className="text-xs text-muted-foreground">{topicMode}</p>
                {topics[item.topic].map((t, i) => (
                  <div key={i} className="rounded-md bg-muted/50 p-2 text-sm">
                    <p><Badge variant="info">{t.platform_label}</Badge> <strong>{t.angle}</strong>：{t.title_angle}</p>
                    <p className="mt-1 text-xs text-muted-foreground">钩子：{t.hook}｜大纲：{t.outline.join(' → ')}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
    </SectionCard>
  );
}

export default function HotspotBrand({
  market,
  onSelection,
  onAnalysis,
}: {
  market: string;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  onAnalysis: (question: string) => void;
}) {
  const queryClient = useQueryClient();
  const [view, setView] = useState('daily');

  // 批 6：日报拉取（热点 + 品牌同批）迁 useQuery，key 按市场区分。
  const dailyQuery = useQuery({
    queryKey: ['hotspot', 'daily', market],
    queryFn: async () => {
      const [hotspotResult, brandResult] = await Promise.all([api.hotspots(market, 1, 100), api.brands(market)]);
      return { hotspots: hotspotResult.items, brands: brandResult.items };
    },
  });
  const hotspots = dailyQuery.data?.hotspots ?? EMPTY_HOTSPOTS;
  const brands = dailyQuery.data?.brands ?? EMPTY_BRANDS;
  const loading = dailyQuery.isPending;
  const error = dailyQuery.isError ? friendlyError(dailyQuery.error, '热点日报加载失败') : '';

  // 刷新 = 按领域资源前缀失效（silent 与否同路径：失效重拉不回退到 isPending 闪屏）。
  const load = async (_silent = false) => {
    void _silent;
    await queryClient.invalidateQueries({ queryKey: ['hotspot', 'daily'] });
  };

  // deep2-dynamic：热点流实时更新（SSE hotspots.changed）。
  useLiveEvent('hotspots.changed', () => { void load(true); });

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
      realBrands ? `真实品牌 ${realBrands} 个。` : '品牌真实数据未接入，当前无真实品牌数据，不作为经营结论。',
    ];
    const url = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `hotspot-daily-${new Date().toISOString().slice(0, 10)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <WorkshopShell chain="hotspot">
    <PageShell
      title="热点日报"
      kicker="HOTSPOTS"
      subtitle="以日报和可行动条目为中心：先看今天值得投入的信号，再一键进入选品或深度分析。敏感话题与重复条目已过滤。"
      description="以日报和可行动条目为中心：先看今天值得投入的信号，再一键进入选品或深度分析。敏感话题与重复条目已过滤。"
      breadcrumb={['市场洞察', '热点日报']}
      workflow="打开日报看可行动条目（0 步）→ 点“去选品”带入关键词（1 步）→ 在选品页算利润下结论"
      extra={(
        <>
          <Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新日报</Button>
          <Button variant="outline" disabled={!actionable.length} onClick={exportDaily}><Download /> 导出日报</Button>
        </>
      )}
    >
      {loading ? <LoadingState label="正在生成热点日报…" variant="list" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <AgentHandoffBar
            domain="hotspots"
            domainLabel="市场洞察"
            route="hotspots"
            resourceIds={actionable.slice(0, 10).map((item) => item.id)}
            selection={{
              market, view,
              actionable_count: actionable.length,
              selection_ready: selectionReady.length,
              analysis_ready: analysisReady.length,
              top_topics: actionable.slice(0, 5).map((item) => item.topic),
            }}
            contextSummary={`可行动热点 ${actionable.length} 条 · 可直接选品 ${selectionReady.length} 条`}
            presets={[
              { label: '热点简报', instruction: '汇总当前可行动热点并判断与我们品类的相关性，给出可跟进的机会清单与证据；敏感话题直接跳过。', artifacts: ['review_report'], title: '热点简报' },
              { label: '热点转选品清单', instruction: '把当前可行动热点转成选品候选清单，标注每个候选的信号强度与待核实项。', artifacts: ['selection_report'], title: '热点转选品' },
              { label: '深挖最高优先级', instruction: `深挖当前最高优先级热点「${topHotspot?.topic ?? '暂无'}」：核实信号真实性、竞品格局与入场窗口，给出是否进入选品的建议。`, artifacts: ['review_report', 'selection_report'], title: '热点深挖' },
            ]}
          />
          <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="可行动热点" value={actionable.length} suffix="条" hint={`原始热点 ${hotspots.length} 条，已过滤敏感/重复`} tone="success" icon={<Flame />} />
            <MetricCard title="可直接选品" value={selectionReady.length} suffix="条" hint="相关性与速度达到行动阈值" tone="primary" icon={<Search />} />
            <MetricCard title="需深度分析" value={analysisReady.length} suffix="条" hint="信号值得核实后再投入" icon={<Target />} />
            <MetricCard title="真实品牌" value={realBrands} suffix="个" hint={realBrands ? '可用于竞品观察' : '品牌真实数据未接入'} tone={realBrands ? 'success' : 'warning'} />
          </div>

          <SectionCard
            title={`今日简报 · ${fmtDate(new Date().toISOString())}`}
            description="结构化日报摘要，不直接堆叠原始新闻列表"
            className="mt-8"
            extra={topHotspot && <Button onClick={() => onSelection(topHotspot.topic, market)}><Search /> 处理最高优先级热点</Button>}
          >
            {topHotspot ? (
              <div className="grid gap-5 lg:grid-cols-3">
                <div className="rounded-lg border border-info-border bg-info-subtle p-4 lg:col-span-2">
                  <p className="text-sm font-semibold text-accent-foreground">最高优先级：{topHotspot.topic}</p>
                  <p className="mt-2 text-sm leading-6 text-accent-foreground">
                    {hotspotAction(topHotspot).reason} 热度 {Math.round(topHotspot.heat)}，速度 {topHotspot.velocity.toFixed(2)}，商业相关性 {hotspotRelevance(topHotspot)}，证据来源 {topHotspot.source_count} 个。
                  </p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button size="sm" onClick={() => onSelection(topHotspot.topic, market)}>去选品</Button>
                    <Button size="sm" variant="outline" onClick={() => onAnalysis(`${topHotspot.topic} 是否值得进入选品？`)}>深度分析</Button>
                  </div>
                </div>
                <div className="bx-card p-6">
                  <p className="text-sm font-semibold">今日行动分布</p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Badge variant="success">进入选品 {selectionReady.length}</Badge>
                    <Badge variant="info">深度分析 {analysisReady.length}</Badge>
                    <Badge variant="muted">持续观察 {actionable.length - selectionReady.length - analysisReady.length}</Badge>
                  </div>
                  <p className="mt-3 text-sm leading-6 text-muted-foreground">品牌侧：{realBrands ? `已有 ${realBrands} 个真实品牌可观察。` : '真实品牌数据未接入，品牌页仅作流程验证，不生成竞品结论。'}</p>
                </div>
              </div>
            ) : (
              <EmptyState
                compact
                title="暂无可行动热点"
                description="已过滤敏感话题、重复条目与非真实数据后无可行动项。可刷新日报等待数据源更新，或切换顶栏市场范围后再看。"
                action={{ label: '刷新日报', onClick: () => void load() }}
              />
            )}
          </SectionCard>

          <DeepHotspotPanel onSelection={onSelection} />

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
    </WorkshopShell>
  );
}
