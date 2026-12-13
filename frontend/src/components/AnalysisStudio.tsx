import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { ExternalLink, FlaskConical, Play, RefreshCw, Search, ShoppingCart } from 'lucide-react';
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, subscribeAnalysisEvents } from '../api';
import type { AnalysisEvidence, AnalysisResult, TraceEvent } from '../types';
import { AGENT_LABELS } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, PageShell, ProvenanceBadge, ScoreBar, SectionCard, StatusBadge, fmtTime, money, percent, toast } from './shared';
import type { AnalysisSeed } from '../App';

const EXAMPLES = ['宠物智能喂食器现在入场晚不晚', '车载香氛跨境和国内哪个先做', '桌面静音加湿器国内做自有品牌值不值', '宠物除毛滚筒跨境测款预算怎么分'];
const AGENT_FLOW = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Critic', 'Reporter'];

const EVENT_META: Record<string, { label: string; variant: 'info' | 'success' | 'warning' | 'danger' | 'muted' }> = {
  plan: { label: '调查计划', variant: 'info' },
  tool_call: { label: '取证', variant: 'info' },
  tool_audit: { label: '工具审计', variant: 'warning' },
  judgment: { label: '专家判断', variant: 'success' },
  critic_challenge: { label: 'Critic 质疑', variant: 'danger' },
  response: { label: '回应质疑', variant: 'warning' },
  decision: { label: '决策', variant: 'info' },
  replan: { label: '重规划', variant: 'warning' },
  skill_loaded: { label: 'Skill 加载', variant: 'muted' },
  context_assembled: { label: '上下文组装', variant: 'muted' },
};

function AgentStrip({ activeAgent, doneAgents }: { activeAgent: string | null; doneAgents: Set<string> }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {AGENT_FLOW.map((agent, index) => {
        const active = activeAgent === agent;
        const done = doneAgents.has(agent);
        return (
          <span key={agent} className="flex items-center gap-2">
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm font-medium transition-colors ${active ? 'border-primary bg-blue-50 text-primary' : done ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'bg-background text-muted-foreground'}`}>
              <span className={`h-2 w-2 rounded-full ${active ? 'animate-pulse bg-primary' : done ? 'bg-emerald-500' : 'bg-slate-300'}`} />
              {agent} · {AGENT_LABELS[agent] ?? agent}
            </span>
            {index < AGENT_FLOW.length - 1 && <span className="h-px w-4 bg-border" />}
          </span>
        );
      })}
    </div>
  );
}

const CONFIDENCE_LABELS: Record<string, string> = {
  evidence_volume: '证据量',
  source_diversity: '来源多样性',
  real_ratio: '真实数据占比',
  corroboration: '佐证强度',
  counter_evidence: '反证压力',
  calibration: '校准度',
};

function confidenceLabel(key: string, label: string) {
  return CONFIDENCE_LABELS[key] ?? CONFIDENCE_LABELS[label] ?? label;
}

function polishConclusion(text: string) {
  return text
    .replaceAll('unknown', '未知')
    .replaceAll('判定 go', '判定 GO')
    .replaceAll('判定 watch', '判定 WATCH')
    .replaceAll('判定 no_go', '判定 NO-GO');
}

export default function AnalysisStudio({
  market,
  seed,
  onSelection,
  onListing,
}: {
  market: string;
  seed: AnalysisSeed;
  onSelection: (keyword: string, market?: string, budget?: number) => void;
  onListing: (category: string, market?: string, budget?: number, autoStart?: boolean) => void;
}) {
  const [question, setQuestion] = useState(seed.question);
  const [questionError, setQuestionError] = useState('');
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [transport, setTransport] = useState<'idle' | 'running' | 'sse' | 'polling' | 'replay'>('idle');
  const [replayIndex, setReplayIndex] = useState(0);
  const [followup, setFollowup] = useState('');
  const [followupError, setFollowupError] = useState('');
  const [busy, setBusy] = useState('');
  const replayTimer = useRef<number | null>(null);
  const unsubscribeRef = useRef<(() => void) | null>(null);

  const stopReplay = useCallback(() => {
    if (replayTimer.current) window.clearInterval(replayTimer.current);
    replayTimer.current = null;
  }, []);

  const playTrace = useCallback((events: TraceEvent[]) => {
    stopReplay();
    setTrace(events);
    setTransport('replay');
    setReplayIndex(0);
    if (!events.length) return;
    replayTimer.current = window.setInterval(() => {
      setReplayIndex((index) => {
        if (index >= events.length) {
          stopReplay();
          return index;
        }
        return index + 1;
      });
    }, 450);
  }, [stopReplay]);

  const attachLive = useCallback((analysis: AnalysisResult) => {
    if (!analysis.id || !['running', 'pending'].includes(analysis.status)) return;
    setTransport('sse');
    unsubscribeRef.current?.();
    unsubscribeRef.current = subscribeAnalysisEvents(analysis.id, {
      onEvent: (event) => setTrace((current) => current.some((item) => item.id === event.id) ? current : [...current, event]),
      onFallback: () => {
        setTransport('polling');
        const poll = async () => {
          try {
            const next = await api.getAnalysis(analysis.id);
            setResult(next);
            if (['running', 'pending'].includes(next.status)) window.setTimeout(() => void poll(), 3000);
            else {
              const events = await api.getTrace(analysis.id).catch(() => [] as TraceEvent[]);
              playTrace(events);
            }
          } catch {
            // 轮询失败时保留当前结果，用户可手动刷新。
          }
        };
        void poll();
      },
    });
  }, [playTrace]);

  const start = useCallback(async (nextQuestion: string) => {
    if (nextQuestion.trim().length < 6) {
      setQuestionError('问题至少 6 个字，请写清品类、市场或预算约束');
      return;
    }
    setQuestionError('');
    setRunning(true);
    setError('');
    setTransport('running');
    setResult(null);
    setTrace([]);
    setReplayIndex(0);
    try {
      const analysis = await api.startAnalysis(nextQuestion.trim(), market);
      setResult(analysis);
      if (['running', 'pending'].includes(analysis.status)) {
        attachLive(analysis);
      } else {
        const events = analysis.id ? await api.getTrace(analysis.id).catch(() => [] as TraceEvent[]) : [];
        playTrace(events);
      }
      toast.success('深度分析已完成');
    } catch (err) {
      setError(err instanceof Error ? err.message : '深度分析失败');
      setTransport('idle');
    } finally {
      setRunning(false);
    }
  }, [attachLive, market, playTrace]);

  useEffect(() => {
    setQuestion(seed.question);
    if (seed.nonce > 0) void start(seed.question);
    // seed.nonce 是跨页跳转触发器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed.nonce]);

  useEffect(() => () => {
    stopReplay();
    unsubscribeRef.current?.();
  }, [stopReplay]);

  const submitFollowup = async () => {
    if (!result) return;
    if (followup.trim().length < 4) {
      setFollowupError('追问至少 4 个字');
      return;
    }
    setFollowupError('');
    setBusy('followup');
    try {
      const next = await api.followupAnalysis(result.id, followup.trim(), result);
      setResult(next.result);
      playTrace(next.trace);
      setFollowup('');
      toast.success('追问分析已更新');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '追问失败');
    } finally {
      setBusy('');
    }
  };

  const refreshTrace = async () => {
    if (!result?.id) return;
    setBusy('trace');
    try {
      const events = await api.getTrace(result.id);
      playTrace(events);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '轨迹加载失败');
    } finally {
      setBusy('');
    }
  };

  const visibleTrace = transport === 'replay' ? trace.slice(0, replayIndex) : trace;
  const activeAgent = running ? AGENT_FLOW[Math.floor(Date.now() / 1200) % AGENT_FLOW.length] : visibleTrace[visibleTrace.length - 1]?.agent ?? null;
  const doneAgents = useMemo(() => new Set(visibleTrace.map((event) => event.agent)), [visibleTrace]);
  const evidenceById = useMemo(() => new Map((result?.evidence ?? []).map((item) => [item.id, item])), [result]);
  const sensitivityData = result?.sensitivity?.series?.map((point) => ({ price: point.price, unit_profit: point.unit_profit, margin_rate: point.margin_rate })) ?? [];

  const evidenceColumns: ColumnDef<AnalysisEvidence, unknown>[] = [
    {
      accessorKey: 'title',
      header: '证据',
      size: 320,
      cell: ({ row }) => (
        <span>
          <span className="block font-medium">{row.original.title}</span>
          <span className="mt-1 block text-xs text-muted-foreground">{row.original.id} · {row.original.kind}{row.original.value ? ` · ${row.original.value}` : ''}</span>
        </span>
      ),
    },
    { accessorKey: 'source', header: '来源', size: 140 },
    { accessorKey: 'platform', header: '平台', size: 120 },
    { accessorKey: 'fetched_at', header: '抓取时间', size: 170, cell: ({ row }) => fmtTime(row.original.fetched_at) },
    { id: 'provenance', header: '数据来源', size: 110, enableSorting: false, cell: ({ row }) => <ProvenanceBadge item={row.original} /> },
    {
      accessorKey: 'url',
      header: '链接',
      size: 90,
      enableSorting: false,
      cell: ({ row }) => row.original.url && row.original.url !== '#' ? <a className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline" href={row.original.url} target="_blank" rel="noreferrer">打开 <ExternalLink className="h-3.5 w-3.5" /></a> : '—',
    },
  ];

  return (
    <PageShell
      title="深度分析"
      description="用调查计划、证据链、多专家判断与 Critic 质疑回答一个经营问题，并给出置信度、敏感度与下一步行动。"
      breadcrumb={['CommercePilot', '智能支撑', '深度分析']}
      workflow="输入经营问题（1 步）→ 查看结论与证据链 → 按行动清单去选品或上架（1 步）"
      extra={result && <Button variant="outline" disabled={busy === 'trace'} onClick={() => void refreshTrace()}><RefreshCw /> 回放轨迹</Button>}
    >
      <SectionCard title="分析问题" description="问题越具体，证据标准越清晰；建议包含品类、市场、预算或时间窗口">
        <div className="space-y-4">
          <FormField label="经营问题" error={questionError} hint={`${question.length}/240`}>
            <Textarea value={question} maxLength={240} rows={3} onChange={(event) => setQuestion(event.target.value)} placeholder="例如：宠物智能喂食器现在入场晚不晚，预算 1 万元先做国内还是跨境？" />
          </FormField>
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={running} onClick={() => void start(question)}><Play /> {running ? '分析中…' : '开始深度分析'}</Button>
            {EXAMPLES.map((example) => (
              <Button key={example} variant="outline" size="sm" onClick={() => { setQuestion(example); void start(example); }}>{example}</Button>
            ))}
          </div>
          <div className="rounded-lg border bg-muted/40 p-3">
            <AgentStrip activeAgent={running ? activeAgent : transport === 'replay' ? activeAgent : null} doneAgents={doneAgents} />
            <p className="mt-2 text-xs text-muted-foreground">
              传输状态：{transport === 'running' ? '后端运行中' : transport === 'sse' ? 'SSE 实时' : transport === 'polling' ? '轮询回退' : transport === 'replay' ? `轨迹回放 ${Math.min(replayIndex, trace.length)}/${trace.length}` : '待开始'}
            </p>
          </div>
        </div>
      </SectionCard>

      {running && !result && <div className="mt-4"><LoadingState label="Agent 正在制定调查计划并取证…" /></div>}
      {error && <div className="mt-4"><ErrorState text={error} onRetry={() => void start(question)} /></div>}
      {!result && !running && !error && (
        <div className="mt-4"><EmptyState text="尚未开始分析。输入问题后，页面将展示调查计划、证据链、Critic 质疑与置信度结论。" /></div>
      )}

      {result && (
        <div className="mt-4 space-y-4">
          <div className="grid gap-4 xl:grid-cols-3">
            <SectionCard title="结论" description="结论必须能被证据链与 Critic 质疑共同支撑" className="xl:col-span-2">
              <div className="space-y-4">
                <Alert variant={result.confidence.score >= 0.7 ? 'success' : result.confidence.score >= 0.45 ? 'warning' : 'destructive'}>
                  <FlaskConical className="h-4 w-4" />
                  <AlertTitle>分析结论 · 置信度 {percent(result.confidence.score)}（{result.confidence.level}）</AlertTitle>
                  <AlertDescription>{result.conclusion ? polishConclusion(result.conclusion) : '后端未返回结论正文，请查看专家判断与证据链。'}</AlertDescription>
                </Alert>
                <DescriptionList items={[
                  { label: '状态', value: <StatusBadge status={result.status} /> },
                  { label: '轮次', value: result.rounds },
                  { label: '执行器', value: result.executor ?? '—' },
                  { label: '模型', value: result.model ?? '—' },
                  { label: '分析 ID', value: result.id },
                  { label: '创建时间', value: fmtTime(result.created_at) },
                ]} />
                {result.metrics && (
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">成功</p><p className="mt-1 font-semibold">{result.metrics.success ? '是' : '否'}</p></div>
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">幻觉率近似</p><p className="mt-1 font-semibold tabular-nums">{percent(result.metrics.hallucination_rate)}</p></div>
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">延迟</p><p className="mt-1 font-semibold tabular-nums">{result.metrics.latency_ms == null ? '—' : `${Math.round(result.metrics.latency_ms)}ms`}</p></div>
                    <div className="rounded-lg border p-3"><p className="text-xs text-muted-foreground">成本 / Schema 失败率</p><p className="mt-1 font-semibold tabular-nums">{result.metrics.cost_usd == null ? '—' : `$${result.metrics.cost_usd.toFixed(4)}`} · {percent(result.metrics.schema_fail_rate)}</p></div>
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => onSelection(result.question, market)}><Search /> 用该问题去选品</Button>
                  <Button variant="outline" onClick={() => onListing(result.question, market, 10000, true)}><ShoppingCart /> 进入上架物料</Button>
                </div>
              </div>
            </SectionCard>

            <SectionCard title="置信度构成" description="分数来自证据覆盖、佐证、反证与校准等后端组件">
              <div className="space-y-4">
                <div>
                  <div className="mb-2 flex items-center justify-between text-sm"><span className="font-medium">综合置信度</span><span className="tabular-nums">{percent(result.confidence.score)}</span></div>
                  <Progress value={Math.round(result.confidence.score * 100)} />
                </div>
                {result.confidence.components.length ? result.confidence.components.map((component) => (
                  <div key={component.key}>
                    <div className="mb-1 flex items-center justify-between text-sm"><span>{confidenceLabel(component.key, component.label)}</span><span className="tabular-nums text-muted-foreground">{percent(component.value)}{component.weight != null ? ` · 权重 ${percent(component.weight, 0)}` : ''}</span></div>
                    <ScoreBar value={component.value} />
                    {component.note && <p className="mt-1 text-xs text-muted-foreground">{component.note}</p>}
                  </div>
                )) : <EmptyState text="后端未返回置信度构成" />}
              </div>
            </SectionCard>
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <SectionCard title="调查计划" description="子问题、证据类型与停止条件" className="xl:col-span-1">
              {result.plan.sub_questions.length ? (
                <ol className="space-y-3">
                  {result.plan.sub_questions.map((subQuestion, index) => (
                    <li key={`${subQuestion.question}-${index}`} className="rounded-lg border p-3 text-sm">
                      <p className="font-medium">{index + 1}. {subQuestion.question}</p>
                      <p className="mt-1 text-xs leading-5 text-muted-foreground">证据：{subQuestion.evidence_kinds.join('、') || '—'}；来源：{subQuestion.sources.join('、') || '—'}；标准：{subQuestion.standard || '—'}</p>
                    </li>
                  ))}
                </ol>
              ) : <EmptyState text="后端未返回调查计划" />}
              {result.plan.stop_conditions.length > 0 && (
                <div className="mt-4">
                  <p className="text-sm font-medium">停止条件</p>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                    {result.plan.stop_conditions.map((condition) => <li key={condition}>{condition}</li>)}
                  </ul>
                </div>
              )}
            </SectionCard>

            <SectionCard title="执行轨迹" description="计划、取证、工具审计、专家判断与 Critic 质疑" className="xl:col-span-2">
              {visibleTrace.length ? (
                <ol className="space-y-3">
                  {visibleTrace.map((event) => {
                    const meta = EVENT_META[event.type] ?? { label: event.type, variant: 'muted' as const };
                    return (
                      <li key={event.id} className="flex gap-3 text-sm">
                        <span className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full bg-primary" />
                        <div className="min-w-0 flex-1 rounded-lg border p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={meta.variant}>{meta.label}</Badge>
                            <span className="font-medium">{event.agent}</span>
                            <span>{event.title}</span>
                            {event.skill_name && <Badge variant="outline">Skill {event.skill_name}{event.skill_version ? ` v${event.skill_version}` : ''}</Badge>}
                            {event.tool && <Badge variant="muted">工具 {event.tool}</Badge>}
                            {event.audit_decision && <Badge variant={event.audit_decision === 'allowed' ? 'success' : 'warning'}>审计 {event.audit_decision}</Badge>}
                            {event.duration_ms != null && <span className="text-xs text-muted-foreground">{event.duration_ms}ms</span>}
                          </div>
                          {event.detail && <p className="mt-2 leading-6 text-muted-foreground">{event.detail}</p>}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              ) : <EmptyState text="暂无轨迹事件；点击右上角回放轨迹可重新拉取" />}
            </SectionCard>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <SectionCard title="专家判断与断言" description="每条断言应能追溯到证据 ID">
              <div className="space-y-4">
                {result.experts.length ? result.experts.map((expert) => (
                  <div key={expert.expert} className="rounded-lg border p-4">
                    <p className="font-medium">{expert.expert}</p>
                    <p className="mt-1 text-sm leading-6 text-muted-foreground">{expert.summary}</p>
                    <ul className="mt-3 space-y-2">
                      {expert.claims.map((claim, index) => (
                        <li key={`${claim.text}-${index}`} className="rounded-md bg-muted/40 p-3 text-sm">
                          <p>{claim.text}</p>
                          <p className="mt-1 text-xs text-muted-foreground">证据：{claim.evidence_ids.length ? claim.evidence_ids.map((id) => evidenceById.get(id)?.title ?? id).join('；') : '无引用（推测）'}{claim.confidence_note ? ` · ${claim.confidence_note}` : ''}</p>
                        </li>
                      ))}
                    </ul>
                  </div>
                )) : result.claims.length ? (
                  <ul className="space-y-2">
                    {result.claims.map((claim, index) => (
                      <li key={`${claim.text}-${index}`} className="rounded-md border p-3 text-sm">
                        <p>{claim.text}</p>
                        <p className="mt-1 text-xs text-muted-foreground">证据：{claim.evidence_ids.length ? claim.evidence_ids.map((id) => evidenceById.get(id)?.title ?? id).join('；') : '无引用（推测）'}</p>
                      </li>
                    ))}
                  </ul>
                ) : <EmptyState text="后端未返回专家判断" />}
              </div>
            </SectionCard>

            <SectionCard title="Critic 质疑" description="质疑未解决前，结论不应被放大执行">
              {result.critic.length ? (
                <div className="space-y-3">
                  {result.critic.map((issue, index) => (
                    <div key={`${issue.target_claim}-${index}`} className="rounded-lg border p-4 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={issue.severity === 'high' ? 'danger' : issue.severity === 'medium' ? 'warning' : 'muted'}>{issue.severity}</Badge>
                        <Badge variant="secondary">{issue.issue_type}</Badge>
                        <Badge variant={issue.resolved ? 'success' : 'warning'}>{issue.resolved ? '已解决' : '未解决'}</Badge>
                      </div>
                      <p className="mt-2 font-medium">{issue.target_claim}</p>
                      <p className="mt-1 leading-6 text-muted-foreground">{issue.detail}</p>
                      {issue.suggested_evidence && <p className="mt-1 text-xs text-muted-foreground">建议补证：{issue.suggested_evidence}</p>}
                    </div>
                  ))}
                </div>
              ) : <EmptyState text="Critic 未提出质疑，或后端未返回质疑列表" />}
            </SectionCard>
          </div>

          <SectionCard title="证据链" description="证据来源、平台、抓取时间与数据来源标注">
            {result.evidence.length ? <DataTable columns={evidenceColumns} data={result.evidence} getRowId={(row) => row.id} searchPlaceholder="搜索证据/来源/平台…" pageSize={8} totalLabel="条证据" /> : <EmptyState text="后端未返回证据链" />}
            {result.counter_evidence.length > 0 && (
              <div className="mt-4">
                <p className="mb-2 text-sm font-medium">反证</p>
                <DataTable columns={evidenceColumns} data={result.counter_evidence} getRowId={(row) => row.id} enableSearch={false} pageSize={5} totalLabel="条反证" />
              </div>
            )}
          </SectionCard>

          <div className="grid gap-4 xl:grid-cols-3">
            <SectionCard title="敏感度分析" description="价格变化对单件利润的影响" className="xl:col-span-2">
              {sensitivityData.length ? (
                <>
                  <ResponsiveContainer width="100%" height={260}>
                    <LineChart data={sensitivityData} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
                      <CartesianGrid stroke="#eaecf0" strokeDasharray="3 3" />
                      <XAxis dataKey="price" tick={{ fill: '#667085', fontSize: 11 }} />
                      <YAxis tick={{ fill: '#667085', fontSize: 11 }} />
                      <Tooltip formatter={(value, name) => [name === 'unit_profit' ? money(Number(value)) : value, name === 'unit_profit' ? '单件利润' : name]} />
                      {result.sensitivity?.breakeven_price != null && <ReferenceLine x={result.sensitivity.breakeven_price} stroke="#b42318" strokeDasharray="4 4" label={{ value: `盈亏平衡 ${money(result.sensitivity.breakeven_price)}`, fill: '#b42318', fontSize: 11 }} />}
                      <Line type="monotone" dataKey="unit_profit" name="unit_profit" stroke="#175cd3" strokeWidth={2} dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                  <p className="mt-2 text-sm text-muted-foreground">盈亏平衡价：{money(result.sensitivity?.breakeven_price)}</p>
                </>
              ) : <EmptyState text="后端未返回敏感度序列" />}
            </SectionCard>
            <SectionCard title="下一步行动" description="把分析结论转成经营动作">
              {result.next_actions.length ? (
                <ol className="space-y-3">
                  {result.next_actions.map((action, index) => (
                    <li key={`${action}-${index}`} className="flex gap-3 text-sm">
                      <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">{index + 1}</span>
                      <span className="leading-6">{action}</span>
                    </li>
                  ))}
                </ol>
              ) : <EmptyState text="后端未返回行动清单" />}
              {result.precedents.length > 0 && (
                <div className="mt-4 border-t pt-4">
                  <p className="text-sm font-medium">案例先例</p>
                  <ul className="mt-2 space-y-2">
                    {result.precedents.map((precedent) => (
                      <li key={precedent.id} className="rounded-md bg-muted/40 p-3 text-sm">
                        <p className="font-medium">{precedent.question}</p>
                        <p className="mt-1 text-muted-foreground">{polishConclusion(precedent.conclusion)}</p>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </SectionCard>
          </div>

          <SectionCard title="继续追问" description="在同一分析上下文中补充证据或调整约束">
            <div className="space-y-4">
              <FormField label="追问" error={followupError}>
                <Textarea value={followup} rows={3} onChange={(event) => setFollowup(event.target.value)} placeholder="例如：如果预算只有 5000 元，结论会变吗？请补退货率敏感度。" />
              </FormField>
              <Button disabled={busy === 'followup'} onClick={() => void submitFollowup()}><Play /> 提交追问</Button>
            </div>
          </SectionCard>
        </div>
      )}
    </PageShell>
  );
}
