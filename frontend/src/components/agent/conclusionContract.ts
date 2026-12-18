// 结论契约解析层（证据门禁降级 + 思考链连贯性，2026-12-17 统一事件契约）。
// 后端线并行实现 claim/gap/risk 分节、置信度三级、完成回执四段；
// 本层防御式消费契约形态与旧形态（claim_text/confidence_label/missing_items），
// 解析不出等级时诚实留空，不编造置信度。

export type ConfidenceLevel = 'high' | 'medium' | 'low';

export const CONFIDENCE_LABELS: Record<ConfidenceLevel, string> = {
  high: '高置信', medium: '中置信', low: '低置信',
};

/** 缺口项：缺什么 / 缺因 / 已尝试路线 / 补齐入口。 */
export interface GapItem {
  item: string;
  cause: string;
  attemptedRoutes: string[];
  /** 补齐入口：管理端路由 key / 路由字符串 / 人话入口名（后端 entry）。 */
  entry: string;
  entryLabel: string;
}

/** 风险项：Critic 风险标注（代替一票否决）。 */
export interface RiskItem {
  text: string;
  severity: string;
  /** 关联主张序号（0 起，与 claims 顺序对应）；无关联为 null。 */
  claimIndex: number | null;
}

export interface ConfidenceInfo {
  level: ConfidenceLevel | null;
  basis: string[];
}

/** 完成回执四段（run.completed receipt / conclusion.emitted receipt）。 */
export interface ReceiptData {
  claims: { text: string; evidenceIds: string[]; level: ConfidenceLevel | null; levelBasis: string[] }[];
  confidence: ConfidenceInfo;
  gaps: GapItem[];
  risks: RiskItem[];
  touchpoints: { input: number | null; approval: number | null; autoFilled: number | null };
}

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));
const strArr = (v: unknown): string[] => (Array.isArray(v) ? v.map(str).map((s) => s.trim()).filter(Boolean) : []);
const asObj = (v: unknown): Record<string, unknown> => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {});

/** 等级归一：契约 high/medium/low；旧中文/英文标签亦映射。 */
export function parseConfidenceLevel(raw: unknown): ConfidenceLevel | null {
  const s = str(raw).trim().toLowerCase();
  if (!s) return null;
  if (s === 'high' || s === '高' || s.startsWith('高')) return 'high';
  if (s === 'medium' || s === 'mid' || s === '中' || s.startsWith('中')) return 'medium';
  if (s === 'low' || s === '低' || s.startsWith('低')) return 'low';
  return null;
}

/** 置信度对象解析：{level, basis[]}；兼容字符串标签与 {label, reasons}。 */
export function parseConfidence(raw: unknown): ConfidenceInfo {
  if (typeof raw === 'string') return { level: parseConfidenceLevel(raw), basis: [] };
  const o = asObj(raw);
  return {
    level: parseConfidenceLevel(o.level ?? o.label ?? o.grade),
    basis: strArr(o.basis ?? o.reasons ?? o.basis_list ?? o.notes),
  };
}

export interface ParsedClaim {
  text: string;
  evidenceIds: string[];
  level: ConfidenceLevel | null;
  levelBasis: string[];
}

/** 单条主张解析：契约 {text, evidence_ids, level, level_basis}，兼容 claim_text/confidence。 */
export function parseClaim(raw: unknown): ParsedClaim {
  const o = asObj(raw);
  const conf = parseConfidence(o.confidence);
  return {
    text: str(o.text ?? o.claim_text ?? o.claim).trim(),
    evidenceIds: strArr(o.evidence_ids ?? o.evidenceIds),
    level: parseConfidenceLevel(o.level) ?? conf.level,
    levelBasis: strArr(o.level_basis ?? o.levelBasis).length
      ? strArr(o.level_basis ?? o.levelBasis)
      : conf.basis,
  };
}

/** 缺口条目解析：契约 {item, cause, attempted_routes, entry}，entry 兼容字符串/对象。 */
export function parseGapItems(raw: unknown): GapItem[] {
  if (!Array.isArray(raw)) return [];
  const out: GapItem[] = [];
  for (const entry of raw) {
    if (typeof entry === 'string' && entry.trim()) {
      out.push({ item: entry.trim(), cause: '', attemptedRoutes: [], entry: '', entryLabel: '' });
      continue;
    }
    const o = asObj(entry);
    const item = str(o.item ?? o.name ?? o.label ?? o.field).trim();
    if (!item) continue;
    const entryObj = asObj(o.entry);
    out.push({
      item,
      cause: str(o.cause ?? o.why ?? o.reason ?? o.hint).trim(),
      attemptedRoutes: strArr(o.attempted_routes ?? o.attemptedRoutes ?? o.attempts ?? o.routes_tried),
      entry: str(o.entry_route ?? entryObj.route ?? entryObj.key ?? (typeof o.entry === 'string' ? o.entry : '')).trim(),
      entryLabel: str(o.entry_label ?? entryObj.label).trim(),
    });
  }
  return out;
}

/** 风险条目解析：契约 {text, severity, claim_index?}，兼容 issue/detail。 */
export function parseRiskItems(raw: unknown): RiskItem[] {
  if (!Array.isArray(raw)) return [];
  const out: RiskItem[] = [];
  for (const entry of raw) {
    if (typeof entry === 'string' && entry.trim()) {
      out.push({ text: entry.trim(), severity: '', claimIndex: null });
      continue;
    }
    const o = asObj(entry);
    const text = str(o.text ?? o.issue ?? o.detail ?? o.summary ?? o.risk).trim();
    if (!text) continue;
    const idx = o.claim_index ?? o.claimIndex;
    out.push({
      text,
      severity: str(o.severity ?? o.level).trim(),
      claimIndex: typeof idx === 'number' && Number.isFinite(idx) ? idx : null,
    });
  }
  return out;
}

const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** 回执解析：契约 {conclusion:{claims,gaps,risks}, confidence, gaps, touchpoints}，全字段防御式。 */
export function parseReceipt(raw: unknown): ReceiptData | null {
  const o = asObj(raw);
  if (!Object.keys(o).length) return null;
  const concl = asObj(o.conclusion);
  const claimsRaw = Array.isArray(concl.claims) ? concl.claims : (Array.isArray(o.claims) ? o.claims : []);
  const claims = claimsRaw.map(parseClaim).filter((c) => c.text);
  const gaps = parseGapItems(o.gaps ?? concl.gaps ?? o.gap_items);
  const risks = parseRiskItems(concl.risks ?? o.risks ?? o.risk_items);
  const tp = asObj(o.touchpoints ?? o.touchpoint_counts);
  const receipt: ReceiptData = {
    claims,
    confidence: parseConfidence(o.confidence ?? concl.confidence),
    gaps,
    risks,
    touchpoints: {
      input: numOrNull(tp.input ?? tp.questions ?? tp.input_confirmations),
      approval: numOrNull(tp.approval ?? tp.approvals),
      autoFilled: numOrNull(tp.auto_filled ?? tp.autoFilled ?? tp.auto_fill),
    },
  };
  // 全空回执视为无回执（旧后端），由前端按状态派生四段，不冒充后端回执。
  const hasContent = claims.length > 0 || gaps.length > 0 || risks.length > 0
    || receipt.confidence.level != null
    || receipt.touchpoints.input != null || receipt.touchpoints.approval != null;
  return hasContent ? receipt : null;
}

/** 假设依据判定：等级依据中明示假设/默认/待确认/待核验的条目（假设明示标记来源）。 */
export function assumptionBasisOf(basis: string[]): string[] {
  return basis.filter((b) => /假设|默认|待确认|待核验|推测/.test(b));
}

/** 严重度人话：后端 severity token 不直出。 */
export const SEVERITY_LABELS: Record<string, string> = {
  high: '高风险', medium: '中风险', low: '低风险',
  critical: '严重', major: '重要', minor: '轻微', info: '提示',
  高: '高风险', 中: '中风险', 低: '低风险',
};
export function severityLabel(severity: string): string {
  const s = severity.trim();
  if (!s) return '风险提示';
  return SEVERITY_LABELS[s.toLowerCase()] ?? SEVERITY_LABELS[s] ?? (/[一-鿿]/.test(s) ? s : '风险提示');
}

/**
 * 推理双区切分（Codex reasoning item 模式重写，Apache-2.0 模式借用）：
 * 稳定前缀 = 已闭合句子（句末标点/换行之前），锁定不再跳变；
 * 尾部 = 最后一个未闭合片段，可变呈现。completed 时全文即稳定区。
 */
export function splitStableTail(text: string, done: boolean): { stable: string; tail: string } {
  if (done || !text) return { stable: text, tail: '' };
  const boundary = Math.max(
    text.lastIndexOf('。'), text.lastIndexOf('！'), text.lastIndexOf('？'),
    text.lastIndexOf('\n'), text.lastIndexOf('. '), text.lastIndexOf('；'),
  );
  if (boundary < 0) return { stable: '', tail: text };
  const cut = boundary + 1;
  return { stable: text.slice(0, cut), tail: text.slice(cut) };
}

/** tool_result_refs 解析：{tool_call_id: [evidence_ids]} 防御式。 */
export function parseToolResultRefs(raw: unknown): Record<string, string[]> {
  const o = asObj(raw);
  const out: Record<string, string[]> = {};
  for (const [k, v] of Object.entries(o)) {
    const ids = strArr(v);
    if (ids.length) out[k] = ids;
  }
  return out;
}

/** 步骤 id 列表解析：added_steps/rerun_steps 兼容 id 字符串数组与步骤对象数组。 */
export function parseStepIds(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const entry of raw) {
    if (typeof entry === 'string' && entry.trim()) out.push(entry.trim());
    else {
      const o = asObj(entry);
      const id = str(o.step_id ?? o.id).trim();
      if (id) out.push(id);
    }
  }
  return out;
}
