import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlarmClock, Check, Copy, History, RefreshCw, Search, Send, Sparkles, TriangleAlert, UserRound, X } from 'lucide-react';
import { api, friendlyError } from '../api';
import WorkshopShell from './workshop/WorkshopShell';
import {
  policyDisplayNames, supportReApi,
  type BuyerProfile, type SimilarResult, type SupportDeepTicket, type SupportOverview, type TicketTimeline,
} from '../api';
import type { Sla, Ticket, TriageResult } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';
import { PageHeader, SavedViewTabs } from '@/components/ui/list-kit';
import { DescriptionList, EmptyState, ErrorState, FormField, LoadingState, SectionCard, SegmentedControl, StatusBadge, fmtTime, money, toast } from './shared';
import AgentHandoffBar from './AgentHandoffBar';

type SourceScope = 'real' | 'seed' | 'all';

const PRIORITY_META: Record<string, { label: string; variant: 'danger' | 'warning' | 'info' | 'muted' }> = {
  urgent: { label: '紧急', variant: 'danger' },
  high: { label: '高', variant: 'warning' },
  normal: { label: '普通', variant: 'info' },
  medium: { label: '普通', variant: 'info' },
  low: { label: '低', variant: 'muted' },
};

function PriorityBadge({ priority }: { priority: string }) {
  const meta = PRIORITY_META[priority] ?? { label: priority, variant: 'muted' as const };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

const CATEGORY_LABELS: Record<string, string> = {
  complaint: '投诉', order_status: '订单状态', return: '退货退款',
  refund: '退款', shipping: '物流', delivery: '物流',
  product: '产品咨询', payment: '支付', address_change: '改地址',
  pre_sale: '售前咨询', other: '其他',
};

function categoryLabel(category: string) {
  return CATEGORY_LABELS[category] ?? category;
}

const ALL_CATEGORIES = ['order_status', 'return', 'address_change', 'complaint', 'pre_sale'];

const TIMELINE_KIND_LABELS: Record<string, { label: string; variant: 'secondary' | 'success' | 'warning' | 'danger' | 'info' }> = {
  created: { label: '工单创建', variant: 'secondary' },
  approved: { label: '已批准', variant: 'info' },
  sent: { label: '已发送', variant: 'success' },
  send_receipt: { label: '发送回执', variant: 'success' },
  buyer_reply: { label: '客户回复', variant: 'warning' },
  resolved: { label: '已解决', variant: 'success' },
  rejected: { label: '已拒绝', variant: 'danger' },
  event: { label: '处理记录', variant: 'secondary' },
};

function buyerLabelOf(ticket: Ticket, profile?: BuyerProfile | null): string {
  if (profile?.buyer_label) return profile.buyer_label;
  return ticket.customer ?? '未标识联系人';
}

const EMPTY_TICKETS: Ticket[] = [];

export default function SupportDesk() {
  const queryClient = useQueryClient();
  const [scope, setScope] = useState<SourceScope>('real');
  const [statusView, setStatusView] = useState('pending_approval');
  const [search, setSearch] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [busy, setBusy] = useState('');
  const [triageText, setTriageText] = useState('我的订单三天了还没发货，到底什么情况？');
  const [triageError, setTriageError] = useState('');
  const [triageResult, setTriageResult] = useState<TriageResult | null>(null);
  const [deepDetail, setDeepDetail] = useState<SupportDeepTicket | null>(null);
  const [profile, setProfile] = useState<BuyerProfile | null>(null);
  const [timeline, setTimeline] = useState<TicketTimeline | null>(null);
  const [similar, setSimilar] = useState<SimilarResult | null>(null);
  const [similarLoading, setSimilarLoading] = useState(false);
  const [recatCategory, setRecatCategory] = useState('');
  const [draftEdit, setDraftEdit] = useState('');

  // 批 6：工单列表/SLA 与客服 overview 两路挂载拉取迁 useQuery；
  // 三态映射回既有口径（loading 仅首拉、error/deepError 走 friendlyError 友好文案）。
  const ticketsQuery = useQuery({ queryKey: ['support', 'tickets'], queryFn: () => api.tickets() });
  const overviewQuery = useQuery({ queryKey: ['support', 'overview'], queryFn: () => supportReApi.overview() });
  const tickets = ticketsQuery.data?.items ?? EMPTY_TICKETS;
  const sla: Sla | null = ticketsQuery.data?.sla ?? null;
  const loading = ticketsQuery.isPending;
  const error = ticketsQuery.isError ? friendlyError(ticketsQuery.error, '加载工单失败') : '';
  const overview: SupportOverview | null = overviewQuery.data ?? null;
  const deepError = overviewQuery.isError ? friendlyError(overviewQuery.error, '客服数据加载失败') : '';

  const loadDeep = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ['support', 'overview'] });
  }, [queryClient]);

  // 刷新 = 按 'support' 领域前缀失效（列表与 overview 一并重拉），写操作成功后同路径。
  const load = useCallback(async (keepActive = true) => {
    if (!keepActive) setActiveId(null);
    await queryClient.invalidateQueries({ queryKey: ['support'] });
  }, [queryClient]);

  useEffect(() => {
    const onPending = () => { void load(false); };
    window.addEventListener('cp:pending-changed', onPending);
    return () => window.removeEventListener('cp:pending-changed', onPending);
  }, [load]);

  const filtered = useMemo(() => tickets.filter((ticket) => {
    if (scope === 'real' && ticket.is_demo) return false;
    if (scope === 'seed' && !ticket.is_demo) return false;
    if (statusView !== 'all' && ticket.status !== statusView) return false;
    if (search && !`${ticket.id} ${ticket.customer ?? ''} ${ticket.text} ${ticket.draft}`.toLowerCase().includes(search.toLowerCase())) return false;
    return true;
  }).sort((a, b) => {
    const rank = (priority: string) => ({ urgent: 0, high: 1, normal: 2, medium: 2, low: 3 }[priority] ?? 4);
    const diff = rank(a.priority) - rank(b.priority);
    return diff !== 0 ? diff : new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
  }), [scope, search, statusView, tickets]);

  const activeTicket = useMemo(
    () => filtered.find((t) => t.id === activeId) ?? filtered[0] ?? null,
    [activeId, filtered]);
  const activeIndex = activeTicket ? filtered.findIndex((t) => t.id === activeTicket.id) : -1;

  const overdueMap = useMemo(
    () => new Map((overview?.overdue ?? []).map((item) => [item.ticket_id, item])), [overview]);
  const escalatedIds = useMemo(() => new Set(overview?.escalated_ticket_ids ?? []), [overview]);
  const selectedTickets = useMemo(() => tickets.filter((t) => selectedIds.includes(t.id)), [selectedIds, tickets]);
  const selectedPending = selectedTickets.filter((t) => t.status === 'pending_approval');

  const counts = useMemo(() => {
    const real = tickets.filter((t) => !t.is_demo);
    return {
      pending: overview?.pending_approval_count ?? real.filter((t) => t.status === 'pending_approval').length,
      overdue: overview?.overdue_count ?? sla?.timeout_count ?? 0,
      sent: overview?.sent_count ?? real.filter((t) => t.status === 'sent' || t.status === 'resolved').length,
      demoPending: overview?.demo_pending_count ?? tickets.filter((t) => t.is_demo && t.status === 'pending_approval').length,
      pendingSend: real.filter((t) => t.status === 'pending_send').length,
    };
  }, [overview, sla, tickets]);

  const loadActiveDetail = useCallback(async (ticket: Ticket) => {
    setRecatCategory(ticket.category);
    setDraftEdit(ticket.draft ?? '');
    setSimilarLoading(true);
    const [deep, prof, tl, sim] = await Promise.allSettled([
      supportReApi.ticket(ticket.id),
      supportReApi.buyerProfile(ticket.id),
      supportReApi.timeline(ticket.id),
      supportReApi.similar(ticket.id),
    ]);
    setDeepDetail(deep.status === 'fulfilled' ? deep.value : null);
    if (deep.status === 'fulfilled' && typeof deep.value.draft === 'string') setDraftEdit(deep.value.draft);
    setProfile(prof.status === 'fulfilled' ? prof.value : null);
    setTimeline(tl.status === 'fulfilled' ? tl.value : null);
    setSimilar(sim.status === 'fulfilled' ? sim.value : null);
    setSimilarLoading(false);
  }, []);

  useEffect(() => {
    if (activeTicket) void loadActiveDetail(activeTicket);
    else { setDeepDetail(null); setProfile(null); setTimeline(null); setSimilar(null); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTicket?.id]);

  const decide = useCallback(async (ticket: Ticket, ok: boolean) => {
    setBusy(ticket.id);
    try {
      const edited = ticket.id === activeTicket?.id && draftEdit.trim() && draftEdit.trim() !== (ticket.draft ?? '').trim();
      if (ok && edited) {
        const result = await supportReApi.batchDecide([ticket.id], 'approve', draftEdit.trim());
        if (result.failure_count) throw new Error(result.results[0]?.error ?? '批准失败');
        toast.success('已按修改后的草稿批准，待发送确认');
      } else {
        await api.approveTicket(ticket.id, '运营负责人', ok);
        toast.success(ok ? '草稿已批准，请发送后点「确认已发送」' : '工单已拒绝');
      }
      await load();
      const refreshed = queryClient.getQueryData<{ items: Ticket[]; sla: Sla }>(['support', 'tickets'])?.items.find((t) => t.id === ticket.id);
      if (refreshed) { void loadActiveDetail(refreshed); }
    } catch (err) {
      toast.error(friendlyError(err, '工单处理失败'));
    } finally {
      setBusy('');
    }
  }, [activeTicket?.id, draftEdit, load, loadActiveDetail, queryClient]);

  const confirmSent = useCallback(async (ticket: Ticket) => {
    setBusy(`sent-${ticket.id}`);
    try {
      await supportReApi.confirmSent(ticket.id, '运营负责人');
      toast.success('发送已确认，回执已进入会话时间线');
      await load();
      void loadActiveDetail(ticket);
    } catch (err) {
      toast.error(friendlyError(err, '确认发送失败'));
    } finally {
      setBusy('');
    }
  }, [load, loadActiveDetail]);

  const resolve = useCallback(async (ticket: Ticket) => {
    setBusy(`resolve-${ticket.id}`);
    try {
      await supportReApi.resolve(ticket.id, '运营负责人');
      toast.success('工单已标记解决');
      await load();
      void loadActiveDetail(ticket);
    } catch (err) {
      toast.error(friendlyError(err, '标记解决失败'));
    } finally {
      setBusy('');
    }
  }, [load, loadActiveDetail]);

  const decideBatch = useCallback(async (ok: boolean) => {
    if (!selectedPending.length) { toast.warning('没有可处理的待批准工单'); return; }
    setBusy('batch');
    try {
      const result = await supportReApi.batchDecide(selectedPending.map((t) => t.id), ok ? 'approve' : 'reject');
      const failedIds = result.results.filter((item) => !item.ok).map((item) => item.ticket_id);
      toast[result.failure_count ? 'warning' : 'success'](
        `批量${ok ? '批准' : '拒绝'}完成：成功 ${result.success_count} 条，失败 ${result.failure_count} 条${failedIds.length ? `（失败：${failedIds.join('、')}）` : ''}`);
    } catch (err) {
      toast.error(friendlyError(err, '批量处理失败'));
    }
    setSelectedIds([]);
    await load();
    setBusy('');
  }, [load, selectedPending]);

  const scanEscalations = useCallback(async () => {
    setBusy('scan');
    try {
      const result = await supportReApi.scanEscalations();
      const notifyNote = result.notify.any_sent
        ? '提醒推送已发送'
        : result.notify.summary_status === 'needs_config'
          ? '提醒渠道未配置，升级已站内记录'
          : '提醒推送未成功，升级已站内记录';
      toast[result.created ? 'warning' : 'success'](
        `超时扫描完成：超时 ${result.scanned_overdue} 张，新升级 ${result.created} 张；${notifyNote}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '超时扫描失败'));
    } finally {
      setBusy('');
    }
  }, [load]);

  const adoptReuse = useCallback(async (sourceTicketId: string) => {
    if (!activeTicket) return;
    setBusy(`reuse-${sourceTicketId}`);
    try {
      const updated = await supportReApi.reuse(activeTicket.id, sourceTicketId);
      setDeepDetail(updated);
      if (typeof updated.draft === 'string') setDraftEdit(updated.draft);
      toast.success(`已采用历史回复为草稿（相似度 ${updated.reuse_of ? Math.round(updated.reuse_of.similarity * 100) : '—'}%），批准前请复核`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '采用复用失败'));
    } finally {
      setBusy('');
    }
  }, [activeTicket, load]);

  const recategorize = useCallback(async () => {
    if (!activeTicket || !recatCategory) return;
    setBusy('recat');
    try {
      const result = await supportReApi.recategorize(activeTicket.id, recatCategory);
      setDeepDetail(result.ticket);
      if (typeof result.ticket.draft === 'string') setDraftEdit(result.ticket.draft);
      toast.success(result.correction.is_correction
        ? `已改类为「${categoryLabel(String(result.ticket.category))}」，草稿已按新政策重出`
        : '已确认分类无误');
      await load();
      void loadActiveDetail(activeTicket);
    } catch (err) {
      toast.error(friendlyError(err, '改类失败'));
    } finally {
      setBusy('');
    }
  }, [activeTicket, load, loadActiveDetail, recatCategory]);

  const copyDraft = useCallback(async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success('草稿已复制，可粘贴到商家后台发送');
    } catch {
      toast.warning('浏览器未允许复制，请手动复制草稿');
    }
  }, []);

  const runTriage = async () => {
    if (triageText.trim().length < 4) { setTriageError('客户消息至少 4 个字'); return; }
    setTriageError('');
    setBusy('triage');
    try {
      const result = await api.triage(triageText.trim());
      setTriageResult(result);
      await load();
      setScope('all');
      setStatusView('pending_approval');
      setActiveId(result.ticket_id);
      toast.success('分流完成，工单已进入处理队列');
    } catch (err) {
      toast.error(friendlyError(err, '分流失败'));
    } finally {
      setBusy('');
    }
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;
      if (target?.isContentEditable || !filtered.length) return;
      const key = event.key.toLowerCase();
      if (key === 'j' || event.key === 'ArrowDown') {
        event.preventDefault();
        setActiveId(filtered[Math.min(filtered.length - 1, activeIndex + 1)]?.id ?? null);
      } else if (key === 'k' || event.key === 'ArrowUp') {
        event.preventDefault();
        setActiveId(filtered[Math.max(0, activeIndex - 1)]?.id ?? null);
      } else if (event.key === ' ' && activeTicket) {
        event.preventDefault();
        setSelectedIds((current) => current.includes(activeTicket.id)
          ? current.filter((id) => id !== activeTicket.id) : [...current, activeTicket.id]);
      } else if (key === 'a' && activeTicket?.status === 'pending_approval') {
        event.preventDefault();
        void decide(activeTicket, true);
      } else if (key === 'r' && activeTicket?.status === 'pending_approval') {
        event.preventDefault();
        void decide(activeTicket, false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeIndex, activeTicket, decide, filtered]);

  const activePolicyNames = activeTicket
    ? policyDisplayNames({
        policy_names: deepDetail?.policy_names,
        policy_refs: deepDetail?.policy_refs,
        policy_ids: activeTicket.policy_ids,
      })
    : [];

  return (
    <WorkshopShell chain="support">
    <div className="page-shell">
      <nav aria-label="面包屑" className="mb-2 flex items-center gap-1 text-xs text-muted-foreground">
        <span>客户中心</span>
        <span aria-hidden>/</span>
        <span className="font-medium text-foreground">客服处理</span>
      </nav>
      <p className="bx-kicker mb-2">SUPPORT</p>
      <PageHeader
        title="客服处理"
        total={counts.pending}
        totalLabel="待批准"
        actions={(
          <>
            <Button variant="outline" disabled={busy === 'scan'} onClick={() => void scanEscalations()}>
              <AlarmClock /> 扫描超时
            </Button>
            <Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新</Button>
          </>
        )}
      />

      {/* 队列计数条（替代 KPI 墙） */}
      <div className="mt-3 flex flex-wrap items-center gap-2" aria-label="队列计数">
        <Badge variant={counts.pending ? 'warning' : 'success'}>待批准 {counts.pending}</Badge>
        <Badge variant={counts.overdue ? 'danger' : 'secondary'}>超时 {counts.overdue}</Badge>
        <Badge variant="secondary">待发送 {counts.pendingSend}</Badge>
        <Badge variant="success">已发送 {counts.sent}</Badge>
        {sla && <span className="text-xs text-muted-foreground">平均首响 {sla.avg_first_response_minutes.toFixed(1)} 分钟（真实工单口径）</span>}
        {counts.demoPending > 0 && <span className="text-xs text-muted-foreground">示例工单（演示数据）待批准 {counts.demoPending}，不计入真实待办</span>}
      </div>

      <AgentHandoffBar
        domain="support"
        domainLabel="客服处理"
        route="support"
        resourceIds={selectedIds.length ? selectedIds : activeTicket ? [activeTicket.id] : []}
        selection={{
          status_view: statusView, scope, search,
          active_ticket_id: activeTicket?.id ?? null,
          active_category: activeTicket?.category ?? null,
          pending_count: counts.pending, overdue_count: counts.overdue,
          pending_send: counts.pendingSend, selected_count: selectedIds.length,
        }}
        contextSummary={`待批准 ${counts.pending} · 超时 ${counts.overdue} · 已选 ${selectedIds.length} 单${activeTicket ? ` · 当前工单 ${activeTicket.id}` : ''}`}
        presets={[
          { label: '为当前工单拟回复', instruction: '针对当前选中的客服工单，结合订单与政策依据生成回复草稿并标注依据；先不要发送。', artifacts: ['support_draft'], title: '工单回复草稿' },
          { label: '批量梳理待批准', instruction: '梳理当前待批准工单，按紧急程度排序并逐单生成回复草稿；先不要发送，超时工单优先。', artifacts: ['support_draft'], title: '待批准工单梳理' },
          { label: '超时工单处置', instruction: '针对超时工单给出处置顺序与安抚话术草稿，标注每单的风险点；先不要发送。', artifacts: ['support_draft', 'disposition_plan'], title: '超时工单处置' },
        ]}
        className="mt-3"
      />

      {deepError && (
        <Alert variant="warning" className="mt-3">
          <TriangleAlert className="h-4 w-4" />
          <AlertTitle>客服深化数据未取到</AlertTitle>
          <AlertDescription>{deepError}。工单主流程不受影响，可稍后重新加载深化数据。</AlertDescription>
          <Button variant="outline" size="sm" className="mt-2" onClick={() => void loadDeep()}>重新加载</Button>
        </Alert>
      )}

      {loading ? <div className="mt-4"><LoadingState label="正在加载客服工单…" variant="table" /></div>
        : error ? <div className="mt-4"><ErrorState text={error} onRetry={() => void load()} /></div> : (
          <div className="mt-6 grid items-start gap-5 xl:grid-cols-[330px_minmax(0,1fr)_310px]">
            {/* 左：会话队列 */}
            <SectionCard title="会话队列" contentClassName="p-3">
              <div className="space-y-3">
                <SegmentedControl value={scope} onChange={setScope} options={[
                  { value: 'real', label: '真实工单' },
                  { value: 'seed', label: '示例工单（演示数据）' },
                  { value: 'all', label: '全部' },
                ]} />
                <SavedViewTabs
                  active={statusView}
                  onChange={setStatusView}
                  views={[
                    { key: 'pending_approval', label: '待批准', count: counts.pending, tone: counts.pending ? 'warning' : 'default' },
                    { key: 'pending_send', label: '待发送', count: counts.pendingSend },
                    { key: 'sent', label: '已发送', count: counts.sent },
                    { key: 'all', label: '全部' },
                  ]}
                />
                <div className="relative">
                  <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                  <Input placeholder="搜索买家/内容/草稿…" value={search} onChange={(event) => setSearch(event.target.value)} className="w-full pl-8" />
                </div>
                {selectedIds.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 p-2">
                    <span className="text-sm">已选 {selectedIds.length}，待批准 {selectedPending.length}</span>
                    <Button size="sm" disabled={!selectedPending.length || busy === 'batch'} onClick={() => void decideBatch(true)}>
                      <Check /> 批量批准
                    </Button>
                    <Button size="sm" variant="destructive" disabled={!selectedPending.length || busy === 'batch'} onClick={() => void decideBatch(false)}>
                      <X /> 批量拒绝
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setSelectedIds([])}>清空</Button>
                  </div>
                )}
                <div className="max-h-[560px] space-y-2 overflow-y-auto pr-1">
                  {filtered.length ? filtered.map((ticket) => {
                    const overdue = overdueMap.get(ticket.id);
                    const isActive = activeTicket?.id === ticket.id;
                    return (
                      <div key={ticket.id}
                        className={`rounded-xl border p-4 ${isActive ? 'border-primary bg-info-subtle/70' : 'bg-background hover:bg-muted/40'}`}>
                        <div className="flex items-start gap-2">
                          <Checkbox
                            checked={selectedIds.includes(ticket.id)}
                            aria-label={`选择工单 ${ticket.id}`}
                            onCheckedChange={() => setSelectedIds((current) => current.includes(ticket.id)
                              ? current.filter((id) => id !== ticket.id) : [...current, ticket.id])}
                          />
                          <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setActiveId(ticket.id)}>
                            <span className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium">{ticket.customer ?? '未标识联系人'}</span>
                              {ticket.is_demo && <Badge variant="muted">示例数据</Badge>}
                              <PriorityBadge priority={ticket.priority} />
                              {overdue && <Badge variant="danger">超时 {Math.round(overdue.age_minutes)} 分钟</Badge>}
                              {escalatedIds.has(ticket.id) && <Badge variant="warning">已升级</Badge>}
                            </span>
                            <span className="mt-1 line-clamp-2 block text-sm leading-5 text-muted-foreground">{ticket.text}</span>
                            <span className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                              <Badge variant="secondary">{categoryLabel(ticket.category)}</Badge>
                              <StatusBadge status={ticket.status} />
                              <span>{fmtTime(ticket.created_at)}</span>
                            </span>
                          </button>
                        </div>
                      </div>
                    );
                  }) : (
                    <EmptyState
                      title={scope === 'real' ? '暂无真实工单' : '当前筛选下没有工单'}
                      description={scope === 'real' ? '真实客户队列为空，可用下方「新消息分流」粘贴一条客户消息生成首条工单。' : '放宽状态筛选或刷新队列。'}
                      action={{ label: '查看全部', onClick: () => { setScope('all'); setStatusView('all'); setSearch(''); } }}
                    />
                  )}
                </div>
                <div className="rounded-xl border p-4">
                  <p className="text-sm font-medium">新消息分流</p>
                  <FormField label="客户消息" error={triageError} hint={`${triageText.length}/500`}>
                    <Textarea rows={3} maxLength={500} value={triageText} onChange={(event) => setTriageText(event.target.value)} />
                  </FormField>
                  <Button className="mt-2 w-full" disabled={busy === 'triage'} onClick={() => void runTriage()}>
                    <Send /> 分流并生成草稿
                  </Button>
                  {triageResult && (
                    <p className="mt-2 text-xs leading-5 text-muted-foreground">
                      已生成工单 {triageResult.ticket_id} · {categoryLabel(triageResult.category)} · 已在中间栏打开
                    </p>
                  )}
                </div>
                <p className="text-xs text-muted-foreground">快捷键：J/K 上下切换 · 空格勾选 · A 批准 · R 拒绝</p>
              </div>
            </SectionCard>

            {/* 中：对话与草稿审批 */}
            <SectionCard
              title={activeTicket ? `对话 · ${buyerLabelOf(activeTicket, profile)}` : '对话'}
              extra={activeTicket ? <StatusBadge status={activeTicket.status} /> : undefined}
            >
              {activeTicket ? (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <Badge variant="secondary">{categoryLabel(activeTicket.category)}</Badge>
                    <PriorityBadge priority={activeTicket.priority} />
                    {activeTicket.is_demo && <Badge variant="muted">示例工单（演示数据）</Badge>}
                    <span className="text-muted-foreground">工单 {activeTicket.id} · {fmtTime(activeTicket.created_at)}</span>
                    <span className="text-muted-foreground">首响：{activeTicket.first_response_minutes == null ? '—' : `${activeTicket.first_response_minutes} 分钟`}</span>
                  </div>

                  <div>
                    <p className="text-sm font-medium">买家消息</p>
                    <p className="mt-2 rounded-lg border bg-muted/40 p-3 text-sm leading-6">{activeTicket.text}</p>
                  </div>

                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-medium">回复草稿{activeTicket.status === 'pending_approval' ? '（可修改后批准）' : ''}</p>
                      <Button variant="outline" size="sm" onClick={() => void copyDraft(draftEdit)}><Copy /> 复制草稿</Button>
                    </div>
                    <Textarea
                      rows={4}
                      value={draftEdit}
                      readOnly={activeTicket.status !== 'pending_approval'}
                      onChange={(event) => setDraftEdit(event.target.value)}
                      className="mt-2 border-info-border bg-info-subtle/60"
                    />
                    <div className="mt-2 flex flex-wrap gap-2">
                      {activePolicyNames.length
                        ? activePolicyNames.map((name) => <Badge key={name} variant="outline">依据政策《{name}》</Badge>)
                        : <Badge variant="muted">无匹配政策，转人工处理</Badge>}
                      {deepDetail?.predicted_category && deepDetail.predicted_category !== activeTicket.category && (
                        <Badge variant="warning">系统预测：{categoryLabel(String(deepDetail.predicted_category))}（已人工改类）</Badge>
                      )}
                      {deepDetail?.reuse_of && (
                        <Badge variant="success">复用历史回复（相似度 {Math.round(deepDetail.reuse_of.similarity * 100)}%）</Badge>
                      )}
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {activeTicket.status === 'pending_approval' && (
                        <>
                          <Button disabled={busy === activeTicket.id} onClick={() => void decide(activeTicket, true)}>
                            <Send /> 批准草稿
                          </Button>
                          <Button variant="destructive" disabled={busy === activeTicket.id} onClick={() => void decide(activeTicket, false)}>
                            <X /> 拒绝
                          </Button>
                        </>
                      )}
                      {activeTicket.status === 'pending_send' && (
                        <Button disabled={busy === `sent-${activeTicket.id}`} onClick={() => void confirmSent(activeTicket)}>
                          <Check /> 已粘贴发送，确认回执
                        </Button>
                      )}
                      {activeTicket.status === 'sent' && (
                        <Button variant="outline" disabled={busy === `resolve-${activeTicket.id}`} onClick={() => void resolve(activeTicket)}>
                          <Check /> 标记已解决
                        </Button>
                      )}
                    </div>
                  </div>

                  <div className="rounded-xl border p-4">
                    <p className="flex items-center gap-2 text-sm font-medium"><Sparkles className="h-4 w-4" /> 相似工单复用推荐</p>
                    {similarLoading ? <p className="mt-2 text-sm text-muted-foreground">正在检索历史已批准回复…</p>
                      : similar?.recommendations.length ? (
                        <ul className="mt-3 space-y-3">
                          {similar.recommendations.map((rec) => (
                            <li key={rec.ticket_id} className="rounded-md border bg-muted/40 p-3">
                              <div className="flex flex-wrap items-center gap-2">
                                <Badge variant="success">相似度 {Math.round(rec.similarity * 100)}%</Badge>
                                <span className="text-xs text-muted-foreground">{categoryLabel(rec.category)} · {fmtTime(rec.created_at)}</span>
                              </div>
                              <p className="mt-2 text-xs leading-5 text-muted-foreground">原问题：{rec.source_text}</p>
                              <p className="mt-1 text-sm leading-6">{rec.reply_text}</p>
                              {activeTicket.status === 'pending_approval' && (
                                <Button size="sm" className="mt-2" disabled={busy === `reuse-${rec.ticket_id}`} onClick={() => void adoptReuse(rec.ticket_id)}>
                                  <History /> 采用为当前草稿
                                </Button>
                              )}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="mt-2 text-sm text-muted-foreground">
                          {similar ? `无达到阈值（${Math.round(similar.threshold * 100)}%）的推荐；最高相似度 ${Math.round(similar.best_similarity * 100)}%，候选历史回复 ${similar.candidate_count} 条。` : '复用检索暂无结果。'}
                        </p>
                      )}
                  </div>

                  <div className="rounded-xl border p-4">
                    <p className="text-sm font-medium">分类回填</p>
                    <p className="mt-1 text-xs leading-5 text-muted-foreground">改类后草稿按新类政策重出；选当前类别即确认无误。</p>
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <Select value={recatCategory} onValueChange={setRecatCategory}>
                        <SelectTrigger className="w-[160px]"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          {ALL_CATEGORIES.map((cat) => <SelectItem key={cat} value={cat}>{categoryLabel(cat)}</SelectItem>)}
                        </SelectContent>
                      </Select>
                      <Button size="sm" variant="outline" disabled={busy === 'recat' || !recatCategory} onClick={() => void recategorize()}>
                        {recatCategory === activeTicket.category ? '确认分类无误' : '改类并重出草稿'}
                      </Button>
                    </div>
                  </div>

                  <div>
                    <p className="mb-2 text-sm font-medium">会话时间线{timeline?.buyer_reply_count ? `（含客户回复 ${timeline.buyer_reply_count} 条）` : ''}</p>
                    {timeline?.events.length ? (
                      <ol className="space-y-3 border-l pl-4">
                        {timeline.events.map((event, index) => {
                          const meta = TIMELINE_KIND_LABELS[event.kind] ?? TIMELINE_KIND_LABELS.event;
                          return (
                            <li key={index} className="relative text-sm">
                              <span className="absolute left-[-21px] top-1.5 h-2.5 w-2.5 rounded-full bg-primary" />
                              <span className="flex flex-wrap items-center gap-2">
                                <Badge variant={meta.variant}>{meta.label}</Badge>
                                <span className="text-xs text-muted-foreground">{fmtTime(event.at)} · {event.actor}</span>
                              </span>
                              <span className="mt-1 block leading-6">{event.text}</span>
                            </li>
                          );
                        })}
                      </ol>
                    ) : <EmptyState compact title="暂无工单事件" description="该工单产生状态变更、回复或备注后，事件会记录在这里。" />}
                  </div>
                </div>
              ) : (
                <EmptyState title="暂无会话" description="左侧队列为空时，可用「新消息分流」粘贴一条客户消息开始处理。" />
              )}
            </SectionCard>

            {/* 右：买家画像 */}
            <div className="space-y-4">
              <SectionCard title="买家画像" extra={<UserRound className="h-4 w-4 text-muted-foreground" />}>
                {!activeTicket ? <EmptyState compact title="尚未选择会话" description="选择左侧会话后，这里会显示买家画像。" />
                  : !profile ? (
                      <div className="space-y-2" aria-busy="true" aria-label="正在加载买家画像…">
                        <div className="h-3.5 w-2/3 animate-pulse rounded bg-primary/10" aria-hidden="true" />
                        <div className="h-3.5 w-1/2 animate-pulse rounded bg-primary/10" aria-hidden="true" />
                        <div className="h-3.5 w-3/5 animate-pulse rounded bg-primary/10" aria-hidden="true" />
                      </div>
                    )
                    : !profile.identified ? (
                      <div className="space-y-2">
                        <Badge variant="muted">未识别买家</Badge>
                        <p className="text-sm leading-6 text-muted-foreground">{profile.missing_reason}</p>
                        <p className="text-xs text-muted-foreground">画像不编造数据：关联订单号后将自动聚合购买记录。</p>
                      </div>
                    ) : (
                      <div className="space-y-4">
                        <DescriptionList columns={1} items={[
                          { label: '买家', value: profile.buyer_label ?? '—' },
                          { label: '等级', value: <Badge variant="info">{profile.level_label}</Badge> },
                          { label: '历史订单', value: `${profile.order_count ?? 0} 单 · 累计 ${money(profile.total_amount)}` },
                          ...(profile.linked_order ? [{
                            label: '关联订单',
                            value: `${profile.linked_order.order_no} · ${profile.linked_order.product_name} · ${money(profile.linked_order.amount)} · ${profile.linked_order.status_label}`,
                          }] : []),
                        ]} />
                        <p className="text-xs text-muted-foreground">{profile.level_basis}</p>
                        {profile.risk_flags.length > 0 && (
                          <div>
                            <p className="mb-2 text-sm font-medium">风险标注</p>
                            <ul className="space-y-2">
                              {profile.risk_flags.map((flag) => (
                                <li key={flag.kind} className="rounded-md border border-warning-border bg-warning-subtle p-2 text-sm">
                                  <span className="font-medium">{flag.label}</span>
                                  <span className="block text-xs text-muted-foreground">{flag.detail}</span>
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                        <div>
                          <p className="mb-2 text-sm font-medium">最近订单</p>
                          {profile.recent_orders.length ? (
                            <ul className="space-y-2 text-sm">
                              {profile.recent_orders.map((order) => (
                                <li key={order.id} className="rounded-md border p-2">
                                  <span className="flex flex-wrap items-center gap-2">
                                    <span className="font-medium">{order.order_no}</span>
                                    <Badge variant="secondary">{order.platform_label}</Badge>
                                    <span>{money(order.amount)}</span>
                                  </span>
                                  <span className="mt-1 block text-xs text-muted-foreground">{order.product_name} · {order.status_label} · {fmtTime(order.ordered_at)}</span>
                                </li>
                              ))}
                            </ul>
                          ) : <EmptyState compact title="暂无关联订单" description="该买家暂无关联订单记录。" />}
                        </div>
                        <div>
                          <p className="mb-2 text-sm font-medium">最近咨询</p>
                          {profile.recent_consultations.length ? (
                            <ul className="space-y-2 text-sm">
                              {profile.recent_consultations.map((item) => (
                                <li key={item.ticket_id} className="rounded-md border p-2">
                                  <span className="flex flex-wrap items-center gap-2">
                                    <Badge variant="secondary">{item.category_label}</Badge>
                                    <span className="text-xs text-muted-foreground">{item.status_label} · {fmtTime(item.created_at)}</span>
                                  </span>
                                  <span className="mt-1 block leading-5 text-muted-foreground">{item.text}</span>
                                </li>
                              ))}
                            </ul>
                          ) : <p className="text-sm text-muted-foreground">无其他咨询记录。</p>}
                        </div>
                      </div>
                    )}
              </SectionCard>

              <SectionCard title="分类质量">
                {overview?.category_stats ? (
                  <div className="space-y-2 text-sm">
                    <p>分类准确率：{overview.category_stats.accuracy == null ? '暂无复核' : `${Math.round(overview.category_stats.accuracy * 100)}%（${overview.category_stats.correct_count}/${overview.category_stats.total_reviewed}）`}</p>
                    {overview.category_stats.confusion_pairs.slice(0, 3).map((pair) => (
                      <p key={`${pair.original}-${pair.corrected}`} className="flex items-center justify-between rounded-md border px-2 py-1">
                        <span>{categoryLabel(pair.original)} → {categoryLabel(pair.corrected)}</span>
                        <Badge variant="warning">{pair.count} 张</Badge>
                      </p>
                    ))}
                    <p className="text-xs text-muted-foreground">政策库：{overview.policies.map((p) => `《${p.title}》`).join('、') || '暂无'}</p>
                  </div>
                ) : <p className="text-sm text-muted-foreground">完成一次改类/确认后这里会更新。</p>}
              </SectionCard>
            </div>
          </div>
        )}
    </div>
    </WorkshopShell>
  );
}
