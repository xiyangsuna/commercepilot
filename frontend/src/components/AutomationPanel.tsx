import { useCallback, useEffect, useState } from 'react';
import type { AutomationLog, EvolutionProposal } from '../types';
import { AUTOMATION_SWITCHES } from '../types';
import { api, healthInfo, liveMode } from '../api';
import { DemoBanner, Empty, ErrorState, ProvenanceBadge, Skeleton, fmtTime } from './shared';

const STATUS_META: Record<string, { label: string; color: string; bg: string }> = {
  success: { label: '成功', color: '#a3e635', bg: '#1a2e05' },
  succeeded: { label: '成功', color: '#a3e635', bg: '#1a2e05' },
  ok: { label: '成功', color: '#a3e635', bg: '#1a2e05' },
  failed: { label: '失败', color: '#fca5a5', bg: '#450a0a' },
  error: { label: '失败', color: '#fca5a5', bg: '#450a0a' },
  running: { label: '运行中', color: '#22d3ee', bg: '#082f49' },
  pending: { label: '待执行', color: '#facc15', bg: '#422006' },
};
const PROPOSAL_META: Record<string, { label: string; color: string }> = {
  pending: { label: '待批准', color: '#facc15' },
  approved: { label: '已批准', color: '#a3e635' },
  rejected: { label: '已拒绝', color: '#f87171' },
  merged: { label: '已合并', color: '#a3e635' },
};

function StatusBadge({ status }: { status: string }) {
  const m = STATUS_META[status] ?? { label: status || '未知', color: '#94a3b8', bg: '#1e293b' };
  return <span className="badge" style={{ color: m.color, borderColor: '#334155', background: m.bg }}>{m.label}</span>;
}

export default function AutomationPanel() {
  const [logs, setLogs] = useState<AutomationLog[]>([]);
  const [proposals, setProposals] = useState<EvolutionProposal[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [decidingId, setDecidingId] = useState<string | null>(null);
  const [decideMsg, setDecideMsg] = useState('');

  const load = useCallback(async () => {
    setLoading(true); setErr('');
    try {
      const [l, p] = await Promise.all([api.automationLogs(), api.automationProposals()]);
      setLogs(l); setProposals(p);
    } catch (e) { setErr(e instanceof Error ? e.message : '自动化数据加载失败'); }
    setLoading(false);
  }, []);
  useEffect(() => { void load(); }, [load]);

  const decide = async (p: EvolutionProposal, decision: 'approve' | 'reject') => {
    setDecidingId(p.id); setDecideMsg('');
    try {
      const next = await api.decideProposal(p.id, decision);
      setProposals(next);
      setDecideMsg(`提案「${p.title}」已${decision === 'approve' ? '批准' : '拒绝'}${liveMode ? '' : '（演示模式：仅本地样本状态变化，未真实合并）'}`);
    } catch (e) {
      setDecideMsg(`操作失败：${e instanceof Error ? e.message : '未知错误'}（提案状态未变更）`);
    }
    setDecidingId(null);
  };

  const switches = healthInfo?.automation;
  const failedCount = logs.filter((l) => ['failed', 'error'].includes(l.status)).length;

  return (
    <div className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 items-center">
          <h3 className="text-lg font-bold">自动化中心</h3>
          <span className="text-xs text-slate-400">定时扫描 / 定时评估 / 健康巡检 / 失败挖掘：开关、日志、失败全部可见，不静默失败</span>
          <span className="ml-auto"><ProvenanceBadge kind={liveMode ? 'real' : 'demo'} /></span>
        </div>
        <div className="mt-3">
          <button className="btn" disabled={loading} onClick={() => void load()}>{loading ? '加载中…' : '重新加载'}</button>
        </div>
      </div>

      {!liveMode && <DemoBanner text="演示模式：以下为内置自动化日志与进化提案样本；批准/拒绝仅改变演示样本状态，连接后端后将走真实 decide 接口" />}
      {loading && <Skeleton rows={3} label="正在加载自动化日志与提案…" />}
      {err && !loading && <ErrorState text={`自动化数据加载失败：${err}（后端 v0.3 自动化接口可能尚未就绪）`} onRetry={() => void load()} />}

      {!loading && !err && (
        <>
          <div className="card p-4">
            <h4 className="font-semibold mb-1">自动化开关（只读）</h4>
            <p className="text-xs text-slate-500 mb-3">开关由后端环境变量控制，此处只读展示当前状态；修改 env 并重启后端后生效，前端不直接改开关。</p>
            <div className="grid gap-3 md:grid-cols-2">
              {AUTOMATION_SWITCHES.map((s) => {
                const on = liveMode ? switches?.[s.key] : true;
                return (
                  <div key={s.key} className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
                    <div className="flex gap-2 items-center">
                      <span className="inline-block w-2.5 h-2.5 rounded-full" style={{ background: on == null ? '#64748b' : on ? '#a3e635' : '#f87171', boxShadow: on ? '0 0 8px #a3e635' : 'none' }} />
                      <span className="text-sm font-medium text-slate-100">{s.label}</span>
                      <span className="badge ml-auto" style={{ color: on == null ? '#94a3b8' : on ? '#a3e635' : '#f87171', borderColor: '#334155' }}>
                        {!liveMode ? '演示：开启' : on == null ? '后端未上报' : on ? '已开启' : '已关闭'}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-400">{s.desc}</p>
                    <p className="mt-1 text-[11px] text-slate-500">env：<span className="text-slate-300">{s.env}=1/0</span></p>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="card p-4">
            <div className="flex flex-wrap gap-2 items-center mb-3">
              <h4 className="font-semibold">任务运行日志</h4>
              <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>共 {logs.length} 条</span>
              {failedCount > 0 && <span className="badge" style={{ color: '#fca5a5', borderColor: '#7f1d1d', background: '#450a0a' }}>失败 {failedCount} 条（已明示原因）</span>}
            </div>
            {logs.length ? (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs text-slate-500">
                      <th className="py-2 pr-3 font-medium">任务</th>
                      <th className="py-2 pr-3 font-medium">状态</th>
                      <th className="py-2 pr-3 font-medium">开始</th>
                      <th className="py-2 pr-3 font-medium">结束</th>
                      <th className="py-2 font-medium">详情 / 失败原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    {logs.map((l, i) => (
                      <tr key={`${l.task}-${l.started_at}-${i}`} style={{ borderTop: '1px solid #1e293b' }}>
                        <td className="py-2 pr-3 text-slate-100">{l.task}</td>
                        <td className="py-2 pr-3"><StatusBadge status={l.status} /></td>
                        <td className="py-2 pr-3 text-xs text-slate-400">{fmtTime(l.started_at)}</td>
                        <td className="py-2 pr-3 text-xs text-slate-400">{fmtTime(l.finished_at)}</td>
                        <td className="py-2 text-slate-300" style={['failed', 'error'].includes(l.status) ? { color: '#fca5a5' } : undefined}>{l.detail || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <Empty text="暂无自动化运行日志（等待首次定时任务执行）" />}
          </div>

          <div className="card p-4">
            <h4 className="font-semibold mb-1">进化提案（双门禁）</h4>
            <p className="text-xs text-slate-500 mb-3">提案由失败模式挖掘生成，先过自动评估，再经人工批准后才合并；此处批准/拒绝走 decide 接口。</p>
            {decideMsg && <p className="text-xs font-semibold rounded-lg px-3 py-2 mb-3" style={{ background: '#082f49', border: '1px solid #075985', color: '#7dd3fc' }}>{decideMsg}</p>}
            {proposals.length ? (
              <div className="space-y-3">
                {proposals.map((p) => {
                  const meta = PROPOSAL_META[p.status] ?? { label: p.status, color: '#94a3b8' };
                  const pending = p.status === 'pending';
                  return (
                    <div key={p.id} className="rounded-xl p-3" style={{ background: '#020617', border: `1px solid ${pending ? '#713f12' : '#1e293b'}` }}>
                      <div className="flex flex-wrap gap-2 items-center">
                        <span className="badge" style={{ color: meta.color, borderColor: '#334155' }}>{meta.label}</span>
                        <span className="text-sm font-medium text-slate-100">{p.title}</span>
                        <span className="text-xs text-slate-600">{p.id}</span>
                      </div>
                      {p.rationale && <p className="mt-2 text-sm text-slate-300">{p.rationale}</p>}
                      {p.eval_result && (
                        <p className="mt-2 text-xs rounded-lg px-3 py-2" style={{ background: '#0f172a', border: '1px solid #1e293b', color: '#a3e635' }}>{p.eval_result}</p>
                      )}
                      {pending && (
                        <div className="mt-3 flex gap-2">
                          <button className="btn btn-lime" disabled={decidingId === p.id} onClick={() => void decide(p, 'approve')}>{decidingId === p.id ? '处理中…' : '批准合并'}</button>
                          <button className="btn btn-danger" disabled={decidingId === p.id} onClick={() => void decide(p, 'reject')}>拒绝</button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : <Empty text="暂无进化提案（失败挖掘尚未生成，或全部已处理）" />}
          </div>
        </>
      )}
    </div>
  );
}
