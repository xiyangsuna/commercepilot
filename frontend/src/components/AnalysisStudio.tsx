import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, ReferenceLine, ReferenceDot } from 'recharts';
import type { AnalysisResult, TraceEvent, AnalysisEvidence, RunMetrics } from '../types';
import { AGENT_LABELS } from '../types';
import { api, liveMode, subscribeAnalysisEvents } from '../api';
import { DemoBanner, ErrorState, ProvenanceBadge, ScoreBar, Skeleton, fmtTime } from './shared';
import NumberTicker from './NumberTicker';

const EXAMPLES = ['宠物智能喂食器现在入场晚不晚', '车载香氛跨境和国内哪个先做', '桌面静音加湿器国内做自有品牌值不值', '宠物除毛滚筒跨境测款预算怎么分'];
const AGENT_FLOW = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Critic', 'Reporter'];
const EVENT_META: Record<string, { label: string; color: string }> = {
  plan: { label: '调查计划', color: '#22d3ee' },
  tool_call: { label: '取证', color: '#38bdf8' },
  tool_audit: { label: '工具审计', color: '#fb923c' },
  judgment: { label: '专家判断', color: '#a3e635' },
  critic_challenge: { label: 'Critic 质疑', color: '#f87171' },
  response: { label: '回应质疑', color: '#facc15' },
  decision: { label: '决策', color: '#e879f9' },
  replan: { label: '重规划', color: '#e879f9' },
};
const AUDIT_LABEL: Record<string, string> = { allowed: '审计通过', denied: '权限拦截', rejected: '权限拦截', degraded: '已降级', retry: '重试中' };
const LEVEL_META: Record<string, { label: string; color: string }> = {
  high: { label: '高', color: '#a3e635' }, medium: { label: '中', color: '#facc15' }, low: { label: '低', color: '#f87171' },
  高: { label: '高', color: '#a3e635' }, 中: { label: '中', color: '#facc15' }, 低: { label: '低', color: '#f87171' },
};
const SEV_META: Record<string, { label: string; color: string }> = {
  high: { label: '高严重度', color: '#f87171' }, medium: { label: '中严重度', color: '#facc15' }, low: { label: '低严重度', color: '#94a3b8' },
};

function AgentStrip({ trace, visibleCount, running }: { trace: TraceEvent[]; visibleCount: number; running: boolean }) {
  const visible = trace.slice(0, visibleCount);
  const doneAgents = new Set(visible.map((e) => e.agent));
  const activeAgent = running && visibleCount < trace.length ? trace[visibleCount]?.agent : null;
  return (
    <div className="flex flex-wrap gap-2 items-center justify-center py-2">
      {AGENT_FLOW.map((a, i) => {
        const isActive = activeAgent === a;
        const isDone = doneAgents.has(a) && !isActive;
        const color = a === 'Critic' ? '#f87171' : '#22d3ee';
        return (
          <div key={a} className="flex items-center gap-2">
            <motion.div animate={{ scale: isActive ? 1.12 : 1 }} className={isActive ? 'node-active' : ''}
              style={{ border: `2px solid ${isActive ? color : isDone ? '#a3e635' : '#334155'}`, background: isActive ? '#164e63' : isDone ? '#1a2e05' : '#0f172a', borderRadius: 999, padding: '6px 12px', textAlign: 'center', minWidth: 76 }}>
              <div className="text-xs font-bold text-slate-100">{a}</div>
              <div className="text-[10px] text-slate-400">{AGENT_LABELS[a] ?? ''}{isDone ? ' · 已完成' : isActive ? ' · 执行中' : ''}</div>
            </motion.div>
            {i < AGENT_FLOW.length - 1 && <span style={{ color: isDone ? '#a3e635' : '#334155' }}>→</span>}
          </div>
        );
      })}
    </div>
  );
}

function ConfidenceGauge({ result }: { result: AnalysisResult }) {
  const { confidence } = result;
  const level = LEVEL_META[confidence.level] ?? LEVEL_META.low;
  const pct = Math.round(confidence.score * 100);
  const r = 52; const c = 2 * Math.PI * r;
  const realComp = confidence.components.find((x) => x.key === 'real_share' || x.label.includes('真实'));
  return (
    <div className="card p-4">
      <h4 className="font-semibold mb-3">置信度（规则计算，非 LLM 自报）</h4>
      <div className="flex flex-wrap gap-4 items-center">
        <div className="relative" style={{ width: 140, height: 140 }}>
          <svg width="140" height="140" viewBox="0 0 140 140">
            <circle cx="70" cy="70" r={r} fill="none" stroke="#1e293b" strokeWidth="12" />
            <motion.circle cx="70" cy="70" r={r} fill="none" stroke={level.color} strokeWidth="12" strokeLinecap="round"
              strokeDasharray={c} initial={{ strokeDashoffset: c }} animate={{ strokeDashoffset: c * (1 - confidence.score) }} transition={{ duration: 1 }}
              transform="rotate(-90 70 70)" />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-3xl font-bold" style={{ color: level.color }}><NumberTicker value={pct} suffix="%" /></span>
            <span className="text-xs text-slate-400">分档：{level.label}</span>
          </div>
        </div>
        <div className="flex-1 space-y-2" style={{ minWidth: 220 }}>
          {confidence.components.map((comp) => (
            <div key={comp.key}>
              <div className="flex justify-between text-xs"><span className="text-slate-300">{comp.label}{comp.weight != null ? `（权重 ${Math.round(comp.weight * 100)}%）` : ''}</span><span style={{ color: comp.value < 0.3 ? '#f87171' : '#22d3ee' }}>{Math.round(comp.value * 100)}%</span></div>
              <ScoreBar value={comp.value} color={comp.value < 0.3 ? '#f87171' : comp.value < 0.6 ? '#facc15' : '#a3e635'} />
              {comp.note && <p className="text-[11px] text-slate-500 mt-0.5">{comp.note}</p>}
            </div>
          ))}
          {realComp && realComp.value < 0.5 && (
            <p className="text-xs font-semibold rounded-lg px-3 py-2" style={{ background: '#450a0a', border: '1px solid #7f1d1d', color: '#fca5a5' }}>
              诚实提示：真实数据占比仅 {Math.round(realComp.value * 100)}%，置信度如实压低——这正是 Critic 提出数据质量质疑的原因。补齐真实源（Shopme Key / 替代真实源）后重跑，置信度才会上升。
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

const pctText = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 1000) / 10}%`);
const latencyText = (ms: number | null | undefined) => (ms == null ? '—' : ms >= 1000 ? `${Math.round(ms / 100) / 10}s` : `${Math.round(ms)}ms`);

function MetricsBar({ metrics, isDemo }: { metrics: RunMetrics; isDemo: boolean }) {
  const hallColor = metrics.hallucination_rate == null ? '#94a3b8' : metrics.hallucination_rate > 0.3 ? '#f87171' : metrics.hallucination_rate > 0.15 ? '#facc15' : '#a3e635';
  const schemaColor = metrics.schema_fail_rate == null ? '#94a3b8' : metrics.schema_fail_rate > 0.1 ? '#f87171' : metrics.schema_fail_rate > 0.03 ? '#facc15' : '#a3e635';
  const items: { label: string; value: string; color: string; hint: string }[] = [
    { label: '运行状态', value: metrics.success ? '成功' : '失败', color: metrics.success ? '#a3e635' : '#f87171', hint: '本次分析是否完整产出' },
    { label: '幻觉率近似', value: pctText(metrics.hallucination_rate), color: hallColor, hint: '无引用断言占比（近似）' },
    { label: '延迟', value: latencyText(metrics.latency_ms), color: '#22d3ee', hint: metrics.latency_p95_ms != null ? `P50 ${latencyText(metrics.latency_p50_ms)} · P95 ${latencyText(metrics.latency_p95_ms)}` : '端到端耗时' },
    { label: '单次成本', value: metrics.cost_usd == null ? '—' : `$${metrics.cost_usd.toFixed(4)}`, color: '#22d3ee', hint: metrics.cost_usd === 0 ? '规则引擎记 0' : '模型调用成本' },
    { label: '结构校验失败率', value: pctText(metrics.schema_fail_rate), color: schemaColor, hint: 'Agent 输出 schema 校验' },
  ];
  return (
    <div className="card p-4">
      <div className="flex flex-wrap gap-2 items-center mb-3">
        <h4 className="font-semibold">运行指标</h4>
        {isDemo && <ProvenanceBadge kind="demo" />}
        <span className="text-xs text-slate-500">幻觉率为无引用断言占比的近似值，非语义级幻觉判定</span>
      </div>
      <div className="grid gap-3 grid-cols-2 md:grid-cols-5">
        {items.map((it) => (
          <div key={it.label} className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
            <div className="text-xs text-slate-400">{it.label}</div>
            <div className="mt-1 text-2xl font-bold" style={{ color: it.color }}>{it.value}</div>
            <div className="mt-1 text-[11px] text-slate-500">{it.hint}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function Precedents({ result }: { result: AnalysisResult }) {
  return (
    <div className="card p-4">
      <div className="flex flex-wrap gap-2 items-center mb-3">
        <h4 className="font-semibold">先例引用（案例记忆）</h4>
        {result.is_demo && <ProvenanceBadge kind="demo" />}
        <span className="text-xs text-slate-500">历史分析沉淀的案例记忆，本次检索命中的先例</span>
      </div>
      {result.precedents.length ? (
        <div className="space-y-2">
          {result.precedents.map((p) => (
            <div key={p.id} className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
              <div className="flex flex-wrap gap-2 items-center">
                <span className="badge" style={{ color: '#e879f9', borderColor: '#701a75' }}>{p.id}</span>
                <span className="text-sm font-medium text-slate-100">{p.question}</span>
              </div>
              <p className="mt-1 text-sm text-slate-300">{p.conclusion}</p>
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-slate-500">本次分析未引用先例（案例库暂无相似案例，或后端未返回 precedents）。</p>
      )}
    </div>
  );
}

function EvidenceRow({ ev, highlighted, onToggle, open }: { ev: AnalysisEvidence; highlighted: boolean; open: boolean; onToggle: () => void }) {
  const isReal = ev.provenance === 'real' && ev.url.startsWith('http');
  return (
    <div id={`evidence-${ev.id}`} className="rounded-xl p-3" style={{ background: '#020617', border: `1px solid ${highlighted ? '#22d3ee' : '#1e293b'}`, transition: 'border-color .3s' }}>
      <button className="w-full text-left" onClick={onToggle} aria-expanded={open}>
        <div className="flex flex-wrap gap-2 items-center">
          <span className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{ev.kind}</span>
          <span className="font-medium text-sm text-slate-100">{ev.title}</span>
          <ProvenanceBadge kind={ev.provenance} />
          <span className="ml-auto text-xs text-slate-500">{open ? '收起' : '展开'}</span>
        </div>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="mt-2 text-xs text-slate-400 space-y-1">
              <p>证据 id：<span className="text-slate-200">{ev.id}</span>{ev.value ? <> · 值：<span className="text-slate-200">{ev.value}</span></> : null}</p>
              <p>来源：{ev.source} · 平台：{ev.platform || '—'} · 抓取时间：{fmtTime(ev.fetched_at)}</p>
              {isReal
                ? <a className="inline-block font-semibold" style={{ color: '#22d3ee' }} href={ev.url} target="_blank" rel="noreferrer">打开原始来源 ↗</a>
                : <span className="text-slate-500">原始链接：{ev.provenance === 'real' ? '后端未提供' : '演示/回退条目无外链（真实条目可点外链核验）'}</span>}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export default function AnalysisStudio({ market }: { market: string }) {
  const [question, setQuestion] = useState('宠物智能喂食器现在入场晚不晚');
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [trace, setTrace] = useState<TraceEvent[]>([]);
  const [visibleCount, setVisibleCount] = useState(0);
  const [running, setRunning] = useState(false);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const [openEv, setOpenEv] = useState<string | null>(null);
  const [highlightEv, setHighlightEv] = useState<string | null>(null);
  const [followup, setFollowup] = useState('');
  const [followupBusy, setFollowupBusy] = useState(false);
  const [checkedActions, setCheckedActions] = useState<Set<number>>(new Set());
  const [transport, setTransport] = useState<'sse' | 'polling' | 'replay'>('replay');
  const [transportNote, setTransportNote] = useState('');
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const sseCloseRef = useRef<(() => void) | null>(null);

  const clearTimers = () => {
    timers.current.forEach(clearTimeout); timers.current = [];
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
    if (sseCloseRef.current) { sseCloseRef.current(); sseCloseRef.current = null; }
  };
  useEffect(() => clearTimers, []);

  const playTrace = useCallback((events: TraceEvent[], total: number, onDone: () => void) => {
    setTransport('replay'); setTransportNote(liveMode ? '轨迹回放' : '演示回放');
    setTrace(events); setVisibleCount(0); setRunning(true);
    events.forEach((_, i) => { timers.current.push(setTimeout(() => setVisibleCount(i + 1), 650 * (i + 1))); });
    timers.current.push(setTimeout(() => { setRunning(false); setVisibleCount(total); onDone(); }, 650 * events.length + 250));
  }, []);

  // SSE/轮询共用：按 seq（优先）或 id 去重合并，seq 升序
  const mergeEvents = useCallback((prev: TraceEvent[], incoming: TraceEvent[]): TraceEvent[] => {
    const map = new Map<string, TraceEvent>();
    for (const e of prev) map.set(e.seq != null ? `seq-${e.seq}` : e.id, e);
    for (const e of incoming) map.set(e.seq != null ? `seq-${e.seq}` : e.id, e);
    return [...map.values()].sort((a, b) => (a.seq != null && b.seq != null ? a.seq - b.seq : 0));
  }, []);

  const startPolling = useCallback((id: string) => {
    setTransport('polling');
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
    let tries = 0;
    pollRef.current = setInterval(() => {
      tries += 1;
      void (async () => {
        const [nr, nt] = await Promise.all([api.getAnalysis(id).catch(() => null), api.getTrace(id).catch(() => [] as TraceEvent[])]);
        if (nt.length) setTrace((prev) => { const merged = mergeEvents(prev, nt); setVisibleCount(merged.length); return merged; });
        if (nr) setResult(nr);
        if ((nr && nr.status !== 'running' && nr.status !== 'pending') || tries >= 90) { clearTimers(); setRunning(false); }
      })();
    }, 2000);
  }, [mergeEvents]);

  const start = useCallback(async (q: string) => {
    const query = q.trim();
    if (!query || loading) return;
    clearTimers();
    setLoading(true); setErr(''); setResult(null); setTrace([]); setVisibleCount(0); setCheckedActions(new Set());
    try {
      const r = await api.startAnalysis(query, market);
      setResult(r);
      const events = await api.getTrace(r.id).catch(() => [] as TraceEvent[]);
      const allEvents = events.length ? events : [];
      if (liveMode && (r.status === 'running' || r.status === 'pending')) {
        // v0.3 真实模式：优先 SSE 实时订阅，失败回退轮询；结果完成度仍以轮询确认
        setTrace(allEvents); setVisibleCount(allEvents.length); setRunning(true);
        setTransport('sse'); setTransportNote('SSE 实时订阅中');
        sseCloseRef.current = subscribeAnalysisEvents(r.id, {
          onEvent: (ev) => setTrace((prev) => { const merged = mergeEvents(prev, [ev]); setVisibleCount(merged.length); return merged; }),
          onOpen: () => setTransportNote('SSE 已连接，轨迹实时推送'),
          onFallback: (reason) => {
            if (sseCloseRef.current) { sseCloseRef.current(); sseCloseRef.current = null; }
            setTransportNote(`SSE 不可用（${reason}），已回退轮询`);
            startPolling(r.id);
          },
        });
        let tries = 0;
        pollRef.current = setInterval(() => {
          tries += 1;
          void (async () => {
            const nr = await api.getAnalysis(r.id).catch(() => null);
            if (nr) setResult(nr);
            if ((nr && nr.status !== 'running' && nr.status !== 'pending') || tries >= 90) {
              const nt = await api.getTrace(r.id).catch(() => [] as TraceEvent[]);
              if (nt.length) setTrace((prev) => { const merged = mergeEvents(prev, nt); setVisibleCount(merged.length); return merged; });
              clearTimers(); setRunning(false);
            }
          })();
        }, 3000);
      } else {
        playTrace(allEvents, allEvents.length, () => undefined);
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : '分析启动失败');
    }
    setLoading(false);
  }, [loading, market, playTrace, mergeEvents, startPolling]);

  useEffect(() => { void start('宠物智能喂食器现在入场晚不晚'); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const doFollowup = async () => {
    if (!result || !followup.trim() || followupBusy) return;
    setFollowupBusy(true); setErr('');
    try {
      const { result: nr, trace: nt } = await api.followupAnalysis(result.id, followup.trim(), result);
      setResult(nr);
      const prev = trace.length;
      setTrace(nt);
      setRunning(true);
      nt.slice(prev).forEach((_, i) => { timers.current.push(setTimeout(() => setVisibleCount(prev + i + 1), 600 * (i + 1))); });
      timers.current.push(setTimeout(() => { setRunning(false); setVisibleCount(nt.length); }, 600 * Math.max(1, nt.length - prev) + 200));
      setFollowup('');
    } catch (e) { setErr(e instanceof Error ? e.message : '追问失败'); }
    setFollowupBusy(false);
  };

  const jumpToEvidence = (id: string) => {
    setOpenEv(id); setHighlightEv(id);
    document.getElementById(`evidence-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setTimeout(() => setHighlightEv(null), 2200);
  };

  const sens = result?.sensitivity;
  const sensData = useMemo(() => sens?.series ?? [], [sens]);
  const breakevenPoint = useMemo(() => {
    if (!sens || sens.breakeven_price == null || !sensData.length) return null;
    const nearest = sensData.reduce((a, b) => (Math.abs(b.price - sens.breakeven_price!) < Math.abs(a.price - sens.breakeven_price!) ? b : a));
    return { price: sens.breakeven_price, unit_profit: nearest.unit_profit };
  }, [sens, sensData]);
  const unresolvedCritic = result?.critic.filter((c) => !c.resolved) ?? [];
  const reportReady = result && !running && visibleCount >= trace.length;

  return (
    <div className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 items-center">
          <h3 className="text-lg font-bold">分析现场</h3>
          <span className="text-xs text-slate-400">观察多 Agent 团队按调查计划取证、质疑与合成结论的全过程</span>
          {result && <span className="ml-auto flex gap-2 items-center"><ProvenanceBadge kind={result.is_demo ? 'demo' : 'real'} /><span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>补查轮次 {result.rounds}/2</span></span>}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <input className="input" style={{ flex: '1 1 280px' }} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="提出分析问题，如：宠物智能喂食器现在入场晚不晚" onKeyDown={(e) => { if (e.key === 'Enter') void start(question); }} aria-label="分析问题" />
          <button className="btn btn-primary" disabled={loading || running} onClick={() => void start(question)}>{loading ? '启动中…' : running ? '分析进行中…' : '开始深度分析'}</button>
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          {EXAMPLES.map((ex) => <button key={ex} className="chip" onClick={() => { setQuestion(ex); void start(ex); }}>{ex}</button>)}
        </div>
        <AgentStrip trace={trace} visibleCount={visibleCount} running={running} />
      </div>

      {!liveMode && <DemoBanner text="演示模式：内置完整分析样本（轨迹回放 + 运行指标样本 + 先例样本，全程标注演示）；连接后端后将经 SSE 实时推送并按真实证据重跑" />}
      {err && <ErrorState text={`分析失败：${err}`} onRetry={() => void start(question)} />}
      {loading && !result && <Skeleton rows={3} label="正在生成调查计划并取证…" />}

      {result && (
        <>
          <div className="card p-4">
            <h4 className="font-semibold mb-2">调查计划（Supervisor）</h4>
            {result.plan.evidence_standard && <p className="text-xs text-slate-400 mb-2">证据标准：{result.plan.evidence_standard}</p>}
            <div className="grid gap-3 md:grid-cols-2">
              {result.plan.sub_questions.map((s, i) => (
                <motion.div key={i} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.08 }} className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
                  <p className="text-sm font-medium text-slate-100">子问题 {i + 1}：{s.question}</p>
                  <div className="mt-2 flex flex-wrap gap-1">{s.evidence_kinds.map((k) => <span key={k} className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{k}</span>)}{s.sources.map((src) => <span key={src} className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>{src}</span>)}</div>
                  {s.standard && <p className="mt-2 text-xs text-slate-400">证据标准：{s.standard}</p>}
                </motion.div>
              ))}
            </div>
            {result.plan.stop_conditions.length > 0 && <p className="mt-3 text-xs text-slate-500">停止条件：{result.plan.stop_conditions.join('；')}</p>}
          </div>

          {result.metrics ? <MetricsBar metrics={result.metrics} isDemo={result.is_demo} /> : running ? (
            <div className="card p-4 text-sm text-slate-400">运行指标（成功 / 幻觉率近似 / 延迟 / 成本 / 校验失败率）将在分析完成后生成。</div>
          ) : reportReady ? (
            <div className="card p-4 text-sm text-slate-400">后端未返回运行指标（v0.3 契约 metrics 缺失），此处不伪造数字；后端补齐后将自动显示。</div>
          ) : null}

          <div className="card p-4">
            <h4 className="font-semibold mb-3">推理轨迹 {running && <span className="text-xs" style={{ color: '#22d3ee' }}>实时呈现中（{visibleCount}/{trace.length}）</span>}</h4>
            <div className="flex flex-wrap gap-2 items-center mb-3">
              <span className="badge" style={{ color: transport === 'sse' ? '#a3e635' : transport === 'polling' ? '#facc15' : '#94a3b8', borderColor: '#334155' }}>
                {transport === 'sse' ? 'SSE 实时' : transport === 'polling' ? '轮询回退' : liveMode ? '轨迹回放' : '演示回放'}
              </span>
              {transportNote && <span className="text-xs text-slate-500">{transportNote}</span>}
              {(result.executor || result.model) && <span className="text-xs text-slate-500">执行器：{result.executor ?? '—'}{result.model ? ` · 模型：${result.model}` : ''}</span>}
            </div>
            <div className="trace-line space-y-3 pl-8">
              <AnimatePresence>
                {trace.slice(0, visibleCount).map((ev) => {
                  const meta = EVENT_META[ev.type] ?? { label: ev.type, color: '#94a3b8' };
                  const isCritic = ev.type === 'critic_challenge';
                  const isAudit = ev.type === 'tool_audit';
                  const auditBad = isAudit && (ev.audit_decision === 'denied' || ev.audit_decision === 'rejected');
                  return (
                    <motion.div key={ev.seq != null ? `seq-${ev.seq}` : ev.id} initial={{ opacity: 0, x: -10 }} animate={{ opacity: 1, x: 0 }} className="relative">
                      <span className="absolute rounded-full" style={{ left: -26, top: 6, width: 12, height: 12, background: meta.color, boxShadow: `0 0 8px ${meta.color}` }} />
                      <div className="rounded-xl p-3" style={isCritic || auditBad ? { background: '#450a0a', border: '1px solid #ef4444' } : isAudit ? { background: '#431407', border: '1px solid #7c2d12' } : { background: '#020617', border: '1px solid #1e293b' }}>
                        <div className="flex flex-wrap gap-2 items-center">
                          <span className="badge" style={{ color: meta.color, borderColor: meta.color }}>{meta.label}</span>
                          <span className="font-semibold text-sm" style={{ color: meta.color }}>{ev.agent}（{AGENT_LABELS[ev.agent] ?? ''}）</span>
                          <span className="text-sm text-slate-100">{ev.title}</span>
                          {ev.skill_name && <span className="badge" style={{ color: '#38bdf8', borderColor: '#075985', background: '#082f49' }}>Skill：{ev.skill_name}{ev.skill_version ? ` v${ev.skill_version}` : ''}</span>}
                          {isAudit && ev.audit_decision && <span className="badge" style={{ color: auditBad ? '#fca5a5' : ev.degraded ? '#facc15' : '#a3e635', borderColor: '#334155' }}>{AUDIT_LABEL[ev.audit_decision] ?? ev.audit_decision}</span>}
                          {isAudit && ev.retries != null && ev.retries > 0 && <span className="badge" style={{ color: '#fb923c', borderColor: '#7c2d12' }}>重试 {ev.retries} 次</span>}
                          {ev.tool && !isAudit && <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>{ev.tool}</span>}
                          {ev.round != null && <span className="badge" style={{ color: '#e879f9', borderColor: '#701a75' }}>第 {ev.round} 轮</span>}
                          {ev.seq != null && <span className="text-xs text-slate-600">#{ev.seq}</span>}
                          {ev.duration_ms != null && <span className="text-xs text-slate-500">{ev.duration_ms}ms</span>}
                          {ev.ts && <span className="text-xs text-slate-500">{fmtTime(ev.ts)}</span>}
                        </div>
                        {ev.detail && <p className="mt-1 text-sm text-slate-300">{ev.detail}</p>}
                      </div>
                    </motion.div>
                  );
                })}
              </AnimatePresence>
              {trace.length === 0 && <p className="text-sm text-slate-500">暂无轨迹事件</p>}
            </div>
          </div>

          {reportReady && (
            <>
              <div className="grid gap-4 lg:grid-cols-3">
                {result.experts.map((ex) => (
                  <motion.div key={ex.expert} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="card p-4">
                    <h4 className="font-semibold" style={{ color: '#a3e635' }}>{ex.expert}（{AGENT_LABELS[ex.expert] ?? '专家'}）结论</h4>
                    <p className="mt-2 text-sm text-slate-200">{ex.summary}</p>
                  </motion.div>
                ))}
              </div>

              <div className="card p-4" style={{ borderColor: '#164e63' }}>
                <h4 className="font-semibold mb-2">分析报告</h4>
                <p className="text-sm text-slate-100 leading-relaxed">{result.conclusion || '后端未返回结论文本，请查看下方断言与证据链。'}</p>
                <div className="mt-4 space-y-2">
                  {result.claims.map((c, i) => (
                    <div key={i} className="rounded-xl p-3" style={{ background: '#020617', border: `1px solid ${c.speculative ? '#713f12' : '#1e293b'}` }}>
                      <div className="flex flex-wrap gap-2 items-center">
                        {c.expert && <span className="badge" style={{ color: '#a3e635', borderColor: '#365314' }}>{c.expert}</span>}
                        {c.speculative && <span className="badge" style={{ color: '#facc15', borderColor: '#713f12', background: '#422006' }}>推测（无证据）</span>}
                        <span className="text-sm text-slate-100">{c.text}</span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1 items-center">
                        <span className="text-xs text-slate-500">证据：</span>
                        {c.evidence_ids.length ? c.evidence_ids.map((id) => <button key={id} className="chip" style={{ padding: '2px 10px', fontSize: 11 }} onClick={() => jumpToEvidence(id)}>{id}</button>) : <span className="text-xs" style={{ color: '#facc15' }}>无引用——护栏已降级，不计入置信度证据量</span>}
                      </div>
                      {c.confidence_note && <p className="mt-1 text-xs text-slate-500">{c.confidence_note}</p>}
                    </div>
                  ))}
                </div>
              </div>

              <Precedents result={result} />

              <ConfidenceGauge result={result} />

              <div className="card p-4">
                <h4 className="font-semibold mb-3">证据链（{result.evidence.length} 条）</h4>
                <div className="space-y-2">
                  {result.evidence.map((ev) => <EvidenceRow key={ev.id} ev={ev} highlighted={highlightEv === ev.id} open={openEv === ev.id} onToggle={() => setOpenEv(openEv === ev.id ? null : ev.id)} />)}
                  {result.evidence.length === 0 && <p className="text-sm text-slate-500">暂无证据条目</p>}
                </div>
              </div>

              <div className="card p-4" style={{ borderColor: '#7f1d1d' }}>
                <h4 className="font-semibold mb-3" style={{ color: '#fca5a5' }}>Critic 质疑与反方证据</h4>
                <div className="space-y-2">
                  {result.critic.map((c, i) => {
                    const sev = SEV_META[c.severity] ?? SEV_META.medium;
                    return (
                      <div key={i} className="rounded-xl p-3" style={{ background: c.resolved ? '#020617' : '#450a0a', border: `1px solid ${c.resolved ? '#1e293b' : '#ef4444'}` }}>
                        <div className="flex flex-wrap gap-2 items-center">
                          <span className="badge" style={{ color: sev.color, borderColor: sev.color }}>{sev.label}</span>
                          <span className="badge" style={{ color: '#fca5a5', borderColor: '#7f1d1d' }}>{c.issue_type}</span>
                          <span className="badge" style={{ color: c.resolved ? '#a3e635' : '#f87171', borderColor: '#334155' }}>{c.resolved ? '已解决' : '未决'}</span>
                          <span className="text-sm text-slate-200">针对：{c.target_claim}</span>
                        </div>
                        <p className="mt-1 text-sm text-slate-300">{c.detail}</p>
                        {c.suggested_evidence && <p className="mt-1 text-xs text-slate-500">建议补证：{c.suggested_evidence}</p>}
                      </div>
                    );
                  })}
                </div>
                {result.counter_evidence.length > 0 && (
                  <>
                    <h5 className="mt-4 mb-2 text-sm font-semibold text-slate-200">反方证据条目</h5>
                    <div className="space-y-2">{result.counter_evidence.map((ev) => <EvidenceRow key={ev.id} ev={ev} highlighted={highlightEv === ev.id} open={openEv === ev.id} onToggle={() => setOpenEv(openEv === ev.id ? null : ev.id)} />)}</div>
                  </>
                )}
                {unresolvedCritic.length > 0 && <p className="mt-3 text-xs" style={{ color: '#fca5a5' }}>未决质疑 {unresolvedCritic.length} 条已如实保留在报告中，并扣减置信度；补齐真实证据后重跑可消除。</p>}
              </div>

              {sens && sensData.length > 0 && (
                <div className="card p-4">
                  <h4 className="font-semibold mb-2">敏感度分析（利润模型区间扫描）</h4>
                  <p className="text-xs text-slate-400 mb-2">售价—单件利润曲线，盈亏平衡售价 {sens.breakeven_price != null ? `¥${sens.breakeven_price}` : '—'}（红点标记）；货源价为 1688 工厂价口径，未含运费税费时请结合下一步询价校准。</p>
                  <ResponsiveContainer width="100%" height={260}>
                    <LineChart data={sensData} margin={{ top: 8, right: 16, left: -8, bottom: 0 }}>
                      <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                      <XAxis dataKey="price" tick={{ fill: '#94a3b8', fontSize: 11 }} label={{ value: '售价 ¥', fill: '#64748b', fontSize: 11, position: 'insideBottomRight' }} />
                      <YAxis tick={{ fill: '#94a3b8', fontSize: 11 }} label={{ value: '单件利润 ¥', fill: '#64748b', fontSize: 11, angle: -90, position: 'insideLeft' }} />
                      <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', color: '#e2e8f0' }} formatter={(v) => [`¥${v ?? 0}`, '单件利润']} labelFormatter={(l) => `售价 ¥${l}`} />
                      <ReferenceLine y={0} stroke="#ef4444" strokeDasharray="4 4" />
                      {sens.breakeven_price != null && <ReferenceLine x={sens.breakeven_price} stroke="#facc15" strokeDasharray="4 4" label={{ value: `盈亏平衡 ¥${sens.breakeven_price}`, fill: '#facc15', fontSize: 11 }} />}
                      <Line type="monotone" dataKey="unit_profit" name="单件利润" stroke="#22d3ee" strokeWidth={2.5} dot={{ r: 3 }} />
                      {breakevenPoint && <ReferenceDot x={breakevenPoint.price} y={0} r={6} fill="#ef4444" stroke="#fecaca" />}
                    </LineChart>
                  </ResponsiveContainer>
                  {sens.extra_series && sens.extra_series.length > 0 && (
                    <div className="mt-3 grid gap-3 md:grid-cols-2">
                      {sens.extra_series.map((s) => (
                        <div key={s.variable} className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
                          <p className="text-xs font-semibold text-slate-200">{s.label}敏感度（售价固定时）</p>
                          <p className="mt-1 text-xs text-slate-400">{s.points.map((p) => `${Math.round(p.x * 100)}%→¥${p.unit_profit}`).join(' · ')}</p>
                          {s.breakeven_x != null && <p className="mt-1 text-xs" style={{ color: '#facc15' }}>盈亏平衡{s.label}约 {Math.round(s.breakeven_x * 100)}%</p>}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              <div className="card p-4">
                <h4 className="font-semibold mb-3">下一步行动清单</h4>
                <div className="space-y-2">
                  {result.next_actions.map((a, i) => (
                    <label key={i} className="flex gap-2 items-start rounded-xl p-3 cursor-pointer" style={{ background: '#020617', border: '1px solid #1e293b' }}>
                      <input type="checkbox" className="mt-1" checked={checkedActions.has(i)} onChange={() => setCheckedActions((prev) => { const n = new Set(prev); if (n.has(i)) n.delete(i); else n.add(i); return n; })} />
                      <span className="text-sm" style={{ color: checkedActions.has(i) ? '#64748b' : '#e2e8f0', textDecoration: checkedActions.has(i) ? 'line-through' : 'none' }}>{a}</span>
                    </label>
                  ))}
                  {result.next_actions.length === 0 && <p className="text-sm text-slate-500">暂无下一步建议</p>}
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  <input className="input" style={{ flex: '1 1 260px' }} value={followup} onChange={(e) => setFollowup(e.target.value)} placeholder="追问：如「如果广告率涨到 20% 还成立吗？」" onKeyDown={(e) => { if (e.key === 'Enter') void doFollowup(); }} aria-label="追问输入" />
                  <button className="btn btn-primary" disabled={followupBusy || !followup.trim()} onClick={() => void doFollowup()}>{followupBusy ? '追问分析中…' : '追问'}</button>
                </div>
              </div>
            </>
          )}
          {result && !reportReady && <Skeleton rows={2} label="Agent 团队分析中，报告将在轨迹完成后呈现…" />}
        </>
      )}
    </div>
  );
}
