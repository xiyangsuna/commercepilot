// types 领域模块：support（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。

export interface Ticket { id: string; customer?: string; text: string; category: string; priority: string; status: string; policy_ids: string[]; draft: string; created_at: string; first_response_minutes: number | null; approved_by: string | null; approved_at: string | null; is_demo: boolean; }

export interface Sla { avg_first_response_minutes: number; timeout_count: number; total: number; }

export interface TriageResult { ticket_id: string; category: string; priority: string; matched_rules: string[]; policy_ids: string[]; draft: string; status: string; handoff_path: string[]; guardrail_tripped: boolean; }
