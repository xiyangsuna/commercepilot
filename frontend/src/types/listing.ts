// types 领域模块：listing（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。
import type { LlmStatus } from './admin';

export interface ProductParamsInput {
  product_name: string; category: string; material: string; specs: Record<string, string>;
  scenarios: string[]; core_selling_points: string[]; forbidden_words: string[];
  target_platform: string; price_cny: number | null; brand: string;
}

export interface ListingSellingPoint { text: string; evidence_ids?: string[]; supported?: boolean; [key: string]: unknown; }

export interface ListingDetailSection { section: string; content: string; }

export interface GuardrailFlag { field: string; word: string; type: string; suggestion: string; }

export interface ListingMaterial {
  material_id: string; status: 'needs_llm' | 'draft' | 'needs_review' | string;
  generation_mode: string; keyword: string; target_platform: string;
  product_params: ProductParamsInput;
  title_cn: string; title_en: string;
  selling_points: ListingSellingPoint[]; detail_sections: ListingDetailSection[];
  pricing_script: string[]; search_keywords: string[];
  evidence_ids: string[]; guardrail_flags: GuardrailFlag[];
  claims_downgraded?: unknown; note?: string; llm_status?: LlmStatus;
  usage?: Record<string, unknown>; created_at: string; updated_at: string; edited?: boolean;
}
