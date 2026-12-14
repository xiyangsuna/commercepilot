import { useCallback, useEffect, useState } from 'react';
import { Bot, Check, CircleAlert, Clock3, FileOutput, Loader2, X } from 'lucide-react';
import { decidePending, fetchResident, fmtElapsed, friendlyError, runPrimaryAction, type ResidentData, type ResidentPending } from '../api-rc';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { cn } from '@/lib/utils';
import { fmtTime, toast } from './shared';

// ============================================================
// 业务域驻场横幅（refactor-rc 显形规则 P0-7）
// 仅当该域有待批准事项或运行中任务时显形（计数+一键处理），
// 无事不渲染；接口失败静默不渲染（错误进控制台），不留
// 「接口尚未就绪」占位。域-Agent 映射由后端校正（交易=Order、
// 库存=Inventory、营销=Campaign、商品=Selector+下属动作）。
// 数据：GET /api/team/resident/{domain}（api-rc 封装）。
// ============================================================

export interface ResidentAgentCardProps {
  /** 业务域 key，如 products / orders / inventory / customers / marketing / selection / support / hotspots / review。 */
  domain: string;
  /** 跳转：route 为目标路由（处理直达传对应域路由，进入工作台传 'team'），agentId 为驻场 Agent。 */
  onNavigate: (route: string, agentId?: string) => void;
  /** 可选：直接打开工作台（优先于 onNavigate('team')）。 */
  onOpenWorkbench?: (agentId: string) => void;
  /** 域中文名覆盖；不传时用后端 domain_label。 */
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

export default function ResidentAgentCard({ domain, onNavigate, onOpenWorkbench, domainLabel, className }: ResidentAgentCardProps) {
  const [data, setData] = useState<ResidentData | null>(null);
  const [busyKey, setBusyKey] = useState('');

  const load = useCallback(async () => {
    try {
      setData(await fetchResident(domain));
    } catch (err) {
      // 显形规则：接口不可用时不渲染占位横幅，错误只进控制台。
      console.warn('[resident] load failed:', domain, friendlyError(err, '驻场状态加载失败'));
      setData(null);
    }
  }, [domain]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const onPending = () => { void load(); };
    window.addEventListener('cp:pending-changed', onPending);
    return () => window.removeEventListener('cp:pending-changed', onPending);
  }, [load]);

  // 无待批准且无运行中任务：不显形。
  if (!data || !data.visible) return null;

  const label = domainLabel ?? data.domainLabel ?? domain;

  const goWorkbench = () => {
    if (data.agentId && onOpenWorkbench) onOpenWorkbench(data.agentId);
    else onNavigate('team', data.agentId || undefined);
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
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-amber-100 text-amber-700">
            <Bot className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-semibold">{data.agentLabel}{data.agentRole ? ` · ${data.agentRole}` : ''}</p>
              <span className="text-xs text-muted-foreground">{label}驻场</span>
              {data.pendingCount > 0 && (
                <Badge variant="warning"><CircleAlert className="mr-1 h-3 w-3" /> 待批准 {data.pendingCount}</Badge>
              )}
              {data.running.length > 0 && (
                <Badge variant="info"><Loader2 className="mr-1 h-3 w-3 animate-spin" /> 运行中 {data.running.length}</Badge>
              )}
            </div>
            {data.doingText && (
              <p className="mt-0.5 flex items-center gap-1 text-xs leading-5 text-muted-foreground">
                <Clock3 className="h-3.5 w-3.5 shrink-0" /> 正在：{data.doingText}
              </p>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap gap-2">
            {data.primaryAction && (
              <Button variant="outline" size="sm" disabled={busyKey === 'scan'} onClick={() => void runScan()}>
                {data.primaryAction.label}
              </Button>
            )}
            <Button size="sm" onClick={goWorkbench}>进入工作台 →</Button>
          </div>
        </div>

        {data.running.length > 0 && (
          <ul className="space-y-1.5">
            {data.running.map((task, i) => (
              <li key={`${task.ref?.id ?? i}-${i}`} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md border border-blue-100 bg-white/70 px-2.5 py-1.5 text-xs">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-600" />
                <span className="font-medium">{task.agent}</span>
                <span className="min-w-0 truncate">{task.current_tool}：{task.task}</span>
                <span className="ml-auto shrink-0 text-muted-foreground">{task.elapsed_seconds == null ? '耗时未知' : `已耗时 ${fmtElapsed(task.elapsed_seconds)}`}</span>
              </li>
            ))}
          </ul>
        )}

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
                  <Button variant="outline" size="sm" onClick={() => onNavigate(item.action?.route ?? 'team', data.agentId || undefined)}>去处理 →</Button>
                )}
              </li>
            ))}
            {data.pending.length > 3 && (
              <li className="text-xs text-muted-foreground">另有 {data.pending.length - 3} 项待批准，可在团队中心统一处理。</li>
            )}
          </ul>
        )}

        {data.outputs.length > 0 && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1"><FileOutput className="h-3.5 w-3.5" /> 最近产出：</span>
            {data.outputs.slice(0, 3).map((output, i) => (
              <button
                key={`${output.ref.id}-${i}`}
                type="button"
                className="inline-flex max-w-full items-center gap-1 text-primary hover:underline"
                onClick={() => onNavigate(output.ref.route, data.agentId || undefined)}
              >
                <Badge variant="muted">{KIND_LABELS[output.kind] ?? output.kind}</Badge>
                <span className="truncate">{output.title}</span>
                {output.at && <span className="shrink-0 text-muted-foreground">{fmtTime(output.at)}</span>}
              </button>
            ))}
          </div>
        )}

        {data.subActions.length > 0 && (
          <p className="text-xs text-muted-foreground">
            下属动作：{data.subActions.map((s) => `${s.agent} ${s.label}`).join(' · ')}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
