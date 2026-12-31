import { useCallback, useEffect, useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Check, ChevronRight, Copy, Download, FileText, Play, RotateCcw, TriangleAlert, X } from 'lucide-react';
import { api, friendlyError } from '../api';
import type { PipelineRun } from '../types';
import { PIPELINE_STAGES } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Progress } from '@/components/ui/progress';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MarketBadge, PageShell, ProvenanceBadge, SectionCard, StatusBadge, fmtTime, money, toast } from './shared';
import AgentHandoffBar from './AgentHandoffBar';
import type { ListingSeed } from '../App';
import ListingMaterials from './ListingMaterials';
import WorkshopShell from './workshop/WorkshopShell';

function StageIcon({ status }: { status: string }) {
  if (status === 'done' || status === 'completed') return <span className="grid h-7 w-7 place-items-center rounded-full bg-success text-white"><Check className="h-4 w-4" /></span>;
  if (status === 'running') return <span className="grid h-7 w-7 place-items-center rounded-full bg-primary text-white"><Play className="h-3.5 w-3.5" /></span>;
  if (status === 'awaiting_approval') return <span className="grid h-7 w-7 place-items-center rounded-full bg-warning text-white"><TriangleAlert className="h-4 w-4" /></span>;
  if (status === 'rejected' || status === 'blocked') return <span className="grid h-7 w-7 place-items-center rounded-full bg-destructive text-white"><X className="h-4 w-4" /></span>;
  return <span className="grid h-7 w-7 place-items-center rounded-full border bg-background text-muted-foreground"><ChevronRight className="h-4 w-4" /></span>;
}

export default function PipelineWorkbench({
  market,
  seed,
  onSelection,
  onPrefillToProducts,
}: {
  market: string;
  seed: ListingSeed;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  /** 物料预填后跳商品中心新建商品（App 层接线 navigate('products')）。 */
  onPrefillToProducts?: () => void;
}) {
  const [category, setCategory] = useState(seed.category);
  const [pipelineMarket, setPipelineMarket] = useState(seed.market || market);
  const [budget, setBudget] = useState(seed.budget);
  const [formError, setFormError] = useState('');
  const [run, setRun] = useState<PipelineRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [gateReason, setGateReason] = useState('');
  const [gateError, setGateError] = useState('');
  const [exportText, setExportText] = useState('');
  // deep-placement 单一工作台：物料区段（第②步）回报状态，驱动步骤指示。
  const [materialInfo, setMaterialInfo] = useState<{ materialId: string; status: string } | null>(null);

  // 批 6：本页无挂载拉取（run 为启动后本地状态）；写操作统一迁 useMutation，
  // 处理函数仍走 mutateAsync 保持原 busy/loading/toast 口径，成功后以返回值 setRun。
  const startMutation = useMutation({
    mutationFn: (args: { category: string; market: string; budget: number }) => api.startPipeline(args.category, args.market, args.budget),
  });
  const advanceMutation = useMutation({ mutationFn: (id: string) => api.advancePipeline(id) });
  const gateMutation = useMutation({
    mutationFn: (args: { id: string; gateKey: string; ok: boolean; reason: string }) => api.approvePipeline(args.id, args.gateKey, args.ok, args.reason),
  });
  const exportMutation = useMutation({ mutationFn: (id: string) => api.exportPipeline(id) });

  const start = useCallback(async (nextCategory: string, nextMarket: string, nextBudget: number) => {
    if (nextCategory.trim().length < 2) {
      setFormError('品类至少 2 个字');
      return;
    }
    if (nextBudget < 100) {
      setFormError('预算至少 100 元');
      return;
    }
    setFormError('');
    setLoading(true);
    setError('');
    setExportText('');
    try {
      const result = await startMutation.mutateAsync({ category: nextCategory.trim(), market: nextMarket, budget: nextBudget });
      setRun(result);
      toast.success('开店计划流水线已启动');
    } catch (err) {
      setError(friendlyError(err, '流水线启动失败'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setCategory(seed.category);
    setPipelineMarket(seed.market || market);
    setBudget(seed.budget);
    if (seed.autoStart && seed.nonce > 0) void start(seed.category, seed.market || market, seed.budget);
    // seed.nonce 是跨页跳转触发器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed.nonce]);

  const advance = async () => {
    if (!run) return;
    setBusy('advance');
    try {
      setRun(await advanceMutation.mutateAsync(run.id));
      toast.success('已推进到下一阶段');
    } catch (err) {
      toast.error(friendlyError(err, '推进失败'));
    } finally {
      setBusy('');
    }
  };

  const pendingGate = useMemo(() => run?.gates.find((gate) => ['pending', 'awaiting_approval', 'pending_approval'].includes(gate.status)) ?? null, [run]);

  const decideGate = async (ok: boolean) => {
    if (!run || !pendingGate) return;
    if (!ok && gateReason.trim().length < 4) {
      setGateError('拒绝时请填写至少 4 个字的理由，便于后续复盘');
      return;
    }
    setGateError('');
    setBusy('gate');
    try {
      setRun(await gateMutation.mutateAsync({ id: run.id, gateKey: pendingGate.key, ok, reason: gateReason.trim() }));
      setGateReason('');
      toast.success(ok ? '审批已通过' : '已拒绝并记录理由');
    } catch (err) {
      toast.error(friendlyError(err, '审批失败'));
    } finally {
      setBusy('');
    }
  };

  const exportPack = async () => {
    if (!run) return;
    setBusy('export');
    try {
      const text = await exportMutation.mutateAsync(run.id);
      setExportText(text);
      const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = `launch-pack-${run.category}.md`;
      link.click();
      URL.revokeObjectURL(url);
      toast.success('开店包已导出');
    } catch (err) {
      toast.error(friendlyError(err, '导出失败'));
    } finally {
      setBusy('');
    }
  };

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(`${label}已复制`);
    } catch {
      toast.warning('浏览器未允许复制，请手动选中文本复制');
    }
  };

  const completedStages = run?.stages.filter((stage) => stage.status === 'done' || stage.status === 'completed').length ?? 0;
  const progress = run ? Math.round((completedStages / Math.max(1, run.stages.length)) * 100) : 0;
  const artifacts = run?.stages.filter((stage) => stage.artifact) ?? [];

  // 工作台四步状态：①带入结论 ②生成物料与版本 ③开店计划与审批门 ④导出。
  const materialReady = !!materialInfo && materialInfo.status !== 'needs_llm';
  const steps = [
    { label: '带入选品结论', done: !!seed.candidate || !!run || !!materialInfo, hint: seed.candidate ? `已带入 ${seed.candidate.name}` : '手动填写品类亦可' },
    { label: '生成物料与版本', done: materialReady, hint: materialInfo ? (materialReady ? `物料 ${materialInfo.materialId}` : '需配置 LLM 后生成') : '在右侧区段生成' },
    { label: '开店计划与审批门', done: run?.status === 'completed', hint: run ? `当前阶段 ${run.current_stage}` : '启动流水线后推进' },
    { label: '导出', done: !!exportText, hint: '物料 MD/TXT 与开店包' },
  ];

  return (
    <WorkshopShell chain="listing">
    <PageShell
      title="上架物料"
      kicker="LISTING MATERIALS"
      subtitle="单一工作台一条线：带入选品结论 → 生成物料与版本 → 开店计划与审批门 → 导出。真实平台注册仍由你本人完成。"
      description="单一工作台一条线：带入选品结论 → 生成物料与版本 → 开店计划与审批门 → 导出。真实平台注册仍由你本人完成。"
      breadcrumb={['商品中心', '上架物料']}
      workflow="① 带入选品结论 → ② 生成物料与版本 → ③ 开店计划与审批门 → ④ 导出"
      extra={run && <Button variant="outline" disabled={busy === 'export'} onClick={() => void exportPack()}><Download /> 导出开店包</Button>}
    >
      <AgentHandoffBar
        domain="listing"
        domainLabel="上架物料"
        route="listing"
        resourceIds={run ? [run.id] : []}
        selection={{
          category, market: pipelineMarket, budget,
          candidate_name: seed.candidate?.name ?? null,
          pipeline_run_id: run?.id ?? null,
          pipeline_status: run?.status ?? null,
          pending_gate: pendingGate?.label ?? null,
          material_id: materialInfo?.materialId ?? null,
        }}
        contextSummary={`品类「${category || '未填写'}」${run ? ` · 流水线 ${run.status}` : ' · 流水线未启动'}${pendingGate ? ` · 待审批门：${pendingGate.label}` : ''}`}
        presets={[
          { label: '生成物料草稿', instruction: `为「${category || '当前品类'}」生成上架物料草稿（标题、卖点、详情结构与定价依据），先不要上架；缺成本或资质条件时明确标注。`, artifacts: ['listing_draft'], title: `物料草稿：${category || '当前品类'}` },
          { label: '核对审批门待办', instruction: '核对当前上架流水线的审批门待办与缺失条件，给出逐项处理建议；不要直接推进或上架。', artifacts: ['disposition_plan'], title: '审批门核对' },
        ]}
      />
      <ol className="mb-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-4" aria-label="上架物料工作台步骤">
        {steps.map((step, index) => (
          <li key={step.label} className={`flex items-start gap-3 rounded-xl border p-4 ${step.done ? 'border-success-border bg-success-subtle' : 'bg-card'}`}>
            <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-full text-sm font-semibold ${step.done ? 'bg-success text-white' : 'bg-primary text-white'}`}>{step.done ? <Check className="h-4 w-4" /> : index + 1}</span>
            <span className="min-w-0">
              <span className="block font-medium">{step.label}</span>
              <span className="block truncate text-xs text-muted-foreground">{step.hint}</span>
            </span>
          </li>
        ))}
      </ol>

      <div className="grid gap-5 xl:grid-cols-3">
        <SectionCard title="第①步 · 带入选品结论与参数" description="通常从选品决策页带入 GO/WATCH 候选，也可手动填写品类；参数同时供第③步开店计划使用">
          <div className="space-y-4">
            {seed.candidate ? (
              <div className="rounded-lg border border-info-border bg-info-subtle p-3 text-sm leading-6 text-accent-foreground">
                <p className="font-medium">已带入选品候选：{seed.candidate.name}</p>
                <p className="mt-1">结论 {seed.candidate.verdict.toUpperCase()} · 总分 {seed.candidate.total_score == null ? '无信号' : seed.candidate.total_score.toFixed(1)} · 售价 {money(seed.candidate.price_cny)} · 拿货价 {money(seed.candidate.cost_cny)}</p>
                <p className="mt-1">下一步在右侧第②步点「从选品候选生成」。</p>
              </div>
            ) : (
              <p className="rounded-lg border bg-muted/40 p-3 text-sm leading-6 text-muted-foreground">未带入选品候选：可手动填写品类与预算开始，或先回选品页把 GO/WATCH 候选送入本页。</p>
            )}
            <FormField label="品类 / 商品" error={formError}>
              <Input value={category} onChange={(event) => setCategory(event.target.value)} placeholder="例如：宠物智能喂食器" />
            </FormField>
            <FormField label="市场">
              <Select value={pipelineMarket} onValueChange={setPipelineMarket}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="both">双市场</SelectItem>
                  <SelectItem value="domestic">国内</SelectItem>
                  <SelectItem value="cross_border">跨境</SelectItem>
                </SelectContent>
              </Select>
            </FormField>
            <FormField label="启动预算">
              <div className="relative">
                <span className="absolute left-3 top-2 text-sm text-muted-foreground">¥</span>
                <Input type="number" min={100} step={1000} value={budget} className="pl-7" onChange={(event) => setBudget(Number(event.target.value))} />
              </div>
            </FormField>
            <Button className="w-full" disabled={loading} onClick={() => void start(category, pipelineMarket, budget)}><Play /> 启动开店计划流水线（第③步）</Button>
            <p className="text-xs leading-5 text-muted-foreground">物料文案在右侧第②步生成；本按钮启动的是货源/利润/Listing 计划/30 天日历流水线与审批门（第③步），两步可并行推进。</p>
            <Button variant="outline" className="w-full" onClick={() => onSelection(category, pipelineMarket, budget)}>先回选品页核对利润</Button>
            <Alert variant="info">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>开店边界</AlertTitle>
              <AlertDescription>本页生成物料与计划，不代办平台注册、资质提交或付款。注册、实名与保证金请在平台官方页面由本人完成。</AlertDescription>
            </Alert>
          </div>
        </SectionCard>

        <div className="xl:col-span-2">
          <ListingMaterials initialCategory={seed.category} candidate={seed.candidate ?? null} onMaterialChange={setMaterialInfo} onPrefillToProducts={onPrefillToProducts} />
        </div>

        <SectionCard title="第③步 · 开店计划流水线" description="选品、货源、利润、Listing、开店计划与日历；关键阶段经审批门确认" className="xl:col-span-2">
          {loading ? <LoadingState label="正在启动开店计划流水线…" /> : error ? <ErrorState text={error} onRetry={() => void start(category, pipelineMarket, budget)} /> : !run ? (
            <EmptyState title="尚未启动开店计划" description="在第①步填写品类与预算后点「启动开店计划流水线」，或从选品决策页把 GO 候选送入本页自动启动。" />
          ) : (
            <div className="space-y-5">
              <DescriptionList items={[
                { label: '品类', value: run.category },
                { label: '市场', value: <MarketBadge m={run.market} /> },
                { label: '预算', value: money(run.budget_cny) },
                { label: '状态', value: <StatusBadge status={run.status} /> },
                { label: '当前阶段', value: run.current_stage },
                { label: '数据来源', value: <ProvenanceBadge item={run} /> },
                { label: '流水线 ID', value: run.id },
                { label: '创建时间', value: fmtTime(run.created_at) },
              ]} />
              {run.is_demo && (
                <Alert variant="warning">
                  <TriangleAlert className="h-4 w-4" />
                  <AlertTitle>后端物料仍含演示数据</AlertTitle>
                  <AlertDescription>当前流水线产物来自后端演示/规则生成，适合打磨物料结构；正式上架前请用真实货源报价、平台规则与竞品页面逐项复核。</AlertDescription>
                </Alert>
              )}
              <div>
                <div className="mb-2 flex items-center justify-between text-sm">
                  <span className="font-medium">完成进度</span>
                  <span className="tabular-nums text-muted-foreground">{completedStages}/{run.stages.length} · {progress}%</span>
                </div>
                <Progress value={progress} />
              </div>
              <ol className="space-y-0">
                {PIPELINE_STAGES.map((definition, index) => {
                  const stage = run.stages.find((item) => item.key === definition.key) ?? { key: definition.key, label: definition.label, status: 'pending', artifact: null, gate_key: definition.gate_key ?? null };
                  const gate = stage.gate_key ? run.gates.find((item) => item.key === stage.gate_key) : null;
                  return (
                    <li key={definition.key} className="relative flex gap-3 pb-5 last:pb-0">
                      {index < PIPELINE_STAGES.length - 1 && <span className="absolute left-[13px] top-8 h-[calc(100%-28px)] w-px bg-border" />}
                      <StageIcon status={stage.status} />
                      <div className="min-w-0 flex-1 rounded-xl border p-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{stage.label}</span>
                          <StatusBadge status={stage.status} />
                          {gate && <Badge variant={gate.status === 'approved' ? 'success' : gate.status === 'rejected' ? 'danger' : 'warning'}>{gate.label}：{gate.status}</Badge>}
                        </div>
                        {stage.artifact ? (
                          <div className="mt-2">
                            <p className="text-sm font-medium">{stage.artifact.title}</p>
                            {stage.artifact.summary && <p className="mt-1 text-sm leading-6 text-muted-foreground">{stage.artifact.summary}</p>}
                            {stage.artifact.markdown && (
                              <details className="mt-2">
                                <summary className="cursor-pointer text-sm font-medium text-primary">查看物料全文</summary>
                                <pre className="markdown-report mt-2 max-h-80 overflow-auto rounded-md border bg-muted/40 p-3 text-xs">{stage.artifact.markdown}</pre>
                                <Button variant="outline" size="sm" className="mt-2" onClick={() => void copyText(stage.artifact!.markdown!, stage.artifact!.title)}><Copy /> 复制物料</Button>
                              </details>
                            )}
                          </div>
                        ) : <p className="mt-1 text-sm text-muted-foreground">产物尚未生成</p>}
                      </div>
                    </li>
                  );
                })}
              </ol>
              <div className="flex flex-wrap gap-2">
                <Button disabled={busy === 'advance' || !!pendingGate || run.status === 'completed'} onClick={() => void advance()}><RotateCcw /> 推进下一步</Button>
                <Button variant="outline" disabled={busy === 'export'} onClick={() => void exportPack()}><Download /> 导出开店包</Button>
                <Button variant="ghost" onClick={() => { setRun(null); setExportText(''); }}>重置页面</Button>
              </div>
            </div>
          )}
        </SectionCard>
      </div>

      {run && (
        <div className="mt-8 grid gap-5 xl:grid-cols-3">
          <SectionCard title="审批门" description="关键阶段需人工确认后才能继续；拒绝必须写理由">
            {pendingGate ? (
              <div className="space-y-4">
                <DescriptionList columns={1} items={[
                  { label: '待审批项', value: pendingGate.label },
                  { label: '状态', value: <StatusBadge status={pendingGate.status} /> },
                  { label: '已有理由', value: pendingGate.reason || '—' },
                ]} />
                <FormField label="审批理由" error={gateError} hint="批准可不填；拒绝必填，便于复盘">
                  <Textarea value={gateReason} rows={3} onChange={(event) => setGateReason(event.target.value)} placeholder="例如：利润复核通过，货源 MOQ 可接受" />
                </FormField>
                <div className="flex gap-2">
                  <Button disabled={busy === 'gate'} onClick={() => void decideGate(true)}><Check /> 批准</Button>
                  <Button variant="destructive" disabled={busy === 'gate'} onClick={() => void decideGate(false)}><X /> 拒绝</Button>
                </div>
              </div>
            ) : <EmptyState compact title="暂无待审批阶段门" description="当前没有等待批准的阶段门，可推进下一步或导出物料。" />}
            <div className="mt-4 space-y-2">
              {run.gates.map((gate) => (
                <div key={gate.key} className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
                  <span>{gate.label}</span>
                  <StatusBadge status={gate.status} />
                </div>
              ))}
            </div>
          </SectionCard>

          <SectionCard title="第④步 · 导出与产物" description="流水线产物可直接复制到平台后台；物料文件在第②步区段导出 MD/TXT，开店包在此导出" className="xl:col-span-2">
            {artifacts.length ? (
              <div className="space-y-3">
                {artifacts.map((stage) => (
                  <div key={stage.key} className="bx-card p-6">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="flex items-center gap-2 font-medium"><FileText className="h-4 w-4 text-primary" /> {stage.artifact!.title}</p>
                      {stage.artifact!.markdown && <Button variant="outline" size="sm" onClick={() => void copyText(stage.artifact!.markdown!, stage.artifact!.title)}><Copy /> 复制</Button>}
                    </div>
                    {stage.artifact!.summary && <p className="mt-2 text-sm leading-6 text-muted-foreground">{stage.artifact!.summary}</p>}
                    {stage.artifact!.markdown && <pre className="markdown-report mt-3 max-h-64 overflow-auto rounded-md bg-muted/40 p-3 text-xs">{stage.artifact!.markdown}</pre>}
                  </div>
                ))}
              </div>
            ) : <EmptyState compact title="暂无物料产物" description="推进流水线后，生成的物料会在此汇总。" />}
            {exportText && (
              <div className="mt-4">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-sm font-medium">开店包预览</p>
                  <Button variant="outline" size="sm" onClick={() => void copyText(exportText, '开店包')}><Copy /> 复制开店包</Button>
                </div>
                <pre className="markdown-report mt-2 max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 text-xs">{exportText}</pre>
              </div>
            )}
          </SectionCard>
        </div>
      )}
    </PageShell>
    </WorkshopShell>
  );
}
