// 页面助手（Agent-first 升级，方案 §5.3）：创建统一任务并直达运行现场，
// 带 domain / resource_ids / selection 上下文；不再统一跳转深度分析。
import { useEffect, useState } from 'react';
import { Bot, Loader2, Send, X } from 'lucide-react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Textarea } from './ui/textarea';
import { createAgentTask, friendlyError, getWorkspace } from '../api';
import { toast } from 'sonner';

export interface AgentEntryContext {
  domain: string;
  label: string;
  resourceIds?: string[];
  selection?: Record<string, unknown>;
}

const DOMAIN_BY_ROUTE: Record<string, { domain: string; label: string; presets: { label: string; instruction: string; artifacts: string[] }[] }> = {
  orders: {
    domain: 'orders', label: '交易中心',
    presets: [{ label: '巡检订单异常', instruction: '巡检最近 7 天订单异常，优先处理影响发货的问题，给我可执行方案；先不要给客户发消息。', artifacts: ['anomaly_report', 'disposition_plan'] }],
  },
  aftersale: {
    domain: 'orders', label: '交易中心',
    presets: [{ label: '巡检订单异常', instruction: '巡检最近 7 天订单异常，优先处理影响发货的问题，给我可执行方案；先不要给客户发消息。', artifacts: ['anomaly_report', 'disposition_plan'] }],
  },
  products: {
    domain: 'products', label: '商品中心',
    presets: [{ label: '价格巡检', instruction: '巡检在售商品价格与竞品变化，给出调价建议（先生成提议，不要直接改价）。', artifacts: ['disposition_plan'] }],
  },
  inventory: {
    domain: 'inventory', label: '库存履约',
    presets: [{ label: '生成补货建议', instruction: '根据库存与近期销量生成补货建议，标注缺货风险；先不要下采购单。', artifacts: ['replenishment_plan'] }],
  },
  selection: {
    domain: 'selection', label: '选品决策',
    presets: [{ label: '判断入场机会', instruction: '基于真实价格与成本依据判断当前选品方向是否值得进入，证据不足时明确说缺什么。', artifacts: ['selection_report'] }],
  },
  listing: {
    domain: 'listing', label: '上架物料',
    presets: [{ label: '生成物料草稿', instruction: '生成上架物料草稿（标题、卖点、详情），先不要上架。', artifacts: ['listing_draft'] }],
  },
  support: {
    domain: 'support', label: '客服处理',
    presets: [{ label: '梳理待处理工单', instruction: '梳理待处理客服工单，按紧急程度排序并生成回复草稿；先不要发送。', artifacts: ['support_draft'] }],
  },
  hotspots: {
    domain: 'market', label: '市场洞察',
    presets: [{ label: '热点简报', instruction: '汇总近期热点并判断与我们品类的相关性，给出可跟进的机会清单。', artifacts: ['review_report'] }],
  },
  alerts: {
    domain: 'market', label: '市场洞察',
    presets: [{ label: '扫描经营告警', instruction: '扫描经营告警并按影响排序，给出处置建议。', artifacts: ['anomaly_report', 'disposition_plan'] }],
  },
  review: {
    domain: 'review', label: '经营复盘',
    presets: [{ label: '本周复盘', instruction: '复盘最近 7 天经营情况：指出异常与机会，给出下周可执行动作清单。', artifacts: ['review_report'] }],
  },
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

  const ctx = context
    ? { domain: context.domain, label: context.label, presets: DOMAIN_BY_ROUTE[route]?.presets ?? [] }
    : DOMAIN_BY_ROUTE[route] ?? { domain: 'general', label: '综合经营', presets: [] };

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getWorkspace()
      .then((ws) => { if (!cancelled) setPendingCount(ws.waiting_input.length + ws.waiting_approval.length); })
      .catch(() => { if (!cancelled) setPendingCount(null); });
    return () => { cancelled = true; };
  }, [open]);

  const createTask = async (text: string, artifacts: string[], key: string) => {
    setBusy(key);
    try {
      const created = await createAgentTask({
        instruction: text,
        context: {
          domain: ctx.domain,
          resource_ids: context?.resourceIds ?? [],
          time_range: { kind: 'last_days', days: 7 },
          selection: { route, ...(context?.selection ?? {}) },
        },
        constraints: {
          allow_external_send: false,
          allow_purchase: false,
          allow_listing: false,
          forbidden_actions: ['external_send', 'purchase', 'listing_publish'],
        },
        budget: { max_steps: 12, max_wall_seconds: 300, max_credits: 3, max_tool_calls: 40 },
        expected_artifacts: artifacts,
      });
      if (!created.run_id) throw new Error('任务受理回执缺少运行编号');
      setOpen(false);
      setInstruction('');
      toast.success('任务已受理，正在进入运行现场');
      onOpenRun(created.run_id);
    } catch (err) {
      toast.error(friendlyError(err, '任务提交失败，请稍后重试'));
    } finally {
      setBusy('');
    }
  };

  return (
    <>
      <button
        onClick={() => setOpen((o) => !o)}
        className="fixed bottom-5 right-5 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-lg transition-transform hover:scale-105 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-label="打开 Agent 页面助手"
        aria-expanded={open}
      >
        {open ? <X /> : <Bot />}
      </button>
      {open && (
        <div className="fixed bottom-20 right-5 z-40 w-[360px] max-w-[calc(100vw-2.5rem)] rounded-xl border bg-popover p-4 shadow-xl" role="dialog" aria-label="Agent 页面助手">
          <div className="flex items-center justify-between">
            <p className="font-medium">交给 Agent</p>
            <Badge variant="secondary">{ctx.label}上下文</Badge>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            当前在「{ctx.label}」页{pendingCount != null && pendingCount > 0 ? `，有 ${pendingCount} 项等待你处理` : ''}。提交后直接进入运行现场，可看计划、证据并随时补充约束；批准前不会对外执行。
          </p>
          {ctx.presets.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {ctx.presets.map((p) => (
                <Button key={p.label} size="sm" variant="outline" disabled={busy === p.label} onClick={() => void createTask(p.instruction, p.artifacts, p.label)}>
                  {busy === p.label && <Loader2 className="animate-spin" />} {p.label}
                </Button>
              ))}
            </div>
          )}
          <div className="mt-3 space-y-2">
            <Textarea
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              placeholder={`在「${ctx.label}」上下文里交代一件事，如「把影响发货的异常挑出来并给出处置方案」`}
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
