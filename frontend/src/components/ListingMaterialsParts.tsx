// 批 3b 巨型文件拆分：ListingMaterials 的质检子组件（规则命中/质量分/
// 主图建议）与相关类型从主文件抽出，行为等价搬移。
import { Badge } from '@/components/ui/badge';
import type { ListingMaterial } from '../types';
import { ScoreBar } from './shared';

export interface RuleHit {
  field: string; word: string; type: string; rule: string;
  severity: string; suggestion: string;
  position?: [number, number]; occurrences?: number; action?: string;
}
export interface QualityIssue { dimension: string; issue: string; fix: string; severity: string; }
export interface QualityScore {
  completeness: number; compliance: number; evidence_coverage: number;
  overall: number; issues: QualityIssue[]; method?: string;
}
export interface MainImagePart { text: string; evidence_ids?: string[]; }
export interface MainImageSuggestion {
  main_title: MainImagePart; subtitle: MainImagePart; badge: MainImagePart;
  selling_point_strip: MainImagePart[]; layout?: Record<string, string>;
  evidence_ids?: string[]; source?: string; notes?: string[];
}
export interface TitleMetrics {
  char_count: number; hanzi_count: number; weight: number; weight_limit: number;
  limit_desc: string; platform_label?: string;
  keyword_density?: Record<string, number>;
  repeated_keywords?: { word: string; count: number }[];
}
export interface DeepFields {
  quality_score?: QualityScore; rule_hits?: RuleHit[];
  main_image_suggestion?: MainImageSuggestion; title_metrics?: TitleMetrics;
}
export interface ListingVersion extends ListingMaterial, DeepFields {
  angle: string; angle_label: string;
}
export type DeepMaterial = ListingMaterial & DeepFields & {
  versions?: ListingVersion[]; version_angles?: string[];
  versions_status?: string; versions_note?: string; versions_dropped?: string[];
};
export interface DeepView {
  quality?: QualityScore; hits: RuleHit[]; mainImage?: MainImageSuggestion;
  metrics?: TitleMetrics; evaluated?: boolean;
}

const RULE_LABELS: Record<string, string> = {
  title_too_long: '标题超长', title_too_short: '标题过短', title_empty: '标题为空',
  forbidden_symbol: '禁用符号', other_platform_word: '跨平台词', contact_info: '联系方式导流',
  keyword_stuffing: '关键词堆砌', keyword_density: '关键词密度', punctuation_abuse: '标点滥用',
  excessive_spaces: '连续空格', title_soft_word: '标题风险词', ad_law_absolute: '绝对化用语',
  ad_law_extreme: '广告法极限词', ad_law_extreme_bare_zui: '极限词「最」',
  unproven_efficacy: '未证实功效', brand_infringement: '品牌侵权',
  merchant_forbidden: '商家禁忌词', platform_forbidden: '平台违禁词',
};

function fieldLabel(field: string): string {
  const base: Record<string, string> = {
    title_cn: '中文标题', title_en: '英文标题',
  };
  if (base[field]) return base[field];
  const match = field.match(/^(\w+)\[(\d+)\]$/);
  if (match) {
    const names: Record<string, string> = {
      selling_points: '卖点', detail_sections: '详情章节',
      pricing_script: '定价话术', search_keywords: '搜索词',
    };
    return `${names[match[1]] ?? match[1]} ${Number(match[2]) + 1}`;
  }
  return field;
}

function severityBadge(severity: string) {
  if (severity === 'error') return <Badge variant="destructive">错误</Badge>;
  if (severity === 'warning') return <Badge variant="secondary">警告</Badge>;
  return <Badge variant="outline">提示</Badge>;
}

const ACTION_LABELS: Record<string, string> = {
  rewritten: '已改写', removed: '已移除', truncated: '已截断', flagged: '待人工',
};
const DIM_LABELS: Record<string, string> = {
  completeness: '完整度', compliance: '合规', evidence_coverage: '证据覆盖',
};

export function RuleHitsList({ hits, metrics }: { hits: RuleHit[]; metrics?: TitleMetrics }) {
  const counts = { error: 0, warning: 0, info: 0 } as Record<string, number>;
  hits.forEach((hit) => { counts[hit.severity] = (counts[hit.severity] ?? 0) + 1; });
  return (
    <div className="space-y-2">
      {metrics && (
        <p className="text-sm text-muted-foreground">
          标题度量：权重 {metrics.weight}/{metrics.weight_limit}（{metrics.limit_desc}）· 汉字 {metrics.hanzi_count} · 字符 {metrics.char_count}
          {metrics.repeated_keywords?.length
            ? ` · 重复词：${metrics.repeated_keywords.map((item) => `${item.word}×${item.count}`).join('、')}` : ''}
          {metrics.keyword_density && Object.keys(metrics.keyword_density).length
            ? ` · 关键词密度：${Object.entries(metrics.keyword_density).map(([kw, d]) => `${kw} ${(d * 100).toFixed(0)}%`).join('、')}` : ''}
        </p>
      )}
      <p className="text-sm">
        命中 {hits.length} 项（错误 {counts.error ?? 0} · 警告 {counts.warning ?? 0} · 提示 {counts.info ?? 0}）
      </p>
      {hits.length === 0 ? (
        <p className="text-sm text-muted-foreground">未命中任何平台规则，标题与文案合规。</p>
      ) : (
        <ul className="space-y-2">
          {hits.map((hit, index) => (
            <li key={index} className="rounded-md border p-2 text-sm">
              <span className="flex flex-wrap items-center gap-2">
                {severityBadge(hit.severity)}
                <span className="font-medium">{RULE_LABELS[hit.rule] ?? hit.rule}</span>
                <span>{fieldLabel(hit.field)}「{hit.word || '（空）'}」</span>
                {hit.position && <span className="text-muted-foreground">位置 {hit.position[0]}-{hit.position[1]}</span>}
                {hit.occurrences && hit.occurrences > 1 && <span className="text-muted-foreground">出现 {hit.occurrences} 次</span>}
                {hit.action && <Badge variant="outline">{ACTION_LABELS[hit.action] ?? hit.action}</Badge>}
              </span>
              <span className="mt-1 block text-muted-foreground">{hit.suggestion}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function QualityCard({ quality }: { quality: QualityScore }) {
  const dims = [
    { key: 'completeness', label: '完整度', value: quality.completeness },
    { key: 'compliance', label: '合规', value: quality.compliance },
    { key: 'evidence_coverage', label: '卖点证据覆盖', value: quality.evidence_coverage },
  ];
  return (
    <div className="space-y-3">
      <div className="flex items-baseline gap-3">
        <span className="tnum text-kpi font-extrabold">{quality.overall}</span>
        <span className="text-sm text-muted-foreground">综合分{quality.method ? `（${quality.method}）` : ''}</span>
      </div>
      {dims.map((dim) => (
        <div key={dim.key} className="grid grid-cols-[110px_1fr_36px] items-center gap-2 text-sm">
          <span>{dim.label}</span>
          <ScoreBar value={dim.value} />
          <span className="text-right font-medium">{dim.value}</span>
        </div>
      ))}
      {quality.issues.length > 0 && (
        <ul className="space-y-1 text-sm">
          {quality.issues.map((issue, index) => (
            <li key={index} className="flex flex-wrap items-center gap-2">
              {severityBadge(issue.severity)}
              <span className="font-medium">{DIM_LABELS[issue.dimension] ?? issue.dimension}</span>
              <span>{issue.issue}</span>
              <span className="text-muted-foreground">→ {issue.fix}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function MainImagePreview({ suggestion }: { suggestion: MainImageSuggestion }) {
  if (!suggestion.main_title?.text) return null;
  return (
    <div className="space-y-2">
      <div className="relative mx-auto aspect-video w-full max-w-md overflow-hidden rounded-lg border bg-muted/40">
        {suggestion.badge?.text && (
          <span className="absolute right-3 top-3 rounded-md bg-primary px-2 py-1 text-xs font-semibold text-primary-foreground">
            {suggestion.badge.text}
          </span>
        )}
        <div className="flex h-full flex-col items-center justify-center px-6 text-center">
          <p className="text-2xl font-bold leading-snug">{suggestion.main_title.text}</p>
          {suggestion.subtitle?.text && <p className="mt-2 text-sm text-muted-foreground">{suggestion.subtitle.text}</p>}
        </div>
        {suggestion.selling_point_strip.length > 0 && (
          <div className="absolute inset-x-0 bottom-0 flex flex-wrap justify-center gap-1 bg-background/85 px-3 py-2">
            {suggestion.selling_point_strip.map((part, index) => (
              <span key={index} className="rounded-full border px-2 py-0.5 text-xs">{part.text}</span>
            ))}
          </div>
        )}
      </div>
      <p className="text-sm text-muted-foreground">
        来源：{suggestion.source === 'merchant_params' ? '商家录入卖点（未生成）' : suggestion.source === 'selling_points' ? '生成卖点' : '无'}
        {suggestion.evidence_ids?.length ? ` · 证据：${suggestion.evidence_ids.join('、')}` : ''}
        {suggestion.layout?.main_title ? ` · ${suggestion.layout.main_title}` : ''}
      </p>
      {(suggestion.notes ?? []).map((note, index) => (
        <p key={index} className="text-sm text-muted-foreground">注意：{note}</p>
      ))}
    </div>
  );
}

export interface SpecRow { key: string; value: string; }


