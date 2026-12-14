import type { Hotspot } from '../types';
import { isMockSession } from '../mock/session';

const SENSITIVE_TERMS = [
  '公祭日',
  '南京大屠杀',
  '政治',
  '党代会',
  '政府',
  '领导人',
  '军事',
  '战争',
  '台湾',
  '香港',
  '新疆',
  '西藏',
  '宗教',
  '民族',
  '意识形态',
];

const COMMERCE_TERMS = [
  '价格',
  '降价',
  '涨价',
  '销量',
  '消费',
  '购物',
  '电商',
  '品牌',
  '新品',
  '发布',
  '汽车',
  '手机',
  '电脑',
  '家电',
  '宠物',
  '家居',
  '收纳',
  '香氛',
  '喂食',
  '饮水',
  '充电宝',
  '3C',
  '认证',
  '召回',
  '质量',
  '测评',
  '推荐',
  '避坑',
  '热卖',
  '爆款',
  '跨境',
  '出海',
];

export function isSensitiveTopic(topic: string): boolean {
  return SENSITIVE_TERMS.some((term) => topic.includes(term));
}

export function hotspotRelevance(hotspot: Hotspot): number {
  const text = `${hotspot.topic} ${hotspot.category} ${hotspot.brands.join(' ')}`;
  const commerceHits = COMMERCE_TERMS.filter((term) => text.includes(term)).length;
  const categoryScore = hotspot.category && hotspot.category !== '公开源' ? 18 : 0;
  const brandScore = Math.min(18, hotspot.brands.length * 6);
  const evidenceScore = Math.min(14, hotspot.source_count * 3 + hotspot.corroboration_score * 8);
  const velocityScore = Math.min(18, hotspot.velocity * 4);
  return Math.round(commerceHits * 8 + categoryScore + brandScore + evidenceScore + velocityScore);
}

export function hotspotAction(hotspot: Hotspot): { label: string; action: 'selection' | 'analysis' | 'watch'; reason: string } {
  const relevance = hotspotRelevance(hotspot);
  if (relevance >= 55 && hotspot.velocity >= 1.5) {
    return { label: '进入选品', action: 'selection', reason: '热度与商业相关性较高，适合立即查竞品与利润。' };
  }
  if (relevance >= 35) {
    return { label: '深度分析', action: 'analysis', reason: '信号值得核实，先用证据链判断是否形成购买需求。' };
  }
  return { label: '持续观察', action: 'watch', reason: '商业相关性不足，暂不投入选品动作。' };
}

export function actionableHotspots(items: Hotspot[], includeDemo = isMockSession()): Hotspot[] {
  const byTopic = new Map<string, Hotspot>();
  for (const item of items) {
    if ((!includeDemo && item.is_demo) || isSensitiveTopic(item.topic)) continue;
    const key = item.topic.trim().toLowerCase();
    const existing = byTopic.get(key);
    if (!existing || item.heat > existing.heat) byTopic.set(key, item);
  }
  return [...byTopic.values()].sort((a, b) => {
    const scoreDiff = hotspotRelevance(b) - hotspotRelevance(a);
    if (scoreDiff !== 0) return scoreDiff;
    return b.heat - a.heat;
  });
}
