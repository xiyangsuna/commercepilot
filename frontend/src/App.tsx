import { Suspense, lazy, useEffect, useState } from 'react';
import type { TeamRun } from './types';
import { executorInfoOf } from './types';
import { probeHealth, healthInfo } from './api';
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

const TABS = ['分析现场', '总览', '决策链', '选品', '热点品牌', '客服', '知识库', '数据源', '评估', '自动化', '运行记录'] as const;
type Tab = (typeof TABS)[number];
const MARKETS = [{ v: 'cross_border', label: '跨境' }, { v: 'domestic', label: '国内' }, { v: 'both', label: '双市场' }];

export default function App() {
  const [ready, setReady] = useState(false);
  const [live, setLive] = useState(false);
  const [tab, setTab] = useState<Tab>('分析现场');
  const [market, setMarket] = useState('both');
  const [runsKey, setRunsKey] = useState(0);
  const [replayRun, setReplayRun] = useState<TeamRun | null>(null);

  useEffect(() => { (async () => { const ok = await probeHealth(); setLive(ok); setReady(true); })(); }, []);

  const engineLabel = live ? (healthInfo?.engine_mode === 'llm-assisted' ? 'BYOK 增强' : '规则引擎') : '规则引擎（演示）';
  const execInfo = live ? executorInfoOf(healthInfo) : null;

  return (
    <div className="min-h-screen" style={{ background: '#0a0f1a' }}>
      <header className="sticky top-0 z-20 border-b border-slate-800" style={{ background: 'rgba(10,15,26,.92)', backdropFilter: 'blur(8px)' }}>
        <div className="mx-auto max-w-7xl px-4 py-3 flex flex-wrap gap-3 items-center">
          <div>
            <div className="text-xl font-bold tracking-tight">Commerce<span style={{ color: '#22d3ee' }}>Pilot</span></div>
            <div className="text-xs text-slate-400">多 Agent 深度分析 · 电商决策</div>
          </div>
          <div className="flex rounded-xl overflow-hidden border border-slate-700 ml-auto" role="group" aria-label="市场切换">
            {MARKETS.map((m) => <button key={m.v} onClick={() => setMarket(m.v)} className="px-4 py-2 text-sm font-semibold" style={{ background: market === m.v ? '#0891b2' : '#0f172a', color: market === m.v ? '#ecfeff' : '#94a3b8' }}>{m.label}</button>)}
          </div>
          <span className="flex items-center gap-2 text-xs"><span className="inline-block w-2.5 h-2.5 rounded-full" style={{ background: live ? '#a3e635' : '#facc15', boxShadow: `0 0 8px ${live ? '#a3e635' : '#facc15'}` }} />{live ? '后端已连接' : '演示模式'}</span>
          <span className="badge" style={{ color: '#22d3ee', borderColor: '#164e63' }}>{engineLabel}</span>
          {execInfo && <span className="badge" style={{ color: '#7dd3fc', borderColor: '#075985' }} title="当前执行器">执行器：{execInfo.executor}</span>}
          {execInfo?.model && <span className="badge" style={{ color: '#c4b5fd', borderColor: '#5b21b6' }} title="当前模型">模型：{execInfo.model}</span>}
          {execInfo?.adapterVersion && <span className="badge" style={{ color: '#a3e635', borderColor: '#365314' }} title={execInfo.dataVersion ? `微调数据版本 ${execInfo.dataVersion}` : '微调 adapter 版本'}>LoRA adapter：{execInfo.adapterVersion}{execInfo.dataVersion ? ` · 数据 ${execInfo.dataVersion}` : ''}</span>}
          {execInfo && execInfo.skillVersions.length > 0 && <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }} title={execInfo.skillVersions.map((s) => `${s.name} v${s.version}`).join('、')}>Skills ×{execInfo.skillVersions.length}</span>}
          {!live && ready && <span className="badge" style={{ color: '#94a3b8', borderColor: '#334155' }}>执行器：RuleExecutor（演示）</span>}
        </div>
        <nav className="mx-auto max-w-7xl px-4 pb-2 flex gap-1 overflow-x-auto" aria-label="主导航">
          {TABS.map((t) => <button key={t} onClick={() => setTab(t)} className="px-4 py-2 rounded-lg text-sm font-semibold whitespace-nowrap" style={{ background: tab === t ? '#1e293b' : 'transparent', color: tab === t ? '#22d3ee' : '#94a3b8', border: `1px solid ${tab === t ? '#22d3ee' : 'transparent'}` }}>{t}</button>)}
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
      <footer className="border-t border-slate-800 py-4 text-center text-xs text-slate-500">CommercePilot · 多 Agent 深度分析系统：调查计划 → 取证 → 专家分析 → Critic 质疑 → 置信结论 · LangGraph 外层编排 + OpenAI Agents SDK 内层执行 · 演示数据均有标记</footer>
    </div>
  );
}
