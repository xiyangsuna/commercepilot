// 由 runReducer.ts 按 action 域机械拆分而来（逐字搬运，行为等价）；公共入口仍为 ./runReducer。
import { type RunEvent } from '../../types';
import { type QuestionOption, type PendingQuestion, type AnsweredQuestion } from './runState';
import { str } from './runParseUtils';


/**
 * 提问解析（Claude Code AskUserQuestion 结构对齐：question/header/options[{label,description}]/multiSelect，
 * Other 自由文本恒可用）。后端现状：input.required 载荷为 {clarifications: string[], missing_items?}，
 * 后端线将补结构化 options/question_id；此处防御式兼容两种形态，缺选项时不编造。
 */
export function parseQuestionOptions(raw: unknown): QuestionOption[] {
  if (!Array.isArray(raw)) return [];
  const out: QuestionOption[] = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.trim()) {
      out.push({ label: item.trim(), description: '', value: item.trim(), action: 'reply', recommended: false, needsInput: false });
    } else if (item && typeof item === 'object') {
      const o = item as Record<string, unknown>;
      const label = str(o.label ?? o.text).trim() || str(o.value).trim();
      if (!label) continue;
      const value = str(o.value).trim();
      const action = str(o.action).trim() || 'reply';
      const needsInput = o.needs_input === true || o.needsInput === true
        || value.startsWith('provide_') || value === 'shop_id'
        || (action === 'reply' && /补充|指定|填写/.test(label));
      out.push({
        label,
        description: str(o.description ?? o.detail).trim(),
        value,
        action,
        recommended: o.recommended === true || o.is_recommended === true,
        needsInput,
      });
    }
  }
  return out;
}

/** 推荐项派生：后端显式标记 > recommended_value 匹配 > 与超时假设值匹配 > 首项。 */
function markRecommended(options: QuestionOption[], assumption: unknown, recommendedValue?: string): QuestionOption[] {
  if (!options.length) return options;
  if (options.some((o) => o.recommended)) return options;
  if (recommendedValue) {
    const vi = options.findIndex((o) => o.value === recommendedValue);
    if (vi >= 0) return options.map((o, i) => (i === vi ? { ...o, recommended: true } : o));
  }
  const assumptionValues = new Set<string>();
  if (assumption && typeof assumption === 'object') {
    for (const v of Object.values(assumption as Record<string, unknown>)) {
      if (typeof v === 'string') assumptionValues.add(v);
    }
  }
  const matchIdx = options.findIndex((o) => o.value && assumptionValues.has(o.value));
  const recIdx = matchIdx >= 0 ? matchIdx : 0;
  return options.map((o, i) => (i === recIdx ? { ...o, recommended: true } : o));
}

/** 推荐值人话标签：机器 value（如 continue）不直出，优先推荐选项的 label。 */
export function recommendedLabelOf(q: PendingQuestion): string {
  const rec = q.options.find((o) => o.recommended);
  if (rec) return rec.label;
  const v = q.autoFillValue.trim();
  if (v && /[一-鿿]/.test(v)) return v;
  return '按现有信息继续';
}

/** 后端未给选项时的前端默认选项（镜像后端确定性 spec 的兜底口径：补充继续 / 证据不足收尾）。 */
function defaultQuestionOptions(): QuestionOption[] {
  return [
    { label: '补充上述信息后继续', description: '在下方填写补充内容，Agent 按补充继续', value: 'provide_info', action: 'reply', recommended: true, needsInput: true },
    { label: '按现有证据出降级结论', description: '不补充，按现有证据给出带置信度的结论并明示缺口', value: 'conclude', action: 'conclude', recommended: false, needsInput: false },
  ];
}

/** missing_items 条目人话化：后端形态为 {item, hint} 对象或字符串，禁止 "[object Object]" 直出。 */
export function missingTextOf(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.trim()) out.push(item.trim());
    else if (item && typeof item === 'object') {
      const o = item as Record<string, unknown>;
      const name = str(o.item ?? o.name ?? o.label ?? o.field).trim();
      const hint = str(o.hint ?? o.detail ?? o.reason).trim();
      const text = name && hint ? `${name}：${hint}` : name || hint;
      if (text) out.push(text);
    }
  }
  return out;
}

export function parsePendingQuestion(
  payload: Record<string, unknown>,
  fallbackId: string,
  at: string,
  source: 'event' | 'snapshot',
): PendingQuestion | null {
  // 后端快照形态：{question, clarifications, questions: [{id, text, options}], options}
  const questionsRaw = Array.isArray(payload.questions) ? payload.questions : [];
  const firstQ = (questionsRaw[0] && typeof questionsRaw[0] === 'object' ? questionsRaw[0] : {}) as Record<string, unknown>;
  const clarificationsRaw = Array.isArray(payload.clarifications) ? payload.clarifications : [];
  const clarificationTexts: string[] = [];
  let optionsFromClarifications: QuestionOption[] = [];
  for (const c of clarificationsRaw) {
    if (typeof c === 'string' && c.trim()) clarificationTexts.push(c.trim());
    else if (c && typeof c === 'object') {
      const o = c as Record<string, unknown>;
      const t = str(o.question ?? o.text ?? o.prompt).trim();
      if (t) clarificationTexts.push(t);
      if (!optionsFromClarifications.length) optionsFromClarifications = parseQuestionOptions(o.options);
    }
  }
  const question = str(payload.question ?? payload.prompt).trim() || str(firstQ.text ?? firstQ.question).trim() || clarificationTexts[0] || str(payload.summary).trim();
  if (!question) return null;
  const options = parseQuestionOptions(payload.options);
  const context: string[] = [];
  for (const t of clarificationTexts.slice(1)) context.push(t);
  for (const m of missingTextOf(payload.missing_items ?? payload.missing)) context.push(`还缺：${m}`);
  // context 可能是对象（后端契约 {kind, goal, completed_steps, plan_version}）或字符串。
  const ctxRaw = payload.context;
  if (typeof ctxRaw === 'string' && ctxRaw.trim()) context.unshift(ctxRaw.trim());
  else if (ctxRaw && typeof ctxRaw === 'object') {
    const co = ctxRaw as Record<string, unknown>;
    const doneSteps = Array.isArray(co.completed_steps) ? co.completed_steps.length : 0;
    if (doneSteps > 0) context.push(`已完成 ${doneSteps} 步，回答后从断点继续`);
  }
  const detailText = str(payload.detail).trim();
  if (detailText) context.unshift(detailText);
  return {
    questionId: str(payload.question_id ?? payload.id ?? firstQ.id) || fallbackId,
    question,
    header: str(payload.header).trim(),
    context,
    options: (() => {
      const merged = options.length ? options
        : (parseQuestionOptions(firstQ.options).length ? parseQuestionOptions(firstQ.options) : optionsFromClarifications);
      return merged.length ? markRecommended(merged, payload.assumption, str(payload.recommended_value).trim() || undefined) : defaultQuestionOptions();
    })(),
    multiSelect: payload.multi_select === true || payload.multiSelect === true,
    allowFreeText: payload.allow_free_text !== false,
    defaultAssumption: str(payload.default_assumption ?? payload.timeout_default ?? payload.default ?? firstQ.default_assumption).trim(),
    deadlineAt: str(payload.deadline_at).trim(),
    timeoutAction: str(payload.timeout_action).trim(),
    autoFilled: payload.auto_filled === true,
    autoFillValue: str((payload.auto_fill as Record<string, unknown> | undefined)?.value ?? payload.recommended_value).trim(),
    autoFillReason: str((payload.auto_fill as Record<string, unknown> | undefined)?.reason).trim(),
    askedAt: str(payload.asked_at).trim() || at,
    source,
  };
}

/** input.required 事件的问题 ID 派生（reducer 与 buildMessages 共用，保证去重一致）。 */
export function questionIdOfEvent(event: RunEvent): string {
  const p = event.payload ?? {};
  const firstQ = Array.isArray(p.questions) && p.questions[0] && typeof p.questions[0] === 'object'
    ? (p.questions[0] as Record<string, unknown>)
    : {};
  return str(p.question_id ?? p.id ?? firstQ.id) || `q-${event.seq || event.event_id}`;
}

/** route.* 事件的条目 ID 派生（reducer 与 buildMessages 共用，保证去重一致）。 */
export function routeSwitchIdOfEvent(event: RunEvent): string {
  const p = event.payload ?? {};
  if (event.type === 'route.planned') return `planned-${event.seq || event.event_id}`;
  if (event.type === 'route.exhausted') return `exhausted-${event.seq || event.event_id}`;
  return str(p.route_id ?? p.to_route ?? p.switch_id) || `route-${event.seq || event.event_id}`;
}

const GENERIC_QUESTION_PREFIX = 'Agent 需要你补充信息后才能继续';
export function isGenericQuestion(text: string): boolean {
  return text.startsWith(GENERIC_QUESTION_PREFIX);
}

/**
 * 已回答条目合并：同一等待回合可能经快照兜底（通用文案）与事件（真实问题）双通道到达，
 * 合并为一条——问题文本取真实版，答复取非空版，避免两张已回答卡。
 */
export function upsertAnswered(list: AnsweredQuestion[], entry: AnsweredQuestion): AnsweredQuestion[] {
  const idx = list.findIndex((a) => a.questionId === entry.questionId
    || (entry.answer && a.answer === entry.answer && (isGenericQuestion(a.question) || isGenericQuestion(entry.question)))
    || a.question === entry.question);
  if (idx < 0) return [...list, entry];
  const prev = list[idx];
  const merged: AnsweredQuestion = {
    questionId: isGenericQuestion(prev.question) && !isGenericQuestion(entry.question) ? entry.questionId : prev.questionId,
    question: isGenericQuestion(prev.question) && !isGenericQuestion(entry.question) ? entry.question : prev.question,
    answer: prev.answer || entry.answer,
    at: prev.at || entry.at,
  };
  const copy = [...list];
  copy[idx] = merged;
  return copy;
}

