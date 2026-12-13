export type Market = 'cross_border' | 'domestic' | 'both';
export type MarketFilter = 'cross_border' | 'domestic' | 'both';

export interface Health { status: string; engine_mode: 'rules' | 'llm-assisted'; executor: string; version: string; demo_data: boolean; }
export interface Evidence { source: string; title: string; url: string; excerpt: string; ts: string; is_demo: boolean; }
export interface Hotspot { id: string; topic: string; market: string; category: string; heat: number; velocity: number; baseline_missing: boolean; corroboration_score: number; source_count: number; brands: string[]; evidence: Evidence[]; is_demo: boolean; }
export interface TrendPoint { date: string; cross_border: number; domestic: number; }
export interface Kpis { hotspot_count: number; brand_count: number; avg_velocity: number; pending_tickets: number; go_candidates: number; }
export interface Summary { kpis: Kpis; trend_series: TrendPoint[]; top_hotspots: Hotspot[]; engine_mode: string; is_demo: boolean; }
export interface Sentiment { positive: number; neutral: number; negative: number; }
export interface Brand { name: string; category: string; market: string; volume: number; sov: number; sentiment: Sentiment; hotspot_count: number; price_band: string; is_demo: boolean; }
export interface BrandDetail { name: string; category: string; market: string; volume: number; sov: number; sentiment: Sentiment; price_band: string; sentiment_trend: { date: string; positive: number; negative: number }[]; related_hotspots: { topic: string; cooccurrence: number }[]; competitors: { name: string; volume: number; sov: number; sentiment_positive: number; price_band: string }[]; is_demo: boolean; }
export interface Scores { demand: number; competition: number; margin: number; trend: number; risk: number; }
export interface Profit { unit_profit: number; margin_rate: number; breakeven_units: number | null; }
export interface Candidate { id: string; name: string; category: string; market: string; platforms: string[]; price_cny: number; cost_cny: number; scores: Scores; total_score: number; profit: Profit; verdict: 'go' | 'watch' | 'no_go'; verdict_reason: string; approval_status: string; is_demo: boolean; }
export interface ProfitInput { price_cny: number; cost_cny: number; shipping_cny: number; platform_fee_rate: number; ad_rate: number; return_rate: number; return_loss_rate: number; fixed_cost_cny: number; }
export interface ProfitResult { unit_profit: number; margin_rate: number; breakeven_units: number | null; loss_warning: boolean; breakdown: Record<string, number>; }
export interface Ticket { id: string; text: string; category: string; priority: string; status: string; policy_ids: string[]; draft: string; created_at: string; first_response_minutes: number | null; approved_by: string | null; approved_at: string | null; is_demo: boolean; }
export interface Sla { avg_first_response_minutes: number; timeout_count: number; total: number; }
export interface TriageResult { ticket_id: string; category: string; priority: string; matched_rules: string[]; policy_ids: string[]; draft: string; status: string; handoff_path: string[]; guardrail_tripped: boolean; }
export interface SourceItem { id: string; name: string; platform: string; tier: string; method: string; status: string; last_checked: string | null; detail: string; }
export interface RunStep { agent: string; action: string; duration_ms: number; evidence: string; conclusion: string; guardrail_tripped?: boolean; handoff_path?: string[]; }
export interface TeamRun { run_id: string; goal: string; status: 'completed' | 'awaiting_approval'; engine_mode: string; executor: string; steps: RunStep[]; conclusions: string; approvals: { type: string; status: string; ref_id: string }[]; trace_id: string; thread_id: string; created_at: string; }
export interface RunListItem { run_id: string; goal: string; status: string; created_at: string; engine_mode: string; }
export const AGENTS = ['Supervisor', 'Scout', 'Trend', 'Brand', 'Selector', 'Support', 'Reporter'] as const;
export const AGENT_LABELS: Record<string, string> = { Supervisor: '总控', Scout: '侦察', Trend: '趋势', Brand: '品牌', Selector: '选品', Support: '客服', Reporter: '报告' };
