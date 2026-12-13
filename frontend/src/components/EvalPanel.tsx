import { useCallback, useEffect, useMemo, useState } from 'react';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend } from 'recharts';
import type { EvalReport, EvalSuite, EvalTrendPoint } from '../types';
import { EVAL_SUITES } from '../types';
import { api, liveMode } from '../api';
import { DemoBanner, Empty, ErrorState, ProvenanceBadge, ScoreBar, Skeleton, fmtTime } from './shared';

const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 1000) / 10}%`);
const SUITE_COLORS: Record<string, string> = { hotspot: '#22d3ee', selection: '#a3e635', support: '#facc15', analysis: '#e879f9' };
const ATTR_COLORS = ['#f87171', '#fb923c', '#facc15', '#38bdf8', '#e879f9', '#94a3b8'];

function SuiteCard({ label, desc, suite, color }: { label: string; desc: string; suite: EvalSuite; color: string }) {
  const extras: { label: string; value: string }[] = [];
  if (suite.spearman != null) extras.push({ label: 'Spearman', value: suite.spearman.toFixed(2) });
  if (suite.violation_rate != null) extras.push({ label: '违规率', value: pct(suite.violation_rate) });
  if (suite.citation_coverage != null) extras.push({ label: '引用覆盖率', value: pct(suite.citation_coverage) });
  if (suite.calibration_error != null) extras.push({ label: '校准误差', value: suite.calibration_error.toFixed(2) });
  return (
    <div className="card p-4">
      <div className="flex gap-2 items-center">
        <h4 className="font-semibold">{label}</h4>
        <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>n={suite.n}</span>
      </div>
      <p className="mt-1 text-xs text-slate-500">{desc}</p>
      <div className="mt-3 flex items-baseline gap-2">
        <span className="text-3xl font-bold" style={{ color }}>{pct(suite.hit_rate)}</span>
        <span className="text-xs text-slate-400">命中率</span>
      </div>
      <div className="mt-2"><ScoreBar value={suite.hit_rate ?? 0} color={color} /></div>
      {extras.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {extras.map((e) => <span key={e.label} className="badge" style={{ color: '#cbd5e1', borderColor: '#334155' }}>{e.label} {e.value}</span>)}
        </div>
      )}
      {suite.n === 0 && <p className="mt-2 text-xs text-slate-500">后端未返回该套件结果（n=0），不伪造数字。</p>}
    </div>
  );
}

export default function EvalPanel() {
  const [report, setReport] = useState<EvalReport | null>(null);
  const [trends, setTrends] = useState<EvalTrendPoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [trendErr, setTrendErr] = useState('');

  const load = useCallback(async () => {
    setLoading(true); setErr(''); setTrendErr('');
    try {
      setReport(await api.evalReport());
      try { setTrends(await api.evalTrends()); }
      catch (e) { setTrendErr(e instanceof Error ? e.message : '趋势加载失败'); }
    } catch (e) { setErr(e instanceof Error ? e.message : '评估报告加载失败'); }
    setLoading(false);
  }, []);
  useEffect(() => { void load(); }, [load]);

  const trendData = useMemo(() => {
    const byTs = new Map<string, Record<string, number | string>>();
    for (const p of trends) {
      if (p.metric !== 'hit_rate') continue;
      const row = byTs.get(p.ts) ?? { ts: p.ts };
      row[p.suite] = Math.round(p.value * 1000) / 10;
      byTs.set(p.ts, row);
    }
    return [...byTs.values()].sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
  }, [trends]);

  const attrTotal = report?.attribution.reduce((s, a) => s + a.count, 0) ?? 0;
  const llmJudge = report?.judges.find((j) => /llm/i.test(j.name));

  return (
    <div className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap gap-2 items-center">
          <h3 className="text-lg font-bold">评估中心</h3>
          <span className="text-xs text-slate-400">四类黄金集 + 多路 Judge + 对抗子集 + 检索质量，基线门禁拦截回归</span>
          {report && (
            <span className="ml-auto flex gap-2 items-center">
              <span className="badge" style={report.baseline_pass ? { color: '#a3e635', borderColor: '#365314', background: '#1a2e05' } : { color: '#fca5a5', borderColor: '#7f1d1d', background: '#450a0a' }}>
                基线门禁：{report.baseline_pass ? '通过' : '未通过（拦截发布）'}
              </span>
              <ProvenanceBadge kind={report.is_demo || !liveMode ? 'demo' : 'real'} />
            </span>
          )}
        </div>
        {report?.generated_at && <p className="mt-2 text-xs text-slate-500">报告生成时间：{fmtTime(report.generated_at)}</p>}
        <div className="mt-3">
          <button className="btn" disabled={loading} onClick={() => void load()}>{loading ? '加载中…' : '重新加载评估报告'}</button>
        </div>
      </div>

      {!liveMode && <DemoBanner text="演示模式：以下为内置评估样本（四类黄金集 / Judge 一致率 / 归因 / 趋势），全程标注演示；连接后端后将展示真实评估运行结果" />}
      {loading && <Skeleton rows={3} label="正在加载评估报告…" />}
      {err && !loading && <ErrorState text={`评估报告加载失败：${err}（后端 v0.3 评估接口可能尚未就绪）`} onRetry={() => void load()} />}

      {report && !loading && (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            {EVAL_SUITES.map((def) => (
              <SuiteCard key={def.key} label={def.label} desc={def.desc} suite={report.suites[def.key]} color={SUITE_COLORS[def.key]} />
            ))}
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <div className="card p-4">
              <h4 className="font-semibold mb-1">Judge 一致率（vs 人工 Gold）</h4>
              <p className="text-xs text-slate-500 mb-3">多路 Judge 与人工 Gold 校准集的一致率与 Cohen κ；缺席的 Judge 明示，不计入。</p>
              {llmJudge && !llmJudge.available && (
                <p className="text-xs font-semibold rounded-lg px-3 py-2 mb-3" style={{ background: '#422006', border: '1px solid #713f12', color: '#facc15' }}>
                  LLM Judge 缺席：未配置 LLM Key（BYOK），本路不参与一致率计算；配置后自动启用。
                </p>
              )}
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs text-slate-500">
                      <th className="py-2 pr-3 font-medium">Judge</th>
                      <th className="py-2 pr-3 font-medium">一致率</th>
                      <th className="py-2 pr-3 font-medium">κ</th>
                      <th className="py-2 pr-3 font-medium">样本 n</th>
                      <th className="py-2 font-medium">状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.judges.map((j) => (
                      <tr key={j.name} style={{ borderTop: '1px solid #1e293b' }}>
                        <td className="py-2 pr-3 text-slate-100">{j.name}</td>
                        <td className="py-2 pr-3" style={{ color: j.available ? '#a3e635' : '#64748b' }}>{pct(j.agreement)}</td>
                        <td className="py-2 pr-3 text-slate-300">{j.kappa == null ? '—' : j.kappa.toFixed(2)}</td>
                        <td className="py-2 pr-3 text-slate-300">{j.n}</td>
                        <td className="py-2">
                          <span className="badge" style={j.available ? { color: '#a3e635', borderColor: '#365314' } : { color: '#facc15', borderColor: '#713f12' }}>{j.available ? '可用' : '缺席'}</span>
                          {j.note && <span className="block mt-1 text-[11px] text-slate-500">{j.note}</span>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {report.judges.length === 0 && <Empty text="后端未返回 Judge 结果" />}
              </div>
            </div>

            <div className="card p-4">
              <h4 className="font-semibold mb-1">Badcase 归因分布</h4>
              <p className="text-xs text-slate-500 mb-3">失败用例自动归因：模型错误 / Prompt 问题 / 检索供给错误 / 工具故障 / Judge 误判，归因回流评估集。</p>
              {report.attribution.length ? (
                <div className="space-y-3">
                  {report.attribution.map((a, i) => (
                    <div key={a.category}>
                      <div className="flex justify-between text-xs">
                        <span className="text-slate-200">{a.category}</span>
                        <span className="text-slate-400">{a.count} 例 · {attrTotal ? Math.round((a.count / attrTotal) * 100) : 0}%</span>
                      </div>
                      <ScoreBar value={attrTotal ? a.count / attrTotal : 0} color={ATTR_COLORS[i % ATTR_COLORS.length]} height={10} />
                    </div>
                  ))}
                </div>
              ) : <Empty text="暂无归因数据（本轮无失败用例或后端未返回）" />}
              <div className="mt-4 grid gap-3 grid-cols-2">
                <div className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
                  <div className="text-xs text-slate-400">对抗子集</div>
                  <div className="mt-1 text-2xl font-bold" style={{ color: '#e879f9' }}>{pct(report.adversarial.pass_rate)}</div>
                  <div className="text-[11px] text-slate-500">通过率 · n={report.adversarial.n}（注入/边界/夸大宣称等对抗用例）</div>
                </div>
                <div className="rounded-xl p-3" style={{ background: '#020617', border: '1px solid #1e293b' }}>
                  <div className="text-xs text-slate-400">检索质量</div>
                  <div className="mt-1 text-2xl font-bold" style={{ color: '#38bdf8' }}>{pct(report.retrieval.recall_at_5)}</div>
                  <div className="text-[11px] text-slate-500">Recall@5 · 引用精确率 {pct(report.retrieval.citation_precision)}</div>
                </div>
              </div>
            </div>
          </div>

          <div className="card p-4">
            <h4 className="font-semibold mb-1">指标趋势（命中率）</h4>
            <p className="text-xs text-slate-500 mb-3">定时全量评估的指标历史落库后在此呈现；漂移超阈值将触发告警。</p>
            {trendErr ? <p className="text-sm" style={{ color: '#fca5a5' }}>趋势加载失败：{trendErr}</p>
              : trendData.length ? (
                <ResponsiveContainer width="100%" height={280}>
                  <LineChart data={trendData} margin={{ top: 8, right: 16, left: -8, bottom: 0 }}>
                    <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                    <XAxis dataKey="ts" tick={{ fill: '#94a3b8', fontSize: 11 }} />
                    <YAxis domain={[50, 100]} tick={{ fill: '#94a3b8', fontSize: 11 }} label={{ value: '命中率 %', fill: '#64748b', fontSize: 11, angle: -90, position: 'insideLeft' }} />
                    <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', color: '#e2e8f0' }} formatter={(v) => [`${v ?? 0}%`, '']} />
                    <Legend />
                    {EVAL_SUITES.map((def) => (
                      <Line key={def.key} type="monotone" dataKey={def.key} name={def.label} stroke={SUITE_COLORS[def.key]} strokeWidth={2} dot={{ r: 3 }} connectNulls />
                    ))}
                  </LineChart>
                </ResponsiveContainer>
              ) : <Empty text="暂无趋势数据（等待首次定时评估落库）" />}
          </div>
        </>
      )}
    </div>
  );
}
