// 「问 Agent」侧抽屉（批 1，openspec 2026-12-30-frontend-design-refactor-b12）：
// 对话在运营端的唯一形态——顶栏唤起的右侧抽屉，只做随问随答与页面上下文起草，
// 不再有独立整页视图（完整 Run 控制台在管理端 Lab）。
// 实时通道纪律：只接 live/ 一条（useRunSubscription → /api/agent/runs/{id}/events），
// 禁止引用 codex-workbench/event-stream.ts（批 1 起冻结新增引用）。
// 呈现纪律：只用业务语言状态（已收到/处理中/待补充/已生成草稿/已完成/失败），
// 不渲染事件流、trace、工具调用等运行内核细节。
import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, Send, Sparkles } from 'lucide-react';
import { createAskTask, friendlyError, getRun } from '../api';
import { RUN_CONNECTION_TEXT, useRunSubscription } from '../live';
import type { RunEvent } from '../types';
import { Button } from './ui/button';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from './ui/sheet';
import { Textarea } from './ui/textarea';

type TurnStatus = 'sending' | 'running' | 'waiting_input' | 'need_approval' | 'done' | 'failed' | 'interrupted';

interface Turn {
  id: number;
  question: string;
  answer: string;
  progressNote: string;
  status: TurnStatus;
  note: string;
  artifactCount: number;
  runId: string;
}

const STATUS_TEXT: Record<TurnStatus, string> = {
  sending: '已收到 · 正在提交',
  running: '已收到 · 处理中',
  waiting_input: '需要你补充信息',
  need_approval: '已生成待审批草稿',
  done: '已完成',
  failed: '这次没处理成功',
  interrupted: '已中断',
};

let turnSeq = 0;

export default function AskAgentDrawer({
  open,
  onOpenChange,
  contextLabel,
  prefill,
  onGoApprovals,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 当前模块的「组 · 页」标签，随问题一并带给 Agent。 */
  contextLabel: string | null;
  /** 打开时预填的提问（模块页「让 Agent 处理本页」模板）。 */
  prefill?: string;
  /** 跳审批中心（抽屉关闭后由壳切模块）。 */
  onGoApprovals: () => void;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState('');
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<number | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  // 预填同步用渲染期调整模式（React 官方模式，避免 effect 内 setState 级联）：
  // 每次以新 prefill 打开抽屉时把模板写入输入框，用户已编辑的内容不被覆盖。
  const [appliedPrefill, setAppliedPrefill] = useState<string | null>(null);
  if (open && prefill && appliedPrefill !== prefill) {
    setAppliedPrefill(prefill);
    setInput(prefill);
  }

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [turns, open]);

  const patchTurn = useCallback((id: number, patch: Partial<Turn> | ((t: Turn) => Partial<Turn>)) => {
    setTurns((prev) => prev.map((t) => (t.id === id ? { ...t, ...(typeof patch === 'function' ? patch(t) : patch) } : t)));
  }, []);

  const finishFromSnapshot = useCallback(async (turnId: number, runId: string) => {
    try {
      const snap = await getRun(runId);
      const artifacts = snap.artifacts?.length ?? 0;
      const verdict = typeof snap.conclusion?.verdict === 'string' ? snap.conclusion.verdict : '';
      patchTurn(turnId, (t) => ({
        artifactCount: artifacts,
        status: artifacts > 0 && t.status !== 'failed' ? 'need_approval' : t.status,
        note: verdict || t.note,
      }));
    } catch {
      // 快照补拉失败不影响事件流结论，静默即可。
    }
  }, [patchTurn]);

  const onEvent = useCallback((ev: RunEvent) => {
    if (activeTurnId === null) return;
    const p = (ev.payload ?? {}) as Record<string, unknown>;
    const str = (v: unknown) => (typeof v === 'string' ? v : '');
    switch (ev.type) {
      case 'message.delta': {
        const delta = str(p.delta_text ?? p.delta ?? p.text ?? p.content);
        if (!delta) return;
        const phase = str(p.phase ?? p.kind).toLowerCase();
        if (phase === 'answer' || phase === 'final') {
          patchTurn(activeTurnId, (t) => ({ answer: t.answer + delta, status: 'running' }));
        } else {
          // commentary 只作进展提示（业务语言一行），不渲染推理/事件细节。
          patchTurn(activeTurnId, { progressNote: delta.slice(0, 80) });
        }
        return;
      }
      case 'message.completed':
      case 'message.final': {
        const finalText = str(p.text ?? p.content);
        if (finalText) patchTurn(activeTurnId, { answer: finalText });
        return;
      }
      case 'input.required':
        patchTurn(activeTurnId, { status: 'waiting_input', note: '这个任务需要你补充信息，已挂到审批中心的「等待补充」区，补充后会接着跑，不用重来。' });
        return;
      case 'approval.required':
        patchTurn(activeTurnId, { status: 'need_approval', note: '草稿已生成并挂到审批中心，批准前不会对外执行。' });
        return;
      case 'run.completed': {
        const turnId = activeTurnId;
        patchTurn(turnId, (t) => ({ status: t.status === 'need_approval' ? 'need_approval' : 'done' }));
        if (activeRunId) void finishFromSnapshot(turnId, activeRunId);
        return;
      }
      case 'run.failed':
        patchTurn(activeTurnId, { status: 'failed', note: '处理过程中出了问题，可以换个说法重试；反复失败请到管理端运行控制台 Lab 查看。' });
        return;
      case 'run.cancelled':
      case 'run.interrupted':
        patchTurn(activeTurnId, { status: 'interrupted' });
        return;
      default:
        return;
    }
  }, [activeTurnId, activeRunId, patchTurn, finishFromSnapshot]);

  const connState = useRunSubscription(activeRunId, {
    onEvent,
    onSnapshotNeeded: () => {
      if (activeTurnId !== null && activeRunId) void finishFromSnapshot(activeTurnId, activeRunId);
    },
  });

  const send = useCallback(async () => {
    const text = input.trim();
    if (!text) return;
    setInput('');
    turnSeq += 1;
    const id = turnSeq;
    const full = contextLabel && !text.startsWith('基于【') && !text.startsWith('【页面')
      ? `【页面：${contextLabel}】${text}`
      : text;
    setTurns((prev) => [...prev, {
      id, question: text, answer: '', progressNote: '', status: 'sending', note: '', artifactCount: 0, runId: '',
    }]);
    setActiveTurnId(id);
    try {
      const { run_id } = await createAskTask(full);
      patchTurn(id, { runId: run_id, status: 'running' });
      setActiveRunId(run_id);
    } catch (err) {
      patchTurn(id, { status: 'failed', note: friendlyError(err, '提问没有提交成功，请稍后重试') });
    }
  }, [input, contextLabel, patchTurn]);

  const busy = turns.some((t) => t.status === 'sending' || t.status === 'running');

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-[430px] max-w-[94vw] flex-col p-0">
        <SheetHeader className="border-b px-5 py-4 text-left">
          <SheetTitle className="flex items-center gap-2.5 text-card-title"><span className="bx-icon-tile h-9 w-9"><Sparkles className="h-4 w-4" /></span> 问 Agent</SheetTitle>
          <SheetDescription className="text-xs leading-5">
            随问随答与本页起草都在这里；写动作只落草稿、去审批中心批准。
            {contextLabel ? ` 当前页面：${contextLabel}。` : ''}
          </SheetDescription>
        </SheetHeader>

        <div ref={scrollRef} className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {turns.length === 0 && (
            <div className="rounded-2xl border border-dashed p-5 text-sm">
              <p className="font-medium">想让 Agent 帮你处理什么？</p>
              <p className="mt-1 leading-6 text-muted-foreground">
                可以问经营问题、让它基于当前页面数据起草，或从模块页点「让 Agent 处理本页」带上下文提问。
                完整的运行过程（事件流、成本、trace）在管理端「运行控制台 Lab」。
              </p>
            </div>
          )}
          {turns.map((t) => (
            <div key={t.id} className="space-y-2">
              <div className="gradient-primary ml-8 rounded-2xl rounded-tr-md px-4 py-2.5 text-sm leading-6 text-white">{t.question}</div>
              <div className="mr-2 rounded-2xl rounded-tl-md border bg-card px-4 py-3 text-sm shadow-xs">
                <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground" role="status">
                  {(t.status === 'sending' || t.status === 'running') && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {STATUS_TEXT[t.status]}
                  {t.status === 'running' && <span className="font-normal">· {RUN_CONNECTION_TEXT[connState]}</span>}
                </p>
                {t.progressNote && t.status === 'running' && (
                  <p className="mt-1.5 truncate text-xs text-muted-foreground">{t.progressNote}</p>
                )}
                {t.answer && <p className="mt-2 whitespace-pre-wrap leading-6">{t.answer}</p>}
                {t.note && <p className="mt-2 leading-6 text-muted-foreground">{t.note}</p>}
                {(t.status === 'need_approval' || t.artifactCount > 0) && (
                  <Button size="sm" className="mt-2.5" onClick={onGoApprovals}>
                    去审批中心{t.artifactCount > 0 ? `（${t.artifactCount} 份草稿）` : ''}
                  </Button>
                )}
                {t.status === 'waiting_input' && (
                  <Button size="sm" variant="outline" className="mt-2.5" onClick={onGoApprovals}>去补充信息</Button>
                )}
              </div>
            </div>
          ))}
        </div>

        <div className="border-t px-5 py-4">
          <div className="flex items-end gap-2">
            <Textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void send();
                }
              }}
              placeholder="输入问题，Enter 发送…"
              rows={2}
              className="min-h-[44px] resize-none"
              aria-label="向 Agent 提问"
            />
            <Button size="icon" onClick={() => void send()} disabled={busy || !input.trim()} aria-label="发送">
              <Send className="h-4 w-4" />
            </Button>
          </div>
          <p className="mt-1.5 text-[11px] leading-4 text-muted-foreground">一次处理一个问题；结论只来自真实证据，缺证据会明说。</p>
        </div>
      </SheetContent>
    </Sheet>
  );
}
