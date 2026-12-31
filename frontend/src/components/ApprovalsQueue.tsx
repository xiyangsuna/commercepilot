// 待我处理（Agent-first 升级）：统一审批卡列表 + 等待补充清单。
// 批量处理仅限同类同风险；409/412 明确提示内容已变化。
// 旧团队待批准队列保留为历史区（统一服务未就绪时兜底展示真实数据）。
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, CircleHelp, Loader2, RefreshCw, ShieldAlert, X } from 'lucide-react';
import { useLiveEvent } from '../live/hooks';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { EmptyState } from './ui/empty-state';
import { SectionCard, toast } from './shared';
import { api, decideApproval, friendlyError, getRun, getWorkspace, isVersionConflict } from '../api';
import { hashQueryParam, openRouteDeepLink, runMatchesDomain } from './agentHandoff';
import type { AgentApproval, AgentRunListItem } from '../types';
import ActionApprovalCard from './agent/ActionApprovalCard';
import { RunListItemRow } from './agent/RunList';

type LegacyGroup = {
  class: string; class_label: string; count: number; expired_count: number;
  items: { id: string; title: string; detail: string; agent: string; created_at: string | null; age_days: number | null; expired: boolean }[];
};

type QueueData = {
  approvals: AgentApproval[];
  waitingInput: AgentRunListItem[];
  runDomains: Record<string, string>;
  legacyGroups: LegacyGroup[];
  agentError: string;
};

/** 批 6：原 load() 的收集逻辑整体迁入 queryFn（workspace → 逐 run 快照收集待批 → 历史队列）。 */
async function fetchApprovalsQueue(): Promise<QueueData> {
  let agentError = '';
  let waitingInput: AgentRunListItem[] = [];
  let approvals: AgentApproval[] = [];
  const runDomains: Record<string, string> = {};
  try {
    const ws = await getWorkspace();
    waitingInput = ws.waiting_input;
    for (const run of [...ws.waiting_input, ...ws.waiting_approval]) runDomains[run.run_id] = run.domain ?? '';
    const collected: AgentApproval[] = [];
    for (const run of ws.waiting_approval.slice(0, 12)) {
      try {
        const snap = await getRun(run.run_id);
        for (const a of snap.approvals ?? []) {
          if (a.status === 'pending') collected.push(a);
        }
        const covered = new Set(collected.map((a) => a.artifact_id).filter(Boolean));
        for (const artifact of snap.artifacts) {
          if (artifact.approval_status === 'pending' && artifact.approval_id && !covered.has(artifact.artifact_id)) {
            collected.push({
              approval_id: artifact.approval_id,
              run_id: run.run_id,
              artifact_id: artifact.artifact_id,
              artifact_version: artifact.version,
              artifact_hash: artifact.content_hash,
              kind: artifact.kind,
              title: artifact.title || run.goal,
              content: artifact.content,
              risk_level: 'medium',
              status: 'pending',
              execution_status: artifact.execution_status,
              created_at: artifact.created_at,
              business_ref: artifact.business_ref,
            });
          }
        }
      } catch {
        // 单个运行拉取失败不阻塞其余待批项。
      }
    }
    approvals = collected;
  } catch (err) {
    agentError = friendlyError(err, '统一待批列表加载失败');
  }
  let legacyGroups: LegacyGroup[] = [];
  try {
    const legacy = await api.teamApprovals();
    legacyGroups = legacy.groups.filter((g) => g.count > 0);
  } catch {
    legacyGroups = [];
  }
  return { approvals, waitingInput, runDomains, legacyGroups, agentError };
}

const EMPTY_APPROVALS: AgentApproval[] = [];
const EMPTY_WAITING: AgentRunListItem[] = [];
const EMPTY_LEGACY: LegacyGroup[] = [];
const EMPTY_DOMAINS: Record<string, string> = {};

export default function ApprovalsQueue({ onOpenRun }: { onOpenRun?: (runId: string) => void }) {
  const queryClient = useQueryClient();
  const queueQuery = useQuery({ queryKey: ['approvals', 'queue'], queryFn: fetchApprovalsQueue });
  const approvals = queueQuery.data?.approvals ?? EMPTY_APPROVALS;
  const waitingInput = queueQuery.data?.waitingInput ?? EMPTY_WAITING;
  const legacyGroups = queueQuery.data?.legacyGroups ?? EMPTY_LEGACY;
  const runDomains = queueQuery.data?.runDomains ?? EMPTY_DOMAINS;
  const agentError = queueQuery.data?.agentError ?? '';
  const loaded = !queueQuery.isPending;
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState('');
  // 每次队列数据刷新后清空勾选（与原 load() 行为一致）。
  useEffect(() => { if (queueQuery.data) setSelected(new Set()); }, [queueQuery.data]);
  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['approvals'] }),
    [queryClient],
  );
  // 域过滤：业务页融入条以 #agent-approvals?domain=xxx 深链进入，只看本域统一待批；
  // 历史待批准区不按域过滤（旧队列无统一域口径），过滤 chip 明示。
  const [domainFilter, setDomainFilter] = useState(() => hashQueryParam('domain'));
  useEffect(() => {
    const onHash = () => setDomainFilter(hashQueryParam('domain'));
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useLiveEvent('approvals.count_changed', () => { void load(); });

  const visibleWaitingInput = useMemo(
    () => (domainFilter ? waitingInput.filter((item) => runMatchesDomain(item.domain, domainFilter)) : waitingInput),
    [waitingInput, domainFilter],
  );
  const visibleApprovals = useMemo(
    () => (domainFilter ? approvals.filter((a) => runMatchesDomain(runDomains[a.run_id], domainFilter)) : approvals),
    [approvals, domainFilter, runDomains],
  );

  const selectedApprovals = useMemo(
    () => approvals.filter((a) => selected.has(a.approval_id)),
    [approvals, selected],
  );
  const batchEligible = selectedApprovals.length > 1
    && selectedApprovals.every((a) => a.kind === selectedApprovals[0].kind && a.risk_level === selectedApprovals[0].risk_level);

  const toggleSelect = (approvalId: string, checked: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(approvalId); else next.delete(approvalId);
      return next;
    });
  };

  const batchDecide = async (decision: 'approve' | 'reject') => {
    if (!batchEligible) return;
    setBusy(`batch-${decision}`);
    let ok = 0;
    let conflict = 0;
    let failed = 0;
    for (const approval of selectedApprovals) {
      try {
        await decideApproval(approval.approval_id, {
          decision,
          expected_artifact_version: approval.artifact_version ?? undefined,
          expected_artifact_hash: approval.artifact_hash ?? undefined,
        });
        ok += 1;
      } catch (err) {
        if (isVersionConflict(err)) conflict += 1; else failed += 1;
      }
    }
    toast[failed || conflict ? 'error' : 'success'](
      `批量${decision === 'approve' ? '批准' : '驳回'}完成：成功 ${ok} 项${conflict ? `，内容已变化 ${conflict} 项需重新确认` : ''}${failed ? `，失败 ${failed} 项` : ''}`,
    );
    setBusy('');
    await load();
  };

  const legacyDecide = async (cls: string, ids: string[], decision: 'approve' | 'reject') => {
    setBusy(`${cls}-${decision}`);
    try {
      const r = await api.approvalsBatchDecide(cls, ids, decision);
      toast.success(`已${decision === 'approve' ? '批准' : '驳回'} ${r.decided} 项${r.failed ? `，失败 ${r.failed} 项` : ''}`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '处理失败'));
    } finally {
      setBusy('');
    }
  };

  const legacyTotal = legacyGroups.reduce((sum, g) => sum + g.count, 0);

  // 来源分面计数（批 2）：统一队列按运行域计数，点 chip 即走既有域过滤深链；
  // 历史待批准区无统一域口径，不计入分面（其计数在下方历史区标题处）。
  const facets = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of waitingInput) {
      const d = item.domain || '其他';
      counts.set(d, (counts.get(d) ?? 0) + 1);
    }
    for (const a of approvals) {
      const d = runDomains[a.run_id] || '其他';
      counts.set(d, (counts.get(d) ?? 0) + 1);
    }
    return [...counts.entries()].sort((x, y) => y[1] - x[1]);
  }, [waitingInput, approvals, runDomains]);
  const unifiedTotal = waitingInput.length + approvals.length;

  // 提交反馈（批 2）：决定完成后该行 220ms 滑出再刷新列表，角标经实时通道
  // （approvals.count_changed）与 App 快照同步联动，不整页刷新。
  const [leavingIds, setLeavingIds] = useState<Set<string>>(new Set());
  const handleApprovalDecided = useCallback((approvalId: string) => {
    setLeavingIds((prev) => new Set(prev).add(approvalId));
    window.setTimeout(() => { void load(); }, 230);
  }, [load]);

  return (
    <div className="space-y-8">
      {!domainFilter && unifiedTotal > 0 && (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="按来源筛选统一队列">
          <span className="mr-1 text-[13px] text-muted-foreground">队列来源</span>
          <Badge variant="info" className="tnum">全部 {unifiedTotal}</Badge>
          {facets.map(([domain, count]) => (
            <button
              key={domain}
              type="button"
              className="rounded-full focus:outline-hidden focus:ring-2 focus:ring-ring"
              onClick={() => openRouteDeepLink('agent-approvals', { domain })}
              title={`只看${domain}来源`}
            >
              <Badge variant="secondary" className="tnum hover:bg-secondary/70">{domain} · {count}</Badge>
            </button>
          ))}
        </div>
      )}
      {domainFilter && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-info-border bg-info-subtle p-4 text-sm" role="status">
          <Badge variant="info">域过滤：{domainFilter}</Badge>
          <span className="text-muted-foreground">仅显示该业务域的统一待批（等待补充 {visibleWaitingInput.length} · 待批准 {visibleApprovals.length}）；历史待批准区不受过滤影响。</span>
          <Button size="sm" variant="ghost" onClick={() => openRouteDeepLink('agent-approvals')}>清除过滤，看全部</Button>
        </div>
      )}
      <SectionCard
        title="等待补充"
        description="Agent 缺少关键条件时停在这里；进入运行现场补充后，同一运行会继续，不会重新跑一遍。"
        extra={<Button variant="outline" size="sm" onClick={() => void load()}><RefreshCw /> 刷新</Button>}
      >
        {visibleWaitingInput.length ? (
          <ul className="space-y-2">
            {visibleWaitingInput.map((item) => <RunListItemRow key={item.run_id} item={item} onOpenRun={onOpenRun} />)}
          </ul>
        ) : (
          <EmptyState title={domainFilter ? '本域暂无等待补充的任务' : '暂无等待补充的任务'} description="需要你提供成本、范围或数据源时，任务会出现在这里。" compact />
        )}
      </SectionCard>

      <SectionCard
        title="待批准动作"
        description="每张卡绑定具体产物版本与内容校验；批准文案与执行对外动作分开两步。批量处理仅限同类同风险。"
      >
        {agentError && (
          <p className="mb-3 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive" role="alert">
            {agentError}。统一审批服务恢复前，历史待批准仍可在下方处理。
          </p>
        )}
        {selectedApprovals.length > 1 && (
          <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 p-3 text-sm" role="status">
            <span>已选 {selectedApprovals.length} 项</span>
            {batchEligible ? (
              <>
                <Badge variant="success">同类同风险，可批量</Badge>
                <Button size="sm" disabled={busy === 'batch-approve'} onClick={() => void batchDecide('approve')}><Check /> 批量批准</Button>
                <Button size="sm" variant="destructive" disabled={busy === 'batch-reject'} onClick={() => void batchDecide('reject')}><X /> 批量驳回</Button>
              </>
            ) : (
              <Badge variant="warning">所选包含不同类别或不同风险，请逐项处理（批量仅限同类同风险）</Badge>
            )}
            <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>清空选择</Button>
          </div>
        )}
        {loaded && !visibleApprovals.length ? (
          <EmptyState title={domainFilter ? '本域暂无待批准动作' : '暂无待批准动作'} description="Agent 产出（调价、客服草稿、活动方案等）会先进入这里等你审理，批准前不会对外执行。" />
        ) : (
          <div className="space-y-3">
            {visibleApprovals.map((approval) => (
              <div key={approval.approval_id} className={leavingIds.has(approval.approval_id) ? 'approval-leaving' : undefined}>
                <ActionApprovalCard
                  approval={approval}
                  selectable
                  selected={selected.has(approval.approval_id)}
                  onToggleSelect={toggleSelect}
                  onDecided={() => handleApprovalDecided(approval.approval_id)}
                  onRefresh={() => void load()}
                />
                {onOpenRun && (
                  <Button variant="link" size="sm" className="px-0" onClick={() => onOpenRun(approval.run_id)}>进入运行现场查看证据</Button>
                )}
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      {legacyTotal > 0 && (
        <SectionCard
          title="历史待批准（旧队列）"
          description="统一运行上线前的待批准产出，仍按类别逐项处理；发布前不落库、不发送。"
        >
          <div className="space-y-5">
            {legacyGroups.map((g) => (
              <div key={g.class}>
                <p className="font-medium">
                  {g.class_label} <Badge variant="warning">{g.count}</Badge>
                  {g.expired_count > 0 && <Badge variant="danger" className="ml-1">过期 {g.expired_count}</Badge>}
                </p>
                <ul className="mt-2 divide-y rounded-lg border">
                  {g.items.map((item) => (
                    <li key={item.id} className="flex items-start gap-3 px-3 py-2.5">
                      <div className="min-w-0 flex-1">
                        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                          {item.title}
                          <Badge variant="secondary" className="text-[11px]">{item.agent}</Badge>
                          {item.expired && <Badge variant="danger" className="text-[11px]">已过期 {item.age_days} 天</Badge>}
                        </p>
                        {item.detail && <p className="mt-0.5 text-sm leading-6 text-muted-foreground">{item.detail}</p>}
                      </div>
                      <div className="flex shrink-0 gap-1.5">
                        <Button size="sm" variant="outline" disabled={busy === `${g.class}-approve`} onClick={() => void legacyDecide(g.class, [item.id], 'approve')}><Check /> 批准</Button>
                        <Button size="sm" variant="ghost" disabled={busy === `${g.class}-reject`} onClick={() => void legacyDecide(g.class, [item.id], 'reject')}><X /> 驳回</Button>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </SectionCard>
      )}

      {!loaded && <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> 正在汇总待处理事项…</p>}
      {loaded && !visibleApprovals.length && !visibleWaitingInput.length && !legacyTotal && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground"><CircleHelp className="h-4 w-4" /> {domainFilter ? '本域目前没有需要你处理的事项。' : '目前没有需要你处理的事项。'}</p>
      )}
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><ShieldAlert className="h-3.5 w-3.5" /> 批准仅对卡片上的具体版本生效；内容变化后批准自动失效，需要重新确认。</p>
    </div>
  );
}
