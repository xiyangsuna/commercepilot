import { useCallback, useEffect, useState } from 'react';
import { Download, FileText, Gauge, Image as ImageIcon, Layers, ListChecks, PackagePlus, Save, ShieldCheck, Sparkles, TriangleAlert } from 'lucide-react';
import { API_BASE, api, friendlyError, isUserFacingMessage, statusFriendlyMessage } from '../api';
import {
  loadDraftExtras, saveDraftExtras, writeListingPrefill,
  type ListingPrefill, type PrefillHighlight,
} from '../api-re';
import { loadSession } from '../auth';
import type { ListingMaterial, LlmStatus, ProductParamsInput } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DescriptionList, EmptyState, FormField, ScoreBar, SectionCard, StatusBadge, money, toast } from './shared';
import type { ListingCandidateSeed } from '../App';

const PLATFORMS = [
  { value: 'taobao', label: '淘宝' },
  { value: 'tmall', label: '天猫' },
  { value: 'pinduoduo', label: '拼多多' },
  { value: 'jd', label: '京东' },
  { value: 'douyin', label: '抖音电商' },
  { value: 'amazon', label: 'Amazon' },
  { value: 'aliexpress', label: '速卖通' },
  { value: 'shopee', label: 'Shopee' },
  { value: 'shopify', label: 'Shopify' },
];

const VERSION_ANGLES = [
  { value: 'functional', label: '功能型' },
  { value: 'scenario', label: '场景型' },
  { value: 'value', label: '性价比型' },
];

const RULE_LABELS: Record<string, string> = {
  title_too_long: '标题超长', title_too_short: '标题过短', title_empty: '标题为空',
  forbidden_symbol: '禁用符号', other_platform_word: '跨平台词', contact_info: '联系方式导流',
  keyword_stuffing: '关键词堆砌', keyword_density: '关键词密度', punctuation_abuse: '标点滥用',
  excessive_spaces: '连续空格', title_soft_word: '标题风险词', ad_law_absolute: '绝对化用语',
  ad_law_extreme: '广告法极限词', ad_law_extreme_bare_zui: '极限词「最」',
  unproven_efficacy: '未证实功效', brand_infringement: '品牌侵权',
  merchant_forbidden: '商家禁忌词', platform_forbidden: '平台违禁词',
};
const ACTION_LABELS: Record<string, string> = {
  rewritten: '已改写', removed: '已移除', truncated: '已截断', flagged: '待人工',
};
const DIM_LABELS: Record<string, string> = {
  completeness: '完整度', compliance: '合规', evidence_coverage: '证据覆盖',
};

interface RuleHit {
  field: string; word: string; type: string; rule: string;
  severity: string; suggestion: string;
  position?: [number, number]; occurrences?: number; action?: string;
}
interface QualityIssue { dimension: string; issue: string; fix: string; severity: string; }
interface QualityScore {
  completeness: number; compliance: number; evidence_coverage: number;
  overall: number; issues: QualityIssue[]; method?: string;
}
interface MainImagePart { text: string; evidence_ids?: string[]; }
interface MainImageSuggestion {
  main_title: MainImagePart; subtitle: MainImagePart; badge: MainImagePart;
  selling_point_strip: MainImagePart[]; layout?: Record<string, string>;
  evidence_ids?: string[]; source?: string; notes?: string[];
}
interface TitleMetrics {
  char_count: number; hanzi_count: number; weight: number; weight_limit: number;
  limit_desc: string; platform_label?: string;
  keyword_density?: Record<string, number>;
  repeated_keywords?: { word: string; count: number }[];
}
interface DeepFields {
  quality_score?: QualityScore; rule_hits?: RuleHit[];
  main_image_suggestion?: MainImageSuggestion; title_metrics?: TitleMetrics;
}
interface ListingVersion extends ListingMaterial, DeepFields {
  angle: string; angle_label: string;
}
type DeepMaterial = ListingMaterial & DeepFields & {
  versions?: ListingVersion[]; version_angles?: string[];
  versions_status?: string; versions_note?: string; versions_dropped?: string[];
};
interface DeepView {
  quality?: QualityScore; hits: RuleHit[]; mainImage?: MainImageSuggestion;
  metrics?: TitleMetrics; evaluated?: boolean;
}

const lines = (text: string) => text.split('\n').map((item) => item.trim()).filter(Boolean);
const commas = (text: string) => text.split(/[,，、\n]/).map((item) => item.trim()).filter(Boolean);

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

/** 深优化端点调用封装：相对 API 基址路径 + cookie 凭据（api.ts 补齐前组件内使用）。 */
async function listingFetch<T>(path: string, init?: RequestInit, timeoutMs = 30000): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      signal: ctrl.signal,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
    if (!response.ok) {
      let message = '';
      try {
        const body = (await response.json()) as { error?: { message?: string }; detail?: string };
        message = body?.error?.message ?? body?.detail ?? '';
      } catch { /* 非 JSON 错误走状态映射 */ }
      if (!message || !isUserFacingMessage(message)) {
        console.warn('[listing] error detail suppressed for user:', path, response.status, message);
        message = statusFriendlyMessage(response.status);
      }
      throw new Error(message.trim());
    }
    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('请求超时，请稍后重试');
    if (error instanceof Error && isUserFacingMessage(error.message)) throw error;
    console.warn('[listing] network error:', path, error);
    throw new Error('网络连接不稳定，请检查网络后重试');
  } finally {
    clearTimeout(timer);
  }
}

function RuleHitsList({ hits, metrics }: { hits: RuleHit[]; metrics?: TitleMetrics }) {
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

function QualityCard({ quality }: { quality: QualityScore }) {
  const dims = [
    { key: 'completeness', label: '完整度', value: quality.completeness },
    { key: 'compliance', label: '合规', value: quality.compliance },
    { key: 'evidence_coverage', label: '卖点证据覆盖', value: quality.evidence_coverage },
  ];
  return (
    <div className="space-y-3">
      <div className="flex items-baseline gap-3">
        <span className="text-3xl font-semibold">{quality.overall}</span>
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

function MainImagePreview({ suggestion }: { suggestion: MainImageSuggestion }) {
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

interface SpecRow { key: string; value: string; }

const FREIGHT_MODES = [
  { value: 'free_shipping', label: '包邮' },
  { value: 'per_item', label: '按件计费' },
  { value: 'per_weight', label: '按重量计费' },
  { value: 'template', label: '运费模板' },
];
const SHIP_WITHIN = [
  { value: '24h', label: '24 小时内发货' },
  { value: '48h', label: '48 小时内发货' },
  { value: '72h', label: '72 小时内发货' },
  { value: 'presale', label: '预售（下单后约定时间）' },
];
const CHANNEL_STATUSES = [
  { value: 'draft', label: '草稿' },
  { value: 'ready', label: '待发布' },
  { value: 'skip', label: '本渠道不上架' },
];

export default function ListingMaterials({ initialCategory, candidate, onMaterialChange, onPrefillToProducts }: { initialCategory: string; candidate?: ListingCandidateSeed | null; onMaterialChange?: (info: { materialId: string; status: string } | null) => void; onPrefillToProducts?: () => void }) {
  const [llmStatus, setLlmStatus] = useState<LlmStatus | null>(null);
  const [llmStatusNote, setLlmStatusNote] = useState('');
  const [productName, setProductName] = useState(candidate?.name ?? initialCategory);
  const [category, setCategory] = useState(candidate?.category ?? initialCategory);
  const [materialText, setMaterialText] = useState('');
  const [specs, setSpecs] = useState<SpecRow[]>([{ key: '', value: '' }]);
  const [scenarios, setScenarios] = useState('');
  const [sellingPoints, setSellingPoints] = useState('');
  const [forbiddenWords, setForbiddenWords] = useState('');
  const [platform, setPlatform] = useState('taobao');
  const [price, setPrice] = useState(candidate?.price_cny != null ? String(candidate.price_cny) : '');
  const [brand, setBrand] = useState('');
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [material, setMaterial] = useState<DeepMaterial | null>(null);
  const [loadId, setLoadId] = useState('');
  const [editTitleCn, setEditTitleCn] = useState('');
  const [editTitleEn, setEditTitleEn] = useState('');
  const [editPoints, setEditPoints] = useState('');
  const [editSections, setEditSections] = useState<{ section: string; content: string }[]>([]);
  const [editPricing, setEditPricing] = useState('');
  const [editKeywords, setEditKeywords] = useState('');
  const [wantVersions, setWantVersions] = useState(false);
  const [activeAngle, setActiveAngle] = useState<string | null>(null);
  const [generatingVersions, setGeneratingVersions] = useState(false);
  const [liveCheck, setLiveCheck] = useState<{ hits: RuleHit[]; metrics?: TitleMetrics } | null>(null);
  const [checking, setChecking] = useState(false);
  const [evaluated, setEvaluated] = useState<DeepView | null>(null);
  const [evaluating, setEvaluating] = useState(false);
  // 表单密度补强（refactor-re）：类目属性/运费发货/渠道发布，随物料草稿保存。
  const [attributes, setAttributes] = useState<SpecRow[]>([{ key: '', value: '' }]);
  const [freightMode, setFreightMode] = useState('free_shipping');
  const [shipWithin, setShipWithin] = useState('48h');
  const [shipFrom, setShipFrom] = useState('');
  const [channels, setChannels] = useState<Record<string, string>>({ taobao: 'ready' });
  const [prefilledAt, setPrefilledAt] = useState('');

  useEffect(() => {
    // /api/llm/status 为 admin-only：operator 不发请求，生成结果本身会标注模式。
    if (loadSession()?.user.role !== 'admin') {
      setLlmStatusNote('LLM 状态接口仅管理员可见；生成结果会如实标注是否需配置 LLM。');
      return;
    }
    let cancelled = false;
    void api.llmStatus()
      .then((status) => { if (!cancelled) setLlmStatus(status); })
      .catch(() => { if (!cancelled) setLlmStatusNote('LLM 状态未取到，生成结果会如实标注模式。'); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    setProductName(candidate?.name ?? initialCategory);
    setCategory(candidate?.category ?? initialCategory);
    if (candidate?.price_cny != null) setPrice(String(candidate.price_cny));
  }, [candidate, initialCategory]);

  const loadFields = useCallback((source: ListingMaterial) => {
    setEditTitleCn(source.title_cn ?? '');
    setEditTitleEn(source.title_en ?? '');
    setEditPoints((source.selling_points ?? []).map((point) => point.text).join('\n'));
    setEditSections((source.detail_sections ?? []).map((section) => ({ section: section.section ?? '', content: section.content ?? '' })));
    setEditPricing((source.pricing_script ?? []).join('\n'));
    setEditKeywords((source.search_keywords ?? []).join('、'));
  }, []);

  const applyMaterial = useCallback((next: DeepMaterial) => {
    setMaterial(next);
    loadFields(next);
    setActiveAngle(next.versions?.length ? next.versions[0].angle : null);
    setLiveCheck(null);
    setEvaluated(null);
    setPrefilledAt('');
    // 草稿扩展字段（类目属性/运费/渠道）从本地物料草稿恢复。
    const extras = loadDraftExtras(next.material_id);
    if (extras) {
      setAttributes(extras.attributes.length ? extras.attributes.map((a) => ({ key: a.name, value: a.value })) : [{ key: '', value: '' }]);
      setFreightMode(extras.shipping.freight_mode);
      setShipWithin(extras.shipping.ship_within);
      setShipFrom(extras.shipping.ship_from);
      setChannels(extras.channels);
    }
    // deep-placement：向上架物料工作台回报物料状态，驱动工作台步骤指示。
    onMaterialChange?.({ materialId: next.material_id, status: next.status });
  }, [loadFields, onMaterialChange]);

  const currentExtras = useCallback(() => ({
    attributes: attributes.filter((row) => row.key.trim()).map((row) => ({ name: row.key.trim(), value: row.value.trim() })),
    shipping: { freight_mode: freightMode, ship_within: shipWithin, ship_from: shipFrom.trim() },
    channels,
  }), [attributes, channels, freightMode, shipFrom, shipWithin]);

  const applyVersion = (version: ListingVersion) => {
    loadFields(version);
    setActiveAngle(version.angle);
    setLiveCheck(null);
    setEvaluated(null);
    toast.success(`已载入${version.angle_label}版本到编辑区，保存后成为当前物料`);
  };

  const buildParams = (): ProductParamsInput | null => {
    const errors: Record<string, string> = {};
    if (!productName.trim()) errors.productName = '请输入产品名称';
    if (!category.trim()) errors.category = '请输入类目';
    const priceValue = price.trim() ? Number(price) : null;
    if (price.trim() && (priceValue == null || !Number.isFinite(priceValue) || priceValue < 0)) errors.price = '售价须为非负数字';
    setFormErrors(errors);
    if (Object.keys(errors).length) return null;
    const specDict: Record<string, string> = {};
    specs.forEach((row) => { if (row.key.trim()) specDict[row.key.trim()] = row.value.trim(); });
    return {
      product_name: productName.trim(),
      category: category.trim(),
      material: materialText.trim(),
      specs: specDict,
      scenarios: lines(scenarios),
      core_selling_points: lines(sellingPoints),
      forbidden_words: commas(forbiddenWords),
      target_platform: platform,
      price_cny: priceValue,
      brand: brand.trim(),
    };
  };

  const generate = async (fromSelection: boolean) => {
    const params = buildParams();
    if (!params) return;
    setGenerating(true);
    setError('');
    try {
      let result: DeepMaterial;
      if (wantVersions) {
        const angles = VERSION_ANGLES.map((item) => item.value);
        result = fromSelection
          ? await listingFetch<DeepMaterial>('/api/listing/materials/from-selection', {
              method: 'POST',
              body: JSON.stringify({
                params,
                candidate: candidate ? {
                  name: candidate.name, category: candidate.category, price_cny: candidate.price_cny,
                  cost_cny: candidate.cost_cny, verdict: candidate.verdict, total_score: candidate.total_score,
                  confidence: candidate.confidence, platforms: candidate.platforms,
                } : null,
                versions: angles,
              }),
            }, 300000)
          : await listingFetch<DeepMaterial>('/api/listing/materials', {
              method: 'POST',
              body: JSON.stringify({ params, versions: angles }),
            }, 300000);
      } else {
        result = (fromSelection
          ? await api.createListingFromSelection(params, candidate ? {
              name: candidate.name, category: candidate.category, price_cny: candidate.price_cny,
              cost_cny: candidate.cost_cny, verdict: candidate.verdict, total_score: candidate.total_score,
              confidence: candidate.confidence, platforms: candidate.platforms,
            } : null)
          : await api.createListingMaterial(params)) as DeepMaterial;
      }
      applyMaterial(result);
      if (result.status === 'needs_llm') toast.warning('需先补充产品参数或配置智能生成服务');
      else if (result.generation_mode === 'rule_template') toast.warning('已生成规则模板草稿，请人工定稿并补齐缺失参数');
      else toast.success(`物料已生成（${result.material_id}）${result.versions?.length ? `，含 ${result.versions.length} 个版本` : ''}，请人工定稿后导出`);
    } catch (err) {
      setError(friendlyError(err, '物料生成失败'));
    } finally {
      setGenerating(false);
    }
  };

  const generateVersions = async () => {
    if (!material) return;
    setGeneratingVersions(true);
    try {
      const updated = await listingFetch<DeepMaterial>(
        `/api/listing/materials/${encodeURIComponent(material.material_id)}/versions`,
        { method: 'POST', body: JSON.stringify({ angles: VERSION_ANGLES.map((item) => item.value) }) },
        300000);
      applyMaterial(updated);
      if (updated.versions_status === 'needs_llm') toast.warning('版本生成未完成，请补充参数后重试');
      else if (updated.versions_status === 'rule_template') toast.warning('已生成规则模板版本，请人工挑选定稿');
      else toast.success(`已生成 ${updated.versions?.length ?? 0} 个版本，可切换挑选`);
    } catch (err) {
      toast.error(friendlyError(err, '版本生成失败'));
    } finally {
      setGeneratingVersions(false);
    }
  };

  const saveEdits = async () => {
    if (!material) return;
    setSaving(true);
    try {
      const updated = await api.updateListingMaterial(material.material_id, {
        title_cn: editTitleCn,
        title_en: editTitleEn,
        selling_points: lines(editPoints).map((text) => ({ text, evidence_ids: [] })),
        detail_sections: editSections.filter((section) => section.section.trim() || section.content.trim()),
        pricing_script: lines(editPricing),
        search_keywords: commas(editKeywords),
        target_platform: platform,
      }) as DeepMaterial;
      applyMaterial(updated);
      // 类目属性/运费/渠道随物料草稿保存（后端物料编辑白名单外字段存本地草稿）。
      saveDraftExtras(material.material_id, currentExtras());
      toast.success(updated.guardrail_flags.length ? `已保存，护栏复检发现 ${updated.guardrail_flags.length} 处需人工处理` : '已保存，护栏复检通过');
    } catch (err) {
      toast.error(friendlyError(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  /** Sidekick 式预填：生成结果写入交接键并跳商品中心新建，保存才落库。 */
  const prefillToProducts = () => {
    if (!material) return;
    const priceValue = price.trim() ? Number(price) : null;
    const validPrice = priceValue != null && Number.isFinite(priceValue) && priceValue >= 0 ? priceValue : null;
    const mainImage = deepView?.mainImage;
    const mainImageCopy = mainImage?.main_title?.text
      ? [mainImage.main_title.text, mainImage.subtitle?.text, mainImage.badge?.text,
        ...(mainImage.selling_point_strip ?? []).map((part) => part.text)].filter(Boolean).join('｜')
      : '';
    const angleLabel = activeVersion?.angle_label ?? null;
    const agentLabel = angleLabel ? `智能生成 · ${angleLabel}版本` : '智能生成';
    const generatedFields = ['title', 'main_image_copy', 'selling_points', 'detail_sections', 'search_keywords', 'pricing_script'];
    const highlights: Record<string, PrefillHighlight> = {
      title: { source: 'agent_generated', label: agentLabel },
      main_image_copy: { source: 'agent_generated', label: agentLabel },
      selling_points: { source: 'agent_generated', label: agentLabel },
      detail_sections: { source: 'agent_generated', label: agentLabel },
      search_keywords: { source: 'agent_generated', label: agentLabel },
      pricing_script: { source: 'agent_generated', label: agentLabel },
      skus: { source: 'merchant_input', label: '商家录入规格' },
      category: candidate
        ? { source: 'candidate', label: '选品候选带入' }
        : { source: 'merchant_input', label: '商家录入' },
      price: candidate?.price_cny != null
        ? { source: 'candidate', label: '选品候选售价' }
        : { source: 'merchant_input', label: '商家录入' },
      attributes: { source: 'merchant_input', label: '商家录入' },
      shipping: { source: 'merchant_input', label: '商家录入' },
      channels: { source: 'merchant_input', label: '商家录入' },
    };
    const extras = currentExtras();
    const prefill: ListingPrefill = {
      title: editTitleCn.trim(),
      category: category.trim(),
      price: validPrice,
      skus: specs.filter((row) => row.key.trim() || row.value.trim()).map((row) => ({
        spec: row.key.trim() ? `${row.key.trim()}：${row.value.trim()}` : row.value.trim(),
        price: validPrice,
        stock: null,
      })),
      main_image_copy: mainImageCopy,
      generated_fields: generatedFields,
      source: 'listing_agent',
      version: 1,
      material_id: material.material_id,
      angle: activeAngle,
      angle_label: angleLabel,
      created_at: new Date().toISOString(),
      title_en: editTitleEn.trim(),
      brand: brand.trim(),
      platform,
      selling_points: lines(editPoints),
      detail_sections: editSections.filter((section) => section.section.trim() || section.content.trim()),
      search_keywords: commas(editKeywords),
      pricing_script: lines(editPricing),
      main_image: mainImage?.main_title?.text ? {
        main_title: mainImage.main_title.text,
        subtitle: mainImage.subtitle?.text ?? '',
        badge: mainImage.badge?.text ?? '',
        selling_point_strip: (mainImage.selling_point_strip ?? []).map((part) => part.text),
      } : null,
      attributes: extras.attributes,
      shipping: extras.shipping,
      channels: extras.channels,
      highlights,
      quality: deepView?.quality ? {
        overall: deepView.quality.overall,
        completeness: deepView.quality.completeness,
        compliance: deepView.quality.compliance,
        evidence_coverage: deepView.quality.evidence_coverage,
      } : null,
    };
    writeListingPrefill(prefill);
    saveDraftExtras(material.material_id, extras);
    setPrefilledAt(prefill.created_at);
    toast.success('已预填到商品编辑：到商品中心核对高亮字段，保存后才落库');
    if (onPrefillToProducts) {
      onPrefillToProducts();
    } else {
      // 导航回调未接线时广播事件，协调者在 App 层监听跳商品中心。
      window.dispatchEvent(new CustomEvent('cp:navigate', { detail: { route: 'products', create: true } }));
    }
  };

  const checkTitleLive = async () => {
    setChecking(true);
    try {
      const result = await listingFetch<{ rule_hits: RuleHit[]; title_metrics: TitleMetrics }>(
        '/api/listing/rules/check', {
          method: 'POST',
          body: JSON.stringify({
            title_cn: editTitleCn, title_en: editTitleEn, platform,
            keywords: commas(editKeywords), forbidden_words: commas(forbiddenWords),
            search_keywords: commas(editKeywords),
          }),
        });
      setLiveCheck({ hits: result.rule_hits, metrics: result.title_metrics });
    } catch (err) {
      toast.error(friendlyError(err, '标题规则检查失败'));
    } finally {
      setChecking(false);
    }
  };

  const evaluateCurrent = async () => {
    setEvaluating(true);
    try {
      const result = await listingFetch<{
        quality_score: QualityScore; rule_hits: RuleHit[];
        title_metrics: TitleMetrics; main_image_suggestion: MainImageSuggestion;
      }>('/api/listing/quality/evaluate', {
        method: 'POST',
        body: JSON.stringify({
          listing: {
            title_cn: editTitleCn, title_en: editTitleEn, target_platform: platform,
            product_params: material?.product_params,
            selling_points: lines(editPoints).map((text) => ({ text, evidence_ids: [] })),
            detail_sections: editSections, pricing_script: lines(editPricing),
            search_keywords: commas(editKeywords),
          },
          platform, forbidden_words: commas(forbiddenWords),
        }),
      });
      setEvaluated({
        quality: result.quality_score, hits: result.rule_hits,
        metrics: result.title_metrics, mainImage: result.main_image_suggestion,
        evaluated: true,
      });
    } catch (err) {
      toast.error(friendlyError(err, '质量评估失败'));
    } finally {
      setEvaluating(false);
    }
  };

  const exportMaterial = async (format: 'md' | 'txt') => {
    if (!material) return;
    try {
      const text = await api.exportListingMaterial(material.material_id, format);
      const url = URL.createObjectURL(new Blob([text], { type: format === 'md' ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = `${material.material_id}.${format}`;
      link.click();
      URL.revokeObjectURL(url);
      toast.success(`物料已导出为 ${format.toUpperCase()}`);
    } catch (err) {
      toast.error(friendlyError(err, '导出失败'));
    }
  };

  const loadMaterial = async () => {
    if (!loadId.trim()) return;
    setError('');
    try {
      applyMaterial(await api.getListingMaterial(loadId.trim()) as DeepMaterial);
      toast.success('物料已载入');
    } catch (err) {
      setError(friendlyError(err, '物料载入失败'));
    }
  };

  const needsLlm = material?.status === 'needs_llm';
  const activeVersion = material?.versions?.find((version) => version.angle === activeAngle) ?? null;
  const deepSource: DeepFields | null = activeVersion ?? material;
  const deepView: DeepView | null = evaluated ?? (deepSource ? {
    quality: deepSource.quality_score, hits: deepSource.rule_hits ?? [],
    metrics: deepSource.title_metrics, mainImage: deepSource.main_image_suggestion,
  } : null);

  return (
    <SectionCard
      title="第②步 · 生成物料与版本"
      description="录入产品事实参数后生成标题/卖点/详情草稿，做版本挑选与质量评分后预填到商品编辑，保存才落库。未配置智能生成服务时生成规则模板草稿并明示，发布前须人工定稿。"
    >
      {llmStatus ? (
        <Alert variant={llmStatus.enabled ? 'success' : 'warning'}>
          <Sparkles className="h-4 w-4" />
          <AlertTitle>{llmStatus.mode_label}{llmStatus.enabled ? ` · ${llmStatus.provider ?? ''} / ${llmStatus.model ?? ''}` : ''}</AlertTitle>
          <AlertDescription>
            {llmStatus.enabled
              ? '物料由智能生成服务基于下方产品参数生成，卖点引用证据校验，保存时复检护栏。'
              : '当前为规则模式：将基于商家参数生成规则模板草稿并明示，配置智能生成服务后可生成更完整的成稿。'}
          </AlertDescription>
        </Alert>
      ) : llmStatusNote ? (
        <Alert variant="info"><Sparkles className="h-4 w-4" /><AlertTitle>LLM 状态</AlertTitle><AlertDescription>{llmStatusNote}</AlertDescription></Alert>
      ) : null}

      {candidate && (
        <Alert variant="info" className="mt-3">
          <FileText className="h-4 w-4" />
          <AlertTitle>已带入选品候选</AlertTitle>
          <AlertDescription>
            {candidate.name} · 结论 {candidate.verdict.toUpperCase()} · 总分 {candidate.total_score == null ? '无信号' : candidate.total_score.toFixed(1)} · 售价 {money(candidate.price_cny)} · 拿货价 {money(candidate.cost_cny)}。点「从选品候选生成」会把候选上下文传给后端。
          </AlertDescription>
        </Alert>
      )}

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <FormField label="产品名称" error={formErrors.productName}>
          <Input value={productName} placeholder="如 座椅缝隙收纳盒" onChange={(event) => setProductName(event.target.value)} />
        </FormField>
        <FormField label="类目" error={formErrors.category}>
          <Input value={category} placeholder="如 车载收纳" onChange={(event) => setCategory(event.target.value)} />
        </FormField>
        <FormField label="材质">
          <Input value={materialText} placeholder="如 ABS+植绒内衬" onChange={(event) => setMaterialText(event.target.value)} />
        </FormField>
        <FormField label="目标平台">
          <Select value={platform} onValueChange={setPlatform}>
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              {PLATFORMS.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
            </SelectContent>
          </Select>
        </FormField>
        <FormField label="售价（元，可选）" error={formErrors.price}>
          <Input type="number" min={0} step="0.01" value={price} placeholder="如 49.9" onChange={(event) => setPrice(event.target.value)} />
        </FormField>
        <FormField label="自有品牌（可选）">
          <Input value={brand} placeholder="自有品牌名；竞品品牌词会被护栏拦截" onChange={(event) => setBrand(event.target.value)} />
        </FormField>
      </div>

      <div className="mt-4">
        <p className="mb-2 text-sm font-medium">规格参数</p>
        <div className="space-y-2">
          {specs.map((row, index) => (
            <div key={index} className="grid gap-2 sm:grid-cols-[1fr_2fr_auto]">
              <Input value={row.key} placeholder="参数名，如 尺寸" onChange={(event) => setSpecs(specs.map((item, i) => i === index ? { ...item, key: event.target.value } : item))} />
              <Input value={row.value} placeholder="参数值，如 32×12×8cm" onChange={(event) => setSpecs(specs.map((item, i) => i === index ? { ...item, value: event.target.value } : item))} />
              <Button variant="outline" onClick={() => setSpecs(specs.length > 1 ? specs.filter((_, i) => i !== index) : [{ key: '', value: '' }])}>删除</Button>
            </div>
          ))}
        </div>
        <Button variant="outline" size="sm" className="mt-2" onClick={() => setSpecs([...specs, { key: '', value: '' }])}>添加规格</Button>
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <FormField label="使用场景（每行一个）">
          <Textarea rows={3} value={scenarios} placeholder={'主驾座椅缝隙\n副驾收纳手机钥匙'} onChange={(event) => setScenarios(event.target.value)} />
        </FormField>
        <FormField label="核心卖点（每行一个，须为可验证事实）">
          <Textarea rows={3} value={sellingPoints} placeholder={'防滑底座不晃动\n大容量可放两部手机'} onChange={(event) => setSellingPoints(event.target.value)} />
        </FormField>
        <FormField label="禁忌词（逗号分隔，生成与保存时护栏拦截）" className="sm:col-span-2">
          <Input value={forbiddenWords} placeholder="如 全网第一，绝对防漏" onChange={(event) => setForbiddenWords(event.target.value)} />
        </FormField>
      </div>

      <div className="mt-4 rounded-lg border p-3">
        <p className="text-sm font-medium">类目属性</p>
        <p className="mt-1 text-xs text-muted-foreground">按类目填写属性（如 适用车型/安装方式），随物料草稿保存并预填到商品编辑。</p>
        <div className="mt-2 space-y-2">
          {attributes.map((row, index) => (
            <div key={index} className="grid gap-2 sm:grid-cols-[1fr_2fr_auto]">
              <Input value={row.key} placeholder="属性名，如 适用车型" onChange={(event) => setAttributes(attributes.map((item, i) => i === index ? { ...item, key: event.target.value } : item))} />
              <Input value={row.value} placeholder="属性值，如 通用型" onChange={(event) => setAttributes(attributes.map((item, i) => i === index ? { ...item, value: event.target.value } : item))} />
              <Button variant="outline" onClick={() => setAttributes(attributes.length > 1 ? attributes.filter((_, i) => i !== index) : [{ key: '', value: '' }])}>删除</Button>
            </div>
          ))}
        </div>
        <Button variant="outline" size="sm" className="mt-2" onClick={() => setAttributes([...attributes, { key: '', value: '' }])}>添加属性</Button>
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        <FormField label="运费方式">
          <Select value={freightMode} onValueChange={setFreightMode}>
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              {FREIGHT_MODES.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
            </SelectContent>
          </Select>
        </FormField>
        <FormField label="发货时效">
          <Select value={shipWithin} onValueChange={setShipWithin}>
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              {SHIP_WITHIN.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
            </SelectContent>
          </Select>
        </FormField>
        <FormField label="发货地">
          <Input value={shipFrom} placeholder="如 浙江杭州" onChange={(event) => setShipFrom(event.target.value)} />
        </FormField>
      </div>

      <div className="mt-4 rounded-lg border p-3">
        <p className="text-sm font-medium">渠道发布状态</p>
        <div className="mt-2 grid gap-2 sm:grid-cols-3">
          {PLATFORMS.slice(0, 6).map((item) => (
            <div key={item.value} className="flex items-center justify-between gap-2 rounded-md border px-2 py-1.5">
              <span className="text-sm">{item.label}</span>
              <Select value={channels[item.value] ?? 'draft'} onValueChange={(value) => setChannels({ ...channels, [item.value]: value })}>
                <SelectTrigger className="w-[110px]"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {CHANNEL_STATUSES.map((status) => <SelectItem key={status.value} value={status.value}>{status.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          ))}
        </div>
        <p className="mt-2 text-xs text-muted-foreground">渠道状态随物料草稿保存，预填后在商品页确认发布；此处不直接上架。</p>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button disabled={generating} onClick={() => void generate(false)}><Sparkles /> {generating ? '生成中…' : '生成物料'}</Button>
        <Button variant="outline" disabled={generating || !candidate} title={candidate ? '' : '先在选品页选 GO/WATCH 候选送入上架'} onClick={() => void generate(true)}>从选品候选生成</Button>
        <Button variant={wantVersions ? 'default' : 'outline'} aria-pressed={wantVersions} onClick={() => setWantVersions(!wantVersions)}>
          <Layers /> 同时生成三版本{wantVersions ? '（已开启）' : ''}
        </Button>
        <span className="flex items-center gap-2">
          <Input className="w-[190px]" value={loadId} placeholder="物料 ID，如 mat-xxxx" onChange={(event) => setLoadId(event.target.value)} />
          <Button variant="outline" onClick={() => void loadMaterial()}>载入物料</Button>
        </span>
      </div>
      {wantVersions && <p className="mt-2 text-sm text-muted-foreground">三版本：功能型 / 场景型 / 性价比型，同一事实口径不同表达角度，生成后可切换挑选；未配置智能生成服务时如实提示。</p>}

      {error && <Alert variant="destructive" className="mt-4"><TriangleAlert className="h-4 w-4" /><AlertTitle>物料操作失败</AlertTitle><AlertDescription>{error}</AlertDescription></Alert>}

      {material && needsLlm && (
        <div className="mt-4 space-y-4">
          <Alert variant="warning">
            <TriangleAlert className="h-4 w-4" />
            <AlertTitle>需配置智能生成服务</AlertTitle>
            <AlertDescription>
              <p>{material.note || '未配置 LLM，未生成任何模板文案。'}</p>
              <p className="mt-1">物料记录 {material.material_id} 已保存产品参数；请补充产品名称、类目与卖点后重新生成，或联系管理员配置智能生成服务。</p>
            </AlertDescription>
          </Alert>
          {material.main_image_suggestion?.main_title?.text && (
            <div>
              <p className="mb-2 flex items-center gap-2 text-sm font-medium"><ImageIcon className="h-4 w-4" /> 主图建议（基于商家录入卖点，生成后按成稿更新）</p>
              <MainImagePreview suggestion={material.main_image_suggestion} />
            </div>
          )}
        </div>
      )}

      {material && !needsLlm && (
        <div className="mt-4 space-y-4">
          <DescriptionList items={[
            { label: '物料 ID', value: material.material_id },
            { label: '状态', value: <StatusBadge status={material.status} /> },
            { label: '生成模式', value: material.generation_mode === 'rule_template' ? '规则模板草稿' : material.generation_mode === 'llm' ? '智能生成' : material.generation_mode },
            { label: '目标平台', value: PLATFORMS.find((item) => item.value === material.target_platform)?.label ?? material.target_platform },
            { label: '引用证据', value: material.evidence_ids.length ? material.evidence_ids.join('、') : '无（卖点将标注推测）', span: true },
            ...(material.note ? [{ label: '说明', value: material.note, span: true }] : []),
          ]} />
          {material.guardrail_flags.length > 0 && (
            <Alert variant="warning">
              <TriangleAlert className="h-4 w-4" />
              <AlertTitle>护栏复检发现 {material.guardrail_flags.length} 处</AlertTitle>
              <AlertDescription>
                <ul className="list-disc space-y-1 pl-5">
                  {material.guardrail_flags.map((flag, index) => <li key={index}>{flag.field}「{flag.word}」：{flag.suggestion}</li>)}
                </ul>
              </AlertDescription>
            </Alert>
          )}

          <div className="rounded-lg border-2 border-primary/40 bg-primary/5 p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="flex items-center gap-2 text-sm font-semibold"><PackagePlus className="h-4 w-4" /> 预填到商品编辑</p>
                <p className="mt-1 text-sm leading-6 text-muted-foreground">
                  生成结果将预填进商品中心新建商品表单并高亮标注来源，你在商品页核对修改、点保存才落库；预填本身不创建商品。
                </p>
              </div>
              <Button onClick={prefillToProducts}><PackagePlus /> 预填到商品编辑</Button>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <Badge variant="outline">标题 · 智能生成{activeVersion ? `（${activeVersion.angle_label}）` : ''}</Badge>
              <Badge variant="outline">主图文案 · 智能生成</Badge>
              <Badge variant="outline">卖点/详情/关键词 · 智能生成</Badge>
              <Badge variant="outline">类目/价格 · {candidate ? '选品带入' : '商家录入'}</Badge>
              <Badge variant="outline">SKU 建议 {specs.filter((row) => row.key.trim() || row.value.trim()).length} 行 · 商家规格</Badge>
              <Badge variant="outline">类目属性 {attributes.filter((row) => row.key.trim()).length} 项</Badge>
              <Badge variant="outline">运费发货 · {FREIGHT_MODES.find((f) => f.value === freightMode)?.label} / {SHIP_WITHIN.find((s) => s.value === shipWithin)?.label}</Badge>
            </div>
            {prefilledAt && (
              <p className="mt-2 text-sm text-emerald-700">已预填（{new Date(prefilledAt).toLocaleString('zh-CN', { hour12: false })}），请到商品中心核对保存；修改文案后可再次预填覆盖。</p>
            )}
          </div>

          <div className="rounded-lg border p-3">
            <p className="mb-2 flex items-center gap-2 text-sm font-medium"><Layers className="h-4 w-4" /> 物料版本对比</p>
            {material.versions?.length ? (
              <>
                <div className="flex flex-wrap gap-2">
                  {material.versions.map((version) => (
                    <Button key={version.angle} size="sm"
                      variant={activeAngle === version.angle ? 'default' : 'outline'}
                      onClick={() => applyVersion(version)}>
                      {version.angle_label} · 综合分 {version.quality_score?.overall ?? '-'}
                    </Button>
                  ))}
                </div>
                <p className="mt-2 text-sm text-muted-foreground">
                  当前编辑区为{activeVersion ? `「${activeVersion.angle_label}」` : '顶层'}版本；切换载入该版文案，预填与保存均以所选版本为准。下方评分/规则/主图随所选版本切换。
                  {material.versions_dropped?.length ? ` 角度 ${material.versions_dropped.join('、')} 生成不合规已丢弃，可重新生成补齐。` : ''}
                </p>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[520px] text-sm">
                    <thead>
                      <tr className="border-b text-left text-muted-foreground">
                        <th className="py-1.5 pr-3 font-medium">版本</th>
                        <th className="py-1.5 pr-3 font-medium">中文标题</th>
                        <th className="py-1.5 pr-3 font-medium">综合分</th>
                        <th className="py-1.5 font-medium">卖点数</th>
                      </tr>
                    </thead>
                    <tbody>
                      {material.versions.map((version) => (
                        <tr key={version.angle} className={activeAngle === version.angle ? 'bg-blue-50/70' : undefined}>
                          <td className="py-1.5 pr-3 font-medium">{version.angle_label}{activeAngle === version.angle ? '（当前）' : ''}</td>
                          <td className="py-1.5 pr-3">{version.title_cn || '—'}</td>
                          <td className="py-1.5 pr-3">{version.quality_score?.overall ?? '—'}</td>
                          <td className="py-1.5">{version.selling_points?.length ?? 0}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" variant="outline" disabled={generatingVersions} onClick={() => void generateVersions()}>
                  <Layers /> {generatingVersions ? '生成中…' : '生成三版本（功能/场景/性价比）'}
                </Button>
                {material.versions_status === 'needs_llm' && (
                  <span className="text-sm text-muted-foreground">版本生成未完成：{material.versions_note}</span>
                )}
                {material.versions_status === 'rule_template' && (
                  <span className="text-sm text-muted-foreground">当前为规则模板版本，配置智能生成服务后可重新生成成稿版本。</span>
                )}
              </div>
            )}
          </div>

          {deepView?.quality && (
            <div className="rounded-lg border p-3">
              <p className="mb-2 flex items-center gap-2 text-sm font-medium"><Gauge className="h-4 w-4" /> 质量评分{deepView.evaluated ? '（按当前编辑内容评估，未保存）' : ''}</p>
              <QualityCard quality={deepView.quality} />
              <Button size="sm" variant="outline" className="mt-3" disabled={evaluating} onClick={() => void evaluateCurrent()}>
                {evaluating ? '评估中…' : '按当前编辑重新评估'}
              </Button>
            </div>
          )}

          <div className="rounded-lg border p-3">
            <p className="mb-2 flex items-center gap-2 text-sm font-medium"><ShieldCheck className="h-4 w-4" /> 平台规则命中明细{deepView?.evaluated ? '（按当前编辑内容）' : ''}</p>
            <RuleHitsList hits={deepView?.hits ?? []} metrics={deepView?.metrics} />
          </div>

          {deepView?.mainImage?.main_title?.text && (
            <div className="rounded-lg border p-3">
              <p className="mb-2 flex items-center gap-2 text-sm font-medium"><ImageIcon className="h-4 w-4" /> 主图建议</p>
              <MainImagePreview suggestion={deepView.mainImage} />
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="中文标题"><Input value={editTitleCn} onChange={(event) => setEditTitleCn(event.target.value)} /></FormField>
            <FormField label="英文标题"><Input value={editTitleEn} onChange={(event) => setEditTitleEn(event.target.value)} /></FormField>
          </div>
          <div>
            <Button size="sm" variant="outline" disabled={checking} onClick={() => void checkTitleLive()}>
              <ListChecks /> {checking ? '检查中…' : '标题规则检查（当前编辑）'}
            </Button>
            {liveCheck && (
              <div className="mt-3 rounded-lg border p-3">
                <RuleHitsList hits={liveCheck.hits} metrics={liveCheck.metrics} />
              </div>
            )}
          </div>
          <FormField label="卖点（每行一条）">
            <Textarea rows={4} value={editPoints} onChange={(event) => setEditPoints(event.target.value)} />
          </FormField>
          <div>
            <p className="mb-2 text-sm font-medium">详情章节</p>
            <div className="space-y-3">
              {editSections.map((section, index) => (
                <div key={index} className="grid gap-2 sm:grid-cols-[1fr_3fr_auto]">
                  <Input value={section.section} placeholder="章节名" onChange={(event) => setEditSections(editSections.map((item, i) => i === index ? { ...item, section: event.target.value } : item))} />
                  <Textarea rows={2} value={section.content} placeholder="章节内容" onChange={(event) => setEditSections(editSections.map((item, i) => i === index ? { ...item, content: event.target.value } : item))} />
                  <Button variant="outline" onClick={() => setEditSections(editSections.filter((_, i) => i !== index))}>删除</Button>
                </div>
              ))}
            </div>
            <Button variant="outline" size="sm" className="mt-2" onClick={() => setEditSections([...editSections, { section: '', content: '' }])}>添加章节</Button>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="定价话术（每行一条）">
              <Textarea rows={3} value={editPricing} onChange={(event) => setEditPricing(event.target.value)} />
            </FormField>
            <FormField label="搜索关键词（顿号分隔）">
              <Textarea rows={3} value={editKeywords} onChange={(event) => setEditKeywords(event.target.value)} />
            </FormField>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button disabled={saving} onClick={() => void saveEdits()}><Save /> {saving ? '保存中…' : '保存并复检'}</Button>
            <Button variant="outline" onClick={() => void exportMaterial('md')}><Download /> 导出 Markdown</Button>
            <Button variant="outline" onClick={() => void exportMaterial('txt')}><Download /> 导出纯文本</Button>
          </div>
        </div>
      )}

      {!material && !error && <EmptyState title="尚未生成物料" description="填写产品参数后点击「生成物料」；未配置智能生成服务时将如实提示，不会用模板文案冒充。" />}
    </SectionCard>
  );
}
