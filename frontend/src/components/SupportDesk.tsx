import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { Check, Copy, Eye, Keyboard, RefreshCw, Search, Send, X } from 'lucide-react';
import { api } from '../api';
import type { Sla, Ticket, TriageResult } from '../types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';
import { DataTable, DescriptionList, EmptyState, ErrorState, FormField, LoadingState, MetricCard, PageShell, ProvenanceBadge, SectionCard, SegmentedControl, StatusBadge, fmtTime, toast } from './shared';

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
  complaint: '投诉',
  order_status: '订单状态',
  return: '退货',
  refund: '退款',
  shipping: '物流',
  delivery: '物流',
  product: '产品咨询',
  payment: '支付',
  other: '其他',
};

function categoryLabel(category: string) {
  return CATEGORY_LABELS[category] ?? category;
}

export default function SupportDesk() {
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [sla, setSla] = useState<Sla | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [scope, setScope] = useState<SourceScope>('real');
  const [statusFilter, setStatusFilter] = useState('pending_approval');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [priorityFilter, setPriorityFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [activeIndex, setActiveIndex] = useState(0);
  const [detail, setDetail] = useState<Ticket | null>(null);
  const [busy, setBusy] = useState('');
  const [triageText, setTriageText] = useState('我的订单三天了还没发货，到底什么情况？');
  const [triageError, setTriageError] = useState('');
  const [triageResult, setTriageResult] = useState<TriageResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = await api.tickets();
      setTickets(result.items);
      setSla(result.sla);
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载工单失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const categories = useMemo(() => [...new Set(tickets.map((ticket) => ticket.category))].sort(), [tickets]);

  const filtered = useMemo(() => tickets.filter((ticket) => {
    if (scope === 'real' && ticket.is_demo) return false;
    if (scope === 'seed' && !ticket.is_demo) return false;
    if (statusFilter !== 'all' && ticket.status !== statusFilter) return false;
    if (categoryFilter !== 'all' && ticket.category !== categoryFilter) return false;
    if (priorityFilter !== 'all' && ticket.priority !== priorityFilter) return false;
    if (search && !`${ticket.id} ${ticket.customer ?? ''} ${ticket.text} ${ticket.draft}`.toLowerCase().includes(search.toLowerCase())) return false;
    return true;
  }).sort((a, b) => {
    const rank = (priority: string) => ({ urgent: 0, high: 1, normal: 2, medium: 2, low: 3 }[priority] ?? 4);
    const priorityDiff = rank(a.priority) - rank(b.priority);
    if (priorityDiff !== 0) return priorityDiff;
    return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
  }), [categoryFilter, priorityFilter, scope, search, statusFilter, tickets]);

  const activeTicket = filtered[Math.min(activeIndex, Math.max(0, filtered.length - 1))] ?? null;
  const selectedTickets = useMemo(() => tickets.filter((ticket) => selectedIds.includes(ticket.id)), [selectedIds, tickets]);
  const selectedPending = selectedTickets.filter((ticket) => ticket.status === 'pending_approval');
  const realPending = tickets.filter((ticket) => !ticket.is_demo && ticket.status === 'pending_approval').length;
  const seedPending = tickets.filter((ticket) => ticket.is_demo && ticket.status === 'pending_approval').length;
  const approvedCount = tickets.filter((ticket) => ticket.status === 'approved').length;

  const decide = useCallback(async (ticket: Ticket, ok: boolean) => {
    setBusy(ticket.id);
    try {
      await api.approveTicket(ticket.id, '运营负责人', ok);
      toast.success(ok ? `工单 ${ticket.id} 已批准发送` : `工单 ${ticket.id} 已拒绝`);
      setDetail((current) => current?.id === ticket.id ? null : current);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '工单处理失败');
    } finally {
      setBusy('');
    }
  }, [load]);

  const decideBatch = useCallback(async (ok: boolean) => {
    if (!selectedPending.length) {
      toast.warning('没有可处理的待批准工单');
      return;
    }
    setBusy('batch');
    let success = 0;
    let failed = 0;
    for (const ticket of selectedPending) {
      try {
        await api.approveTicket(ticket.id, '运营负责人', ok);
        success += 1;
      } catch {
        failed += 1;
      }
    }
    toast[failed ? 'warning' : 'success'](`批量${ok ? '批准' : '拒绝'}完成：成功 ${success} 条，失败 ${failed} 条`);
    setSelectedIds([]);
    setDetail(null);
    await load();
    setBusy('');
  }, [load, selectedPending]);

  const copyDraft = useCallback(async (ticket: Ticket) => {
    try {
      await navigator.clipboard.writeText(ticket.draft);
      toast.success('草稿已复制');
    } catch {
      toast.warning('浏览器未允许复制，请在详情中手动复制');
    }
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;
      if (target?.isContentEditable) return;
      if (!filtered.length) return;
      const key = event.key.toLowerCase();
      if (key === 'j' || event.key === 'ArrowDown') {
        event.preventDefault();
        setActiveIndex((index) => Math.min(filtered.length - 1, index + 1));
      } else if (key === 'k' || event.key === 'ArrowUp') {
        event.preventDefault();
        setActiveIndex((index) => Math.max(0, index - 1));
      } else if (event.key === ' ') {
        event.preventDefault();
        if (activeTicket) {
          setSelectedIds((current) => current.includes(activeTicket.id) ? current.filter((id) => id !== activeTicket.id) : [...current, activeTicket.id]);
        }
      } else if (key === 'a' && activeTicket?.status === 'pending_approval') {
        event.preventDefault();
        void decide(activeTicket, true);
      } else if (key === 'r' && activeTicket?.status === 'pending_approval') {
        event.preventDefault();
        void decide(activeTicket, false);
      } else if (event.key === 'Enter' && activeTicket) {
        event.preventDefault();
        setDetail(activeTicket);
      } else if (key === 'c' && activeTicket) {
        event.preventDefault();
        void copyDraft(activeTicket);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeTicket, copyDraft, decide, filtered.length]);

  const runTriage = async () => {
    if (triageText.trim().length < 4) {
      setTriageError('客户消息至少 4 个字');
      return;
    }
    setTriageError('');
    setBusy('triage');
    try {
      const result = await api.triage(triageText.trim());
      setTriageResult(result);
      await load();
      toast.success('分流完成，工单已进入处理队列');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '分流失败');
    } finally {
      setBusy('');
    }
  };

  const columns: ColumnDef<Ticket, unknown>[] = [
    {
      accessorKey: 'text',
      header: '工单',
      size: 260,
      cell: ({ row }) => (
        <span>
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{row.original.customer ?? row.original.id}</span>
            <ProvenanceBadge item={row.original} />
            {activeTicket?.id === row.original.id && <Badge variant="info">当前行</Badge>}
          </span>
          <span className="mt-1 block text-xs leading-5 text-muted-foreground">{row.original.text.slice(0, 110)}</span>
          <span className="mt-1 block text-xs text-muted-foreground">ID：{row.original.id}</span>
        </span>
      ),
    },
    { accessorKey: 'category', header: '类别', size: 92, cell: ({ row }) => <Badge variant="secondary">{categoryLabel(row.original.category)}</Badge> },
    { accessorKey: 'priority', header: '优先级', size: 82, cell: ({ row }) => <PriorityBadge priority={row.original.priority} /> },
    { accessorKey: 'status', header: '状态', size: 96, cell: ({ row }) => <StatusBadge status={row.original.status} /> },
    { accessorKey: 'created_at', header: '创建时间', size: 148, cell: ({ row }) => fmtTime(row.original.created_at) },
    {
      accessorKey: 'first_response_minutes',
      header: '首响',
      size: 80,
      cell: ({ row }) => row.original.first_response_minutes == null ? '—' : `${row.original.first_response_minutes} 分钟`,
    },
    {
      id: 'actions',
      header: '操作',
      size: 252,
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={(event) => { event.stopPropagation(); setDetail(row.original); }}><Eye /> 详情</Button>
          <Button variant="outline" size="sm" onClick={(event) => { event.stopPropagation(); void copyDraft(row.original); }}><Copy /> 复制草稿</Button>
          {row.original.status === 'pending_approval' && (
            <>
              <Button size="sm" disabled={busy === row.original.id} onClick={(event) => { event.stopPropagation(); void decide(row.original, true); }}><Send /> 批准发送</Button>
              <Button variant="destructive" size="sm" disabled={busy === row.original.id} onClick={(event) => { event.stopPropagation(); void decide(row.original, false); }}><X /> 拒绝</Button>
            </>
          )}
        </div>
      ),
    },
  ];

  return (
    <PageShell
      title="客服处理"
      description="快速批量处理真实客户工单：默认只看真实待批工单，草稿一键批准发送，键盘可连续处理。"
      breadcrumb={['CommercePilot', '今日运营', '客服处理']}
      workflow="筛选待批工单（1 步）→ 勾选批量批准（1 步）或键盘 A 批准当前行 → 草稿发送并留痕"
      extra={<Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> 刷新工单</Button>}
    >
      {loading ? <LoadingState label="正在加载客服工单…" /> : error ? <ErrorState text={error} onRetry={() => void load()} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="真实待批工单" value={realPending} hint="默认处理队列" tone={realPending ? 'warning' : 'success'} />
            <MetricCard title="种子待批工单" value={seedPending} hint="不计入真实客户待办" />
            <MetricCard title="已批准工单" value={approvedCount} hint={`总工单 ${sla?.total ?? tickets.length}`} tone="success" />
            <MetricCard title="平均首响" value={sla ? sla.avg_first_response_minutes.toFixed(1) : '—'} suffix="分钟" hint={sla ? `超时 ${sla.timeout_count} 条` : '后端未返回 SLA'} tone={sla && sla.timeout_count > 0 ? 'danger' : 'default'} />
          </div>

          <Alert variant="info" className="mt-4">
            <Keyboard className="h-4 w-4" />
            <AlertTitle>键盘快捷处理</AlertTitle>
            <AlertDescription>
              <span className="flex flex-wrap gap-x-4 gap-y-1">
                <span><strong>J / ↓</strong> 下一行</span>
                <span><strong>K / ↑</strong> 上一行</span>
                <span><strong>Space</strong> 勾选</span>
                <span><strong>A</strong> 批准发送</span>
                <span><strong>R</strong> 拒绝</span>
                <span><strong>Enter</strong> 查看详情</span>
                <span><strong>C</strong> 复制草稿</span>
              </span>
            </AlertDescription>
          </Alert>

          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <SectionCard title="工单队列" description="支持状态、类别、优先级筛选与批量批准/拒绝" className="xl:col-span-2">
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <SegmentedControl value={scope} onChange={setScope} options={[{ value: 'real', label: '真实工单' }, { value: 'seed', label: '种子工单' }, { value: 'all', label: '全部' }]} />
                <div className="relative">
                  <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                  <Input placeholder="搜索客户/内容/草稿…" value={search} onChange={(event) => setSearch(event.target.value)} className="w-[240px] pl-8" />
                </div>
                <Select value={statusFilter} onValueChange={setStatusFilter}>
                  <SelectTrigger className="w-[140px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="pending_approval">待批准</SelectItem>
                    <SelectItem value="approved">已批准</SelectItem>
                    <SelectItem value="rejected">已拒绝</SelectItem>
                    <SelectItem value="all">全部状态</SelectItem>
                  </SelectContent>
                </Select>
                <Select value={categoryFilter} onValueChange={setCategoryFilter}>
                  <SelectTrigger className="w-[140px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部类别</SelectItem>
                    {categories.map((category) => <SelectItem key={category} value={category}>{categoryLabel(category)}</SelectItem>)}
                  </SelectContent>
                </Select>
                <Select value={priorityFilter} onValueChange={setPriorityFilter}>
                  <SelectTrigger className="w-[130px]"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部优先级</SelectItem>
                    <SelectItem value="urgent">紧急</SelectItem>
                    <SelectItem value="high">高</SelectItem>
                    <SelectItem value="normal">普通</SelectItem>
                    <SelectItem value="low">低</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 p-3">
                <span className="text-sm text-muted-foreground">已选 {selectedIds.length} 条，其中待批准 {selectedPending.length} 条</span>
                <Button size="sm" disabled={!selectedPending.length || busy === 'batch'} onClick={() => void decideBatch(true)}><Check /> 批量批准发送</Button>
                <Button size="sm" variant="destructive" disabled={!selectedPending.length || busy === 'batch'} onClick={() => void decideBatch(false)}><X /> 批量拒绝</Button>
                <Button size="sm" variant="ghost" disabled={!selectedIds.length} onClick={() => setSelectedIds([])}>清空选择</Button>
                {activeTicket && <span className="text-sm text-muted-foreground">当前行：{activeTicket.customer ?? activeTicket.id}</span>}
              </div>
              {filtered.length ? (
                <DataTable
                  columns={columns}
                  data={filtered}
                  getRowId={(row) => row.id}
                  enableSearch={false}
                  enableSelection
                  selectedIds={selectedIds}
                  onSelectionChange={(ids) => setSelectedIds(ids)}
                  pageSize={10}
                  totalLabel="条工单"
                  onRowClick={(row) => setActiveIndex(filtered.findIndex((ticket) => ticket.id === row.id))}
                  rowClassName={(row) => activeTicket?.id === row.id ? 'bg-blue-50/80' : undefined}
                />
              ) : <EmptyState text={scope === 'real' ? '暂无真实工单；如需验证流程，可切换到种子工单查看后端样本' : '当前筛选条件下没有工单'} />}
            </SectionCard>

            <SectionCard title="新消息分流" description="粘贴客户消息，Agent 生成分类、政策依据与回复草稿">
              <div className="space-y-4">
                <FormField label="客户消息" error={triageError} hint={`${triageText.length}/500`}>
                  <Textarea value={triageText} maxLength={500} rows={5} onChange={(event) => setTriageText(event.target.value)} />
                </FormField>
                <Button className="w-full" disabled={busy === 'triage'} onClick={() => void runTriage()}><Send /> 分流并生成草稿</Button>
                {triageResult && (
                  <div className="space-y-3">
                    <DescriptionList columns={1} items={[
                      { label: '工单 ID', value: triageResult.ticket_id },
                      { label: '类别 / 优先级', value: <span className="flex gap-2"><Badge variant="secondary">{categoryLabel(triageResult.category)}</Badge><PriorityBadge priority={triageResult.priority} /></span> },
                      { label: '状态', value: <StatusBadge status={triageResult.status} /> },
                      { label: '护栏', value: triageResult.guardrail_tripped ? <Badge variant="danger">已触发</Badge> : <Badge variant="success">未触发</Badge> },
                      { label: '交接路径', value: triageResult.handoff_path.join(' → ') || '—' },
                    ]} />
                    <div>
                      <p className="text-sm font-medium">回复草稿</p>
                      <p className="mt-2 rounded-lg border bg-muted/40 p-3 text-sm leading-6">{triageResult.draft}</p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {triageResult.policy_ids.map((policy) => <Badge key={policy} variant="outline">政策 {policy}</Badge>)}
                      {triageResult.matched_rules.map((rule) => <Badge key={rule} variant="muted">{rule}</Badge>)}
                    </div>
                  </div>
                )}
              </div>
            </SectionCard>
          </div>
        </>
      )}

      <Sheet open={!!detail} onOpenChange={(open) => { if (!open) setDetail(null); }}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle>工单详情</SheetTitle>
            <SheetDescription>核对客户原文、政策依据与草稿后批准发送；批准动作会写入后端审批记录。</SheetDescription>
          </SheetHeader>
          {detail && (
            <div className="mt-5 space-y-4">
              <DescriptionList items={[
                { label: '客户', value: detail.customer ?? '—' },
                { label: '工单 ID', value: detail.id },
                { label: '类别', value: <Badge variant="secondary">{categoryLabel(detail.category)}</Badge> },
                { label: '优先级', value: <PriorityBadge priority={detail.priority} /> },
                { label: '状态', value: <StatusBadge status={detail.status} /> },
                { label: '数据来源', value: <ProvenanceBadge item={detail} /> },
                { label: '创建时间', value: fmtTime(detail.created_at) },
                { label: '首响', value: detail.first_response_minutes == null ? '—' : `${detail.first_response_minutes} 分钟` },
                { label: '审批人', value: detail.approved_by ?? '—' },
                { label: '审批时间', value: fmtTime(detail.approved_at) },
              ]} />
              <div>
                <p className="text-sm font-medium">客户原文</p>
                <p className="mt-2 rounded-lg border bg-muted/40 p-3 text-sm leading-6">{detail.text}</p>
              </div>
              <div>
                <div className="flex items-center justify-between gap-3">
                  <p className="text-sm font-medium">回复草稿</p>
                  <Button variant="outline" size="sm" onClick={() => void copyDraft(detail)}><Copy /> 复制草稿</Button>
                </div>
                <p className="mt-2 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm leading-6 text-blue-950">{detail.draft || '暂无草稿'}</p>
                <p className="mt-2 text-xs text-muted-foreground">草稿由后端生成；批准发送将按此文本执行并记录审批人。如需改写，请先复制到渠道侧复核后再发送。</p>
              </div>
              <div className="flex flex-wrap gap-2">
                {detail.policy_ids.length ? detail.policy_ids.map((policy) => <Badge key={policy} variant="outline">政策 {policy}</Badge>) : <Badge variant="muted">无政策引用</Badge>}
              </div>
              {detail.status === 'pending_approval' && (
                <div className="flex flex-wrap gap-2">
                  <Button disabled={busy === detail.id} onClick={() => void decide(detail, true)}><Send /> 批准发送</Button>
                  <Button variant="destructive" disabled={busy === detail.id} onClick={() => void decide(detail, false)}><X /> 拒绝</Button>
                </div>
              )}
            </div>
          )}
        </SheetContent>
      </Sheet>
    </PageShell>
  );
}
