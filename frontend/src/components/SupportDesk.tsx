import { useCallback, useEffect, useState } from 'react';
import type { Ticket, Sla, TriageResult } from '../types';
import { api } from '../api';
import { DemoBadge, Empty, ErrorState, Skeleton } from './shared';
import KpiCard from './KpiCard';

const STATUS_LABEL: Record<string, string> = { pending_approval: '待批准', approved: '已批准', rejected: '已拒绝', draft: '草稿' };
const PRIO_COLOR: Record<string, string> = { urgent: '#ef4444', high: '#f97316', normal: '#22d3ee', low: '#94a3b8' };

export default function SupportDesk() {
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [sla, setSla] = useState<Sla | null>(null);
  const [text, setText] = useState('我的订单三天了还没发货，到底什么情况？');
  const [result, setResult] = useState<TriageResult | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState('');
  const [fStatus, setFStatus] = useState('');
  const [fCat, setFCat] = useState('');
  const [fPrio, setFPrio] = useState('');
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try { const r = await api.tickets(); setTickets([...r.items]); setSla(r.sla); } catch (e) { setErr(e instanceof Error ? e.message : '加载工单失败'); }
    setLoading(false);
  }, []);
  useEffect(() => { void load(); }, [load]);

  const triage = async () => {
    if (!text.trim()) return;
    setBusy('triage'); setErr('');
    try { setResult(await api.triage(text)); await load(); } catch (e) { setErr(e instanceof Error ? e.message : '分流失败'); }
    setBusy('');
  };
  const act = async (id: string, ok: boolean) => {
    setBusy(id);
    try { await api.approveTicket(id, '运营-当前用户', ok); await load(); } catch (e) { setErr(e instanceof Error ? e.message : '审批失败'); }
    setBusy('');
  };
  const cats = [...new Set(tickets.map((t) => t.category))];
  const list = tickets.filter((t) => (!fStatus || t.status === fStatus) && (!fCat || t.category === fCat) && (!fPrio || t.priority === fPrio));

  return (
    <div className="space-y-4">
      {sla && <div className="grid grid-cols-3 gap-3"><KpiCard label="平均首次响应（分钟）" value={sla.avg_first_response_minutes} /><KpiCard label="超时工单" value={sla.timeout_count} accent="#f97316" /><KpiCard label="工单总数" value={sla.total} accent="#a3e635" /></div>}
      {err && <ErrorState text={`客服台出错：${err}`} onRetry={() => void load()} />}
      {loading && <Skeleton rows={2} label="正在加载工单…" />}
      <div className="card p-4">
        <h4 className="font-semibold mb-2">分流试跑</h4>
        <div className="flex flex-wrap gap-2"><input className="input" style={{ flex: '1 1 320px' }} value={text} onChange={(e) => setText(e.target.value)} placeholder="输入一条客户消息…" /><button className="btn btn-primary" disabled={busy === 'triage'} onClick={() => void triage()}>{busy === 'triage' ? '分流中…' : '试跑分流'}</button></div>
        {result && (
          <div className="mt-3 rounded-lg p-3 text-sm space-y-1" style={{ background: '#020617', border: '1px solid #1e293b' }}>
            <div className="flex flex-wrap gap-2 items-center"><span className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{result.category}</span><span className="badge" style={{ color: PRIO_COLOR[result.priority] ?? '#94a3b8', borderColor: '#334155' }}>{result.priority}</span>{result.guardrail_tripped && <span className="badge" style={{ color: '#ef4444', borderColor: '#7f1d1d' }}>Guardrail 触发 · 已降级为合规草稿</span>}<span className="text-xs text-slate-500">工单 {result.ticket_id}</span></div>
            <p className="text-xs text-slate-400">Handoff 路径：{result.handoff_path.join(' → ') || '—'} · 政策引用：{result.policy_ids.join('、') || '无'} · 命中规则：{result.matched_rules.join('、') || '无'}</p>
            <p className="text-slate-200">草稿：{result.draft}</p>
            <p className="text-xs text-slate-500">状态：{STATUS_LABEL[result.status] ?? result.status}（草稿需人工批准后才可发送，MVP 不触达真实渠道）</p>
          </div>
        )}
      </div>
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 mb-3 items-center"><h4 className="font-semibold">工单列表</h4>
          <select className="input" style={{ maxWidth: 140 }} value={fStatus} onChange={(e) => setFStatus(e.target.value)}><option value="">全部状态</option><option value="pending_approval">待批准</option><option value="approved">已批准</option><option value="rejected">已拒绝</option></select>
          <select className="input" style={{ maxWidth: 140 }} value={fCat} onChange={(e) => setFCat(e.target.value)}><option value="">全部类别</option>{cats.map((c) => <option key={c} value={c}>{c}</option>)}</select>
          <select className="input" style={{ maxWidth: 140 }} value={fPrio} onChange={(e) => setFPrio(e.target.value)}><option value="">全部优先级</option><option value="urgent">urgent</option><option value="high">high</option><option value="normal">normal</option></select>
        </div>
        {list.length === 0 && <Empty text="暂无符合筛选条件的工单" />}
        <div className="space-y-3">
          {list.map((t) => (
            <div key={t.id} className="rounded-lg p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
              <div className="flex flex-wrap gap-2 items-center text-sm">
                <span className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{t.category}</span>
                <span className="badge" style={{ color: PRIO_COLOR[t.priority] ?? '#94a3b8', borderColor: '#334155' }}>{t.priority}</span>
                <span className="badge" style={{ color: t.status === 'approved' ? '#a3e635' : t.status === 'rejected' ? '#ef4444' : '#facc15', borderColor: '#334155' }}>{STATUS_LABEL[t.status] ?? t.status}</span>
                <DemoBadge show={t.is_demo} />
                <span className="text-xs text-slate-500">{t.id} · 首响 {t.first_response_minutes ?? '—'} 分钟{t.approved_by ? ` · ${t.approved_by}` : ''}</span>
                {t.status === 'pending_approval' && <span className="ml-auto flex gap-2"><button className="btn btn-lime" disabled={busy === t.id} onClick={() => void act(t.id, true)}>批准发送</button><button className="btn btn-danger" disabled={busy === t.id} onClick={() => void act(t.id, false)}>拒绝</button></span>}
              </div>
              <p className="mt-2 text-sm text-slate-200">客户：{t.text}</p>
              <p className="mt-1 text-sm text-slate-400">草稿：{t.draft}</p>
              <p className="mt-1 text-xs text-slate-500">政策：{t.policy_ids.join('、') || '无'}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
