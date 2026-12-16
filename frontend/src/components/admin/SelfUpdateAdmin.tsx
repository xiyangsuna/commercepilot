import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Play, RefreshCw, RotateCcw, ShieldAlert, XCircle } from 'lucide-react';
import { API_BASE } from '../../api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { DescriptionList, EmptyState, ErrorState, LoadingState, fmtTime } from '../shared';

/**
 * 自我更新治理页（线 B）：侦察报告 / 候选评分 / 提案卡（问题→方案→
 * 证据→风险→回滚）/ 审批与集成 / 回滚 / 策略配置。管理端只做治理，
 * 集成经审批门执行，自动集成默认关闭。
 */

interface ScoreBreakdown { total?: number; license?: number; activity?: number; fit?: number; security?: number; reasons?: Record<string, string[]> }
interface Candidate { id: string; repo_full_name: string; category: string; stars: number; open_issues: number; license: string; pushed_at: string; score_total: number; risk_level: string; already_integrated: boolean; score?: ScoreBreakdown }
interface ProposalCard {
  problem?: string; category_label?: string; risk_level?: string; flags?: string[];
  integration?: { mode?: string; package?: string; steps?: string[]; landing?: string };
  scores?: ScoreBreakdown & { total?: number };
  cost_risk?: { license?: string; requires_manual_license_confirm?: boolean; maintenance?: string; integration_cost?: string };
  replaces?: string; rollback?: { steps?: string[] }; capability_summary?: string;
}
interface Sandbox { passed?: boolean; mode?: string; summary?: string; version?: string; steps?: { step: string; exit_code?: number; log_tail?: string }[] }
interface Proposal { id: string; repo_full_name: string; category: string; status: string; card: ProposalCard; sandbox: Sandbox; created_at: string; decided_by?: string; decision_note?: string }
interface Integration { id: string; repo_full_name: string; mode: string; version: string; status: string; created_at: string; regression?: { passed?: boolean; output_tail?: string }; detail?: { steps?: string[]; rollback_reason?: string } }
interface ScoutRun { id: string; trigger: string; status: string; started_at: string; finished_at?: string; detail?: { categories?: Record<string, { label: string; candidates: number }>; errors?: string[] } }
interface SuConfig { period_days: number; auto_integrate: boolean; auto_min_score: number; categories: string[]; sandbox_timeout_s: number; max_sandbox_per_run: number; proposal_min_score: number }

const STATUS_LABEL: Record<string, string> = {
  candidate: '候选', testing: '沙箱测试中', pending_approval: '待审批',
  approved: '已审批', integrating: '集成中', integrated: '已集成',
  rejected: '已拒绝', failed: '测试失败', rolled_back: '已回滚',
};
const RISK_LABEL: Record<string, string> = { low: '低风险', medium: '中风险', high: '高风险' };
const CATEGORY_LABEL: Record<string, string> = {
  agent_framework: 'Agent 框架', tools: '工具与协议', data_sources: '数据源',
  memory: '记忆系统', eval: '评测体系', ui_components: 'UI 组件',
};

async function suFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init, credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let msg = '请求失败，请稍后重试';
    try {
      const data = (await resp.json()) as { error?: { message?: string } };
      msg = data.error?.message ?? msg;
    } catch { /* keep default */ }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}

function riskBadge(risk?: string) {
  if (risk === 'low') return <Badge variant="success">{RISK_LABEL.low}</Badge>;
  if (risk === 'high') return <Badge variant="destructive">{RISK_LABEL.high}</Badge>;
  return <Badge variant="warning">{RISK_LABEL.medium}</Badge>;
}

export default function SelfUpdateAdmin() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [runs, setRuns] = useState<ScoutRun[]>([]);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [integrations, setIntegrations] = useState<Integration[]>([]);
  const [config, setConfig] = useState<SuConfig | null>(null);
  const [selected, setSelected] = useState<Proposal | null>(null);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [ov, cand, prop, integ] = await Promise.all([
        suFetch<{ runs: ScoutRun[]; config: SuConfig }>('/api/admin/self-update/overview'),
        suFetch<{ candidates: Candidate[] }>('/api/admin/self-update/candidates?limit=60'),
        suFetch<{ proposals: Proposal[] }>('/api/admin/self-update/proposals'),
        suFetch<{ integrations: Integration[] }>('/api/admin/self-update/integrations'),
      ]);
      setRuns(ov.runs); setConfig(ov.config);
      setCandidates(cand.candidates); setProposals(prop.proposals);
      setIntegrations(integ.integrations); setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载失败');
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const act = async (key: string, fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(key); setNotice('');
    try { await fn(); setNotice(okMsg); await load(); }
    catch (e) { setNotice(e instanceof Error ? e.message : '操作失败'); }
    finally { setBusy(''); }
  };

  const saveConfig = async (patch: Partial<SuConfig>) => {
    if (!config) return;
    const next = { ...config, ...patch };
    setConfig(next);
    await act('config', () => suFetch('/api/admin/self-update/config', {
      method: 'PUT', body: JSON.stringify(patch),
    }), '策略已保存');
  };

  if (loading) return <LoadingState label="正在加载自我更新治理数据…" />;
  if (error) return <ErrorState text={error} onRetry={() => void load()} />;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>自我更新 · GitHub 工具侦察与集成流水线</CardTitle>
          <CardDescription>
            定期侦察成熟 GitHub 项目 → 评分（许可证/活跃度/契合度/安全风险）→ 沙箱隔离测试 →
            提案卡说清「解决什么问题、怎么集成」→ 人工审批 → 集成并自动回归，失败自动回滚。
            自动集成默认关闭。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={busy === 'scout'} onClick={() => void act('scout',
              () => suFetch('/api/admin/self-update/scout/run', { method: 'POST' }),
              '本轮侦察完成，候选与提案已更新')}>
              <Play /> 立即跑一轮侦察（含沙箱）
            </Button>
            <Button variant="outline" onClick={() => void load()}><RefreshCw /> 刷新</Button>
            {notice && <span className="text-sm text-muted-foreground">{notice}</span>}
          </div>
          {config && (
            <DescriptionList columns={3} items={[
              { label: '侦察周期', value: (
                <span className="inline-flex items-center gap-1">
                  每
                  <input type="number" min={1} max={90} className="w-16 rounded border px-1 py-0.5"
                    value={config.period_days}
                    onChange={(e) => void saveConfig({ period_days: Number(e.target.value) || 7 })} />
                  天（默认每周）
                </span>) },
              { label: '自动集成', value: (
                <Button size="sm" variant={config.auto_integrate ? 'default' : 'outline'}
                  onClick={() => void saveConfig({ auto_integrate: !config.auto_integrate })}>
                  {config.auto_integrate ? `已开启（低风险且≥${config.auto_min_score}分）` : '已关闭（默认）'}
                </Button>) },
              { label: '侦察类别', value: config.categories.map((c) => CATEGORY_LABEL[c] ?? c).join('、') },
              { label: '沙箱超时', value: `${config.sandbox_timeout_s}s` },
              { label: '每轮沙箱上限', value: `${config.max_sandbox_per_run} 个提案` },
              { label: '提案最低分', value: `${config.proposal_min_score}` },
            ]} />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>侦察报告</CardTitle>
          <CardDescription>真实 GitHub 数据：星数、最近提交、许可证、open issues 与四维评分。</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          {runs.length === 0 ? <EmptyState text="尚未跑过侦察，点击上方按钮跑第一轮。" /> : (
            <div className="space-y-1 text-sm">
              {runs.slice(0, 3).map((r) => (
                <div key={r.id} className="flex flex-wrap gap-2">
                  <Badge variant={r.status === 'completed' ? 'success' : 'destructive'}>{r.status === 'completed' ? '完成' : r.status}</Badge>
                  <span>{r.trigger === 'scheduled' ? '定时' : '手动'} · {fmtTime(r.started_at)}</span>
                  <span className="text-muted-foreground">
                    {Object.values(r.detail?.categories ?? {}).map((c) => `${c.label} ${c.candidates}`).join(' · ')}
                  </span>
                  {(r.detail?.errors ?? []).length > 0 && (
                    <span className="text-destructive">{r.detail?.errors?.join('；')}</span>)}
                </div>
              ))}
            </div>
          )}
          {candidates.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-left text-muted-foreground">
                  <th className="py-1 pr-2">仓库</th><th className="pr-2">类别</th>
                  <th className="pr-2">★</th><th className="pr-2">许可证</th>
                  <th className="pr-2">最近提交</th><th className="pr-2">总分</th>
                  <th className="pr-2">风险</th><th>状态</th></tr></thead>
                <tbody>
                  {candidates.slice(0, 30).map((c) => (
                    <tr key={c.id} className="border-t">
                      <td className="py-1 pr-2 font-mono text-xs">{c.repo_full_name}</td>
                      <td className="pr-2">{CATEGORY_LABEL[c.category] ?? c.category}</td>
                      <td className="pr-2">{c.stars.toLocaleString()}</td>
                      <td className="pr-2">{c.license || '未声明'}</td>
                      <td className="pr-2">{(c.pushed_at || '').slice(0, 10)}</td>
                      <td className="pr-2 font-semibold">{c.score_total}</td>
                      <td className="pr-2">{riskBadge(c.risk_level)}</td>
                      <td>{c.already_integrated ? <Badge variant="info">已集成</Badge> : '候选'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>集成提案卡</CardTitle>
          <CardDescription>每张卡说清：解决什么问题 → 怎么集成 → 沙箱证据 → 成本与风险 → 替代哪块 → 回滚方式。审批后才集成。</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          {proposals.length === 0 ? <EmptyState text="暂无提案。跑一轮侦察后，达标候选会自动生成提案卡并进入沙箱。" /> :
            proposals.map((p) => (
              <div key={p.id} className="rounded-lg border p-3 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-sm font-semibold">{p.repo_full_name}</span>
                  <Badge variant="info">{p.card.category_label ?? p.category}</Badge>
                  <Badge variant={p.status === 'integrated' ? 'success' : p.status === 'pending_approval' ? 'warning' : 'outline'}>
                    {STATUS_LABEL[p.status] ?? p.status}</Badge>
                  {riskBadge(p.card.risk_level)}
                  <span className="text-sm text-muted-foreground">总分 {p.card.scores?.total ?? '—'}</span>
                  <span className="ml-auto flex gap-1">
                    <Button size="sm" variant="outline" onClick={() => setSelected(selected?.id === p.id ? null : p)}>
                      {selected?.id === p.id ? '收起' : '查看提案卡'}</Button>
                    {(p.status === 'candidate' || p.status === 'failed' || p.status === 'rolled_back') && (
                      <Button size="sm" variant="outline" disabled={busy === p.id}
                        onClick={() => void act(p.id, () => suFetch(`/api/admin/self-update/proposals/${p.id}/sandbox`, { method: 'POST' }), '沙箱测试完成')}>
                        跑沙箱</Button>)}
                    {p.status === 'pending_approval' && (<>
                      <Button size="sm" disabled={busy === p.id}
                        onClick={() => void act(p.id, () => suFetch(`/api/admin/self-update/proposals/${p.id}/approve`, { method: 'POST', body: '{}' }), '已审批，可执行集成')}>
                        <CheckCircle2 /> 审批通过</Button>
                      <Button size="sm" variant="outline" disabled={busy === p.id}
                        onClick={() => void act(p.id, () => suFetch(`/api/admin/self-update/proposals/${p.id}/reject`, { method: 'POST', body: '{}' }), '已拒绝')}>
                        <XCircle /> 拒绝</Button></>)}
                    {p.status === 'approved' && (
                      <Button size="sm" disabled={busy === p.id}
                        onClick={() => void act(p.id, () => suFetch(`/api/admin/self-update/proposals/${p.id}/integrate`, { method: 'POST' }), '集成完成（回归见集成记录）')}>
                        执行集成+回归</Button>)}
                    {p.status === 'integrated' && (
                      <Button size="sm" variant="outline" disabled={busy === p.id}
                        onClick={() => void act(p.id, () => suFetch(`/api/admin/self-update/proposals/${p.id}/rollback`, { method: 'POST' }), '已回滚')}>
                        <RotateCcw /> 回滚</Button>)}
                  </span>
                </div>
                <p className="text-sm text-muted-foreground">{p.card.capability_summary}</p>
                {selected?.id === p.id && (
                  <div className="space-y-2 border-t pt-2 text-sm">
                    <p><strong>解决什么问题：</strong>{p.card.problem}</p>
                    <p><strong>怎么集成（{p.card.integration?.mode === 'package' ? `装包 ${p.card.integration?.package}` : '模式借鉴'}）：</strong></p>
                    <ol className="list-decimal pl-5">
                      {(p.card.integration?.steps ?? []).map((s, i) => <li key={i}>{s}</li>)}
                    </ol>
                    <p><strong>四维评分：</strong>许可证 {p.card.scores?.license} / 活跃度 {p.card.scores?.activity} /
                      契合度 {p.card.scores?.fit} / 安全 {p.card.scores?.security}
                      {Object.entries(p.card.scores?.reasons ?? {}).map(([k, v]) => (
                        <span key={k} className="block text-muted-foreground">{k}：{v.join('；')}</span>))}
                    </p>
                    <p><strong>沙箱证据：</strong>{p.sandbox?.passed ? '通过' : '未通过/未跑'}（{p.sandbox?.mode ?? '—'}）{p.sandbox?.summary}</p>
                    {(p.sandbox?.steps ?? []).map((s, i) => (
                      <details key={i}><summary className="cursor-pointer">{s.step}（exit {s.exit_code ?? '—'}）</summary>
                        <pre className="max-h-40 overflow-auto rounded bg-muted p-2 text-xs">{s.log_tail}</pre></details>
                    ))}
                    <p><strong>成本与风险：</strong>{p.card.cost_risk?.integration_cost}；许可证 {p.card.cost_risk?.license}
                      {p.card.cost_risk?.requires_manual_license_confirm && (
                        <span className="text-destructive"> <ShieldAlert className="inline h-4 w-4" /> 需人工确认许可证</span>)}
                      ；{p.card.cost_risk?.maintenance}</p>
                    <p><strong>替代现有哪块：</strong>{p.card.replaces}</p>
                    <p><strong>回滚方式：</strong>{(p.card.rollback?.steps ?? []).join('；')}</p>
                    {p.decided_by && <p className="text-muted-foreground">审批人：{p.decided_by} {p.decision_note}</p>}
                  </div>
                )}
              </div>
            ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>集成记录</CardTitle>
          <CardDescription>集成后自动回归；回归失败自动回滚并在此留痕。</CardDescription></CardHeader>
        <CardContent>
          {integrations.length === 0 ? <EmptyState text="暂无集成记录。" /> : (
            <div className="space-y-2">
              {integrations.map((r) => (
                <div key={r.id} className="rounded-lg border p-3 text-sm space-y-1">
                  <div className="flex flex-wrap gap-2">
                    <span className="font-mono font-semibold">{r.repo_full_name}</span>
                    <Badge variant={r.status === 'integrated' ? 'success' : 'destructive'}>
                      {r.status === 'integrated' ? '已集成' : '已回滚'}</Badge>
                    <span>{r.mode}{r.version ? ` · ${r.version}` : ''}</span>
                    <span className="text-muted-foreground">{fmtTime(r.created_at)}</span>
                    <span>回归：{r.regression?.passed ? '通过' : '未通过/未跑'}</span>
                  </div>
                  {(r.detail?.steps ?? []).map((s, i) => <div key={i} className="text-muted-foreground">· {s}</div>)}
                  {r.detail?.rollback_reason && <div className="text-destructive">回滚原因：{r.detail.rollback_reason}</div>}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
