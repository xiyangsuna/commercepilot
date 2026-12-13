import { useCallback, useEffect, useState } from 'react';
import { Download, FileText, Save, Sparkles, TriangleAlert } from 'lucide-react';
import { api } from '../api';
import { loadSession } from '../auth';
import type { ListingMaterial, LlmStatus, ProductParamsInput } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { DescriptionList, EmptyState, FormField, SectionCard, StatusBadge, money, toast } from './shared';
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

const lines = (text: string) => text.split('\n').map((item) => item.trim()).filter(Boolean);
const commas = (text: string) => text.split(/[,，、\n]/).map((item) => item.trim()).filter(Boolean);

interface SpecRow { key: string; value: string; }

export default function ListingMaterials({ initialCategory, candidate }: { initialCategory: string; candidate?: ListingCandidateSeed | null }) {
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
  const [material, setMaterial] = useState<ListingMaterial | null>(null);
  const [loadId, setLoadId] = useState('');
  const [editTitleCn, setEditTitleCn] = useState('');
  const [editTitleEn, setEditTitleEn] = useState('');
  const [editPoints, setEditPoints] = useState('');
  const [editSections, setEditSections] = useState<{ section: string; content: string }[]>([]);
  const [editPricing, setEditPricing] = useState('');
  const [editKeywords, setEditKeywords] = useState('');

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

  const applyMaterial = useCallback((next: ListingMaterial) => {
    setMaterial(next);
    setEditTitleCn(next.title_cn ?? '');
    setEditTitleEn(next.title_en ?? '');
    setEditPoints((next.selling_points ?? []).map((point) => point.text).join('\n'));
    setEditSections((next.detail_sections ?? []).map((section) => ({ section: section.section ?? '', content: section.content ?? '' })));
    setEditPricing((next.pricing_script ?? []).join('\n'));
    setEditKeywords((next.search_keywords ?? []).join('、'));
  }, []);

  const buildParams = (): ProductParamsInput | null => {
    const errors: Record<string, string> = {};
    if (!productName.trim()) errors.productName = '请输入产品名称';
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
      const result = fromSelection
        ? await api.createListingFromSelection(params, candidate ? {
            name: candidate.name, category: candidate.category, price_cny: candidate.price_cny,
            cost_cny: candidate.cost_cny, verdict: candidate.verdict, total_score: candidate.total_score,
            confidence: candidate.confidence, platforms: candidate.platforms,
          } : null)
        : await api.createListingMaterial(params);
      applyMaterial(result);
      if (result.status === 'needs_llm') toast.warning('需配置 LLM：后端未生成模板文案');
      else toast.success(`物料已生成（${result.material_id}），请人工定稿后导出`);
    } catch (err) {
      setError(err instanceof Error ? err.message : '物料生成失败');
    } finally {
      setGenerating(false);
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
      });
      applyMaterial(updated);
      toast.success(updated.guardrail_flags.length ? `已保存，护栏复检发现 ${updated.guardrail_flags.length} 处需人工处理` : '已保存，护栏复检通过');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSaving(false);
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
      toast.error(err instanceof Error ? err.message : '导出失败');
    }
  };

  const loadMaterial = async () => {
    if (!loadId.trim()) return;
    setError('');
    try {
      applyMaterial(await api.getListingMaterial(loadId.trim()));
      toast.success('物料已载入');
    } catch (err) {
      setError(err instanceof Error ? err.message : '物料载入失败');
    }
  };

  const needsLlm = material?.status === 'needs_llm';

  return (
    <SectionCard
      title="上架物料生成"
      description="录入产品事实参数后由 LLM 生成标题/卖点/详情成稿；未配置 LLM 时后端明确返回 needs_llm，不产出模板文案。"
      className="mt-4"
    >
      {llmStatus ? (
        <Alert variant={llmStatus.enabled ? 'success' : 'warning'}>
          <Sparkles className="h-4 w-4" />
          <AlertTitle>{llmStatus.mode_label}{llmStatus.enabled ? ` · ${llmStatus.provider ?? ''} / ${llmStatus.model ?? ''}` : ''}</AlertTitle>
          <AlertDescription>
            {llmStatus.enabled
              ? '物料由 LLM 基于下方产品参数生成，卖点引用证据校验，保存时后端复检护栏。'
              : `需配置 LLM 后才能生成：${(llmStatus.missing ?? []).join('；') || '设置 DEEPSEEK_API_KEY 或 LLM_API_KEY+LLM_BASE_URL'}。当前提交会返回 needs_llm 状态，不展示模板文案。`}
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
        <FormField label="类目">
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

      <div className="mt-4 flex flex-wrap gap-2">
        <Button disabled={generating} onClick={() => void generate(false)}><Sparkles /> {generating ? '生成中…' : '生成物料'}</Button>
        <Button variant="outline" disabled={generating || !candidate} title={candidate ? '' : '先在选品页选 GO/WATCH 候选送入上架'} onClick={() => void generate(true)}>从选品候选生成</Button>
        <span className="flex items-center gap-2">
          <Input className="w-[190px]" value={loadId} placeholder="物料 ID，如 mat-xxxx" onChange={(event) => setLoadId(event.target.value)} />
          <Button variant="outline" onClick={() => void loadMaterial()}>载入物料</Button>
        </span>
      </div>

      {error && <Alert variant="destructive" className="mt-4"><TriangleAlert className="h-4 w-4" /><AlertTitle>物料操作失败</AlertTitle><AlertDescription>{error}</AlertDescription></Alert>}

      {material && needsLlm && (
        <Alert variant="warning" className="mt-4">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>需配置 LLM（needs_llm）</AlertTitle>
          <AlertDescription>
            <p>{material.note || '未配置 LLM，未生成任何模板文案。'}</p>
            <p className="mt-1">物料记录 {material.material_id} 已保存产品参数；配置 LLM（DEEPSEEK_API_KEY 或 LLM_API_KEY+LLM_BASE_URL+LLM_MODEL）后重新生成即可。</p>
          </AlertDescription>
        </Alert>
      )}

      {material && !needsLlm && (
        <div className="mt-4 space-y-4">
          <DescriptionList items={[
            { label: '物料 ID', value: material.material_id },
            { label: '状态', value: <StatusBadge status={material.status} /> },
            { label: '生成模式', value: material.generation_mode },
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
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="中文标题"><Input value={editTitleCn} onChange={(event) => setEditTitleCn(event.target.value)} /></FormField>
            <FormField label="英文标题"><Input value={editTitleEn} onChange={(event) => setEditTitleEn(event.target.value)} /></FormField>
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
            <Button disabled={saving} onClick={() => void saveEdits()}><Save /> {saving ? '保存中…' : '保存并复检护栏'}</Button>
            <Button variant="outline" onClick={() => void exportMaterial('md')}><Download /> 导出 Markdown</Button>
            <Button variant="outline" onClick={() => void exportMaterial('txt')}><Download /> 导出纯文本</Button>
          </div>
        </div>
      )}

      {!material && !error && <EmptyState text="填写产品参数后点击「生成物料」；未配置 LLM 时将明确返回 needs_llm，不会用模板文案冒充。" />}
    </SectionCard>
  );
}
