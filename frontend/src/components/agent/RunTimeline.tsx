// 实时执行时间线（方案 §5.2）：展示执行摘要与真实工具事件，
// 不伪造思维链；模型等待显示已等待秒数。视觉沿用 LoopRoundsView
// 的轮次卡片语言（徽标 + 摘要行）。
import {
  AlertTriangle, ArrowRightLeft, CheckCircle2, CircleHelp, Compass, FileOutput,
  GitBranch, Loader2, MessageSquare, Play, Search, ShieldAlert, Sparkles,
  Wrench, XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { RUN_EVENT_LABELS, formatIntentConfidence, parseIntentInfo, type RunEvent } from '../../types';
import type { ToolCallState } from './runReducer';
import { fmtClock } from './statusMeta';
import { roleLabel } from './PlanView';
import { useNow } from './useNow';

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));

function eventIcon(type: string) {
  if (type === 'intent.identified') return <Compass className="h-3.5 w-3.5" />;
  if (type.startsWith('tool.')) return <Wrench className="h-3.5 w-3.5" />;
  if (type.startsWith('plan.')) return <GitBranch className="h-3.5 w-3.5" />;
  if (type.startsWith('agent.handoff')) return <ArrowRightLeft className="h-3.5 w-3.5" />;
  if (type.startsWith('agent.')) return <Sparkles className="h-3.5 w-3.5" />;
  if (type.startsWith('input.')) return <CircleHelp className="h-3.5 w-3.5" />;
  if (type.startsWith('approval.')) return <ShieldAlert className="h-3.5 w-3.5" />;
  if (type.startsWith('artifact.')) return <FileOutput className="h-3.5 w-3.5" />;
  if (type === 'evidence.added') return <Search className="h-3.5 w-3.5" />;
  if (type === 'critic.completed') return <ShieldAlert className="h-3.5 w-3.5" />;
  if (type === 'run.failed' || type === 'tool.failed') return <XCircle className="h-3.5 w-3.5" />;
  if (type === 'run.completed' || type === 'tool.completed') return <CheckCircle2 className="h-3.5 w-3.5" />;
  return <Play className="h-3.5 w-3.5" />;
}

function eventSummary(event: RunEvent, toolCalls: Record<string, ToolCallState>): string {
  const p = event.payload ?? {};
  if (event.type === 'intent.identified') {
    const info = parseIntentInfo(p);
    if (info) {
      return `意图：${info.label} · ${formatIntentConfidence(info)} · ${info.route === 'fast_path' ? '快速直答' : '完整分析'}${info.source === 'rule' ? ' · 规则识别' : ''}${info.rationale ? `。${info.rationale}` : ''}`;
    }
  }
  const direct = str(p.summary ?? p.message ?? p.note ?? p.question ?? p.error);
  if (direct) return direct;
  if (event.type === 'tool.started') {
    const decider = str(p.decider_source) === 'model' ? ' · 模型决定调用' : str(p.decider_source) ? ` · 决定来源 ${str(p.decider_source)}` : '';
    return `正在调用 ${str(p.tool) || '工具'}…${decider}`;
  }
  if (event.type === 'tool.completed') {
    const call = toolCalls[str(p.tool_call_id)];
    return call?.summary || `${str(p.tool) || '工具'} 已返回结果`;
  }
  if (event.type === 'tool.failed') return `${str(p.tool) || '工具'} 执行失败`;
  if (event.type === 'tool.outcome_unknown') return '工具已提交但未收到回执，结果未知：系统不会自动重发，请等待核对';
  if (event.type === 'evidence.added') return '已补充新的证据，结论将按新证据重新核验';
  if (event.type === 'plan.revised') return str(p.human_summary) || '计划已根据新信息调整，步骤总数可能变化';
  if (event.type === 'plan.updated') {
    const steps = Array.isArray(p.steps) ? (p.steps as Record<string, unknown>[]) : [];
    const degraded = steps.filter((s) => str(s.status) === 'degraded').length;
    return `计划状态更新：共 ${steps.length} 步${degraded ? `，${degraded} 步已降级` : ''}`;
  }
  if (event.type === 'reasoning.delta') return str(p.delta_text ?? p.text_delta ?? p.delta ?? p.text).slice(0, 120);
  if (event.type === 'reasoning.completed') return str(p.text).slice(0, 120) || '思考摘要已完成';
  if (event.type === 'message.delta') {
    const phase = str(p.phase);
    const label = phase === 'commentary' ? '中途汇报' : phase === 'answer' || phase === 'final' ? '回答生成中' : '流式文本';
    return `${label}：${str(p.delta_text ?? p.delta ?? p.text).slice(0, 100)}`;
  }
  if (event.type === 'plan.round') return str(p.rationale ?? p.label ?? p.summary);
  if (event.type === 'reflection.round') return str(p.note ?? p.summary);
  if (event.type === 'input.received') return '已收到你的补充，Agent 将评估是否需要调整计划';
  if (event.type === 'approval.required') return '已形成待批准动作，批准前不会执行任何对外动作';
  if (event.type === 'run.degraded') return '模型不可用，已降级为规则执行并明确标注';
  if (event.type === 'critic.completed') return '审查已完成';
  if (event.type === 'plan.phase' || event.type === 'message.status') return str(p.label ?? p.note ?? p.phase);
  if (event.type === 'plan.preview') return str(p.note) || '计划草稿已生成，模型规划中';
  if (event.type === 'plan.step_added') {
    const step = (p.step && typeof p.step === 'object' ? p.step : {}) as Record<string, unknown>;
    return str(step.title) ? `计划步：${str(step.title)}` : '计划步已生成';
  }
  if (event.type === 'conclusion.delta') {
    const kind = str(p.section_kind ?? p.kind);
    if (kind === 'gap') return '结论缺口节：列明缺项、已尝试路线与补齐入口';
    if (kind === 'risk') return '结论风险节：Critic 风险标注';
    const claim = (p.claim && typeof p.claim === 'object' ? p.claim : p) as Record<string, unknown>;
    return str(claim.text ?? claim.claim_text ?? p.text).slice(0, 120);
  }
  if (event.type === 'conclusion.emitted') {
    return str(p.quality) === 'partial' ? '降级结论已生成（部分核验，附缺口清单）' : '结论已生成';
  }
  if (event.type === 'tool.retry') return `第 ${typeof p.attempt === 'number' ? p.attempt : ''} 次重试${str(p.reason) ? `：${str(p.reason)}` : ''}`;
  if (event.type === 'tool.progress') {
    if (str(p.partial_args_text)) return `参数生成中：${str(p.partial_args_text).slice(0, 100)}`;
    return str(p.progress_label ?? p.label) || (typeof p.elapsed_s === 'number' ? `已运行 ${Math.round(p.elapsed_s)}s` : '');
  }
  if (event.type === 'watchdog.triggered') return str(p.note ?? p.summary) || '看门狗检测到停滞，正在恢复';
  if (event.type === 'watchdog.recovered') return str(p.note ?? p.summary) || '看门狗已恢复执行';
  if (event.type === 'decider.decision') return str(p.decision_label ?? p.decision ?? p.summary);
  if (event.type === 'tool.args_repaired') return '工具参数已自动修复';
  if (event.type === 'memory.recalled') return '已召回商家记忆';
  return '';
}

function ModelWaitLine({ since }: { since: number }) {
  const now = useNow(true);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return (
    <li className="flex items-center gap-2 rounded-xl border border-primary/30 bg-primary/5 px-4 py-3 text-sm" role="status">
      <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary" />
      <span>模型请求处理中 · 已等待 {seconds} 秒</span>
      <span className="text-xs text-muted-foreground">（无流式输出时按真实等待计时，不模拟打字）</span>
    </li>
  );
}

export default function RunTimeline({ events, toolCalls, modelWaitSince, active, replanNotes }: {
  events: RunEvent[];
  toolCalls: Record<string, ToolCallState>;
  modelWaitSince: number | null;
  active: boolean;
  replanNotes: string[];
}) {
  if (!events.length && !active) {
    return <p className="text-sm text-muted-foreground">暂无执行事件。任务受理后，理解、计划与工具执行会按真实发生顺序出现在这里。</p>;
  }
  return (
    <div className="space-y-4">
      {replanNotes.length > 0 && (
        <div className="rounded-xl border border-info-border bg-info-subtle/60 p-4 text-sm" role="status">
          {replanNotes.slice(-2).map((note) => <p key={note} className="leading-6">{note}</p>)}
        </div>
      )}
      <ol className="space-y-2" aria-label="执行时间线">
        {events.map((event) => {
          const summary = eventSummary(event, toolCalls);
          const danger = event.type === 'tool.failed' || event.type === 'run.failed' || event.type === 'tool.outcome_unknown';
          return (
            <li key={event.event_id || `${event.seq}-${event.type}`} className={`rounded-xl border px-4 py-3 text-sm ${danger ? 'border-danger-border bg-danger-subtle' : ''}`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className={danger ? 'text-destructive' : 'text-primary'}>{eventIcon(event.type)}</span>
                <span className="font-medium">{RUN_EVENT_LABELS[event.type] ?? event.type}</span>
                {event.agent_role && <Badge variant="secondary" className="text-[11px]">{roleLabel(event.agent_role)}</Badge>}
                {event.step_id && <Badge variant="outline" className="text-[11px]">{event.step_id}</Badge>}
                <span className="ml-auto text-xs tabular-nums text-muted-foreground">{fmtClock(event.occurred_at)}</span>
              </div>
              {summary && <p className={`mt-1 leading-6 ${danger ? 'text-destructive' : 'text-muted-foreground'}`}>{summary}</p>}
              {event.type === 'input.received' && str(event.payload?.text) && (
                <p className="mt-1 flex items-start gap-1.5 leading-6"><MessageSquare className="mt-1 h-3.5 w-3.5 shrink-0" />{str(event.payload.text)}</p>
              )}
              {event.type === 'tool.outcome_unknown' && (
                <p className="mt-1 flex items-center gap-1 text-xs text-destructive"><AlertTriangle className="h-3.5 w-3.5" />结果未知时先核对外部状态，不会自动重试写动作。</p>
              )}
            </li>
          );
        })}
        {active && modelWaitSince != null && <ModelWaitLine since={modelWaitSince} />}
        {active && modelWaitSince == null && events.length === 0 && (
          <li className="flex items-center gap-2 rounded-xl border px-4 py-3 text-sm text-muted-foreground" role="status">
            <Loader2 className="h-4 w-4 animate-spin" /> 任务已受理，等待首个执行事件…
          </li>
        )}
      </ol>
    </div>
  );
}
