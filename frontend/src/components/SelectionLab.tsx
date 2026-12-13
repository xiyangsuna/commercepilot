import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Copy, Download, FlaskConical, Plus, Search, ShoppingCart, TriangleAlert } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts';
import { api, isRealCandidate, type SelectionSearchResult } from '../api';
import type { Candidate, CandidateScores, ProfitInput, ProfitResult, Scores } from '../types';
import RadarView, { SCORE_LABELS } from './RadarView';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Slider } from '@/components/ui/slider';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MarketBadge, PageShell, ScoreBar, SectionCard, StatusBadge, money, percent, toast } from './shared';
import type { SelectionSeed } from '../App';

const DEFAULT_WEIGHTS: Scores = { demand: 0.25, competition: 0.2, margin: 0.25, trend: 0.15, risk: 0.15 };
/** 利润面板的 what-if 初始假设（可调）；后端结论使用管理端商家成本配置，不受此处影响。 */
const DEFAULT_PROFIT: ProfitInput = {
  price_cny: 299,
  cost_cny: 120,
  shipping_cny: 6,
  platform_fee_rate: 0.05,
  ad_rate: 0.1,
  return_rate: 0.08,
  return_loss_rate: 0.5,
  fixed_cost_cny: 10000,
};

const COST_BASIS_LABELS: Record<string, string> = {
  merchant_manual: '商家手录成本',
  merchant_csv: '供应商 CSV 成本',
  factory_1688: '1688 工厂价',
  missing: '成本缺失',
  demo_estimate: '演示估算',
  supplier_quote: '供应商报价',
};

function provField(candidate: Candidate, field: string): string {
  const provenance = candidate.provenance as unknown;
  if (provenance && typeof provenance === 'object') {
    const value = (provenance as Record<string, unknown>)[field];
    return value == null ? '' : String(value);
  }
  return '';
}

function costBasisLabel(candidate: Candidate): string {
  const basis = provField(candidate, 'cost_basis');
  return COST_BASIS_LABELS[basis] ?? (basis || '—');
}

type ProvenanceKind = 'real' | 'manual' | 'seed';

function provenanceKind(candidate: Candidate): ProvenanceKind {
  if (candidate.id.startsWith('manual-') || candidate.source === '手工录入') return 'manual';
  return isRealCandidate(candidate) ? 'real' : 'seed';
}

function provenanceBadge(candidate: Candidate) {
  const kind = provenanceKind(candidate);
  if (kind === 'real') return <Badge variant="success">真实数据</Badge>;
  if (kind === 'manual') return <Badge variant="info">手工报价</Badge>;
  return <Badge variant="muted">离线种子</Badge>;
}

function clampScore(value: number): number {
  return Math.max(0, Math.min(100, value));
}

function weightedTotal(scores: CandidateScores, weights: Scores): number {
  const keys = (Object.keys(weights) as (keyof Scores)[]).filter((key) => scores[key] != null);
  const totalWeight = keys.reduce((sum, key) => sum + weights[key], 0) || 1;
  return keys.reduce((sum, key) => sum + (scores[key] ?? 0) * weights[key], 0) / totalWeight;
}

function verdictFrom(total: number, profit: ProfitResult | null): 'go' | 'watch' | 'no_go' {
  const margin = profit?.margin_rate ?? 0;
  const unit = profit?.unit_profit ?? 0;
  if (total >= 72 && margin >= 0.25 && unit > 0) return 'go';
  if (total >= 62 && margin >= 0.15 && unit > 0) return 'watch';
  return 'no_go';
}

function NumberField({ label, value, onChange, min = 0, step = 1, prefix }: { label: string; value: number; onChange: (value: number) => void; min?: number; step?: number; prefix?: string }) {
  return (
    <FormField label={label}>
      <div className="relative">
        {prefix && <span className="absolute left-3 top-2 text-sm text-muted-foreground">{prefix}</span>}
        <Input
          type="number"
          min={min}
          step={step}
          value={Number.isFinite(value) ? value : ''}
          className={prefix ? 'pl-7' : undefined}
          onChange={(event) => onChange(event.target.value === '' ? 0 : Number(event.target.value))}
        />
      </div>
    </FormField>
  );
}

function RateField({ label, value, max, step, onChange }: { label: string; value: number; max: number; step: number; onChange: (value: number) => void }) {
  return (
    <FormField label={label} hint={percent(value)}>
      <Slider min={0} max={max} step={step} value={[value]} onValueChange={([next]) => onChange(next)} />
    </FormField>
  );
}

interface ManualValues {
  name: string;
  category: string;
  platform: string;
  market: string;
  price: number;
  cost: number;
  shipping: number;
  demand: number;
  competition: number;
  trend: number;
  risk: number;
  url: string;
  note: string;
}

const EMPTY_MANUAL: ManualValues = {
  name: '',
  category: '',
  platform: '淘宝',
  market: 'domestic',
  price: 299,
  cost: 120,
  shipping: 6,
  demand: 70,
  competition: 65,
  trend: 70,
  risk: 75,
  url: '',
  note: '',
};

export default function SelectionLab({
  market,
  seed,
  onCreateListing,
  onAnalysis,
  onNavigateSources,
  onNavigateCosts,
}: {
  market: string;
  seed: SelectionSeed;
  onCreateListing: (category: string, market?: string, budget?: number, autoStart?: boolean, candidate?: import('../App').ListingCandidateSeed | null) => void;
  onAnalysis: (question: string) => void;
  onNavigateSources: () => void;
  onNavigateCosts: () => void;
}) {
  const [keyword, setKeyword] = useState(seed.keyword);
  const [queryMarket, setQueryMarket] = useState(seed.market || market);
  const [budget, setBudget] = useState(seed.budget);
  const [queryError, setQueryError] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<SelectionSearchResult | null>(null);
  const [manualCandidates, setManualCandidates] = useState<Candidate[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [checkedIds, setCheckedIds] = useState<string[]>([]);
  const [weights, setWeights] = useState<Scores>(DEFAULT_WEIGHTS);
  const [showWeights, setShowWeights] = useState(false);
  const [profitInput, setProfitInput] = useState<ProfitInput>(DEFAULT_PROFIT);
  const [profit, setProfit] = useState<ProfitResult | null>(null);
  const [profitLoading, setProfitLoading] = useState(false);
  const [profitError, setProfitError] = useState('');
  const [manualOpen, setManualOpen] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);
  const [manual, setManual] = useState<ManualValues>(EMPTY_MANUAL);
  const [manualErrors, setManualErrors] = useState<Partial<Record<keyof ManualValues, string>>>({});
  const [verdictFilter, setVerdictFilter] = useState('all');
  const [provenanceFilter, setProvenanceFilter] = useState('all');
  const profitTimer = useRef<number | null>(null);

  const candidates = useMemo(() => [...manualCandidates, ...(result?.candidates ?? [])], [manualCandidates, result]);
  const selected = useMemo(() => candidates.find((candidate) => candidate.id === selectedId) ?? candidates[0] ?? null, [candidates, selectedId]);
  const selectedKind = selected ? provenanceKind(selected) : null;

  const runSearch = useCallback(async (nextKeyword: string, nextMarket: string, nextBudget: number, nextWeights = weights) => {
    if (nextKeyword.trim().length < 2) {
      setQueryError('关键词至少 2 个字');
      return;
    }
    if (nextBudget < 100) {
      setQueryError('启动预算至少 100 元');
      return;
    }
    setQueryError('');
    setLoading(true);
    setError('');
    try {
      const searchResult = await api.selectionSearch(nextKeyword.trim(), nextMarket, nextBudget, nextWeights);
      setResult(searchResult);
      const firstReal = searchResult.candidates.find(isRealCandidate) ?? searchResult.candidates[0];
      setSelectedId(firstReal?.id ?? '');
      setCheckedIds(firstReal ? [firstReal.id] : []);
      setProfitInput((current) => ({ ...current, fixed_cost_cny: nextBudget }));
    } catch (err) {
      setError(err instanceof Error ? err.message : '选品搜索失败');
      setResult(null);
    } finally {
      setLoading(false);
    }
  }, [weights]);

  useEffect(() => {
    setKeyword(seed.keyword);
    setQueryMarket(seed.market || market);
    setBudget(seed.budget);
    setWeights(DEFAULT_WEIGHTS);
    void runSearch(seed.keyword, seed.market || market, seed.budget, DEFAULT_WEIGHTS);
    // seed.nonce 是跨页跳转触发器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed.nonce]);

  useEffect(() => {
    if (!selected) return;
    // 候选缺真实售价/拿货价时保留面板当前假设值，不写入 null。
    setProfitInput((current) => ({
      ...current,
      price_cny: selected.price_cny ?? current.price_cny,
      cost_cny: selected.cost_cny ?? current.cost_cny,
    }));
  }, [selected?.id]);

  useEffect(() => {
    if (!selected) {
      setProfit(null);
      return;
    }
    if (profitTimer.current) window.clearTimeout(profitTimer.current);
    profitTimer.current = window.setTimeout(() => {
      setProfitLoading(true);
      setProfitError('');
      void api.profit(profitInput)
        .then(setProfit)
        .catch((err) => setProfitError(err instanceof Error ? err.message : '利润测算失败'))
        .finally(() => setProfitLoading(false));
    }, 350);
    return () => {
      if (profitTimer.current) window.clearTimeout(profitTimer.current);
    };
  }, [profitInput, selected]);

  const effectiveScores = useMemo<CandidateScores | null>(() => {
    if (!selected) return null;
    if (selectedKind !== 'manual' || !profit) return selected.scores;
    return { ...selected.scores, margin: clampScore(profit.margin_rate * 200) };
  }, [profit, selected, selectedKind]);

  const effectiveTotal = useMemo<number | null>(() => {
    if (!selected || !effectiveScores) return null;
    return selectedKind === 'manual' ? weightedTotal(effectiveScores, weights) : selected.total_score;
  }, [effectiveScores, selected, selectedKind, weights]);

  // 后端候选以后端结论为准（insufficient_data 不得被前端滑杆改写成 GO）；手工候选才用前端测算结论。
  const effectiveVerdict = useMemo<Candidate['verdict']>(() => {
    if (!selected) return 'insufficient_data';
    if (selectedKind === 'manual') return verdictFrom(effectiveTotal ?? 0, profit);
    return selected.verdict;
  }, [effectiveTotal, profit, selected, selectedKind]);
  const canCreateListing = !!selected && selectedKind !== 'seed' && (effectiveVerdict === 'go' || effectiveVerdict === 'watch');

  const filteredCandidates = useMemo(() => candidates.filter((candidate) => {
    if (verdictFilter !== 'all' && candidate.verdict !== verdictFilter) return false;
    if (provenanceFilter !== 'all' && provenanceKind(candidate) !== provenanceFilter) return false;
    return true;
  }), [candidates, provenanceFilter, verdictFilter]);

  const updateProfit = (patch: Partial<ProfitInput>) => setProfitInput((current) => ({ ...current, ...patch }));

  const openManualFromSelected = () => {
    setManual({
      name: selected?.name ?? keyword,
      category: selected?.category ?? keyword,
      platform: selected?.platforms[0] ?? '淘宝',
      market: selected?.market === 'cross_border' ? 'cross_border' : 'domestic',
      price: profitInput.price_cny,
      cost: profitInput.cost_cny,
      shipping: profitInput.shipping_cny,
      demand: selected?.scores.demand ?? 70,
      competition: selected?.scores.competition ?? 65,
      trend: selected?.scores.trend ?? 70,
      risk: selected?.scores.risk ?? 75,
      url: selected?.url ?? '',
      note: selectedKind === 'seed'
        ? '由离线种子候选转入，请替换为真实供应商报价后再下结论'
        : selected?.verdict === 'insufficient_data'
          ? `由数据不足候选转入（缺失：${(selected.missing_signals ?? []).join('、') || '关键信号'}），请补真实报价`
          : '',
    });
    setManualErrors({});
    setManualOpen(true);
  };

  const addManualCandidate = async () => {
    const errors: Partial<Record<keyof ManualValues, string>> = {};
    if (!manual.name.trim()) errors.name = '请输入商品名称';
    if (!manual.category.trim()) errors.category = '请输入类目';
    if (!manual.platform.trim()) errors.platform = '请输入平台';
    if (manual.price < 1) errors.price = '售价至少 1 元';
    if (manual.cost < 0) errors.cost = '货源价不能为负';
    if (manual.shipping < 0) errors.shipping = '运费不能为负';
    if (manual.url) {
      try { new URL(manual.url); } catch { errors.url = '请输入有效链接'; }
    }
    setManualErrors(errors);
    if (Object.keys(errors).length) return;
    const input: ProfitInput = { ...profitInput, price_cny: manual.price, cost_cny: manual.cost, shipping_cny: manual.shipping, fixed_cost_cny: budget };
    try {
      const profitResult = await api.profit(input);
      const scores: CandidateScores = {
        demand: manual.demand,
        competition: manual.competition,
        margin: clampScore(profitResult.margin_rate * 200),
        trend: manual.trend,
        risk: manual.risk,
      };
      const total = weightedTotal(scores, weights);
      const verdict = verdictFrom(total, profitResult);
      const candidate: Candidate = {
        id: `manual-${Date.now()}`,
        name: manual.name.trim(),
        category: manual.category.trim(),
        market: manual.market,
        platforms: [manual.platform.trim()],
        price_cny: manual.price,
        cost_cny: manual.cost,
        scores,
        total_score: Number(total.toFixed(2)),
        profit: { unit_profit: profitResult.unit_profit, margin_rate: profitResult.margin_rate, breakeven_units: profitResult.breakeven_units },
        verdict,
        verdict_reason: `手工报价测算：总分 ${total.toFixed(1)}，毛利率 ${percent(profitResult.margin_rate)}，单件利润 ${money(profitResult.unit_profit)}。${manual.note}`,
        approval_status: verdict === 'go' ? 'pending_approval' : 'not_required',
        is_demo: false,
        source: '手工录入',
        platform: manual.platform.trim(),
        url: manual.url || undefined,
        sample_count: 1,
        provenance: { source: 'manual_input', is_demo: false, fetched_at: new Date().toISOString(), sample_count: 1, price_basis: 'operator_quote', cost_basis: 'supplier_quote' },
      };
      setManualCandidates((current) => [candidate, ...current]);
      setSelectedId(candidate.id);
      setCheckedIds((current) => [candidate.id, ...current]);
      setProfitInput(input);
      setManualOpen(false);
      toast.success('手工候选已加入，可继续测算并生成结论');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '手工候选测算失败');
    }
  };

  const copyConclusion = async () => {
    if (!selected || !profit) return;
    const verdictText = effectiveVerdict === 'insufficient_data' ? '数据不足（拒绝结论）' : effectiveVerdict.toUpperCase();
    const text = [
      `选品结论：${selected.name}（${selected.category}）`,
      `数据来源：${selectedKind === 'real' ? '真实数据' : selectedKind === 'manual' ? '手工报价' : '离线种子，不可下单'}；成本口径：${costBasisLabel(selected)}`,
      `总分：${effectiveTotal == null ? '无信号' : effectiveTotal.toFixed(1)}；置信度：${selected.confidence == null ? '—' : selected.confidence.toFixed(2)}；结论：${verdictText}`,
      `样本 ${selected.sample_count ?? '—'} 条（带价 ${selected.priced_count ?? '—'} 条，店铺 ${selected.shop_count ?? '—'} 家）`,
      `售价 ${money(profitInput.price_cny)}，货源价 ${money(profitInput.cost_cny)}，单件利润 ${money(profit.unit_profit)}，毛利率 ${percent(profit.margin_rate)}，回本 ${profit.breakeven_units} 单`,
      `理由：${selected.verdict_reason}`,
    ].join('\n');
    try {
      await navigator.clipboard.writeText(text);
      toast.success('结论已复制');
    } catch {
      toast.warning('浏览器未允许复制，请手动选中结论区复制');
    }
  };

  const exportCsv = () => {
    const rows = checkedIds.length ? candidates.filter((candidate) => checkedIds.includes(candidate.id)) : filteredCandidates;
    const header = ['商品', '类目', '市场', '平台', '售价', '货源价', '总分', '置信度', '样本量', '带价样本', '店铺数', '单件利润', '毛利率', '结论', '缺失信号', '成本口径', '数据来源'];
    const body = rows.map((candidate) => [
      candidate.name,
      candidate.category,
      candidate.market,
      candidate.platforms.join('/'),
      candidate.price_cny ?? '',
      candidate.cost_cny ?? '',
      candidate.total_score ?? '',
      candidate.confidence ?? '',
      candidate.sample_count ?? '',
      candidate.priced_count ?? '',
      candidate.shop_count ?? '',
      candidate.profit.unit_profit ?? '',
      candidate.profit.margin_rate ?? '',
      candidate.verdict,
      (candidate.missing_signals ?? []).join('、'),
      costBasisLabel(candidate),
      provenanceKind(candidate),
    ]);
    const csv = [header, ...body].map((row) => row.map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(',')).join('\n');
    const url = URL.createObjectURL(new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `selection-${keyword || 'candidates'}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const columns: ColumnDef<Candidate, unknown>[] = [
    {
      accessorKey: 'name',
      header: '候选商品',
      size: 190,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.name}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.category} · {row.original.platforms.join(' / ')}</span>
          <span className="mt-1 block text-xs text-muted-foreground">样本 {row.original.sample_count ?? '—'} · 带价 {row.original.priced_count ?? '—'} · 店铺 {row.original.shop_count ?? '—'}</span>
          {row.original.url && <a className="text-xs text-primary underline-offset-4 hover:underline" href={row.original.url} target="_blank" rel="noreferrer" onClick={(event) => event.stopPropagation()}>查看竞品链接</a>}
        </span>
      ),
    },
    { accessorKey: 'market', header: '市场', size: 70, cell: ({ row }) => <MarketBadge m={row.original.market} /> },
    { accessorKey: 'price_cny', header: '售价', size: 78, cell: ({ row }) => money(row.original.price_cny) },
    {
      accessorKey: 'cost_cny',
      header: '拿货价',
      size: 104,
      cell: ({ row }) => (
        <span>
          <span className="block tabular-nums">{money(row.original.cost_cny)}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{costBasisLabel(row.original)}</span>
        </span>
      ),
    },
    {
      accessorKey: 'total_score',
      header: '总分',
      size: 96,
      cell: ({ row }) => row.original.total_score == null ? (
        <span className="text-sm text-muted-foreground">无信号</span>
      ) : (
        <span className="block min-w-[78px]">
          <span className="font-semibold tabular-nums">{row.original.total_score.toFixed(1)}</span>
          <span className="mt-1 block"><ScoreBar value={row.original.total_score} /></span>
        </span>
      ),
    },
    {
      id: 'confidence',
      accessorFn: (row) => row.confidence,
      header: '置信度',
      size: 76,
      cell: ({ row }) => <span className="tabular-nums">{row.original.confidence == null ? '—' : row.original.confidence.toFixed(2)}</span>,
    },
    {
      id: 'unit_profit',
      accessorFn: (row) => row.profit.unit_profit,
      header: '单件利润',
      size: 78,
      cell: ({ row }) => money(row.original.id === selected?.id && profit ? profit.unit_profit : row.original.profit.unit_profit),
    },
    {
      id: 'margin',
      accessorFn: (row) => row.profit.margin_rate,
      header: '毛利率',
      size: 78,
      cell: ({ row }) => percent(row.original.id === selected?.id && profit ? profit.margin_rate : row.original.profit.margin_rate),
    },
    { accessorKey: 'verdict', header: '结论', size: 84, cell: ({ row }) => <StatusBadge status={row.original.verdict} /> },
    { id: 'provenance', header: '数据来源', size: 96, enableSorting: false, cell: ({ row }) => provenanceBadge(row.original) },
    {
      id: 'actions',
      header: '操作',
      size: 150,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex gap-2">
          <Button size="sm" variant={row.original.id === selected?.id ? 'default' : 'outline'} onClick={(event) => { event.stopPropagation(); setSelectedId(row.original.id); }}>测算</Button>
          <Button size="sm" variant="outline" onClick={(event) => { event.stopPropagation(); onAnalysis(`${row.original.name} 是否值得上架？请结合竞品价格、毛利空间与风险给出结论。`); }}>分析</Button>
        </div>
      ),
    },
  ];

  const compareColumns: ColumnDef<Candidate, unknown>[] = [
    { accessorKey: 'name', header: '候选', cell: ({ row }) => <span><span className="block font-medium">{row.original.name}</span><span className="text-xs text-muted-foreground">{row.original.platforms.join(' / ')}</span></span> },
    { accessorKey: 'total_score', header: '总分', cell: ({ row }) => row.original.total_score == null ? '无信号' : row.original.total_score.toFixed(1) },
    { accessorKey: 'price_cny', header: '售价', cell: ({ row }) => money(row.original.price_cny) },
    { accessorKey: 'cost_cny', header: '拿货价', cell: ({ row }) => money(row.original.cost_cny) },
    { id: 'profit', accessorFn: (row) => row.profit.unit_profit, header: '单件利润', cell: ({ row }) => money(row.original.profit.unit_profit) },
    { id: 'margin', accessorFn: (row) => row.profit.margin_rate, header: '毛利率', cell: ({ row }) => percent(row.original.profit.margin_rate) },
    { id: 'breakeven', accessorFn: (row) => row.profit.breakeven_units, header: '回本单量', cell: ({ row }) => row.original.profit.breakeven_units },
    { accessorKey: 'verdict', header: '结论', cell: ({ row }) => <StatusBadge status={row.original.verdict} /> },
    { id: 'source', header: '来源', enableSorting: false, cell: ({ row }) => provenanceBadge(row.original) },
  ];

  const priceBandData = selected?.price_band_stats ? [
    { name: '最低', value: selected.price_band_stats.min },
    { name: '中位', value: selected.price_band_stats.median },
    { name: '最高', value: selected.price_band_stats.max },
  ] : [];

  return (
    <PageShell
      title="选品决策"
      description="一屏完成查竞品、算利润、下结论。真实商品源未接通时，页面会明确提示，并允许用供应商报价手工测算。"
      breadcrumb={['CommercePilot', '今日运营', '选品决策']}
      workflow="输入关键词查竞品（1 步）→ 点候选测算（1 步）→ 调利润参数即时出结论 → 送入上架物料（1 步）"
      extra={(
        <>
          <Button variant="outline" onClick={openManualFromSelected}><Plus /> 手工录入候选</Button>
          <Button variant="outline" disabled={!filteredCandidates.length} onClick={exportCsv}><Download /> 导出 CSV</Button>
          <Button variant="outline" disabled={checkedIds.length < 2} onClick={() => setCompareOpen(true)}>对比已选</Button>
        </>
      )}
    >
      <SectionCard title="查询条件" description="关键词、市场与启动预算决定候选池与回本测算基准">
        <div className="flex flex-wrap items-end gap-3">
          <FormField label="关键词" error={queryError} className="min-w-[240px] flex-1">
            <Input value={keyword} onChange={(event) => setKeyword(event.target.value)} placeholder="例如：宠物智能喂食器" />
          </FormField>
          <FormField label="市场" className="w-[150px]">
            <Select value={queryMarket} onValueChange={setQueryMarket}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="both">双市场</SelectItem>
                <SelectItem value="domestic">国内</SelectItem>
                <SelectItem value="cross_border">跨境</SelectItem>
              </SelectContent>
            </Select>
          </FormField>
          <div className="w-[170px]"><NumberField label="启动预算" value={budget} min={100} step={1000} prefix="¥" onChange={setBudget} /></div>
          <Button disabled={loading} onClick={() => void runSearch(keyword, queryMarket, budget)}><Search /> 查竞品</Button>
          <Button variant="ghost" onClick={() => setShowWeights((value) => !value)}>{showWeights ? '收起权重' : '评分权重'}</Button>
        </div>
        {showWeights && (
          <div className="mt-4 grid gap-4 border-t pt-4 sm:grid-cols-2 lg:grid-cols-6">
            {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((key) => (
              <FormField key={key} label={`${SCORE_LABELS[key]} ${Math.round(weights[key] * 100)}%`}>
                <Slider min={0} max={0.5} step={0.05} value={[weights[key]]} onValueChange={([value]) => setWeights((current) => ({ ...current, [key]: value }))} />
              </FormField>
            ))}
            <div className="flex items-end"><Button variant="outline" className="w-full" onClick={() => void runSearch(keyword, queryMarket, budget, weights)}>按权重重算</Button></div>
          </div>
        )}
      </SectionCard>

      {result && (
        <Alert variant={result.selection_status === 'ok' ? 'success' : 'warning'} className="mt-4">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>
            {result.selection_status === 'ok'
              ? '真实数据可支撑选品结论'
              : result.selection_status === 'offline_seed'
                ? '离线种子模式（非真实结论）'
                : '数据不足：已拒绝选品结论'}
          </AlertTitle>
          <AlertDescription>
            <div className="space-y-2">
              <p>{result.notice}</p>
              <p className="text-sm">
                聚类候选 {result.candidates.length} 个（真实 {result.real_count} 个），样本 {result.sample_total} 条、带价 {result.priced_total} 条，手工候选 {manualCandidates.length} 条。
                {result.selection_status === 'insufficient_data' && result.missing_items.length > 0 && (
                  <>缺失：{result.missing_items.map((item) => <Badge key={item} variant="warning" className="mx-0.5">{item}</Badge>)}</>
                )}
              </p>
              {result.data_notes.length > 0 && <p className="text-xs text-muted-foreground">{result.data_notes.join('；')}</p>}
              {result.selection_status === 'insufficient_data' && (
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" onClick={onNavigateCosts}>去管理端补商家成本</Button>
                  <Button size="sm" variant="outline" onClick={onNavigateSources}>去数据源配联盟 Key</Button>
                  <Button size="sm" variant="outline" onClick={openManualFromSelected}>录入供应商报价</Button>
                </div>
              )}
            </div>
          </AlertDescription>
        </Alert>
      )}

      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <SectionCard title="竞品候选" description="支持筛选、排序、分页、勾选对比与行展开五维解释" className="xl:col-span-3">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Select value={verdictFilter} onValueChange={setVerdictFilter}>
              <SelectTrigger className="w-[130px]"><SelectValue placeholder="结论" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部结论</SelectItem>
                <SelectItem value="go">GO</SelectItem>
                <SelectItem value="watch">WATCH</SelectItem>
                <SelectItem value="no_go">NO-GO</SelectItem>
                <SelectItem value="insufficient_data">数据不足</SelectItem>
              </SelectContent>
            </Select>
            <Select value={provenanceFilter} onValueChange={setProvenanceFilter}>
              <SelectTrigger className="w-[150px]"><SelectValue placeholder="数据来源" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部来源</SelectItem>
                <SelectItem value="real">真实数据</SelectItem>
                <SelectItem value="manual">手工报价</SelectItem>
                <SelectItem value="seed">离线种子</SelectItem>
              </SelectContent>
            </Select>
            <span className="text-sm text-muted-foreground">已选 {checkedIds.length} 条用于对比/导出</span>
          </div>
          {loading ? <LoadingState label="正在查询竞品候选…" /> : error ? <ErrorState text={error} onRetry={() => void runSearch(keyword, queryMarket, budget)} /> : filteredCandidates.length ? (
            <DataTable
              columns={columns}
              data={filteredCandidates}
              getRowId={(row) => row.id}
              searchPlaceholder="筛选商品/类目/平台…"
              enableSelection
              selectedIds={checkedIds}
              onSelectionChange={(ids) => setCheckedIds(ids)}
              pageSize={8}
              totalLabel="条候选"
              onRowClick={(row) => setSelectedId(row.id)}
              rowClassName={(row) => row.id === selected?.id ? 'bg-blue-50/70' : undefined}
              renderExpanded={(record) => (
                <div className="grid gap-4 lg:grid-cols-5">
                  <div className="lg:col-span-2"><RadarView c={record} height={220} /></div>
                  <div className="space-y-3 lg:col-span-3">
                    <DescriptionList items={[
                      { label: '结论理由', value: record.verdict_reason, span: true },
                      { label: '样本量', value: record.sample_count ?? '—' },
                      { label: '带价样本', value: record.priced_count ?? '—' },
                      { label: '店铺数', value: record.shop_count ?? '—' },
                      { label: '置信度', value: record.confidence == null ? '—' : record.confidence.toFixed(2) },
                      { label: '价格口径', value: provField(record, 'price_basis') || '—' },
                      { label: '成本口径', value: costBasisLabel(record) },
                      { label: '成本说明', value: provField(record, 'cost_detail') || '—' },
                      { label: '数据说明', value: provField(record, 'price_note') || '—' },
                      {
                        label: '缺失信号',
                        span: true,
                        value: (record.missing_signals ?? []).length
                          ? <span className="flex flex-wrap gap-1">{(record.missing_signals ?? []).map((item) => <Badge key={item} variant="warning">{item}</Badge>)}</span>
                          : '无',
                      },
                    ]} />
                    <div className="space-y-2">
                      {(Object.keys(SCORE_LABELS) as (keyof Scores)[]).map((key) => (
                        <div key={key} className="grid grid-cols-[56px_1fr_64px] items-center gap-2 text-sm">
                          <span>{SCORE_LABELS[key]}</span>
                          {record.scores[key] == null
                            ? <span className="text-xs text-muted-foreground">该维度无真实信号，未参与总分归一化</span>
                            : <ScoreBar value={record.scores[key]} />}
                          <span className="text-right font-semibold tabular-nums">{record.scores[key] == null ? '无信号' : record.scores[key].toFixed(1)}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            />
          ) : <EmptyState text="暂无候选商品，请调整关键词或手工录入供应商报价" action={<Button onClick={openManualFromSelected}><Plus /> 手工录入候选</Button>} />}
        </SectionCard>

        <div className="xl:col-span-2">
          <div className="xl:sticky xl:top-20">
            <SectionCard title="利润测算与结论" description="选中候选后自动带入价格；利润由后端接口实时计算">
              {!selected ? <EmptyState text="请选择一个候选商品" /> : (
                <div className="space-y-4">
                  <DescriptionList items={[
                    { label: '候选', value: <span className="flex flex-wrap items-center gap-2"><strong>{selected.name}</strong>{provenanceBadge(selected)}</span>, span: true },
                    { label: '类目', value: selected.category },
                    { label: '平台', value: selected.platforms.join(' / ') },
                    { label: '综合分', value: effectiveTotal == null ? '无信号' : effectiveTotal.toFixed(1) },
                    { label: '置信度', value: selected.confidence == null ? '—' : selected.confidence.toFixed(2) },
                    { label: '样本', value: `${selected.sample_count ?? '—'} 条 · 带价 ${selected.priced_count ?? '—'} · 店铺 ${selected.shop_count ?? '—'}` },
                    { label: '成本口径', value: costBasisLabel(selected) },
                    { label: '后端结论', value: <StatusBadge status={selected.verdict} /> },
                  ]} />
                  {(selected.price_cny == null || selected.cost_cny == null) && selectedKind !== 'manual' && (
                    <Alert variant="warning">
                      <TriangleAlert className="h-4 w-4" />
                      <AlertTitle>利润面板为假设测算</AlertTitle>
                      <AlertDescription>该候选缺{selected.price_cny == null ? '真实售价' : ''}{selected.price_cny == null && selected.cost_cny == null ? '与' : ''}{selected.cost_cny == null ? '拿货价' : ''}，下方滑杆使用面板假设值做 what-if 测算，不改变后端结论。</AlertDescription>
                    </Alert>
                  )}

                  {priceBandData.length > 0 && (
                    <div>
                      <p className="mb-2 text-sm font-medium">竞品价格带</p>
                      <ResponsiveContainer width="100%" height={150}>
                        <BarChart data={priceBandData} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                          <CartesianGrid stroke="#eaecf0" strokeDasharray="3 3" />
                          <XAxis dataKey="name" tick={{ fill: '#667085', fontSize: 11 }} />
                          <YAxis tick={{ fill: '#667085', fontSize: 11 }} />
                          <ChartTooltip formatter={(value) => money(Number(value))} />
                          <Bar dataKey="value" name="价格" fill="#175cd3" radius={[4, 4, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  )}

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <NumberField label="售价" value={profitInput.price_cny} min={1} prefix="¥" onChange={(value) => updateProfit({ price_cny: value })} />
                      <Slider className="mt-2" min={10} max={2000} value={[profitInput.price_cny]} onValueChange={([value]) => updateProfit({ price_cny: value })} />
                    </div>
                    <div>
                      <NumberField label="货源价" value={profitInput.cost_cny} min={0} prefix="¥" onChange={(value) => updateProfit({ cost_cny: value })} />
                      <Slider className="mt-2" min={0} max={1500} value={[profitInput.cost_cny]} onValueChange={([value]) => updateProfit({ cost_cny: value })} />
                    </div>
                    <NumberField label="运费" value={profitInput.shipping_cny} min={0} prefix="¥" onChange={(value) => updateProfit({ shipping_cny: value })} />
                    <NumberField label="固定投入" value={profitInput.fixed_cost_cny} min={0} step={500} prefix="¥" onChange={(value) => updateProfit({ fixed_cost_cny: value })} />
                    <RateField label="平台费率" value={profitInput.platform_fee_rate} max={0.3} step={0.01} onChange={(value) => updateProfit({ platform_fee_rate: value })} />
                    <RateField label="广告费率" value={profitInput.ad_rate} max={0.4} step={0.01} onChange={(value) => updateProfit({ ad_rate: value })} />
                    <RateField label="退货率" value={profitInput.return_rate} max={0.5} step={0.01} onChange={(value) => updateProfit({ return_rate: value })} />
                    <RateField label="退货损失率" value={profitInput.return_loss_rate} max={1} step={0.05} onChange={(value) => updateProfit({ return_loss_rate: value })} />
                  </div>

                  {profitError ? (
                    <Alert variant="destructive"><TriangleAlert className="h-4 w-4" /><AlertTitle>利润测算失败</AlertTitle><AlertDescription>{profitError}</AlertDescription></Alert>
                  ) : (
                    <div className="grid grid-cols-3 gap-3">
                      <div className="rounded-lg border p-3">
                        <p className="text-xs text-muted-foreground">单件利润</p>
                        <p className={(profit?.unit_profit ?? 0) > 0 ? 'mt-1 text-xl font-semibold tabular-nums text-emerald-600' : 'mt-1 text-xl font-semibold tabular-nums text-red-600'}>{profitLoading ? '…' : money(profit?.unit_profit)}</p>
                      </div>
                      <div className="rounded-lg border p-3">
                        <p className="text-xs text-muted-foreground">毛利率</p>
                        <p className="mt-1 text-xl font-semibold tabular-nums">{profitLoading ? '…' : percent(profit?.margin_rate)}</p>
                      </div>
                      <div className="rounded-lg border p-3">
                        <p className="text-xs text-muted-foreground">回本单量</p>
                        <p className="mt-1 text-xl font-semibold tabular-nums">{profitLoading ? '…' : `${profit?.breakeven_units ?? 0} 单`}</p>
                      </div>
                    </div>
                  )}

                  {profit && (
                    <DescriptionList items={[
                      { label: '平台费', value: money(profit.breakdown.platform_fee) },
                      { label: '广告成本', value: money(profit.breakdown.ad_cost) },
                      { label: '退货损失', value: money(profit.breakdown.return_loss) },
                      { label: '亏损警告', value: profit.loss_warning ? <Badge variant="danger">是</Badge> : <Badge variant="success">否</Badge> },
                    ]} />
                  )}

                  <Alert variant={selectedKind === 'seed' || effectiveVerdict === 'insufficient_data' ? 'warning' : effectiveVerdict === 'go' ? 'success' : effectiveVerdict === 'watch' ? 'warning' : 'destructive'}>
                    <TriangleAlert className="h-4 w-4" />
                    <AlertTitle>
                      {selectedKind === 'seed'
                        ? '离线种子：不能直接下单'
                        : effectiveVerdict === 'insufficient_data'
                          ? '数据不足：后端已拒绝结论'
                          : `选品结论：${effectiveVerdict.toUpperCase()}`}
                    </AlertTitle>
                    <AlertDescription>
                      {selectedKind === 'seed' ? (
                        '当前候选来自离线种子模式，只能验证测算流程。请录入真实供应商报价或接通商品数据源后，再生成上架结论。'
                      ) : effectiveVerdict === 'insufficient_data' ? (
                        <span className="space-y-2">
                          <span className="block">{selected.verdict_reason}</span>
                          <span className="flex flex-wrap gap-2">
                            <Button size="sm" onClick={onNavigateCosts}>去管理端补商家成本</Button>
                            <Button size="sm" variant="outline" onClick={onNavigateSources}>去数据源配联盟 Key</Button>
                            <Button size="sm" variant="outline" onClick={openManualFromSelected}>录入供应商报价</Button>
                          </span>
                        </span>
                      ) : (
                        `综合分 ${effectiveTotal == null ? '无信号' : effectiveTotal.toFixed(1)}，置信度 ${selected.confidence == null ? '—' : selected.confidence.toFixed(2)}，毛利率 ${percent(profit?.margin_rate)}，单件利润 ${money(profit?.unit_profit)}。${selected.verdict_reason}`
                      )}
                    </AlertDescription>
                  </Alert>

                  <div className="flex flex-wrap gap-2">
                    <Button disabled={!canCreateListing} title={selectedKind === 'seed' ? '离线种子数据不能生成上架结论' : effectiveVerdict === 'insufficient_data' ? '数据不足，补齐成本与带价样本后再上架' : effectiveVerdict === 'no_go' ? '当前结论为 NO-GO，不建议进入上架' : ''} onClick={() => onCreateListing(selected.category || selected.name, selected.market, profitInput.fixed_cost_cny, true, {
                      name: selected.name, category: selected.category, price_cny: selected.price_cny,
                      cost_cny: selected.cost_cny, verdict: selected.verdict, total_score: selected.total_score,
                      confidence: selected.confidence, platforms: selected.platforms,
                    })}>
                      <ShoppingCart /> 送入上架物料
                    </Button>
                    <Button variant="outline" onClick={() => onAnalysis(`${selected.name} 是否值得上架？请结合竞品价格、毛利空间、需求趋势与风险给出证据链结论。`)}><FlaskConical /> 深度分析</Button>
                    <Button variant="outline" disabled={!profit} onClick={() => void copyConclusion()}><Copy /> 复制结论</Button>
                    {(selectedKind === 'seed' || effectiveVerdict === 'insufficient_data') && <Button variant="outline" onClick={openManualFromSelected}>转为手工候选</Button>}
                  </div>
                </div>
              )}
            </SectionCard>
          </div>
        </div>
      </div>

      <Sheet open={manualOpen} onOpenChange={setManualOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>手工录入候选</SheetTitle>
            <SheetDescription>适合已拿到供应商报价的场景；录入后调用后端利润接口测算，并标记为手工报价。</SheetDescription>
          </SheetHeader>
          <div className="mt-5 space-y-4">
            <Alert variant="info">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>请使用真实报价</AlertTitle>
              <AlertDescription>价格应来自供应商报价、竞品页面或平台后台，避免用估算价生成下单结论。</AlertDescription>
            </Alert>
            <FormField label="商品名称" error={manualErrors.name}><Input value={manual.name} onChange={(event) => setManual({ ...manual, name: event.target.value })} /></FormField>
            <FormField label="类目" error={manualErrors.category}><Input value={manual.category} onChange={(event) => setManual({ ...manual, category: event.target.value })} /></FormField>
            <div className="grid gap-3 sm:grid-cols-2">
              <FormField label="平台" error={manualErrors.platform}><Input value={manual.platform} onChange={(event) => setManual({ ...manual, platform: event.target.value })} /></FormField>
              <FormField label="市场">
                <Select value={manual.market} onValueChange={(value) => setManual({ ...manual, market: value })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value="domestic">国内</SelectItem><SelectItem value="cross_border">跨境</SelectItem></SelectContent>
                </Select>
              </FormField>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <div><NumberField label="售价" value={manual.price} min={1} prefix="¥" onChange={(value) => setManual({ ...manual, price: value })} />{manualErrors.price && <p className="mt-1 text-xs text-destructive">{manualErrors.price}</p>}</div>
              <div><NumberField label="货源价" value={manual.cost} min={0} prefix="¥" onChange={(value) => setManual({ ...manual, cost: value })} />{manualErrors.cost && <p className="mt-1 text-xs text-destructive">{manualErrors.cost}</p>}</div>
              <div><NumberField label="运费" value={manual.shipping} min={0} prefix="¥" onChange={(value) => setManual({ ...manual, shipping: value })} />{manualErrors.shipping && <p className="mt-1 text-xs text-destructive">{manualErrors.shipping}</p>}</div>
            </div>
            {([
              ['demand', '需求强度'],
              ['competition', '竞争优势（越高越容易切入）'],
              ['trend', '趋势强度'],
              ['risk', '风险安全度（越高越安全）'],
            ] as const).map(([key, label]) => (
              <FormField key={key} label={`${label}：${manual[key]}`}>
                <Slider min={0} max={100} step={1} value={[manual[key]]} onValueChange={([value]) => setManual({ ...manual, [key]: value })} />
              </FormField>
            ))}
            <FormField label="竞品/供应商链接" error={manualErrors.url}><Input value={manual.url} onChange={(event) => setManual({ ...manual, url: event.target.value })} placeholder="https://…" /></FormField>
            <FormField label="备注"><Textarea value={manual.note} rows={3} onChange={(event) => setManual({ ...manual, note: event.target.value })} placeholder="例如：1688 供应商报价，MOQ 50，含包装" /></FormField>
            <Button className="w-full" onClick={() => void addManualCandidate()}>测算并加入候选</Button>
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={compareOpen} onOpenChange={setCompareOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-5xl">
          <SheetHeader>
            <SheetTitle>候选对比</SheetTitle>
            <SheetDescription>并排比较已勾选候选的价格、利润、回本单量与数据来源。</SheetDescription>
          </SheetHeader>
          <div className="mt-5">
            <DataTable columns={compareColumns} data={candidates.filter((candidate) => checkedIds.includes(candidate.id))} getRowId={(row) => row.id} enableSearch={false} pageSize={20} />
          </div>
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
