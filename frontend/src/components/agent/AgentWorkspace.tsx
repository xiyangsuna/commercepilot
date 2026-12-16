// Agent 工作台（默认首页，方案 §5.1）：顶部目标输入区 + 四区任务总览。
// 提交后立即进入运行现场，不等规划；后端未就绪时真实空态降级，不白屏。
import { useCallback, useEffect, useState } from 'react';
import {
  Bot, CheckCircle2, CircleHelp, Coins, FileOutput, History, Loader2,
  Play, RefreshCw, Send, ShieldAlert, Sparkles,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import { api, createAgentTask, friendlyError, getWorkspace, healthInfo, sendCommand } from '../../api';
import { executorInfoOf, normalizeSourceHealth, type AgentRunListItem, type AgentWorkspaceData } from '../../types';
import { useLiveEvent } from '../../live/hooks';
import { RunListItemRow } from './RunList';
import { toast } from '../shared';

const EXPECTED_ARTIFACTS: { key: string; label: string }[] = [
  { key: 'anomaly_report', label: '异常报告' },
  { key: 'disposition_plan', label: '处置方案' },
  { key: 'support_draft', label: '客服回复草稿' },
  { key: 'replenishment_plan', label: '补货建议' },
  { key: 'selection_report', label: '选品报告' },
  { key: 'listing_draft', label: '上架物料草稿' },
  { key: 'review_report', label: '经营复盘' },
];

const DOMAINS: { key: string; label: string }[] = [
  { key: 'general', label: '综合经营' },
  { key: 'orders', label: '订单' },
  { key: 'inventory', label: '库存' },
  { key: 'selection', label: '选品' },
  { key: 'products', label: '商品' },
  { key: 'support', label: '客服' },
  { key: 'marketing', label: '营销' },
  { key: 'review', label: '经营复盘' },
];

const BUDGET_PRESETS: { key: string; label: string; max_steps: number; max_credits: number; max_wall_seconds: number }[] = [
  { key: 'light', label: '轻量（8 步 · 1 credits）', max_steps: 8, max_credits: 1, max_wall_seconds: 180 },
  { key: 'standard', label: '标准（12 步 · 3 credits）', max_steps: 12, max_credits: 3, max_wall_seconds: 300 },
  { key: 'deep', label: '深入（24 步 · 8 credits）', max_steps: 24, max_credits: 8, max_wall_seconds: 900 },
];

const TEMPLATES: { label: string; instruction: string; domain: string; artifacts: string[] }[] = [
  { label: '巡检发货异常', instruction: '检查最近 7 天订单和库存异常，优先处理影响发货的问题，给我可执行方案；先不要给客户发消息，也不要下采购单。', domain: 'orders', artifacts: ['anomaly_report', 'disposition_plan'] },
  { label: '判断选品入场', instruction: '帮我判断宠物智能喂食器是否适合进入；需要真实价格和成本依据，通过后生成上架物料草稿，不要自动上架。', domain: 'selection', artifacts: ['selection_report', 'listing_draft'] },
  { label: '本周经营复盘', instruction: '复盘最近 7 天经营情况：指出异常与机会，给出下周可执行动作清单。', domain: 'review', artifacts: ['review_report'] },
];

function Section({ title, icon, items, emptyText, onOpenRun, extra }: {
  title: string;
  icon: React.ReactNode;
  items: AgentRunListItem[];
  emptyText: string;
  onOpenRun: (runId: string) => void;
  extra?: (item: AgentRunListItem) => React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-[15px]">{icon}{title}<Badge variant="secondary">{items.length}</Badge></CardTitle>
      </CardHeader>
      <CardContent>
        {!items.length ? (
          <EmptyState title={emptyText} compact />
        ) : (
          <ul className="space-y-2">
            {items.slice(0, 6).map((item) => (
              <div key={item.run_id}>
                <RunListItemRow item={item} onOpenRun={onOpenRun} />
                {extra?.(item)}
              </div>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export default function AgentWorkspace({ onOpenRun, onOpenApprovals }: {
  onOpenRun: (runId: string) => void;
  onOpenApprovals?: () => void;
}) {
  const [instruction, setInstruction] = useState('');
  const [days, setDays] = useState('7');
  const [domain, setDomain] = useState('general');
  const [shopId, setShopId] = useState('');
  const [expected, setExpected] = useState<Set<string>>(new Set(['anomaly_report', 'disposition_plan']));
  const [noSend, setNoSend] = useState(true);
  const [noPurchase, setNoPurchase] = useState(true);
  const [noListing, setNoListing] = useState(true);
  const [budgetKey, setBudgetKey] = useState('standard');
  const [submitting, setSubmitting] = useState(false);
  const [workspace, setWorkspace] = useState<AgentWorkspaceData | null>(null);
  const [wsLoading, setWsLoading] = useState(true);
  const [wsError, setWsError] = useState('');
  const [sourceNote, setSourceNote] = useState('');
  const [resuming, setResuming] = useState('');

  const executor = executorInfoOf(healthInfo);
  const executionMode = healthInfo?.engine_mode === 'llm-assisted' ? 'LLM 规划' : healthInfo ? '规则执行' : '执行模式未知';

  const loadWorkspace = useCallback(async () => {
    setWsLoading(true);
    setWsError('');
    try {
      setWorkspace(await getWorkspace());
    } catch (err) {
      setWorkspace(null);
      setWsError(friendlyError(err, '工作台数据加载失败'));
    } finally {
      setWsLoading(false);
    }
  }, []);

  useEffect(() => { void loadWorkspace(); }, [loadWorkspace]);
  useLiveEvent('agent.progress', () => { void loadWorkspace(); });
  useLiveEvent('tasks.changed', () => { void loadWorkspace(); });

  useEffect(() => {
    let cancelled = false;
    api.sources()
      .then((r) => {
        if (cancelled) return;
        const connected = r.items.filter((i) => normalizeSourceHealth(i) === 'connected').length;
        setSourceNote(`数据源 ${connected}/${r.items.length} 已连接${connected < r.items.length ? '；未连接的来源会在任务中明确标为缺失条件，不会用模拟数据补齐' : ''}`);
      })
      .catch(() => { if (!cancelled) setSourceNote('数据源状态暂时不可用，任务执行时会按真实可用性标注缺失条件'); });
    return () => { cancelled = true; };
  }, []);

  const toggleExpected = (key: string, checked: boolean) => {
    setExpected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(key); else next.delete(key);
      return next;
    });
  };

  const submit = async () => {
    const text = instruction.trim();
    if (!text) return;
    setSubmitting(true);
    try {
      const preset = BUDGET_PRESETS.find((b) => b.key === budgetKey) ?? BUDGET_PRESETS[1];
      const daysNum = Number(days);
      const created = await createAgentTask({
        instruction: text,
        context: {
          domain,
          shop_id: shopId.trim() || null,
          resource_ids: [],
          time_range: Number.isFinite(daysNum) && daysNum > 0 ? { kind: 'last_days', days: daysNum } : null,
        },
        constraints: {
          allow_external_send: !noSend,
          allow_purchase: !noPurchase,
          allow_listing: !noListing,
          forbidden_actions: [
            ...(noSend ? ['external_send'] : []),
            ...(noPurchase ? ['purchase'] : []),
            ...(noListing ? ['listing_publish'] : []),
          ],
        },
        budget: { max_steps: preset.max_steps, max_wall_seconds: preset.max_wall_seconds, max_credits: preset.max_credits, max_tool_calls: 40 },
        expected_artifacts: [...expected],
      });
      if (!created.run_id) throw new Error('任务受理回执缺少运行编号');
      toast.success('任务已受理，正在进入运行现场');
      onOpenRun(created.run_id);
    } catch (err) {
      toast.error(friendlyError(err, '任务提交失败，请稍后重试'));
    } finally {
      setSubmitting(false);
    }
  };

  const resumeFailed = async (item: AgentRunListItem) => {
    setResuming(item.run_id);
    try {
      await sendCommand(item.run_id, 'retry');
      toast.success('已请求继续执行，正在进入运行现场');
      onOpenRun(item.run_id);
    } catch (err) {
      toast.error(friendlyError(err, '继续执行失败，请进入运行现场查看原因'));
      onOpenRun(item.run_id);
    } finally {
      setResuming('');
    }
  };

  const waiting = [...(workspace?.waiting_input ?? []), ...(workspace?.waiting_approval ?? [])];

  return (
    <div className="page-shell space-y-4">
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-lg"><Bot className="h-5 w-5" /> 把事情交给 Agent</CardTitle>
          <CardDescription>
            用一句话交代经营目标，Agent 会先理解与规划，再取证执行；批准前不会对外发送、采购或上架。
            执行模式：{executionMode}{executor?.model ? ` · 模型 ${executor.model}` : ''}。{sourceNote}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2" aria-label="常用目标模板">
            {TEMPLATES.map((t) => (
              <Button key={t.label} size="sm" variant="outline" onClick={() => { setInstruction(t.instruction); setDomain(t.domain); setExpected(new Set(t.artifacts)); }}>
                <Sparkles /> {t.label}
              </Button>
            ))}
          </div>
          <Textarea
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            rows={3}
            placeholder="例如：检查最近 7 天发货异常，优先处理影响发货的问题，给我可执行方案"
            aria-label="经营目标"
          />
          <div className="grid gap-3 md:grid-cols-4">
            <label className="space-y-1 text-sm">
              <span className="text-muted-foreground">时间窗（最近天数）</span>
              <Input type="number" min={1} max={365} value={days} onChange={(e) => setDays(e.target.value)} aria-label="时间窗天数" />
            </label>
            <label className="space-y-1 text-sm">
              <span className="text-muted-foreground">业务范围</span>
              <Select value={domain} onValueChange={setDomain}>
                <SelectTrigger aria-label="业务范围"><SelectValue /></SelectTrigger>
                <SelectContent>{DOMAINS.map((d) => <SelectItem key={d.key} value={d.key}>{d.label}</SelectItem>)}</SelectContent>
              </Select>
            </label>
            <label className="space-y-1 text-sm">
              <span className="text-muted-foreground">店铺 / 渠道（可选）</span>
              <Input value={shopId} onChange={(e) => setShopId(e.target.value)} placeholder="默认当前店铺" aria-label="店铺或渠道" />
            </label>
            <label className="space-y-1 text-sm">
              <span className="text-muted-foreground">预算</span>
              <Select value={budgetKey} onValueChange={setBudgetKey}>
                <SelectTrigger aria-label="预算档位"><SelectValue /></SelectTrigger>
                <SelectContent>{BUDGET_PRESETS.map((b) => <SelectItem key={b.key} value={b.key}>{b.label}</SelectItem>)}</SelectContent>
              </Select>
            </label>
          </div>
          <fieldset>
            <legend className="text-sm text-muted-foreground">期望产物</legend>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-2">
              {EXPECTED_ARTIFACTS.map((a) => (
                <label key={a.key} className="flex items-center gap-1.5 text-sm">
                  <Checkbox checked={expected.has(a.key)} onCheckedChange={(checked) => toggleExpected(a.key, checked === true)} />
                  {a.label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={noSend} onCheckedChange={setNoSend} aria-label="禁止对外发消息" /> 不发消息
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={noPurchase} onCheckedChange={setNoPurchase} aria-label="禁止采购" /> 不采购
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={noListing} onCheckedChange={setNoListing} aria-label="禁止上架" /> 不上架
            </label>
            <span className="flex items-center gap-1 text-xs text-muted-foreground"><Coins className="h-3.5 w-3.5" /> 超出预算会停在已完成部分并说明，不会静默超支</span>
          </div>
          <Button className="w-full sm:w-auto" disabled={!instruction.trim() || submitting} onClick={() => void submit()}>
            {submitting ? <Loader2 className="animate-spin" /> : <Send />}
            {submitting ? '提交中…' : '交给 Agent 并进入运行现场'}
          </Button>
        </CardContent>
      </Card>

      {wsError && (
        <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm" role="alert">
          <p className="text-destructive">{wsError}</p>
          <p className="mt-1 text-muted-foreground">统一任务服务暂时不可用时，下方保持真实空状态；业务数据页仍可正常使用。</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void loadWorkspace()}><RefreshCw /> 重试</Button>
        </div>
      )}
      {wsLoading && !workspace && <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> 正在汇总任务…</p>}

      <div className="grid gap-4 xl:grid-cols-2">
        <Section title="等待人工" icon={<CircleHelp className="h-4 w-4 text-amber-600" />} items={waiting} emptyText="暂无等待补充或批准的任务" onOpenRun={onOpenRun} />
        <Section title="最近任务" icon={<History className="h-4 w-4" />} items={workspace?.recent_runs ?? []} emptyText="暂无最近任务" onOpenRun={onOpenRun} />
        <Section
          title="可继续的失败任务"
          icon={<ShieldAlert className="h-4 w-4 text-destructive" />}
          items={workspace?.resumable_failed ?? []}
          emptyText="暂无可继续的失败任务"
          onOpenRun={onOpenRun}
          extra={(item) => (
            <Button size="sm" variant="outline" className="mt-1.5" disabled={resuming === item.run_id} onClick={() => void resumeFailed(item)}>
              <Play /> {resuming === item.run_id ? '请求中…' : '继续执行'}
            </Button>
          )}
        />
        <Section title="已交付成果" icon={<FileOutput className="h-4 w-4 text-emerald-600" />} items={workspace?.delivered ?? []} emptyText="暂无已交付成果" onOpenRun={onOpenRun} />
      </div>

      {onOpenApprovals && waiting.length > 0 && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <CheckCircle2 className="h-4 w-4" /> 有 {waiting.length} 项等待你处理，
          <Button variant="link" size="sm" className="px-0" onClick={onOpenApprovals}>去「待我处理」集中处理</Button>
        </p>
      )}
    </div>
  );
}
