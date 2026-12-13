import type { Health, Summary, Hotspot, Brand, BrandDetail, Candidate, ProfitInput, ProfitResult, Ticket, Sla, TriageResult, SourceItem, TeamRun, RunListItem, Scores, AnalysisResult, TraceEvent, PipelineRun, Playbook, EvalReport, EvalTrendPoint, AutomationLog, EvolutionProposal } from './types';
import { normalizeAnalysis, normalizeTrace, normalizeTraceEvent, normalizePipeline, normalizePlaybook, normalizeEvalReport, normalizeEvalTrends, normalizeAutomationLogs, normalizeProposals, normalizeTeamRun, normalizeConnectorStatus } from './types';
import type { ConnectorStatus } from './types';
import { demoHotspots, demoBrands, demoBrandDetail, demoTrend, demoCandidates, demoTickets, demoTriage, demoSources, demoTeamRun, demoDailyReport, calcProfit, demoAnalysis, demoTrace, demoFollowupTrace, createDemoPipeline, getDemoPipeline, advanceDemoPipeline, approveDemoPipeline, exportDemoPipeline, demoPlaybooks, demoImportPlaybook, demoEvalReport, demoEvalTrends, demoAutomationLogs, demoProposals, decideDemoProposal, demoConnectorStatus } from './demoData';

let lastDemoQuestion = '';
export type SelectionDataStatus = 'real' | 'needs_key_fallback' | 'unreachable_fallback' | 'demo';
export interface SelectionSearchResult { candidates: Candidate[]; data_status: SelectionDataStatus; fallback_demo: boolean; notice: string; sample_count: number; }

const BASE: string = (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE ?? 'http://localhost:8000';
export const API_BASE = BASE;
export let liveMode = false;
export let healthInfo: Health | null = null;

async function req<T>(path: string, init?: RequestInit, timeoutMs = 8000): Promise<T> {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(`${BASE}${path}`, { ...init, signal: ctrl.signal, headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) } });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return (await r.json()) as T;
  } finally { clearTimeout(t); }
}

async function reqText(path: string, timeoutMs = 15000): Promise<string> {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(`${BASE}${path}`, { signal: ctrl.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const ct = r.headers.get('content-type') ?? '';
    if (ct.includes('application/json')) {
      const j = (await r.json()) as { markdown?: string; content?: string };
      return j.markdown ?? j.content ?? JSON.stringify(j, null, 2);
    }
    return await r.text();
  } finally { clearTimeout(t); }
}

export async function probeHealth(): Promise<boolean> {
  try { healthInfo = await req<Health>('/api/health', undefined, 2000); liveMode = true; }
  catch { liveMode = false; healthInfo = null; }
  return liveMode;
}

const mf = (m: string) => (m === 'both' ? '' : m);

export const api = {
  async summary(market: string): Promise<Summary> {
    if (liveMode) return req(`/api/dashboard/summary?market=${mf(market)}`);
    const hs = demoHotspots.filter((h) => market === 'both' || h.market === market);
    const bs = demoBrands.filter((b) => market === 'both' || b.market === market);
    const cands = demoCandidates('', market);
    return { kpis: { hotspot_count: hs.length, brand_count: bs.length, avg_velocity: Math.round((hs.reduce((s, h) => s + h.velocity, 0) / Math.max(1, hs.length)) * 10) / 10, pending_tickets: demoTickets.filter((t) => t.status === 'pending_approval').length, go_candidates: cands.filter((c) => c.verdict === 'go').length }, trend_series: demoTrend, top_hotspots: [...hs].sort((a, b) => b.heat - a.heat).slice(0, 6), engine_mode: 'rules', is_demo: true };
  },
  async hotspots(market: string, page = 1, pageSize = 50): Promise<{ items: Hotspot[]; total: number; page: number; page_size: number }> {
    if (liveMode) return req(`/api/hotspots?market=${mf(market)}&page=${page}&page_size=${pageSize}`);
    const items = demoHotspots.filter((h) => market === 'both' || h.market === market);
    return { items, total: items.length, page, page_size: pageSize };
  },
  async brands(market: string): Promise<{ items: Brand[]; total: number }> {
    if (liveMode) return req(`/api/brands?market=${mf(market)}`);
    const items = demoBrands.filter((b) => market === 'both' || b.market === market);
    return { items, total: items.length };
  },
  async brandDetail(name: string): Promise<BrandDetail> {
    if (liveMode) return req(`/api/brands/${encodeURIComponent(name)}`);
    return demoBrandDetail(name);
  },
  async analyze(keyword: string, market: string, budget: number, weights?: Partial<Scores>): Promise<{ candidates: Candidate[]; weights_used: Scores }> {
    if (liveMode) return req('/api/selection/analyze', { method: 'POST', body: JSON.stringify({ keyword, market, budget_cny: budget, weights }) });
    return { candidates: demoCandidates(keyword, market, weights), weights_used: { demand: 0.25, competition: 0.2, margin: 0.25, trend: 0.15, risk: 0.15, ...(weights ?? {}) } };
  },
  async profit(p: ProfitInput): Promise<ProfitResult> {
    if (liveMode) { try { return await req('/api/selection/profit', { method: 'POST', body: JSON.stringify(p) }); } catch { return calcProfit(p); } }
    return calcProfit(p);
  },
  async tickets(): Promise<{ items: Ticket[]; sla: Sla }> {
    if (liveMode) return req('/api/support/tickets');
    const done = demoTickets.filter((t) => t.first_response_minutes != null);
    return { items: demoTickets, sla: { avg_first_response_minutes: Math.round(done.reduce((s, t) => s + (t.first_response_minutes ?? 0), 0) / Math.max(1, done.length)), timeout_count: demoTickets.filter((t) => (t.first_response_minutes ?? 0) > 30).length, total: demoTickets.length } };
  },
  async triage(text: string): Promise<TriageResult> {
    if (liveMode) return req('/api/support/triage', { method: 'POST', body: JSON.stringify({ text }) });
    return demoTriage(text);
  },
  async approveTicket(id: string, approver: string, ok: boolean): Promise<unknown> {
    if (liveMode) return req(`/api/support/tickets/${id}/${ok ? 'approve' : 'reject'}`, { method: 'POST', body: JSON.stringify({ approver }) });
    const t = demoTickets.find((x) => x.id === id);
    if (t) { t.status = ok ? 'approved' : 'rejected'; t.approved_by = approver; t.approved_at = new Date().toISOString(); }
    return { ok: true };
  },
  async sources(): Promise<{ items: SourceItem[] }> {
    if (liveMode) return req('/api/sources');
    return { items: demoSources };
  },
  async connectorsStatus(): Promise<ConnectorStatus> {
    if (liveMode) return normalizeConnectorStatus(await req('/api/connectors/status'));
    return demoConnectorStatus;
  },
  async importSource(sourceName: string, records: unknown): Promise<{ imported: number; errors: string[] }> {
    if (liveMode) return req('/api/sources/import', { method: 'POST', body: JSON.stringify({ source_name: sourceName, records }) });
    throw new Error('演示模式下导入需要连接后端');
  },
  async refreshSources(): Promise<{ results: { source: string; ok: boolean; count: number; error: string | null }[] }> {
    if (liveMode) return req('/api/sources/refresh', { method: 'POST', body: '{}' });
    return { results: demoSources.filter((s) => s.tier === 'A').map((s) => ({ source: s.name, ok: true, count: 12, error: null })) };
  },
  async runTeam(goal: string, market: string): Promise<TeamRun> {
    if (liveMode) return normalizeTeamRun(await req('/api/team/run', { method: 'POST', body: JSON.stringify({ goal, market }) }, 120000));
    return demoTeamRun(goal, market);
  },
  async resumeRun(id: string, decision: 'approve' | 'reject'): Promise<unknown> {
    if (liveMode) return req(`/api/team/runs/${id}/resume`, { method: 'POST', body: JSON.stringify({ decision }) });
    return { ok: true, decision };
  },
  async runs(): Promise<{ items: RunListItem[]; total: number }> {
    if (liveMode) return req('/api/team/runs');
    return { items: localRuns.map((r) => ({ run_id: r.run_id, goal: r.goal, status: r.status, created_at: r.created_at, engine_mode: r.engine_mode })), total: localRuns.length };
  },
  async runDetail(id: string): Promise<TeamRun> {
    if (liveMode) return normalizeTeamRun(await req(`/api/team/runs/${id}`));
    const r = localRuns.find((x) => x.run_id === id);
    if (!r) throw new Error('运行记录不存在');
    return r;
  },
  async dailyReport(): Promise<{ date: string; markdown: string }> {
    if (liveMode) return req('/api/reports/daily');
    return { date: new Date().toISOString().slice(0, 10), markdown: demoDailyReport() };
  },

  // ---- v0.2 选品真实搜索（data_status 契约） ----
  async selectionSearch(keyword: string, market: string, budget = 10000): Promise<SelectionSearchResult> {
    if (liveMode) {
      try {
        const raw = await req<Record<string, unknown>>('/api/selection/search', { method: 'POST', body: JSON.stringify({ keyword, market, budget_cny: budget }) }, 60000);
        const candidates = (Array.isArray(raw.candidates) ? raw.candidates : Array.isArray(raw.items) ? raw.items : []) as Candidate[];
        const ds = (raw.data_status as string) ?? (raw.fallback_demo ? 'unreachable_fallback' : candidates.some((c) => !c.is_demo) ? 'real' : 'needs_key_fallback');
        const data_status: SelectionDataStatus = ds === 'real' || ds === 'needs_key_fallback' || ds === 'unreachable_fallback' ? ds : 'needs_key_fallback';
        const fallback_demo = Boolean(raw.fallback_demo) || data_status !== 'real';
        const notice = data_status === 'real' ? '真实商品数据（Shopme/真实源）' : data_status === 'needs_key_fallback' ? 'Shopme 待 Key，当前为演示数据' : '真实源不可达，已回退演示数据';
        return { candidates, data_status, fallback_demo, notice, sample_count: typeof raw.sample_count === 'number' ? raw.sample_count : candidates.length };
      } catch (e) {
        if (e instanceof Error && e.message.includes('404')) {
          const r = await api.analyze(keyword, market, budget);
          const hasReal = r.candidates.some((c) => !c.is_demo);
          return { candidates: r.candidates, data_status: hasReal ? 'real' : 'needs_key_fallback', fallback_demo: !hasReal, notice: hasReal ? '真实商品数据' : 'Shopme 待 Key，当前为演示数据', sample_count: r.candidates.length };
        }
        throw e;
      }
    }
    const candidates = demoCandidates(keyword, market);
    return { candidates, data_status: 'needs_key_fallback', fallback_demo: true, notice: '演示模式：Shopme 待 Key，当前为演示数据', sample_count: candidates.length };
  },

  // ---- v0.2 深度分析 ----
  async startAnalysis(question: string, market: string): Promise<AnalysisResult> {
    if (liveMode) {
      const raw = await req<Record<string, unknown>>('/api/analysis/start', { method: 'POST', body: JSON.stringify({ question, market }) }, 180000);
      const result = normalizeAnalysis(raw, question);
      // start 可能只返回 id/状态：补拉详情
      if (!result.claims.length && result.id) {
        try { return normalizeAnalysis(await req(`/api/analysis/${result.id}`), question); } catch { return result; }
      }
      return result;
    }
    lastDemoQuestion = question;
    return demoAnalysis(question);
  },
  async getAnalysis(id: string): Promise<AnalysisResult> {
    if (liveMode) return normalizeAnalysis(await req(`/api/analysis/${id}`));
    return demoAnalysis(lastDemoQuestion);
  },
  async getTrace(id: string): Promise<TraceEvent[]> {
    if (liveMode) return normalizeTrace(await req(`/api/analysis/${id}/trace`));
    return demoTrace(lastDemoQuestion);
  },
  async followupAnalysis(id: string, question: string, current: AnalysisResult): Promise<{ result: AnalysisResult; trace: TraceEvent[] }> {
    if (liveMode) {
      const raw = await req<Record<string, unknown>>(`/api/analysis/${id}/followup`, { method: 'POST', body: JSON.stringify({ question }) }, 180000);
      const result = normalizeAnalysis(raw, current.question);
      const trace = await api.getTrace(id).catch(() => [] as TraceEvent[]);
      return { result: result.claims.length ? result : current, trace };
    }
    const round = current.rounds + 1;
    const result: AnalysisResult = {
      ...current, rounds: round,
      claims: [...current.claims, { text: `追问「${question}」：基于现有证据链，结论方向不变；演示数据局限下不做更强断言，待真实样本补齐后复核。`, evidence_ids: current.evidence.slice(0, 2).map((e) => e.id), confidence_note: '追问答复复用主报告证据，置信度不因追问上调', expert: 'Reporter' }],
    };
    return { result, trace: [...demoTrace(current.question), ...demoFollowupTrace(question, round)] };
  },

  // ---- v0.2 决策链 ----
  async startPipeline(category: string, market: string, budget: number): Promise<PipelineRun> {
    if (liveMode) return normalizePipeline(await req('/api/pipeline/start', { method: 'POST', body: JSON.stringify({ category, market, budget_cny: budget }) }, 180000));
    return createDemoPipeline(category, market, budget);
  },
  async getPipeline(id: string): Promise<PipelineRun> {
    if (liveMode) return normalizePipeline(await req(`/api/pipeline/${id}`));
    return getDemoPipeline(id);
  },
  async advancePipeline(id: string): Promise<PipelineRun> {
    if (liveMode) return normalizePipeline(await req(`/api/pipeline/${id}/advance`, { method: 'POST', body: '{}' }, 180000));
    return advanceDemoPipeline(id);
  },
  async approvePipeline(id: string, gateKey: string, ok: boolean, reason: string): Promise<PipelineRun> {
    if (liveMode) return normalizePipeline(await req(`/api/pipeline/${id}/approve`, { method: 'POST', body: JSON.stringify({ gate: gateKey, gate_key: gateKey, decision: ok ? 'approve' : 'reject', approved: ok, reason }) }, 60000));
    return approveDemoPipeline(id, gateKey, ok, reason);
  },
  async exportPipeline(id: string): Promise<string> {
    if (liveMode) return reqText(`/api/pipeline/${id}/export`);
    return exportDemoPipeline(id);
  },

  // ---- v0.2 知识库 ----
  async playbooks(q: string, scene: string, market: string): Promise<{ items: Playbook[]; total: number }> {
    if (liveMode) {
      const qs = new URLSearchParams();
      if (q) qs.set('q', q);
      if (scene && scene !== '全部') qs.set('scene', scene);
      if (market && market !== 'both') qs.set('market', market);
      const raw = await req<Record<string, unknown>>(`/api/knowledge/playbooks?${qs.toString()}`);
      const list = (Array.isArray(raw.items) ? raw.items : Array.isArray(raw) ? raw : []) as unknown[];
      const items = list.map((p, i) => normalizePlaybook(p, i));
      return { items, total: typeof raw.total === 'number' ? raw.total : items.length };
    }
    const items = demoPlaybooks.filter((p) => (!q || p.title.includes(q) || p.steps.join('').includes(q)) && (scene === '全部' || p.scene === scene) && (market === 'both' || p.market === market || p.market === 'both'));
    return { items, total: items.length };
  },
  async importPlaybook(input: { url?: string; text?: string; title?: string; scene: string; market: string }): Promise<Playbook> {
    if (liveMode) return normalizePlaybook(await req('/api/knowledge/import', { method: 'POST', body: JSON.stringify(input) }, 60000));
    return demoImportPlaybook(input);
  },

  // ---- v0.2 数据源单源刷新 ----
  async refreshSource(id: string): Promise<{ ok: boolean; count: number; error: string | null }> {
    if (liveMode) {
      try { return await req(`/api/sources/${encodeURIComponent(id)}/refresh`, { method: 'POST', body: '{}' }, 30000); }
      catch (e) {
        if (e instanceof Error && e.message.includes('404')) {
          const r = await api.refreshSources();
          const hit = r.results[0];
          return hit ? { ok: hit.ok, count: hit.count, error: hit.error } : { ok: false, count: 0, error: '后端未返回刷新结果' };
        }
        throw e;
      }
    }
    const s = demoSources.find((x) => x.id === id);
    if (s && s.health_status === 'connected') { s.last_success_at = new Date().toISOString(); s.last_checked = s.last_success_at; s.last_count = (s.last_count ?? 0) + 3; return { ok: true, count: s.last_count, error: null }; }
    return { ok: false, count: 0, error: s?.health_status === 'needs_key' ? '待 Key：配置后自动启用' : '未配置' };
  },

  // ---- v0.3 评估（后端未就绪时真实模式抛错，由页面错误态承接，不伪造） ----
  async evalReport(): Promise<EvalReport> {
    if (liveMode) return normalizeEvalReport(await req('/api/eval/report', undefined, 30000));
    return demoEvalReport();
  },
  async evalTrends(): Promise<EvalTrendPoint[]> {
    if (liveMode) return normalizeEvalTrends(await req('/api/eval/trends', undefined, 30000));
    return demoEvalTrends();
  },

  // ---- v0.3 自动化 ----
  async automationLogs(): Promise<AutomationLog[]> {
    if (liveMode) return normalizeAutomationLogs(await req('/api/automation/logs', undefined, 30000));
    return structuredClone(demoAutomationLogs);
  },
  async automationProposals(): Promise<EvolutionProposal[]> {
    if (liveMode) return normalizeProposals(await req('/api/automation/proposals', undefined, 30000));
    return structuredClone(demoProposals);
  },
  async decideProposal(id: string, decision: 'approve' | 'reject'): Promise<EvolutionProposal[]> {
    if (liveMode) {
      await req(`/api/automation/proposals/${encodeURIComponent(id)}/decide`, { method: 'POST', body: JSON.stringify({ decision }) }, 30000);
      return api.automationProposals();
    }
    return decideDemoProposal(id, decision);
  },
};

// ---- v0.3 SSE 轨迹订阅 ----
// 契约：GET /api/analysis/{id}/events，event: trace，data 为轨迹事件 JSON，id 为 seq。
// EventSource 自带断线重连（携带 Last-Event-ID）；连续失败/长时间无事件时回调 onFallback，
// 由调用方切回轮询。返回关闭函数。
export function subscribeAnalysisEvents(
  id: string,
  handlers: { onEvent: (ev: TraceEvent) => void; onOpen?: () => void; onFallback: (reason: string) => void },
): () => void {
  let closed = false;
  let errors = 0;
  let gotEvent = false;
  let fallbackFired = false;
  const fireFallback = (reason: string) => { if (!closed && !fallbackFired) { fallbackFired = true; handlers.onFallback(reason); } };
  let es: EventSource | null = null;
  try {
    es = new EventSource(`${BASE}/api/analysis/${encodeURIComponent(id)}/events`);
  } catch {
    fireFallback('浏览器不支持 EventSource');
    return () => undefined;
  }
  const noEventTimer = setTimeout(() => { if (!gotEvent) fireFallback('SSE 长时间无事件'); }, 15000);
  es.addEventListener('open', () => { errors = 0; handlers.onOpen?.(); });
  const onTraceMsg = (msg: Event) => {
    gotEvent = true; errors = 0;
    try {
      const raw = JSON.parse((msg as MessageEvent).data as string) as unknown;
      const seqHint = Number((msg as MessageEvent).lastEventId);
      handlers.onEvent(normalizeTraceEvent(raw, 0, Number.isFinite(seqHint) && seqHint > 0 ? seqHint : undefined));
    } catch { /* 单条坏事件忽略，不中断流 */ }
  };
  // 后端以 event_type 为 SSE 事件名（plan/tool_call/judgment/...），逐个监听 + trace 兼容
  for (const t of ['trace', 'plan', 'tool_call', 'judgment', 'critic_challenge', 'response', 'replan', 'decision', 'tool_audit', 'skill_loaded', 'context_assembled']) {
    es.addEventListener(t, onTraceMsg);
  }
  es.onmessage = onTraceMsg;
  es.addEventListener('error', () => {
    errors += 1;
    // EventSource 会自动重连；连续 3 次错误视为不可用，切轮询
    if (errors >= 3) fireFallback('SSE 连接连续失败');
  });
  return () => { closed = true; clearTimeout(noEventTimer); es?.close(); };
}

export const localRuns: TeamRun[] = [];
export function pushLocalRun(r: TeamRun) { localRuns.unshift(r); }
