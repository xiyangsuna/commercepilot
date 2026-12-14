// 常驻 Agent 入口（refactor-framework P2-18）：每页悬浮，带当前页上下文。
import { useEffect, useState } from 'react';
import { Bot, X, Send, Loader2 } from 'lucide-react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Textarea } from './ui/textarea';
import { api, friendlyError } from '../api';
import { toast } from 'sonner';

const DOMAIN_BY_ROUTE: Record<string, { domain: string; label: string; agent: string; actions: { label: string; run: () => Promise<unknown> }[] }> = {
  orders: {
    domain: 'orders', label: '交易中心', agent: 'Order Agent',
    actions: [{ label: '巡检订单异常', run: () => api.ordersAnomalyScan({ threshold_hours: 48 }) }],
  },
  aftersale: {
    domain: 'orders', label: '交易中心', agent: 'Order Agent',
    actions: [{ label: '巡检订单异常', run: () => api.ordersAnomalyScan({ threshold_hours: 48 }) }],
  },
  products: {
    domain: 'products', label: '商品中心', agent: 'Selector',
    actions: [{ label: '价格巡检', run: () => api.priceWatchScan() }],
  },
  inventory: {
    domain: 'inventory', label: '库存履约', agent: 'Inventory Agent',
    actions: [{ label: '生成补货建议', run: () => api.inventoryForecast() }],
  },
  hotspots: {
    domain: 'market', label: '市场洞察', agent: 'Trend Agent',
    actions: [{ label: '刷新热点简报', run: () => api.hotspotsList() }],
  },
  alerts: {
    domain: 'market', label: '市场洞察', agent: 'Trend Agent',
    actions: [{ label: '扫描经营告警', run: () => api.alertsScan() }],
  },
};

export default function AgentEntry({ route, onAnalysis }: {
  route: string;
  onAnalysis: (question: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState('');
  const [pendingCount, setPendingCount] = useState<number | null>(null);

  const ctx = DOMAIN_BY_ROUTE[route] ?? { domain: 'today', label: '今日运营', agent: 'Supervisor', actions: [] };

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    api.teamApprovals()
      .then((r) => { if (!cancelled) setPendingCount(r.total); })
      .catch(() => { if (!cancelled) setPendingCount(null); });
    return () => { cancelled = true; };
  }, [open]);

  const runAction = async (label: string, run: () => Promise<unknown>) => {
    setBusy(label);
    try {
      await run();
      toast.success(`${label}已完成，产出已落到当前业务页`);
    } catch (err) {
      toast.error(friendlyError(err, `${label}失败`));
    } finally {
      setBusy('');
    }
  };

  return (
    <>
      <button
        onClick={() => setOpen((o) => !o)}
        className="fixed bottom-5 right-5 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-lg transition-transform hover:scale-105"
        aria-label="打开 Agent 入口"
      >
        {open ? <X /> : <Bot />}
      </button>
      {open && (
        <div className="fixed bottom-20 right-5 z-40 w-[360px] max-w-[calc(100vw-2.5rem)] rounded-xl border bg-popover p-4 shadow-xl">
          <div className="flex items-center justify-between">
            <p className="font-medium">{ctx.agent}</p>
            <Badge variant="secondary">{ctx.label}上下文</Badge>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            当前在「{ctx.label}」页{pendingCount != null && pendingCount > 0 ? `，有 ${pendingCount} 项待批准` : ''}。可以直接让 Agent 干活，或提一个经营问题发起深度分析。
          </p>
          {ctx.actions.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {ctx.actions.map((a) => (
                <Button key={a.label} size="sm" variant="outline" disabled={busy === a.label} onClick={() => void runAction(a.label, a.run)}>
                  {busy === a.label && <Loader2 className="animate-spin" />} {a.label}
                </Button>
              ))}
            </div>
          )}
          <div className="mt-3 space-y-2">
            <Textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={`问 ${ctx.agent} 一个经营问题，如「车载收纳现在入场晚不晚」`}
              rows={3}
            />
            <Button
              className="w-full"
              disabled={!question.trim()}
              onClick={() => { onAnalysis(question.trim()); setOpen(false); }}
            >
              <Send /> 发起深度分析
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
