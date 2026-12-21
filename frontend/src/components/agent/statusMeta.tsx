// Agent 四类状态徽标与通用展示小件（方案 §7.2：四类状态分离展示）。
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import {
  APPROVAL_STATUS_LABELS, EXECUTION_STATUS_LABELS, RESULT_QUALITY_LABELS,
  RUN_STATUS_LABELS, SIDE_EFFECT_LABELS,
  type ApprovalStatus, type ExecutionStatus, type ResultQuality, type RunStatus, type SideEffect,
} from '../../types';
import { streamModeBadgeVariant, streamModeHint, streamModeLabel } from '../streamMode';

type Variant = 'success' | 'warning' | 'danger' | 'info' | 'muted' | 'outline' | 'secondary';

const RUN_VARIANTS: Record<RunStatus, Variant> = {
  queued: 'muted', planning: 'info', running: 'info',
  waiting_input: 'warning', waiting_approval: 'warning',
  pausing: 'warning', paused: 'muted', cancelling: 'warning',
  cancelled: 'muted', completed: 'success', failed: 'danger', interrupted: 'danger',
};

export function RunStatusBadge({ status, className }: { status: RunStatus; className?: string }) {
  return (
    <Badge variant={RUN_VARIANTS[status]} className={className}>
      {(status === 'running' || status === 'planning') && <span className="live-breath mr-1 h-1.5 w-1.5 rounded-full bg-current" aria-hidden />}
      运行：{RUN_STATUS_LABELS[status]}
    </Badge>
  );
}

export function ResultQualityBadge({ quality }: { quality: ResultQuality }) {
  const variant: Variant = quality === 'verified' ? 'success' : quality === 'partial' ? 'warning' : quality === 'insufficient_evidence' ? 'warning' : 'muted';
  return <Badge variant={variant}>结果：{RESULT_QUALITY_LABELS[quality]}</Badge>;
}

export function ApprovalStatusBadge({ status }: { status: ApprovalStatus }) {
  const variant: Variant = status === 'approved' ? 'success' : status === 'pending' ? 'warning' : status === 'rejected' || status === 'expired' ? 'danger' : 'muted';
  return <Badge variant={variant}>批准：{APPROVAL_STATUS_LABELS[status]}</Badge>;
}

export function ExecutionStatusBadge({ status }: { status: ExecutionStatus }) {
  const variant: Variant = status === 'succeeded' ? 'success' : status === 'running' || status === 'pending' ? 'info' : status === 'failed' || status === 'unknown' ? 'danger' : 'muted';
  return <Badge variant={variant}>执行：{EXECUTION_STATUS_LABELS[status]}</Badge>;
}

export function SideEffectBadge({ sideEffect }: { sideEffect: SideEffect }) {
  const variant: Variant = sideEffect === 'commit' ? 'danger' : sideEffect === 'draft' ? 'warning' : 'muted';
  return <Badge variant={variant}>{SIDE_EFFECT_LABELS[sideEffect]}</Badge>;
}

export function RiskBadge({ risk }: { risk: string }) {
  const map: Record<string, { label: string; variant: Variant }> = {
    low: { label: '低风险', variant: 'success' },
    medium: { label: '中风险', variant: 'warning' },
    high: { label: '高风险', variant: 'danger' },
  };
  const meta = map[risk] ?? { label: `风险：${risk}`, variant: 'muted' as Variant };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function FourStatusBadges({ runStatus, resultQuality, approvalStatus, executionStatus, className }: {
  runStatus: RunStatus;
  resultQuality: ResultQuality;
  approvalStatus: ApprovalStatus;
  executionStatus: ExecutionStatus;
  className?: string;
}) {
  return (
    <span className={cn('inline-flex flex-wrap items-center gap-1.5', className)}>
      <RunStatusBadge status={runStatus} />
      <ResultQualityBadge quality={resultQuality} />
      <ApprovalStatusBadge status={approvalStatus} />
      <ExecutionStatusBadge status={executionStatus} />
    </span>
  );
}

export function shortHash(hash?: string | null): string {
  if (!hash) return '—';
  return hash.length > 12 ? `${hash.slice(0, 8)}…${hash.slice(-4)}` : hash;
}

export function fmtDateTime(ts?: string | null): string {
  if (!ts) return '—';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

export function fmtClock(ts?: string | null): string {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

export function isToday(ts?: string | null): boolean {
  if (!ts) return false;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return false;
  const now = new Date();
  return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
}

export const ARTIFACT_KIND_LABELS: Record<string, string> = {
  anomaly_report: '异常报告', disposition_plan: '处置方案', support_draft: '客服回复草稿',
  replenishment_plan: '补货建议', selection_report: '选品报告', listing_draft: '上架物料草稿',
  listing_material: '上架物料', review_report: '经营复盘', report: '报告',
  price_proposal: '调价提议', campaign_plan: '活动方案', ticket_draft: '工单草稿',
  summary: '摘要', plan: '方案',
};

export function artifactKindLabel(kind: string): string {
  return ARTIFACT_KIND_LABELS[kind] ?? kind;
}

export const DOMAIN_LABELS: Record<string, string> = {
  general: '综合经营', orders: '订单', inventory: '库存', products: '商品',
  selection: '选品', listing: '上架物料', support: '客服', customers: '客户',
  marketing: '营销', market: '市场洞察', hotspots: '热点', review: '经营复盘',
  aftersale: '售后',
};

export function domainLabel(domain?: string | null): string {
  if (!domain) return '综合经营';
  return DOMAIN_LABELS[domain] ?? domain;
}

/** 停止原因人话化（后端 stop_reason token 不直出；未知 token 原样保留便于核查）。 */
export function stopReasonLabel(reason?: string | null): string {
  if (!reason) return '';
  const map: Record<string, string> = {
    clarification_timeout: '澄清超时后按现有证据收尾',
    insufficient_evidence: '部分证据未齐备，已按现有证据降级收尾',
    budget_exceeded: '预算用尽，停在已完成部分',
    blocked_by_critic: 'Critic 拦截：证据不足以支撑写动作',
    plan_validation_failed: '计划校验未通过',
    user_cancelled: '用户停止',
    cancelled: '已取消',
    completed: '正常完成',
  };
  return map[reason] ?? reason;
}

/** 流式档位徽标：真流式/文本流/分阶段摘要；档位未下发时不渲染（不冒充）。 */
export function StreamModeBadge({ mode, className }: { mode?: string | null; className?: string }) {
  const label = streamModeLabel(mode ?? '');
  if (!label) return null;
  return (
    <Badge variant={streamModeBadgeVariant(mode ?? '')} className={cn('text-[11px]', className)} title={streamModeHint(mode ?? '')}>
      {label}
    </Badge>
  );
}

/** 本轮模型徽标：provider / model；模型未下发时不渲染。 */
export function RunModelBadge({ provider, model, className }: {
  provider?: string | null; model?: string | null; className?: string;
}) {
  if (!model) return null;
  const text = provider ? `${provider} / ${model}` : model;
  return (
    <Badge variant="outline" className={cn('max-w-56 truncate text-[11px]', className)} title={`本轮模型：${text}`}>
      模型 {text}
    </Badge>
  );
}

/** 执行模式中文标签：区分模型驱动 / 规划回退 / 快速通道 / 规则执行，不冒充。 */
export function executionModeLabel(mode?: string | null): string {
  if (!mode) return '执行模式未知';
  const map: Record<string, string> = {
    llm: 'LLM 规划', rule: '规则执行', rules: '规则执行', hybrid: '混合执行',
    mixed: '混合执行', degraded: '已降级（规则兜底）', llm_assisted: 'LLM 辅助',
    model_loop: '模型驱动', model: '模型驱动',
    plan_fallback: '规划模式（回退）', fallback: '规划模式（回退）',
    fast_path: '快速通道', fast: '快速通道', quick: '快速通道', direct: '快速通道',
  };
  return map[mode.trim().toLowerCase()] ?? mode;
}
