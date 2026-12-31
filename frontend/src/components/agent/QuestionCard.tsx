/**
 * 提问选项卡（P0-1 必达 + 15:44 选项卡+Other 标准）。
 *
 * 数据形态按 Claude Code AskUserQuestion 契约（Claude Agent SDK 官方文档
 * https://code.claude.com/docs/en/agent-sdk/user-input ，2026-12-15 更新）：
 * questions[] 每项含 question / header（≤12 字短标）/ options 2-4 项（label+description）
 * / multiSelect；自由输入经「Other」选项承接，用户文本即答复值。
 * 呈现学 Codex request_user_input（提问暂停 + 选项作答 + 已答固化为历史条目，
 * openai/codex@1d81b7db codex-rs/tui/src/history_cell/request_user_input.rs）与
 * Qoder Quest 需求澄清（多选题卡 + 默认答案可自动采用 + 可手动选择/跳过）。
 *
 * 规则：
 * - 2-4 个选项行，推荐项带「推荐」徽标；必带「Other（其他）」行，点选展开自由输入。
 * - 需补充信息的选项（needsInput）点选后展开输入框，填写后发送原文。
 * - 普通选项点选直接作答；推荐项另有「按推荐继续」快捷按钮（等价超时自动采用）。
 * - 超时说明：倒计时 + 超时将自动按推荐值继续 / 按证据不足收尾（真实 deadline_at）。
 * - 键盘：数字键选、↑↓ 移动、Enter 确认（输入框内 Enter 发送，Shift+Enter 换行）。
 */
import { memo, useEffect, useRef, useState } from 'react';
import { CheckCircle2, CornerDownLeft, HelpCircle, Loader2, Sparkles, Timer } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { recommendedLabelOf, type AnsweredQuestion, type PendingQuestion, type QuestionOption } from './runReducer';
import { cn } from '@/lib/utils';
import { useNow } from './useNow';

export const QUESTION_CARD_ID = 'agent-question-card';

export function scrollToQuestionCard() {
  document.getElementById(QUESTION_CARD_ID)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

/** 选项作答文本：短中文 value 直接发送（如「全店」），其余发 label（后端按文本理解）。 */
function answerTextOf(option: QuestionOption): string {
  const v = option.value.trim();
  if (v && v.length <= 8 && /[一-鿿]/.test(v)) return v;
  return option.label;
}

/** 从选项标签括号内提取示例（如「（如：售价 129 元，成本 60 元）」）作输入占位。 */
function exampleOf(option: QuestionOption): string {
  const m = option.label.match(/[（(]如[：:]\s*([^）)]+)[）)]/);
  return m ? `如：${m[1]}` : '填写补充内容…';
}

function DeadlineNote({ q }: { q: PendingQuestion }) {
  const now = useNow(true);
  const recommended = q.options.find((o) => o.recommended);
  const timeoutLine = q.autoFilled
    ? '主流程已按推荐值继续推进；改选其他选项将以插话影响后续步骤'
    : q.timeoutAction === 'conclude_insufficient'
      ? '超时将按证据不足出结论（明示缺失项）'
      : recommended
        ? `超时将自动按推荐值「${recommended.label}」继续`
        : q.defaultAssumption
          ? `超时将按默认假设继续：${q.defaultAssumption}`
          : '';
  if (!q.deadlineAt && !timeoutLine) return null;
  const remainS = q.deadlineAt ? Math.max(0, Math.floor((new Date(q.deadlineAt).getTime() - now) / 1000)) : null;
  return (
    <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
      <Timer className="size-3.5" aria-hidden />
      {remainS != null && (
        <span>
          {remainS > 0
            ? <>还剩 <span className="font-mono tabular-nums">{Math.floor(remainS / 60)}:{String(remainS % 60).padStart(2, '0')}</span> {q.autoFilled ? '卡片收起' : '自动继续'}</>
            : (q.autoFilled ? '卡片即将收起' : '已到自动继续时间')}
        </span>
      )}
      {timeoutLine && <span>· {timeoutLine}</span>}
    </p>
  );
}

type Selection = { kind: 'option'; index: number } | { kind: 'other' } | null;

function QuestionCardInner({
  question,
  answering,
  onAnswer,
}: {
  question: PendingQuestion;
  answering: boolean;
  onAnswer: (text: string) => void;
}) {
  const [selection, setSelection] = useState<Selection>(null);
  const [multiSel, setMultiSel] = useState<Set<number>>(new Set());
  const [inputText, setInputText] = useState('');
  const [focusedIdx, setFocusedIdx] = useState(0);
  // auto_filled 紧凑态：已按推荐值继续时默认单行呈现，点「改一下」展开完整选项卡。
  const [expanded, setExpanded] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const optionRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const options = question.options;
  const recommended = options.find((o) => o.recommended);
  const otherIndex = options.length; // Other 行的焦点序号

  useEffect(() => {
    // 自动填充卡不抢滚动/焦点（主流程已在推进）；真正阻塞的问题卡才入镜聚焦。
    if (question.autoFilled) return undefined;
    cardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const t = window.setTimeout(() => optionRefs.current[0]?.focus(), 350);
    return () => window.clearTimeout(t);
  }, [question.questionId, question.autoFilled]);

  useEffect(() => {
    if (selection && (selection.kind === 'other' || (selection.kind === 'option' && options[selection.index]?.needsInput))) {
      inputRef.current?.focus();
    }
  }, [selection, options]);

  const needsText = selection?.kind === 'other'
    || (selection?.kind === 'option' && options[selection.index]?.needsInput);
  const canSubmitText = needsText && inputText.trim().length > 0 && !answering;

  const choose = (idx: number) => {
    if (answering) return;
    const opt = options[idx];
    if (!opt) return;
    if (question.multiSelect) {
      setMultiSel((prev) => {
        const next = new Set(prev);
        if (next.has(idx)) next.delete(idx);
        else next.add(idx);
        return next;
      });
      return;
    }
    if (opt.needsInput) {
      setSelection({ kind: 'option', index: idx });
      return;
    }
    onAnswer(answerTextOf(opt));
  };

  const chooseOther = () => {
    if (answering) return;
    setSelection({ kind: 'other' });
  };

  const submitText = () => {
    if (!canSubmitText) return;
    onAnswer(inputText.trim());
  };

  const submitMulti = () => {
    if (answering || multiSel.size === 0) return;
    onAnswer([...multiSel].sort((a, b) => a - b).map((i) => answerTextOf(options[i])).join('、'));
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if ((e.target as HTMLElement).tagName === 'TEXTAREA') return;
    const total = options.length + 1;
    if (e.key >= '1' && e.key <= '9') {
      const idx = Number(e.key) - 1;
      if (idx < options.length) choose(idx);
      else if (idx === options.length) chooseOther();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const next = e.key === 'ArrowDown' ? (focusedIdx + 1) % total : (focusedIdx - 1 + total) % total;
      setFocusedIdx(next);
      optionRefs.current[next]?.focus();
    } else if (e.key === 'Enter' && focusedIdx < options.length) {
      e.preventDefault();
      choose(focusedIdx);
    } else if (e.key === 'Enter' && focusedIdx === otherIndex) {
      e.preventDefault();
      chooseOther();
    }
  };

  const rowClass = (active: boolean) => cn(
    'flex w-full items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors',
    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring/50',
    active ? 'border-primary/60 bg-primary/5' : 'border-border hover:border-primary/40 hover:bg-muted/50',
    answering && 'pointer-events-none opacity-60',
  );

  // 紧凑单行（S10）：auto_filled 时不与计划卡同簇弹出大卡；
  // 已按推荐值继续，可改——点「改一下」展开完整选项卡。
  if (question.autoFilled && !expanded) {
    return (
      <div
        ref={cardRef}
        id={QUESTION_CARD_ID}
        role="status"
        aria-label="已按推荐值继续，可改"
        className="my-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-sky-200 bg-sky-50/70 px-3 py-2 text-sm"
      >
        <Sparkles className="size-3.5 shrink-0 text-sky-600" aria-hidden />
        <span className="min-w-0 flex-1 truncate">
          已按推荐值「{recommendedLabelOf(question)}」继续
          {question.autoFillReason ? <span className="text-muted-foreground"> · {question.autoFillReason}</span> : null}
          <span className="text-muted-foreground"> · {question.question}</span>
        </span>
        <DeadlineNote q={question} />
        <button
          type="button"
          disabled={answering}
          onClick={() => setExpanded(true)}
          className="shrink-0 rounded-full border bg-background px-2.5 py-0.5 text-xs font-medium transition-colors hover:bg-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
        >
          改一下
        </button>
      </div>
    );
  }

  return (
    <div
      ref={cardRef}
      id={QUESTION_CARD_ID}
      role="group"
      aria-label="Agent 提问"
      onKeyDown={onKeyDown}
      className="my-2 rounded-xl border border-amber-500/40 bg-amber-500/5 p-3.5"
    >
      <div className="flex flex-wrap items-center gap-2">
        <HelpCircle className="size-4 text-amber-600 dark:text-amber-400" aria-hidden />
        <span className="text-sm font-medium">{question.autoFilled ? '已自动填充 · 可改' : '需要你确认'}</span>
        {question.header && <Badge variant="secondary">{question.header}</Badge>}
        {question.autoFilled
          ? <Badge variant="outline" className="text-muted-foreground">已按推荐值继续推进，不改也可以</Badge>
          : <Badge variant="outline" className="text-muted-foreground">Agent 已暂停，回答后继续</Badge>}
      </div>
      {question.autoFilled && (question.autoFillReason || question.autoFillValue) && (
        <p className="mt-2 rounded-md bg-sky-500/10 px-2.5 py-1.5 text-xs text-sky-800 dark:text-sky-200">
          已按推荐值「{recommendedLabelOf(question)}」继续{question.autoFillReason ? `：${question.autoFillReason}` : ''}。想改就选其他选项或填 Other。
        </p>
      )}
      <p className="mt-2 text-sm leading-relaxed">{question.question}</p>
      {question.context.length > 0 && (
        <ul className="mt-1.5 space-y-0.5 text-xs text-muted-foreground">
          {question.context.map((c, i) => <li key={i}>· {c}</li>)}
        </ul>
      )}

      <div className="mt-3 space-y-2" role={question.multiSelect ? 'group' : 'radiogroup'} aria-label="选项">
        {options.map((opt, idx) => {
          const active = question.multiSelect ? multiSel.has(idx) : selection?.kind === 'option' && selection.index === idx;
          return (
            <div key={`${opt.label}-${idx}`}>
              <button
                type="button"
                ref={(el) => { optionRefs.current[idx] = el; }}
                role={question.multiSelect ? 'checkbox' : 'radio'}
                aria-checked={active}
                aria-label={`选项 ${idx + 1}：${opt.label}${opt.recommended ? '（推荐）' : ''}`}
                onClick={() => choose(idx)}
                onFocus={() => setFocusedIdx(idx)}
                className={rowClass(active)}
              >
                <span className={cn(
                  'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-medium',
                  active ? 'border-primary bg-primary text-primary-foreground' : 'border-border text-muted-foreground',
                )}>
                  {question.multiSelect && active ? '✓' : idx + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="text-sm">{opt.label}</span>
                    {opt.recommended && (
                      <Badge className="gap-0.5 bg-primary/15 text-primary hover:bg-primary/15">
                        <Sparkles className="size-3" aria-hidden />推荐
                      </Badge>
                    )}
                  </span>
                  {opt.description && <span className="mt-0.5 block text-xs text-muted-foreground">{opt.description}</span>}
                </span>
              </button>
              {active && opt.needsInput && !question.multiSelect && (
                <div className="ml-7 mt-2">
                  <Textarea
                    ref={inputRef}
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitText(); } }}
                    placeholder={exampleOf(opt)}
                    rows={2}
                    className="text-sm"
                    aria-label="补充内容"
                  />
                  <Button type="button" size="sm" className="mt-2" disabled={!canSubmitText} onClick={submitText}>
                    {answering ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <CornerDownLeft className="size-3.5" aria-hidden />}
                    发送回答
                  </Button>
                </div>
              )}
            </div>
          );
        })}

        {/* Other（其他）：必带，点选展开自由输入 */}
        <div>
          <button
            type="button"
            ref={(el) => { optionRefs.current[otherIndex] = el; }}
            role={question.multiSelect ? undefined : 'radio'}
            aria-checked={selection?.kind === 'other'}
            aria-label={`选项 ${options.length + 1}：其他（自由填写）`}
            onClick={chooseOther}
            onFocus={() => setFocusedIdx(otherIndex)}
            className={rowClass(selection?.kind === 'other')}
          >
            <span className={cn(
              'mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-medium',
              selection?.kind === 'other' ? 'border-primary bg-primary text-primary-foreground' : 'border-border text-muted-foreground',
            )}>
              {options.length + 1}
            </span>
            <span className="min-w-0 flex-1">
              <span className="text-sm">Other（其他）</span>
              <span className="mt-0.5 block text-xs text-muted-foreground">以上都不合适时，自己填写</span>
            </span>
          </button>
          {selection?.kind === 'other' && (
            <div className="ml-7 mt-2">
              <Textarea
                ref={inputRef}
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitText(); } }}
                placeholder="写下你的回答…"
                rows={2}
                className="text-sm"
                aria-label="其他回答"
              />
              <Button type="button" size="sm" className="mt-2" disabled={!canSubmitText} onClick={submitText}>
                {answering ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <CornerDownLeft className="size-3.5" aria-hidden />}
                发送回答
              </Button>
            </div>
          )}
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {question.multiSelect && (
          <Button type="button" size="sm" disabled={answering || multiSel.size === 0} onClick={submitMulti}>
            {answering ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : null}
            确认选择（{multiSel.size}）
          </Button>
        )}
        {recommended && !recommended.needsInput && !question.multiSelect && (
          <Button type="button" size="sm" variant="secondary" disabled={answering} onClick={() => onAnswer(answerTextOf(recommended))}>
            <Sparkles className="size-3.5" aria-hidden />
            按推荐继续
          </Button>
        )}
        <DeadlineNote q={question} />
      </div>
      <p className="mt-1.5 text-[11px] text-muted-foreground">数字键选择 · ↑↓ 移动 · Enter 确认；也可以直接在下方输入框回复</p>
    </div>
  );
}

export const QuestionCard = memo(QuestionCardInner);

/** 已回答条目：答后固化（Codex request_user_input 历史格同构：问题+答复+answered 计数）。 */
export function AnsweredQuestionCard({ entry }: { entry: AnsweredQuestion }) {
  return (
    <div className="my-2 rounded-lg border border-border/70 bg-muted/30 px-3 py-2">
      <div className="flex items-start gap-2">
        {entry.autoAssumed
          ? <Timer className="mt-0.5 size-3.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden />
          : <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden />}
        <div className="min-w-0">
          <p className="text-xs text-muted-foreground">{entry.question}</p>
          <p className="mt-0.5 text-sm">
            {entry.answer ? entry.answer : '已处理（答复内容见下方对话）'}
            {entry.autoAssumed && <Badge variant="outline" className="ml-2 text-[10px]">自动填充 · 可改</Badge>}
          </p>
        </div>
      </div>
    </div>
  );
}
