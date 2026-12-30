// 上架物料预填交接（原 api-re 物料预填段，localStorage 交接，无网络请求）。

// ---------------------------------------------------------------- 物料预填交接

/** 预填交接 localStorage 键（商品中心读取由 R-A 实现）。 */
export const LISTING_PREFILL_KEY = 'cp_listing_prefill';
/** 物料草稿扩展字段（类目属性/运费/渠道）本地保存键，按物料 ID 索引。 */
export const LISTING_DRAFT_EXTRAS_KEY = 'cp_listing_draft_extras';

export type PrefillFieldSource = 'agent_generated' | 'merchant_input' | 'candidate';

export interface PrefillHighlight {
  source: PrefillFieldSource;
  /** 中文来源说明，商品页高亮时展示，如「智能生成 · 功能型版本」。 */
  label: string;
}

/**
 * 预填交接结构（与 R-A 商品新建表单约定一致）：
 * 顶层 title/category/price/skus/main_image_copy/generated_fields/source
 * 为商品页读取字段；generated_fields 列出智能生成字段名供高亮渲染。
 * 其余为扩展信息（卖点/详情/属性/运费/渠道/来源标注），商品页可选用。
 */
export interface ListingPrefill {
  title: string;
  category: string;
  price: number | null;
  skus: { spec: string; price: number | null; stock: number | null }[];
  main_image_copy: string;
  /** 智能生成的字段名列表（商品页据此高亮标注）。 */
  generated_fields: string[];
  source: 'listing_agent';
  // ---- 扩展信息 ----
  version: 1;
  material_id: string;
  /** 所选版本角度（functional/scenario/value），无版本时 null。 */
  angle: string | null;
  angle_label: string | null;
  created_at: string;
  title_en: string;
  brand: string;
  platform: string;
  selling_points: string[];
  detail_sections: { section: string; content: string }[];
  search_keywords: string[];
  pricing_script: string[];
  main_image: {
    main_title: string;
    subtitle: string;
    badge: string;
    selling_point_strip: string[];
  } | null;
  /** 类目属性（动态键值）。 */
  attributes: { name: string; value: string }[];
  /** 运费发货设置。 */
  shipping: { freight_mode: string; ship_within: string; ship_from: string };
  /** 渠道发布状态：渠道值 → 草稿/待发布。 */
  channels: Record<string, string>;
  /** 字段级来源标注：键为字段名，含生成/录入/选品带入区分。 */
  highlights: Record<string, PrefillHighlight>;
  quality: { overall: number; completeness: number; compliance: number; evidence_coverage: number } | null;
}

export function writeListingPrefill(prefill: ListingPrefill): void {
  localStorage.setItem(LISTING_PREFILL_KEY, JSON.stringify(prefill));
}

export function readListingPrefill(): ListingPrefill | null {
  try {
    const raw = localStorage.getItem(LISTING_PREFILL_KEY);
    return raw ? (JSON.parse(raw) as ListingPrefill) : null;
  } catch {
    return null;
  }
}

export interface ListingDraftExtras {
  attributes: { name: string; value: string }[];
  shipping: { freight_mode: string; ship_within: string; ship_from: string };
  channels: Record<string, string>;
}

export function saveDraftExtras(materialId: string, extras: ListingDraftExtras): void {
  try {
    const raw = localStorage.getItem(LISTING_DRAFT_EXTRAS_KEY);
    const all = raw ? (JSON.parse(raw) as Record<string, ListingDraftExtras>) : {};
    all[materialId] = extras;
    localStorage.setItem(LISTING_DRAFT_EXTRAS_KEY, JSON.stringify(all));
  } catch { /* 本地草稿保存失败不阻断主流程 */ }
}

export function loadDraftExtras(materialId: string): ListingDraftExtras | null {
  try {
    const raw = localStorage.getItem(LISTING_DRAFT_EXTRAS_KEY);
    if (!raw) return null;
    const all = JSON.parse(raw) as Record<string, ListingDraftExtras>;
    return all[materialId] ?? null;
  } catch {
    return null;
  }
}
