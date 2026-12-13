import { useCallback, useEffect, useState } from 'react';
import type { RunListItem, TeamRun } from '../types';
import { AGENT_LABELS } from '../types';
import { api } from '../api';
import { Empty } from './shared';

export default function RunsPanel({ onReplay, refreshKey }: { onReplay: (run: TeamRun) => void; refreshKey: number }) {
  const [items, setItems] = useState<RunListItem[]>([]);
  const [detail, setDetail] = useState<TeamRun | null>(null);
  const [err, setErr] = useState('');
  const [report, setReport] = useState('');
  const load = useCallback(async () => { try { setItems((await api.runs()).items); } catch (e) { setErr(e instanceof Error ? e.message : '加载失败'); } }, []);
  useEffect(() => { void load(); }, [load, refreshKey]);
  const open = async (id: string) => { try { setDetail(await api.runDetail(id)); } catch (e) { setErr(e instanceof Error ? e.message : '加载详情失败'); } };
  const loadReport = async () => { try { const r = await api.dailyReport(); setReport(r.markdown); } catch (e) { setErr(e instanceof Error ? e.message : '简报加载失败'); } };
  return (
    <div className="space-y-4">
      {err && <p className="text-sm" style={{ color: '#fca5a5' }}>{err}</p>}
      <div className="card p-4">
        <div className="flex gap-2 items-center mb-3"><h4 className="font-semibold">运行记录</h4><button className="btn ml-auto" onClick={() => void loadReport()}>拉取每日简报</button></div>
        {items.length === 0 ? <Empty text="暂无运行记录，先在总览运行一次 Agent Team" /> : (
          <div className="space-y-2">{items.map((r) => (
            <div key={r.run_id} className="flex flex-wrap gap-2 items-center rounded-lg p-3 cursor-pointer" style={{ background: '#020617', border: `1px solid ${detail?.run_id === r.run_id ? '#22d3ee' : '#1e293b'}` }} onClick={() => void open(r.run_id)}>
              <span className="font-medium">{r.goal}</span>
              <span className="badge" style={{ color: r.status === 'completed' ? '#a3e635' : '#facc15', borderColor: '#334155' }}>{r.status === 'completed' ? '已完成' : '待审批'}</span>
              <span className="text-xs text-slate-500">{new Date(r.created_at).toLocaleString('zh-CN')} · 引擎 {r.engine_mode}</span>
            </div>))}</div>
        )}
      </div>
      {detail && (
        <div className="card p-4">
          <div className="flex flex-wrap gap-2 items-center"><h4 className="font-semibold">{detail.goal}</h4><span className="badge" style={{ color: detail.status === 'completed' ? '#a3e635' : '#facc15', borderColor: '#334155' }}>{detail.status}</span><button className="btn btn-primary ml-auto" onClick={() => onReplay(detail)}>在节点图回放</button></div>
          <p className="mt-2 text-xs text-slate-500">trace_id：{detail.trace_id} · thread_id：{detail.thread_id} · executor：{detail.executor}</p>
          <p className="mt-2 text-sm text-slate-200">结论：{detail.conclusions}</p>
          <div className="mt-4 space-y-0">
            {detail.steps.map((s, i) => (
              <div key={i} className="flex gap-3">
                <div className="flex flex-col items-center"><div className="w-3 h-3 rounded-full mt-1" style={{ background: s.guardrail_tripped ? '#ef4444' : '#22d3ee' }} />{i < detail.steps.length - 1 && <div className="w-px flex-1" style={{ background: '#1e293b' }} />}</div>
                <div className="pb-4 text-sm">
                  <div className="flex flex-wrap gap-2 items-center"><span className="font-semibold" style={{ color: '#22d3ee' }}>{s.agent}（{AGENT_LABELS[s.agent] ?? ''}）</span><span>{s.action}</span><span className="text-xs text-slate-500">{s.duration_ms}ms</span>{s.guardrail_tripped && <span className="badge" style={{ color: '#ef4444', borderColor: '#7f1d1d' }}>Guardrail</span>}{s.handoff_path && s.handoff_path.length > 0 && <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>Handoff：{s.handoff_path.join(' → ')}</span>}</div>
                  <p className="text-slate-300 mt-1">{s.conclusion}</p>
                  <p className="text-xs text-slate-500 mt-1">证据：{s.evidence}</p>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      {report && <div className="card p-4"><h4 className="font-semibold mb-2">每日简报</h4><pre className="whitespace-pre-wrap text-sm text-slate-200" style={{ fontFamily: 'inherit' }}>{report}</pre></div>}
    </div>
  );
}
