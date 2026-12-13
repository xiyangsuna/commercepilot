import type { Health, Summary, Hotspot, Brand, BrandDetail, Candidate, ProfitInput, ProfitResult, Ticket, Sla, TriageResult, SourceItem, TeamRun, RunListItem, Scores } from './types';
import { demoHotspots, demoBrands, demoBrandDetail, demoTrend, demoCandidates, demoTickets, demoTriage, demoSources, demoTeamRun, demoDailyReport, calcProfit } from './demoData';

const BASE: string = (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE ?? 'http://localhost:8000';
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
  async importSource(sourceName: string, records: unknown): Promise<{ imported: number; errors: string[] }> {
    if (liveMode) return req('/api/sources/import', { method: 'POST', body: JSON.stringify({ source_name: sourceName, records }) });
    throw new Error('演示模式下导入需要连接后端');
  },
  async refreshSources(): Promise<{ results: { source: string; ok: boolean; count: number; error: string | null }[] }> {
    if (liveMode) return req('/api/sources/refresh', { method: 'POST', body: '{}' });
    return { results: demoSources.filter((s) => s.tier === 'A').map((s) => ({ source: s.name, ok: true, count: 12, error: null })) };
  },
  async runTeam(goal: string, market: string): Promise<TeamRun> {
    if (liveMode) return req('/api/team/run', { method: 'POST', body: JSON.stringify({ goal, market }) }, 120000);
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
    if (liveMode) return req(`/api/team/runs/${id}`);
    const r = localRuns.find((x) => x.run_id === id);
    if (!r) throw new Error('运行记录不存在');
    return r;
  },
  async dailyReport(): Promise<{ date: string; markdown: string }> {
    if (liveMode) return req('/api/reports/daily');
    return { date: new Date().toISOString().slice(0, 10), markdown: demoDailyReport() };
  },
};

export const localRuns: TeamRun[] = [];
export function pushLocalRun(r: TeamRun) { localRuns.unshift(r); }
