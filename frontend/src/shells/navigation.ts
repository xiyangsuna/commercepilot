// 运营端导航与路由定义（阶段 A 重构：自 App.tsx 抽出，行为等价）。
// 路由键、深链解析与导航分组集中在此，App.tsx 只负责会话/连接状态与页面渲染。
import { BarChart3, Bell, Bot, Boxes, CalendarClock, ClipboardCheck, ClipboardList, FileText, Flame, Gauge, Headphones, Inbox, LayoutDashboard, Megaphone, Package, RotateCcw, ScrollText, ShoppingBag, Star, Truck, Users } from 'lucide-react';
import { THREAD_ID_STORAGE_KEY, stashWorkbenchFilter } from '../components/agentHandoff';
import type { ShellNavGroup } from './AppShell';

export type RouteKey =
  | 'codex-workbench'
  | 'agent'
  | 'agent-runs'
  | 'agent-approvals'
  | 'agent-results'
  | 'agent-run'
  | 'home'
  | 'loop-center'
  | 'today'
  | 'selection'
  | 'listing'
  | 'products'
  | 'orders'
  | 'aftersale'
  | 'inventory'
  | 'shipments'
  | 'customers'
  | 'support'
  | 'reviews'
  | 'marketing'
  | 'hotspots'
  | 'alerts'
  | 'review'
  | 'notifications'
  | 'exports'
  | 'imports'
  | 'activity'
  | 'team'
  // 旧路由兼容（重定向到 Agent 团队中心对应 Tab）
  | 'analysis'
  | 'knowledge';

export interface SelectionSeed {
  keyword: string;
  market: string;
  budget: number;
  nonce: number;
}

export interface ListingCandidateSeed {
  name: string;
  category: string;
  price_cny: number | null;
  cost_cny: number | null;
  verdict: string;
  total_score: number | null;
  confidence?: number;
  platforms: string[];
}

export interface ListingSeed {
  category: string;
  market: string;
  budget: number;
  nonce: number;
  autoStart: boolean;
  candidate?: ListingCandidateSeed | null;
}

export interface AnalysisSeed {
  question: string;
  nonce: number;
}

export const ROUTE_KEYS: RouteKey[] = [
  'codex-workbench',
  'agent', 'agent-runs', 'agent-approvals', 'agent-results', 'agent-run',
  'home', 'loop-center',
  'today', 'selection', 'listing', 'products', 'orders', 'aftersale',
  'inventory', 'shipments', 'customers', 'support', 'reviews', 'marketing',
  'hotspots', 'alerts', 'review', 'notifications', 'exports', 'imports',
  'activity', 'team',
];

function hashQueryOf(raw: string): URLSearchParams {
  const qIndex = raw.indexOf('?');
  return new URLSearchParams(qIndex >= 0 ? raw.slice(qIndex + 1) : '');
}

/** Hash 路由解析：#/agent/runs/{run_id} 运行深链、#/agent/threads/{thread_id} 线程深链，其余沿用 #route 风格。默认进 Agent 工作台。 */
export function parseHashRoute(): { route: RouteKey; runId: string; threadId: string } {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const runMatch = raw.match(/^agent\/runs\/([^/?#]+)/);
  if (runMatch) {
    try { sessionStorage.setItem('cw-open-run', decodeURIComponent(runMatch[1])); } catch { /* 忽略 */ }
    return { route: 'codex-workbench', runId: '', threadId: '' };
  }
  const key = raw.split(/[/?#]/)[0] as RouteKey;
  if (key === 'analysis' || key === 'knowledge' || (key as string) === 'office') {
    try { sessionStorage.setItem('cw-module', 'team'); } catch { /* 忽略 */ }
  } else if (ROUTE_KEYS.includes(key) && key !== 'codex-workbench' && !key.startsWith('agent')) {
    try { sessionStorage.setItem('cw-module', key); } catch { /* 忽略 */ }
  }
  return { route: 'codex-workbench', runId: '', threadId: '' };
}

/** 工作台筛选落地：#agent?filter=&domain= 的筛选存 sessionStorage 供工作台首帧消费，hash 本身亦为真源。 */
export function stashFilterFromHash(): void {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const head = raw.split(/[/?#]/)[0];
  if (head !== 'agent') return;
  const query = hashQueryOf(raw);
  stashWorkbenchFilter(query.get('filter') ?? '', query.get('domain') ?? '');
}

/** 线程深链落地：id 存 sessionStorage 供工作台（前端线）消费，hash 本身亦为真源。 */
export function stashThreadId(threadId: string): void {
  if (!threadId) return;
  try { sessionStorage.setItem(THREAD_ID_STORAGE_KEY, threadId); } catch { /* 存储不可用时仅靠 hash */ }
}

/**
 * 运营端导航分组（自 App.tsx 逐字搬运，另新增「工作台」组置于首位：
 * 工作台首页 / 待我处理（闭环审批，ApprovalsQueue 提为一级入口）/ 真实闭环）。
 * 其余分组的标签、顺序、角标口径与搬运前完全一致。
 */
export function buildNavGroups(counts: { actionCount: number; agentWaiting: number; pendingTickets: number }): ShellNavGroup[] {
  const { actionCount, agentWaiting, pendingTickets } = counts;
  return [
    {
      label: '工作台',
      items: [
        { key: 'home', label: '工作台首页', icon: Gauge },
        { key: 'agent-approvals', label: '待我处理', icon: Inbox, badge: actionCount + agentWaiting },
        { key: 'loop-center', label: '真实闭环', icon: CalendarClock },
      ],
    },
    {
      label: 'Agent',
      items: [
        { key: 'codex-workbench', label: 'Agent 工作台', icon: Bot, badge: actionCount + agentWaiting },
      ],
    },
    // 业务数据按商家生命周期拆可折叠分组（去拥挤：默认只展开含当前路由的分组）。
    {
      label: '今日运营',
      collapsible: true,
      items: [
        { key: 'today', label: '今日待办', icon: LayoutDashboard },
        { key: 'notifications', label: '通知中心', icon: Bell },
      ],
    },
    {
      label: '商品中心',
      collapsible: true,
      items: [
        { key: 'selection', label: '选品决策', icon: ShoppingBag },
        { key: 'listing', label: '上架物料', icon: FileText },
        { key: 'products', label: '在售商品', icon: Package },
        { key: 'imports', label: '数据导入', icon: FileText },
      ],
    },
    {
      label: '交易中心',
      collapsible: true,
      items: [
        { key: 'orders', label: '订单管理', icon: ClipboardList },
        { key: 'aftersale', label: '售后工单', icon: RotateCcw, badge: pendingTickets },
      ],
    },
    {
      label: '库存履约',
      collapsible: true,
      items: [
        { key: 'inventory', label: '库存台账', icon: Boxes },
        { key: 'shipments', label: '发货记录', icon: Truck },
      ],
    },
    {
      label: '客户中心',
      collapsible: true,
      items: [
        { key: 'customers', label: '客户档案', icon: Users },
        { key: 'reviews', label: '评价管理', icon: Star },
        { key: 'support', label: '客服处理', icon: Headphones, badge: pendingTickets },
      ],
    },
    {
      label: '营销中心',
      collapsible: true,
      items: [
        { key: 'marketing', label: '活动策划', icon: Megaphone },
      ],
    },
    {
      label: '市场洞察',
      collapsible: true,
      items: [
        { key: 'hotspots', label: '热点日报', icon: Flame },
        { key: 'alerts', label: '经营告警', icon: Bell },
      ],
    },
    {
      label: '数据分析',
      collapsible: true,
      items: [
        { key: 'review', label: '经营复盘', icon: BarChart3 },
        { key: 'exports', label: '导出中心', icon: ClipboardList },
        { key: 'activity', label: '操作日志', icon: ScrollText },
      ],
    },
    {
      label: '辅助',
      items: [
        { key: 'team', label: '知识库 · 办公能力', icon: ClipboardCheck },
      ],
    },
  ];
}
