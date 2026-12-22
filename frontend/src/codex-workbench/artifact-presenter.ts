// 草稿产物友好呈现（2026-12-22 用户定版）：主展示区禁止裸 JSON/原始结构，
// 标题+分段正文/键值卡片，字段名转中文业务语；原始 JSON 只进「技术详情」折叠区。
export interface ArtifactSection {
  label: string;
  text?: string;
  rows?: { label: string; value: string }[];
  items?: string[];
}
export interface PresentedArtifact {
  title: string;
  kindLabel: string;
  sections: ArtifactSection[];
  techJson: string;
}

const KIND_LABEL: Record<string, string> = {
  support_draft: '客服回复草稿',
  report_draft: '经营复盘报告',
  write_proposal: '写操作提案',
  listing_draft: '上架物料草稿',
  selection_report: '选品结论',
  artifact: '草稿产物',
};

const FIELD_LABEL: Record<string, string> = {
  title: '标题', name: '名称', product_name: '商品名', category: '类目',
  price: '售价', price_cny: '售价（元）', cost: '成本', cost_cny: '成本（元）',
  margin: '毛利', margin_rate: '毛利率', description: '描述', desc: '描述',
  selling_points: '卖点', keywords: '关键词', platform: '平台',
  platforms: '平台', verdict: '结论', conclusion: '结论', summary: '摘要',
  reason: '理由', reasons: '理由', risk: '风险', risks: '风险',
  score: '评分', total_score: '总分', confidence: '置信度',
  tool: '拟执行动作', note: '说明', text: '内容', content: '正文', draft_text: '回复正文',
  next_steps: '下一步', actions: '建议动作', quantity: '数量',
  stock: '库存', sales: '销量', revenue: '营收', profit: '利润',
};

const TOOL_LABEL: Record<string, string> = {
  'support.create_ticket': '创建售后工单',
  'support.send_reply': '发送客服回复',
  publish_draft: '发布草稿',
};

function labelOf(key: string): string {
  return FIELD_LABEL[key] ?? key.replace(/_/g, ' ');
}

function scalarText(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  return String(v);
}

function rowsOf(obj: Record<string, unknown>, skip: Set<string>): { label: string; value: string }[] {
  const rows: { label: string; value: string }[] = [];
  for (const [k, v] of Object.entries(obj)) {
    if (skip.has(k) || v === null || v === undefined || v === '') continue;
    if (Array.isArray(v)) {
      if (v.every((x) => typeof x !== 'object')) {
        rows.push({ label: labelOf(k), value: v.map(scalarText).join('、') });
      }
    } else if (typeof v !== 'object') {
      rows.push({ label: labelOf(k), value: scalarText(v) });
    }
  }
  return rows;
}

export function presentArtifact(kind: string, rawContent: unknown, fallbackTitle?: string): PresentedArtifact {
  let content: unknown = rawContent;
  if (typeof content === 'string') {
    const t = content.trim();
    if (t.startsWith('{') || t.startsWith('[')) {
      try { content = JSON.parse(t); } catch { /* 非 JSON 文本原样呈现 */ }
    }
  }
  const kindLabel = KIND_LABEL[kind] ?? '草稿产物';
  const techJson = JSON.stringify(rawContent ?? {}, null, 2);
  const sections: ArtifactSection[] = [];
  let title = fallbackTitle || kindLabel;

  if (typeof content === 'string') {
    if (content.trim()) sections.push({ label: '正文', text: content });
    return { title, kindLabel, sections, techJson };
  }
  if (!content || typeof content !== 'object') {
    return { title, kindLabel, sections, techJson };
  }
  const obj = content as Record<string, unknown>;
  if (typeof obj.title === 'string' && obj.title) title = obj.title;

  if (kind === 'write_proposal') {
    const tool = String(obj.tool ?? '');
    sections.push({ label: '拟执行动作', text: TOOL_LABEL[tool] ?? tool ?? '写操作' });
    const args = (obj.args && typeof obj.args === 'object') ? obj.args as Record<string, unknown> : {};
    if (typeof args.text === 'string') sections.push({ label: '执行内容', text: args.text });
    const rows = rowsOf(args, new Set(['text']));
    if (rows.length) sections.push({ label: '参数', rows });
    return { title: title === kindLabel ? `写操作提案 · ${TOOL_LABEL[tool] ?? tool}` : title, kindLabel, sections, techJson };
  }

  const body = (typeof obj.draft_text === 'string' && obj.draft_text)
    || (typeof obj.content === 'string' && obj.content)
    || (typeof obj.text === 'string' && obj.text) || '';
  if (body) sections.push({ label: kind === 'support_draft' ? '回复正文' : '正文', text: body });

  for (const key of ['selling_points', 'keywords', 'next_steps', 'actions', 'reasons', 'risks']) {
    const v = obj[key];
    if (Array.isArray(v) && v.length && v.every((x) => typeof x !== 'object')) {
      sections.push({ label: labelOf(key), items: v.map(scalarText) });
    }
  }
  const skip = new Set(['title', 'content', 'draft_text', 'text', 'based_on_evidence_ids',
    'evidence_ids', 'proposal_id', 'selling_points', 'keywords', 'next_steps',
    'actions', 'reasons', 'risks', 'generated_by', 'model', 'source', 'kind', 'status', 'version', 'artifact_id', 'run_id']);
  const rows = rowsOf(obj, skip);
  if (rows.length) sections.push({ label: '要点', rows });
  const evIds = obj.based_on_evidence_ids ?? obj.evidence_ids;
  if (Array.isArray(evIds) && evIds.length) {
    sections.push({ label: '依据', text: `证据 ${evIds.length} 条` });
  }
  if (!sections.length) sections.push({ label: '说明', text: '草稿内容已生成，详情见技术详情。' });
  return { title, kindLabel, sections, techJson };
}

/** 主展示区文本（回归断言用）：不得含裸 JSON 结构。 */
export function presentedMainText(p: PresentedArtifact): string {
  const parts = [p.title, p.kindLabel];
  for (const s of p.sections) {
    parts.push(s.label);
    if (s.text) parts.push(s.text);
    for (const r of s.rows ?? []) parts.push(`${r.label}：${r.value}`);
    for (const i of s.items ?? []) parts.push(i);
  }
  return parts.join('\n');
}
