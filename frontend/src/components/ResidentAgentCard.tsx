// 业务域驻场横幅（Agent-first 升级）：状态来自统一运行列表，
// 正在执行 / 等待人工 / 今日活动分开标注；无事不显形。
// 统一服务不可用时回退旧驻场接口，保持原有显形与一键处理行为。
import { useCallback, useEffect, useState } from 'react';
import { Bot, Check, CircleAlert, FileOutput, Loader2, X } from 'lucide-react';
import { decidePending, fetchResident, runPrimaryAction, type ResidentData, type ResidentPending } from '../api-rc';
import { friendlyError, listRuns } from '../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { cn } from '@/lib/utils';
import { fmtTime, toast } from './shared';
import { ACTIVE_RUN_STATUSES, WAITING_RUN_STATUSES } from './agent/RunList';
import { domainLabel, isToday } from './agent/statusMeta';
import { roleLabel } from './agent/PlanView';
import type { AgentRunListItem } from '../types';

export interface ResidentAgentCardProps {
  domain: string;
  /** 跳转：route 为目标路由（'agent' 进工作台，'agent-run' 进运行现场需配合 onOpenRun）。 */
  onNavigate: (route: string, agentId?: string) => void;
  onOpenWorkbench?: (agentId: string) => void;
  onOpenRun?: (runId: string) => void;
  domainLabel?: string;
  className?: string;
}

const KIND_LABELS: Record<string, string> = {
  pipeline: '选品链', selection_report: '选品报告', listing_material: '上架物料',
  listing_strategy: '上架策略', launch_plan: '开店计划', ticket: '客服工单',
  order: '订单', inventory_sku: '库存', campaign: '活动', hotspot: '热点',
  analysis_chain: '深度分析', report: '报告', playbook: '知识条目',
  supervisor_todo: '编排待办',
};

const DOMAIN_MATCH: Record<string, string[]> = {
  selection: ['selection', 'products'],
  listing: ['listing', 'selection'],
  products: ['products', 'selection'],
  orders: ['orders', 'aftersale'],
  inventory: ['inventory', 'orders'],
  customers: ['customers', 'support'],
  support: ['support', 'customers'],
  marketing: ['marketing'],
  hotspots: ['market', 'hotspots'],
  review: ['review'],
};

interface RunSummary {
  running: AgentRunListItem[];
  waiting: AgentRunListItem[];
  todayActivity: number;
}

export default function ResidentAgentCard({ domain, onNavigate, onOpenWorkbench, onOpenRun, domainLabel: labelOverride, className }: ResidentAgentCardProps) {
  const [runSummary, setRunSummary] = useState<RunSummary | null>(null);
  const [legacy, setLegacy] = useState<ResidentData | null>(null);
  const [busyKey, setBusyKey] = useState('');

  const load = useCallback(async () => {
    try {
      const { items } = await listRuns({ limit: 50 });
      const match = DOMAIN_MATCH[domain] ?? [domain];
      const scoped = items.filter((i) => !i.domain || match.includes(i.domain));
      const running = scoped.filter((i) => ACTIVE_RUN_STATUSES.includes(i.run_status));
      const waiting = scoped.filter((i) => WAITING_RUN_STATUSES.includes(i.run_status));
      if (running.length || waiting.length) {
        setRunSummary({
          running,
          waiting,
          todayActivity: scoped.filter((i) => isToday(i.updated_at ?? i.created_at)).length,
        });
        setLegacy(null);
        return;
      }
      // 统一运行暂无该域活动：继续走旧驻场接口，避免过渡期漏报待批准。
    } catch {
      // 统一服务不可用：回退旧驻场接口。
    }
    try {
      setLegacy(await fetchResident(domain));
      setRunSummary(null);
    } catch (err) {
      console.warn('[resident] load failed:', domain, friendlyError(err, '驻场状态加载失败'));
      setLegacy(null);
      setRunSummary(null);
    }
  }, [domain]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const onPending = () => { void load(); };
    window.addEventListener('cp:pending-changed', onPending);
    return () => window.removeEventListener('cp:pending-changed', onPending);
  }, [load]);

  const openRun = (runId: string) => {
    if (onOpenRun) onOpenRun(runId);
    else onNavigate('agent');
  };

  if (runSummary) {
    const { running, waiting, todayActivity } = runSummary;
    if (!running.length && !waiting.length) return null;
    const label = labelOverride ?? domainLabel(domain);
    return (
      <Card className={cn('border-amber-200 bg-amber-50/50', className)}>
        <CardContent className="space-y-3 p-3.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-amber-100 text-amber-700"><Bot className="h-5 w-5" /></span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold">{label}驻场</p>
                {waiting.length > 0 && <Badge variant="warning"><CircleAlert className="mr-1 h-3 w-3" />等待人工 {waiting.length}</Badge>}
                {running.length > 0 && <Badge variant="info"><Loader2 className="mr-1 h-3 w-3 animate-spin" />正在执行 {running.length}</Badge>}
                {todayActivity > 0 && <Badge variant="muted">今日活动 {todayActivity}（含已完成）</Badge>}
              </div>
            </div>
            <Button size="sm" onClick={() => onNavigate('agent')}>进入工作台 →</Button>
          </div>
          <ul className="space-y-1.5">
            {[...waiting, ...running].slice(0, 3).map((item) => (
              <li key={item.run_id} className="flex flex-wrap items-center gap-2 rounded-md border bg-white/70 px-2.5 py-1.5 text-sm">
                <span className="min-w-0 flex-1 truncate">{item.goal}</span>
                {item.current_role && <Badge variant="muted">{roleLabel(item.current_role)}</Badge>}
                <Button size="sm" variant="outline" onClick={() => openRun(item.run_id)}>
                  {WAITING_RUN_STATUSES.includes(item.run_status) ? '去处理 →' : '进入现场 →'}
                </Button>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    );
  }

  if (!legacy || !legacy.visible) return null;
  const data = legacy;
  const label = labelOverride ?? data.domainLabel ?? domain;

  const goWorkbench = () => {
    if (data.agentId && onOpenWorkbench) onOpenWorkbench(data.agentId);
    else onNavigate('agent', data.agentId || undefined);
  };

  const decide = async (item: ResidentPending, approve: boolean) => {
    setBusyKey(`${item.id}-${approve ? 'ok' : 'no'}`);
    try {
      await decidePending(item, approve);
      toast.success(approve ? '已批准' : '已驳回');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, approve ? '批准失败，请稍后重试' : '驳回失败，请稍后重试'));
    } finally {
      setBusyKey('');
    }
  };

  const runScan = async () => {
    setBusyKey('scan');
    try {
      const { created } = await runPrimaryAction(data.primaryAction);
      toast.success(created > 0 ? `巡检完成，新增 ${created} 条今日待办` : '巡检完成，暂无新增待办');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '巡检失败，请稍后重试'));
    } finally {
      setBusyKey('');
    }
  };

  return (
    <Card className={cn('border-amber-200 bg-amber-50/50', className)}>
      <CardContent className="space-y-3 p-3.5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-amber-100 text-amber-700"><Bot className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-semibold">{data.agentLabel}{data.agentRole ? ` · ${data.agentRole}` : ''}</p>
              <span className="text-xs text-muted-foreground">{label}驻场</span>
              {data.pendingCount > 0 && <Badge variant="warning"><CircleAlert className="mr-1 h-3 w-3" /> 待批准 {data.pendingCount}</Badge>}
              {data.running.length > 0 && <Badge variant="info"><Loader2 className="mr-1 h-3 w-3 animate-spin" /> 运行中 {data.running.length}</Badge>}
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap gap-2">
            {data.primaryAction && (
              <Button variant="outline" size="sm" disabled={busyKey === 'scan'} onClick={() => void runScan()}>{data.primaryAction.label}</Button>
            )}
            <Button size="sm" onClick={goWorkbench}>进入工作台 →</Button>
          </div>
        </div>
        {data.pending.length > 0 && (
          <ul className="space-y-1.5">
            {data.pending.slice(0, 3).map((item) => (
              <li key={item.id} className="flex flex-wrap items-center gap-2 rounded-md border bg-white/70 px-2.5 py-1.5 text-sm">
                <span className="min-w-0 flex-1 truncate">{item.title}</span>
                {item.source_agent && <Badge variant="muted">{item.source_agent}</Badge>}
                {item.action?.actionable ? (
                  <span className="flex shrink-0 gap-1.5">
                    <Button size="sm" disabled={busyKey === `${item.id}-ok`} onClick={() => void decide(item, true)}><Check /> 批准</Button>
                    <Button variant="destructive" size="sm" disabled={busyKey === `${item.id}-no`} onClick={() => void decide(item, false)}><X /> 驳回</Button>
                  </span>
                ) : (
                  <Button variant="outline" size="sm" onClick={() => onNavigate(item.action?.route ?? 'agent', data.agentId || undefined)}>去处理 →</Button>
                )}
              </li>
            ))}
          </ul>
        )}
        {data.outputs.length > 0 && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1"><FileOutput className="h-3.5 w-3.5" /> 最近产出：</span>
            {data.outputs.slice(0, 3).map((output, i) => (
              <button key={`${output.ref.id}-${i}`} type="button" className="inline-flex max-w-full items-center gap-1 text-primary hover:underline" onClick={() => onNavigate(output.ref.route, data.agentId || undefined)}>
                <Badge variant="muted">{KIND_LABELS[output.kind] ?? output.kind}</Badge>
                <span className="truncate">{output.title}</span>
                {output.at && <span className="shrink-0 text-muted-foreground">{fmtTime(output.at)}</span>}
              </button>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
