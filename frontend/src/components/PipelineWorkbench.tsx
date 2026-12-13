import { useState } from 'react';
import { motion } from 'framer-motion';
import type { PipelineRun } from '../types';
import { api, liveMode } from '../api';
import { DemoBanner, ErrorState, ProvenanceBadge, Skeleton } from './shared';

const STAGE_META: Record<string, { color: string; label: string }> = {
  pending: { color: '#64748b', label: '待执行' },
  running: { color: '#22d3ee', label: '执行中' },
  done: { color: '#a3e635', label: '已完成' },
  awaiting_approval: { color: '#facc15', label: '待审批' },
  rejected: { color: '#f87171', label: '已拒绝' },
  blocked: { color: '#f87171', label: '已阻断' },
};

export default function PipelineWorkbench({ market }: { market: string }) {
  const [category, setCategory] = useState('宠物智能喂食器');
  const [mkt, setMkt] = useState(market);
  const [budget, setBudget] = useState(10000);
  const [run, setRun] = useState<PipelineRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [reason, setReason] = useState('');
  const [exportMsg, setExportMsg] = useState('');

  const start = async () => {
    if (!category.trim() || busy) return;
    setBusy(true); setErr(''); setExportMsg('');
    try { setRun(await api.startPipeline(category.trim(), mkt, budget)); }
    catch (e) { setErr(e instanceof Error ? e.message : '启动失败'); }
    setBusy(false);
  };

  const advance = async () => {
    if (!run || busy) return;
    setBusy(true); setErr('');
    try { setRun(await api.advancePipeline(run.id)); }
    catch (e) { setErr(e instanceof Error ? e.message : '推进失败'); }
    setBusy(false);
  };

  const approve = async (gateKey: string, ok: boolean) => {
    if (!run || busy) return;
    setBusy(true); setErr('');
    try {
      let next = await api.approvePipeline(run.id, gateKey, ok, reason.trim());
      setReason('');
      if (ok) next = await api.advancePipeline(run.id).catch(() => next);
      setRun(next);
    } catch (e) { setErr(e instanceof Error ? e.message : '审批失败'); }
    setBusy(false);
  };

  const doExport = async () => {
    if (!run || busy) return;
    setBusy(true); setExportMsg('');
    try {
      const md = await api.exportPipeline(run.id);
      const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = `commercepilot-launch-pack-${run.id}.md`; a.click();
      URL.revokeObjectURL(url);
      setExportMsg('开店包已导出（Markdown），含各阶段产物与审批记录。');
    } catch (e) { setExportMsg(`导出失败：${e instanceof Error ? e.message : '未知错误'}`); }
    setBusy(false);
  };

  const pendingGate = run?.gates.find((g) => g.status === 'pending' && run.stages.some((s) => s.gate_key === g.key && s.status === 'awaiting_approval'));
  const doneCount = run?.stages.filter((s) => s.status === 'done').length ?? 0;
  const progress = run ? Math.round((doneCount / run.stages.length) * 100) : 0;

  return (
    <div className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 items-center">
          <h3 className="text-lg font-bold">决策链工作台</h3>
          <span className="text-xs text-slate-400">分析 → 选品 → 货源 → 利润 → Listing → 开店计划，三道审批门把关</span>
          {run && <span className="ml-auto"><ProvenanceBadge kind={run.is_demo ? 'demo' : 'real'} /></span>}
        </div>
        <div className="mt-3 flex flex-wrap gap-2 items-end">
          <div style={{ flex: '1 1 200px' }}><label className="text-xs text-slate-400">品类</label><input className="input" value={category} onChange={(e) => setCategory(e.target.value)} placeholder="如：宠物智能喂食器" /></div>
          <div style={{ flex: '0 1 150px' }}><label className="text-xs text-slate-400">市场</label><select className="input" value={mkt} onChange={(e) => setMkt(e.target.value)}><option value="cross_border">跨境</option><option value="domestic">国内</option><option value="both">双市场</option></select></div>
          <div style={{ flex: '0 1 150px' }}><label className="text-xs text-slate-400">预算（元）</label><input className="input" type="number" value={budget} onChange={(e) => setBudget(Number(e.target.value))} /></div>
          <button className="btn btn-primary" disabled={busy} onClick={() => void start()}>{busy && !run ? '启动中…' : '启动决策链'}</button>
        </div>
        <p className="mt-3 rounded-xl px-3 py-2 text-xs font-semibold" style={{ background: '#422006', border: '1px solid #713f12', color: '#facc15' }}>
          真实平台注册由你本人完成：系统只产出开店包、检查表与话术草稿，不代办账号注册、KYC 或任何平台开店动作。
        </p>
      </div>

      {!liveMode && <DemoBanner text="演示模式：决策链为内置演示流程（产物均标注演示），连接后端后将基于真实取证推进" />}
      {err && <ErrorState text={`决策链出错：${err}`} onRetry={() => void start()} />}
      {busy && !run && <Skeleton rows={2} label="正在启动决策链…" />}

      {run && (
        <>
          <div className="card p-4">
            <div className="flex flex-wrap gap-2 items-center mb-3">
              <h4 className="font-semibold">{run.category} · {run.market === 'cross_border' ? '跨境' : run.market === 'domestic' ? '国内' : '双市场'} · 预算 ¥{run.budget_cny}</h4>
              <span className="badge" style={{ color: run.status === 'completed' ? '#a3e635' : run.status === 'blocked' ? '#f87171' : '#facc15', borderColor: '#334155' }}>{run.status === 'completed' ? '已完成' : run.status === 'blocked' ? '已阻断' : run.status === 'awaiting_approval' ? '待审批' : '运行中'}</span>
              <span className="ml-auto flex gap-2">
                {run.status === 'running' && <button className="btn btn-primary" disabled={busy} onClick={() => void advance()}>{busy ? '推进中…' : '推进下一阶段'}</button>}
                <button className="btn" disabled={busy} onClick={() => void doExport()}>导出开店包（Markdown）</button>
              </span>
            </div>
            <div className="rounded overflow-hidden mb-4" style={{ background: '#1e293b', height: 8 }}>
              <motion.div style={{ background: '#22d3ee', height: 8 }} animate={{ width: `${progress}%` }} transition={{ duration: 0.6 }} />
            </div>
            <div className="flex flex-wrap gap-2 items-stretch">
              {run.stages.map((s, i) => {
                const meta = STAGE_META[s.status] ?? STAGE_META.pending;
                const isCurrent = run.current_stage === s.key && s.status !== 'done';
                return (
                  <div key={s.key} className="flex items-center gap-2" style={{ flex: '1 1 140px' }}>
                    <motion.div animate={{ scale: isCurrent ? 1.05 : 1 }} className={s.status === 'running' || s.status === 'awaiting_approval' ? 'node-active' : ''}
                      style={{ flex: 1, border: `2px solid ${meta.color}`, background: s.status === 'done' ? '#1a2e05' : '#020617', borderRadius: 12, padding: '10px 12px', textAlign: 'center' }}>
                      <div className="text-xs text-slate-500">阶段 {i + 1}</div>
                      <div className="text-sm font-bold text-slate-100">{s.label}</div>
                      <div className="text-xs" style={{ color: meta.color }}>{meta.label}</div>
                      {s.gate_key && <div className="text-[10px] text-slate-500 mt-1">审批门：{run.gates.find((g) => g.key === s.gate_key)?.label}</div>}
                    </motion.div>
                    {i < run.stages.length - 1 && <span style={{ color: s.status === 'done' ? '#a3e635' : '#334155' }}>→</span>}
                  </div>
                );
              })}
            </div>
            {exportMsg && <p className="mt-3 text-sm text-slate-300">{exportMsg}</p>}
          </div>

          {pendingGate && (
            <div className="card p-4" style={{ borderColor: '#713f12', background: '#1c1206' }}>
              <h4 className="font-semibold" style={{ color: '#facc15' }}>审批门：{pendingGate.label}</h4>
              <p className="mt-1 text-sm text-slate-300">请审阅下方阶段产物后决定。批准将推进决策链；拒绝将阻断并记录理由。</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <input className="input" style={{ flex: '1 1 240px' }} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="审批理由（可选，拒绝时建议填写）" aria-label="审批理由" />
                <button className="btn btn-lime" disabled={busy} onClick={() => void approve(pendingGate.key, true)}>批准并推进</button>
                <button className="btn btn-danger" disabled={busy} onClick={() => void approve(pendingGate.key, false)}>拒绝</button>
              </div>
            </div>
          )}
          {run.status === 'blocked' && (
            <div className="card p-4" style={{ borderColor: '#7f1d1d' }}>
              <p className="text-sm" style={{ color: '#fca5a5' }}>决策链已被审批门拒绝阻断{run.gates.find((g) => g.status === 'rejected')?.reason ? `，理由：${run.gates.find((g) => g.status === 'rejected')?.reason}` : ''}。调整品类/预算后重新启动，或回到分析现场复核证据。</p>
            </div>
          )}
          {run.status === 'completed' && (
            <div className="card p-4" style={{ borderColor: '#365314' }}>
              <p className="text-sm" style={{ color: '#a3e635' }}>决策链已完成：可导出开店包。再次提醒——真实平台注册由你本人完成，开店包只提供计划与检查表。</p>
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-2">
            {run.stages.filter((s) => s.artifact).map((s) => {
              const meta = STAGE_META[s.status] ?? STAGE_META.pending;
              return (
                <motion.div key={s.key} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="card p-4">
                  <div className="flex flex-wrap gap-2 items-center">
                    <h4 className="font-semibold">{s.artifact!.title}</h4>
                    <span className="badge" style={{ color: meta.color, borderColor: meta.color }}>{meta.label}</span>
                    <ProvenanceBadge kind={run.is_demo ? 'demo' : 'real'} />
                  </div>
                  {s.artifact!.summary && <p className="mt-2 text-sm" style={{ color: '#22d3ee' }}>{s.artifact!.summary}</p>}
                  {s.artifact!.markdown && <pre className="mt-2 whitespace-pre-wrap text-sm text-slate-300" style={{ fontFamily: 'inherit' }}>{s.artifact!.markdown}</pre>}
                </motion.div>
              );
            })}
          </div>

          <div className="card p-4">
            <h4 className="font-semibold mb-2">审批记录</h4>
            <div className="space-y-1">
              {run.gates.map((g) => (
                <p key={g.key} className="text-sm text-slate-300">{g.label}：<span style={{ color: g.status === 'approved' ? '#a3e635' : g.status === 'rejected' ? '#f87171' : '#facc15' }}>{g.status === 'approved' ? '已批准' : g.status === 'rejected' ? '已拒绝' : '待审批'}</span>{g.reason ? <span className="text-slate-500">（{g.reason}）</span> : null}</p>
              ))}
            </div>
          </div>
        </>
      )}
      {!run && !busy && <p className="text-sm text-slate-500 text-center py-6">填写品类与预算后启动决策链，Agent 将依次产出选品报告、货源、利润复核、Listing 与开店计划。</p>}
    </div>
  );
}
