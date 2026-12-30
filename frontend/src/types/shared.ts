// types 领域模块：shared（批 3a 由 types.ts 按领域拆分，types.ts 桶文件统一再导出）。

// ---------------- contract adapters (backend shape tolerance) ----------------
export type Raw = Record<string, unknown>;

export const asArr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);

export const asStr = (v: unknown, d = ''): string => (typeof v === 'string' ? v : v == null ? d : String(v));

export const asNum = (v: unknown, d = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : d);

export const asBool = (v: unknown): boolean => v === true;

export const asNumOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

export const firstNum = (...vs: unknown[]): number | null => { for (const v of vs) { const n = asNumOrNull(v); if (n != null) return n; } return null; };

export const DETAIL_KEY_LABELS: Record<string, string> = {
  count: '出现次数', examples: '典型案例', suggested_fix: '建议修复', mining: '挖掘方式',
  pattern: '失败模式', status: '状态', runner: '评估方式', recall_at_5: '检索召回率',
  citation_precision: '引用精确率', gate_passed: '门禁', note: '说明', analysis_id: '分析编号',
  total: '总数', created: '新建', updated: '更新', skipped: '跳过', errors: '错误',
};
