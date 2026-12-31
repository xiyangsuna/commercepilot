// 页面助手（全局浮动入口）：与业务页顶部 AgentHandoffBar 共用 agentHandoff 交接层——
// 同一建线程通道（threads 优先、tasks 回退）、同一模板库、同一待处理数据源。
// 业务页顶部融入条是带页面上下文的主入口；本浮动入口保留为任意页面的快捷通道。
import { useEffect, useState } from 'react';
import { Bot, Loader2, Send, X } from 'lucide-react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Textarea } from './ui/textarea';
import { getWorkspace } from '../api';
import { toast } from 'sonner';
import {
  createThreadHandoff, handoffErrorText, presetsForDomain, type HandoffContext,
} from './agentHandoff';

export interface AgentEntryContext {
  domain: string;
  label: string;
  resourceIds?: string[];
  selection?: Record<string, unknown>;
}

const DOMAIN_BY_ROUTE: Record<string, { domain: string; label: string }> = {
  orders: { domain: 'orders', label: '交易中心' },
  aftersale: { domain: 'aftersale', label: '交易中心' },
  products: { domain: 'products', label: '商品中心' },
  inventory: { domain: 'inventory', label: '库存履约' },
  shipments: { domain: 'shipments', label: '库存履约' },
  selection: { domain: 'selection', label: '选品决策' },
  listing: { domain: 'listing', label: '上架物料' },
  customers: { domain: 'customers', label: '客户中心' },
  reviews: { domain: 'reviews', label: '客户中心' },
  support: { domain: 'support', label: '客服处理' },
  marketing: { domain: 'marketing', label: '营销中心' },
  hotspots: { domain: 'hotspots', label: '市场洞察' },
  alerts: { domain: 'alerts', label: '市场洞察' },
  review: { domain: 'review', label: '经营复盘' },
  today: { domain: 'today', label: '今日运营' },
};

export default function AgentEntry({ route, onOpenRun, context }: {
  route: string;
  onOpenRun: (runId: string) => void;
  context?: AgentEntryContext;
}) {
  const [open, setOpen] = useState(false);
  const [instruction, setInstruction] = useState('');
  const [busy, setBusy] = useState('');
  const [pendingCount, setPendingCount] = useState<number | null>(null);

  const base = DOMAIN_BY_ROUTE[route] ?? { domain: 'today', label: '综合经营' };
  const domain = context?.domain ?? base.domain;
  const label = context?.label ?? base.label;
  const presets = presetsForDomain(domain);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getWorkspace()
      .then((ws) => { if (!cancelled) setPendingCount(ws.waiting_input.length + ws.waiting_approval.length); })
      .catch(() => { if (!cancelled) setPendingCount(null); });
    return () => { cancelled = true; };
  }, [open]);

  const createTask = async (text: string, artifacts: string[], key: string, title?: string) => {
    setBusy(key);
    try {
      const ctx: HandoffContext = {
        domain,
        domainLabel: label,
        route,
        resourceIds: context?.resourceIds ?? [],
        selection: context?.selection ?? {},
      };
      const result = await createThreadHandoff(ctx, text, artifacts, title);
      setOpen(false);
      setInstruction('');
      toast.success(result.via === 'threads' ? '线程已创建，正在进入运行现场' : '任务已受理，正在进入运行现场');
      if (result.runId) onOpenRun(result.runId);
      else window.location.hash = result.threadId ? `#/agent/threads/${encodeURIComponent(result.threadId)}` : '#agent';
    } catch (err) {
      toast.error(handoffErrorText(err));
    } finally {
      setBusy('');
    }
  };

  return (
    <>
      <button
        onClick={() => setOpen((o) => !o)}
        className="fixed bottom-5 right-5 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-lg transition-transform hover:scale-105 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        aria-label="打开 Agent 页面助手"
        aria-expanded={open}
      >
        {open ? <X /> : <Bot />}
      </button>
      {open && (
        <div className="fixed bottom-20 right-5 z-40 w-[360px] max-w-[calc(100vw-2.5rem)] rounded-xl border bg-popover p-4 shadow-xl" role="dialog" aria-label="Agent 页面助手">
          <div className="flex items-center justify-between">
            <p className="font-medium">交给 Agent</p>
            <Badge variant="secondary">{label}上下文</Badge>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            当前在「{label}」页{pendingCount != null && pendingCount > 0 ? `，有 ${pendingCount} 项等待你处理` : ''}。提交后直接进入运行现场，可看计划、证据并随时补充约束；批准前不会对外执行。
          </p>
          {presets.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {presets.map((p) => (
                <Button key={p.label} size="sm" variant="outline" disabled={busy === p.label} onClick={() => void createTask(p.instruction, p.artifacts, p.label, p.title)}>
                  {busy === p.label && <Loader2 className="animate-spin" />} {p.label}
                </Button>
              ))}
            </div>
          )}
          <div className="mt-3 space-y-2">
            <Textarea
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              placeholder={`在「${label}」上下文里交代一件事，如「把影响发货的异常挑出来并给出处置方案」`}
              rows={3}
              aria-label="任务指令"
            />
            <Button
              className="w-full"
              disabled={!instruction.trim() || busy === 'custom'}
              onClick={() => void createTask(instruction.trim(), [], 'custom')}
            >
              {busy === 'custom' ? <Loader2 className="animate-spin" /> : <Send />} 创建任务并进入运行现场
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
