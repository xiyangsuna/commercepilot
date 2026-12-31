// 结论降级呈现组件（证据门禁降级改造前端 2.1/2.2）：
// 置信度徽标（整单+逐节，高绿/中黄/低橙）、缺口清单（项/缺因/已尝试路线/补齐入口）、
// 假设明示（「假设·待确认」标记）、风险节、partial 降级结论视觉区分（不呈现为失败）、
// 完成回执四段卡（结论/置信度/缺口/触点数）。数据全部来自事件契约解析结果，不编造。
import { memo } from 'react';
import {
  AlertTriangle, ArrowRight, CheckCircle2, CircleHelp, Gauge, ListChecks,
  MousePointerClick, ShieldAlert, Sparkles,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import type { AgentEvidence } from '../../types';
import {
  CONFIDENCE_LABELS, assumptionBasisOf, severityLabel,
  type ConfidenceLevel, type GapItem, type RiskItem,
} from './conclusionContract';
import type { ConclusionSection } from './runReducer';
import SafeMarkdown from './SafeMarkdown';

/** 置信度徽标：高绿 / 中黄 / 低橙（确定性分级，非模型自报）。 */
export function ConfidenceBadge({ level, className }: { level: ConfidenceLevel | null; className?: string }) {
  if (!level) return null;
  const tone = level === 'high'
    ? 'border-success-border bg-success-subtle text-success'
    : level === 'medium'
      ? 'border-warning-border bg-warning-subtle text-warning-foreground-deep'
      : 'border-warning-border bg-warning-subtle text-warning-foreground-deep';
  return (
    <Badge variant="outline" className={cn('text-[11px]', tone, className)} title="置信度由确定性规则判定（来源数/覆盖/假设数），非模型自报">
      <Gauge className="mr-0.5 h-3 w-3" aria-hidden />{CONFIDENCE_LABELS[level]}
    </Badge>
  );
}

/** 结论质量徽标：verified 完整结论 / partial 降级结论（部分核验，不呈现为失败）。 */
export function QualityBadge({ quality }: { quality: 'verified' | 'partial' | '' }) {
  if (quality === 'verified') return <Badge variant="success" className="text-[11px]">完整结论</Badge>;
  if (quality === 'partial') return <Badge variant="warning" className="text-[11px]">降级结论 · 部分核验</Badge>;
  return null;
}

/** 假设明示标记：等级依据中含假设/默认/待确认条目时逐项标注。 */
export function AssumptionTags({ basis }: { basis: string[] }) {
  const assumptions = assumptionBasisOf(basis);
  if (!assumptions.length) return null;
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {assumptions.map((a) => (
        <Badge key={a} variant="warning" className="text-[11px]" title={a}>
          <Sparkles className="mr-0.5 h-3 w-3" aria-hidden />假设·待确认
        </Badge>
      ))}
    </span>
  );
}

/** 判定依据清单（整单/逐节共用）：来源数/覆盖/假设数等确定性依据。 */
export function BasisList({ basis, compact }: { basis: string[]; compact?: boolean }) {
  if (!basis.length) return null;
  return (
    <ul className={cn('space-y-0.5 text-xs leading-5 text-muted-foreground', compact ? '' : 'mt-1')}>
      {basis.map((b, i) => (
        <li key={i} className="flex items-start gap-1.5">
          <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-muted-foreground/60" aria-hidden />
          <span>{b}{/假设|默认|待确认|待核验/.test(b) && (
            <Badge variant="warning" className="ml-1.5 text-[10px]">假设·待确认</Badge>
          )}</span>
        </li>
      ))}
    </ul>
  );
}

export interface EvidenceClickProps {
  onEvidenceClick?: (evidenceId: string) => void;
  evidenceById?: Map<string, AgentEvidence>;
}

/** 证据角标行：推理行/结论节共用，点开即证据卡（经 onEvidenceClick 打开证据抽屉并高亮）。 */
export function EvidenceBadgeRow({ ids, onEvidenceClick, evidenceById, label = '依据证据' }: { ids: string[]; label?: string } & EvidenceClickProps) {
  if (!ids.length) return null;
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      {ids.map((id) => {
        const ev = evidenceById?.get(id);
        return (
          <button
            key={id}
            type="button"
            onClick={() => onEvidenceClick?.(id)}
            className="rounded-full border bg-background px-2 py-0.5 text-[11px] transition-colors hover:bg-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            title={ev ? `${ev.source} · ${ev.summary}` : `查看证据 ${id}`}
            aria-label={`查看证据：${ev ? ev.source : id}`}
          >
            {ev ? ev.source : id}
          </button>
        );
      })}
    </span>
  );
}

/** 缺口清单：项 / 缺因 / 已尝试路线 / 补齐入口按钮。 */
export const GapListView = memo(function GapListView({ gaps, onGapEntry }: {
  gaps: GapItem[];
  onGapEntry?: (gap: GapItem) => void;
}) {
  if (!gaps.length) return null;
  return (
    <ul className="space-y-2">
      {gaps.map((gap, i) => (
        <li key={`${gap.item}-${i}`} className="rounded-xl border border-warning-border bg-warning-subtle/60 px-4 py-3 text-sm">
          <p className="flex flex-wrap items-center gap-1.5 font-medium">
            <CircleHelp className="h-3.5 w-3.5 text-warning" aria-hidden />缺：{gap.item}
          </p>
          {gap.cause && <p className="mt-0.5 text-xs leading-5 text-muted-foreground">缺因：{gap.cause}</p>}
          {gap.attemptedRoutes.length > 0 && (
            <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
              已尝试路线：{gap.attemptedRoutes.join('；')}
            </p>
          )}
          {onGapEntry && (
            <Button size="sm" variant="outline" className="mt-2" onClick={() => onGapEntry(gap)}>
              {gap.entryLabel || '去补齐'}<ArrowRight className="ml-1 h-3.5 w-3.5" aria-hidden />
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
});

/** 风险节：Critic 风险标注（严重度 + 关联主张定位），不整单拦截。 */
export const RiskListView = memo(function RiskListView({ risks, onClaimJump }: {
  risks: RiskItem[];
  onClaimJump?: (claimIndex: number) => void;
}) {
  if (!risks.length) return null;
  return (
    <ul className="space-y-2">
      {risks.map((risk, i) => (
        <li key={i} className="rounded-xl border border-warning-border bg-warning-subtle/60 px-4 py-3 text-sm">
          <p className="flex flex-wrap items-center gap-1.5">
            <ShieldAlert className="h-3.5 w-3.5 text-warning-foreground-deep" aria-hidden />
            <Badge variant="warning" className="text-[11px]">{severityLabel(risk.severity)}</Badge>
            {risk.claimIndex != null && onClaimJump && (
              <button
                type="button"
                className="text-xs text-primary underline-offset-2 hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                onClick={() => onClaimJump(risk.claimIndex!)}
              >
                关联第 {risk.claimIndex + 1} 条主张
              </button>
            )}
          </p>
          <p className="mt-1 leading-6">{risk.text}</p>
        </li>
      ))}
    </ul>
  );
});

/** 单节主张渲染：文本 + 逐节置信度徽标 + 假设明示 + 证据角标 + 依据清单。 */
export const ClaimSectionView = memo(function ClaimSectionView({ section, claimOrdinal, ...evidenceProps }: {
  section: ConclusionSection;
  /** 主张序号（0 起，风险节定位锚点用）。 */
  claimOrdinal: number;
} & EvidenceClickProps) {
  return (
    <div id={`claim-${claimOrdinal}`} className="animate-in scroll-mt-24 fade-in duration-500">
      <div className="flex flex-wrap items-center gap-1.5">
        <ConfidenceBadge level={section.level} />
        <AssumptionTags basis={section.levelBasis} />
      </div>
      <div className="mt-1 text-[15px] leading-7">
        <SafeMarkdown text={section.text} className="space-y-2 text-[15px] leading-7" />
      </div>
      {section.evidenceIds.length > 0 && (
        <div className="mt-1.5">
          <EvidenceBadgeRow ids={section.evidenceIds} {...evidenceProps} />
        </div>
      )}
      {section.levelBasis.length > 0 && (
        <details className="mt-1.5">
          <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">判定依据</summary>
          <BasisList basis={section.levelBasis} compact />
        </details>
      )}
    </div>
  );
});

export interface ReceiptTouchpoints {
  input: number;
  approval: number;
  autoFilled: number;
}

/**
 * 完成回执四段卡：结论 / 置信度（等级+依据清单）/ 缺口（无缺口明示「无缺口」）/
 * 触点数（输入/审批分列、自动填充单列）。partial 以降级视觉呈现，不呈现为失败。
 */
export function ReceiptFourSections({
  sections, quality, confidenceLevel, confidenceBasis, gaps, risks, touchpoints,
  onGapEntry, fallbackText, ...evidenceProps
}: {
  sections: ConclusionSection[];
  quality: 'verified' | 'partial' | '';
  confidenceLevel: ConfidenceLevel | null;
  confidenceBasis: string[];
  gaps: GapItem[];
  risks: RiskItem[];
  touchpoints: ReceiptTouchpoints;
  onGapEntry?: (gap: GapItem) => void;
  /** 无分节时的整段结论兜底文本。 */
  fallbackText?: string;
} & EvidenceClickProps) {
  const claimSections = sections.filter((s) => s.kind === 'claim' && s.text);
  const sectionGaps = sections.filter((s) => s.kind === 'gap').flatMap((s) => s.gaps);
  const sectionRisks = sections.filter((s) => s.kind === 'risk').flatMap((s) => s.risks);
  const allGaps = gaps.length ? gaps : sectionGaps;
  const allRisks = risks.length ? risks : sectionRisks;
  const jumpToClaim = (idx: number) => {
    document.getElementById(`claim-${idx}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };
  const totalTouch = touchpoints.input + touchpoints.approval;
  return (
    <div className="space-y-4">
      {/* 一、结论 */}
      <section aria-label="回执 · 结论">
        <p className="flex flex-wrap items-center gap-2 text-xs font-semibold text-muted-foreground">
          <ListChecks className="h-3.5 w-3.5" aria-hidden />结论
          <QualityBadge quality={quality} />
          {quality === 'partial' && (
            <span className="font-normal">已按现有证据给出最佳结论，缺口见下方清单</span>
          )}
        </p>
        {claimSections.length > 0 ? (
          <div className="mt-1.5 space-y-3">
            {claimSections.map((s, i) => (
              <ClaimSectionView key={s.index} section={s} claimOrdinal={i} {...evidenceProps} />
            ))}
          </div>
        ) : fallbackText ? (
          <div className="mt-1.5 text-[15px] leading-7">
            <SafeMarkdown text={fallbackText} className="space-y-2 text-[15px] leading-7" />
          </div>
        ) : (
          <p className="mt-1 text-sm leading-6 text-muted-foreground">本轮已完成，成果见下方成果卡与右侧抽屉。</p>
        )}
      </section>

      {/* 二、置信度 */}
      <section aria-label="回执 · 置信度" className="border-t pt-4">
        <p className="flex flex-wrap items-center gap-2 text-xs font-semibold text-muted-foreground">
          <Gauge className="h-3.5 w-3.5" aria-hidden />置信度
          <ConfidenceBadge level={confidenceLevel} />
          {!confidenceLevel && <span className="font-normal">整单等级未下发，逐节等级见结论各节</span>}
        </p>
        <BasisList basis={confidenceBasis} />
      </section>

      {/* 三、缺口 */}
      <section aria-label="回执 · 缺口" className="border-t pt-4">
        <p className="flex flex-wrap items-center gap-2 text-xs font-semibold text-muted-foreground">
          <CircleHelp className="h-3.5 w-3.5" aria-hidden />缺口
          {allGaps.length > 0 && <span className="font-normal">共 {allGaps.length} 项，补齐后可提升置信度</span>}
        </p>
        <div className="mt-1.5">
          {allGaps.length > 0
            ? <GapListView gaps={allGaps} onGapEntry={onGapEntry} />
            : (
              <p className="flex items-center gap-1.5 text-sm text-success">
                <CheckCircle2 className="h-4 w-4" aria-hidden />无缺口，结论所需证据齐备
              </p>
            )}
        </div>
        {allRisks.length > 0 && (
          <div className="mt-3">
            <p className="flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
              <AlertTriangle className="h-3.5 w-3.5 text-warning-foreground-deep" aria-hidden />风险提示（Critic 标注）
            </p>
            <div className="mt-1.5">
              <RiskListView risks={allRisks} onClaimJump={jumpToClaim} />
            </div>
          </div>
        )}
      </section>

      {/* 四、触点数 */}
      <section aria-label="回执 · 触点数" className="border-t pt-4">
        <p className="flex flex-wrap items-center gap-2 text-xs font-semibold text-muted-foreground">
          <MousePointerClick className="h-3.5 w-3.5" aria-hidden />触点数
          <span className="font-normal">
            {totalTouch === 0 ? '本次全自动完成，你无需操作' : `本次你共操作 ${totalTouch} 次`}
          </span>
        </p>
        <div className="mt-1.5 flex flex-wrap gap-2 text-sm">
          <span className="rounded-full bg-muted/60 px-3 py-1">输入确认 {touchpoints.input} 次</span>
          <span className="rounded-full bg-muted/60 px-3 py-1">审批 {touchpoints.approval} 次</span>
          <span className="rounded-full bg-info-subtle px-3 py-1 text-accent-foreground">
            自动填充 {touchpoints.autoFilled} 次（无需你操作，可改）
          </span>
        </div>
      </section>
    </div>
  );
}
