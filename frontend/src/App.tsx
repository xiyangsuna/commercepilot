import { Suspense, lazy, useEffect, useState } from 'react';
import type { TeamRun } from './types';
import { executorInfoOf } from './types';
import { api, probeHealth, healthInfo } from './api';
import { DemoBanner, Skeleton } from './components/shared';

const AnalysisStudio = lazy(() => import('./components/AnalysisStudio'));
const Overview = lazy(() => import('./components/Overview'));
const PipelineWorkbench = lazy(() => import('./components/PipelineWorkbench'));
const SelectionLab = lazy(() => import('./components/SelectionLab'));
const HotspotBrand = lazy(() => import('./components/HotspotBrand'));
const SupportDesk = lazy(() => import('./components/SupportDesk'));
const KnowledgePanel = lazy(() => import('./components/KnowledgePanel'));
const SourcesPanel = lazy(() => import('./components/SourcesPanel'));
const RunsPanel = lazy(() => import('./components/RunsPanel'));
const EvalPanel = lazy(() => import('./components/EvalPanel'));
const AutomationPanel = lazy(() => import('./components/AutomationPanel'));

const NAV = [
  { key: '总览', label: '总览' },
  { key: '分析现场', label: '深度分析' },
  { key: '热点品牌', label: '热点品牌' },
  { key: '选品', label: '选品' },
  { key: '客服', label: '客服' },
  { key: '知识库', label: '知识库' },
  { key: '评估', label: '评估' },
  { key: '自动化', label: '自动化' },
  { key: '决策链', label: '开店' },
  { key: '数据源', label: '数据源' },
  { key: '运行记录', label: '运行记录' },
] as const;
type Tab = (typeof NAV)[number]['key'];
const MARKETS = [{ v: 'cross_border', label: '跨境' }, { v: 'domestic', label: '国内' }, { v: 'both', label: '双市场' }];

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
}

export default function App() {
  const [ready, setReady] = useState(false);
  const [live, setLive] = useState(false);
  const [tab, setTab] = useState<Tab>('总览');
  const [market, setMarket] = useState('both');
  const [runsKey, setRunsKey] = useState(0);
  const [replayRun, setReplayRun] = useState<TeamRun | null>(null);
  const [freshness, setFreshness] = useState('');

  useEffect(() => { (async () => { const ok = await probeHealth(); setLive(ok); setReady(true); })(); }, []);

  useEffect(() => {
    if (!ready) return;
    (async () => {
      try {
        const { items } = await api.sources();
        const connected = items.filter((s) => (s.health_status ?? s.status) === 'connected').length;
        const latest = items
          .map((s) => s.last_success_at ?? s.last_checked)
          .filter((t): t is string => Boolean(t))
          .sort()
          .pop();
        setFreshness(latest ? `数据源 ${connected}/${items.length} 已连接 · 更新 ${fmtTime(latest)}` : `数据源 ${connected}/${items.length} 已连接`);
      } catch { setFreshness(''); }
    })();
  }, [ready, live]);

  const engineLabel = live ? (healthInfo?.engine_mode === 'llm-assisted' ? 'BYOK 增强' : '规则引擎') : '规则引擎（演示）';
  const execInfo = live ? executorInfoOf(healthInfo) : null;

  return (
    <div className="min-h-screen" style={{ background: '#f4f7fb' }}>
      <header className="sticky top-0 z-20 border-b border-slate-200" style={{ background: 'rgba(255,255,255,.94)', backdropFilter: 'blur(8px)', boxShadow: '0 1px 8px rgba(15,23,42,.05)' }}>
        <div className="mx-auto max-w-7xl px-4 pt-3 pb-2 flex flex-wrap gap-x-4 gap-y-2 items-center">
          <div className="flex items-center gap-3">
            <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true"><rect x="1" y="1" width="32" height="32" rx="9" fill="#0891b2" /><circle cx="11" cy="17" r="3.2" fill="#ffffff" /><circle cx="23" cy="10" r="2.4" fill="#a5f3fc" /><circle cx="23" cy="24" r="2.4" fill="#bef264" /><path d="M13.5 15.5 20.8 11.2M13.5 18.5 20.8 22.8" stroke="#ffffff" strokeWidth="1.8" strokeLinecap="round" /></svg>
            <div>
              <div className="text-xl font-bold tracking-tight leading-5">Commerce<span style={{ color: '#0891b2' }}>Pilot</span></div>
              <div className="text-xs text-slate-500">多 Agent 深度分析 · 电商决策</div>
            </div>
          </div>
          <div className="flex rounded-xl overflow-hidden border border-slate-300" role="group" aria-label="市场切换">
            {MARKETS.map((m) => <button key={m.v} onClick={() => setMarket(m.v)} className="px-3 py-1.5 text-sm font-semibold" style={{ background: market === m.v ? '#0891b2' : '#ffffff', color: market === m.v ? '#ffffff' : '#64748b' }}>{m.label}</button>)}
          </div>
          <div className="ml-auto flex flex-wrap items-center gap-2" aria-label="运行状态">
            <span className="flex items-center gap-2 text-xs font-semibold" style={{ color: live ? '#4d7c0f' : '#b45309' }}>
              <span className="inline-block w-2.5 h-2.5 rounded-full" style={{ background: live ? '#65a30d' : '#d97706', boxShadow: `0 0 8px ${live ? '#65a30d' : '#d97706'}` }} />
              {live ? '后端已连接' : '演示模式'}
            </span>
            <span className="badge" style={{ color: '#0891b2', borderColor: '#a5f3fc', background: '#ecfeff' }}>{engineLabel}</span>
            {execInfo && <span className="badge" style={{ color: '#0369a1', borderColor: '#7dd3fc', background: '#f0f9ff' }} title="当前执行器">执行器：{execInfo.executor}</span>}
            {execInfo?.model && <span className="badge" style={{ color: '#7c3aed', borderColor: '#c4b5fd', background: '#f5f3ff' }} title="当前模型">模型：{execInfo.model}</span>}
            {execInfo?.adapterVersion && <span className="badge" style={{ color: '#4d7c0f', borderColor: '#bef264', background: '#f7fee7' }} title={execInfo.dataVersion ? `微调数据版本 ${execInfo.dataVersion}` : '微调 adapter 版本'}>LoRA adapter：{execInfo.adapterVersion}{execInfo.dataVersion ? ` · 数据 ${execInfo.dataVersion}` : ''}</span>}
            {execInfo && execInfo.skillVersions.length > 0 && <span className="badge" style={{ color: '#64748b', borderColor: '#cbd5e1' }} title={execInfo.skillVersions.map((s) => `${s.name} v${s.version}`).join('、')}>Skills ×{execInfo.skillVersions.length}</span>}
            {!live && ready && <span className="badge" style={{ color: '#64748b', borderColor: '#cbd5e1' }}>执行器：RuleExecutor（演示）</span>}
            {freshness && <span className="text-xs text-slate-500" title="数据新鲜度">{freshness}</span>}
          </div>
        </div>
        <nav className="mx-auto max-w-7xl px-4 pb-2 flex gap-1 overflow-x-auto nav-scroll" aria-label="主导航">
          {NAV.map((n) => (
            <button
              key={n.key}
              onClick={() => setTab(n.key)}
              aria-current={tab === n.key ? 'page' : undefined}
              className="px-4 py-2 rounded-lg text-sm font-semibold whitespace-nowrap transition-colors"
              style={tab === n.key
                ? { background: '#0891b2', color: '#ffffff', border: '1px solid #0891b2', boxShadow: '0 2px 8px rgba(8,145,178,.3)' }
                : { background: 'transparent', color: '#475569', border: '1px solid transparent' }}
            >{n.label}</button>
          ))}
        </nav>
      </header>

      {!live && ready && (
        <div className="mx-auto max-w-7xl px-4 mt-3"><DemoBanner text="演示模式（后端未连接）— 当前展示内置演示数据并全程标注，启动后端后将自动切换为真实 API" /></div>
      )}

      <main className="mx-auto max-w-7xl px-4 py-4 pb-12">
        {!ready ? <Skeleton rows={3} label="正在探测后端连接…" /> : (
          <Suspense fallback={<Skeleton rows={3} label="正在加载页面…" />}>
            <div key={tab} className="fade-in">
              {tab === '分析现场' && <AnalysisStudio market={market} />}
              {tab === '总览' && <Overview market={market} replayRun={replayRun} onRunsChanged={() => setRunsKey((k) => k + 1)} />}
              {tab === '决策链' && <PipelineWorkbench market={market} />}
              {tab === '选品' && <SelectionLab market={market} />}
              {tab === '热点品牌' && <HotspotBrand market={market} />}
              {tab === '客服' && <SupportDesk />}
              {tab === '知识库' && <KnowledgePanel />}
              {tab === '数据源' && <SourcesPanel />}
              {tab === '评估' && <EvalPanel />}
              {tab === '自动化' && <AutomationPanel />}
              {tab === '运行记录' && <RunsPanel refreshKey={runsKey} onReplay={(r) => { setReplayRun(r); setTab('总览'); }} />}
            </div>
          </Suspense>
        )}
      </main>
      <footer className="border-t border-slate-200 py-4 text-center text-xs text-slate-500">CommercePilot · 多 Agent 深度分析系统：调查计划 → 取证 → 专家分析 → Critic 质疑 → 置信结论 · LangGraph 外层编排 + OpenAI Agents SDK 内层执行 · 演示数据均有标记</footer>
    </div>
  );
}
