// ArtifactDrawer：右侧任务侧栏/成果抽屉——任务 tab（双层计划 + 运行指标）
// 与成果 tab（草稿 artifact + 证据 source/时间/hash + Sources）。
import { useState } from 'react';
import type { RunState } from '../types';
import { PlanSteps } from './PlanPanel';
import { presentArtifact } from '../artifact-presenter';
import Markdown from './Markdown';

export default function ArtifactDrawer({ run, open, onClose }: { run: RunState | null; open: boolean; onClose: () => void }) {
  const [tab, setTab] = useState<'task' | 'artifacts'>('artifacts');
  if (!open) return null;
  const delegatePlan = run?.blocks.find((b): b is Extract<import('../types').Block, { kind: 'tool' }> => b.kind === 'tool' && Boolean(b.delegate))?.delegate?.plan ?? [];
  const m = run?.metrics;
  const durationS = m?.endedOffsetMs !== undefined && m?.startedOffsetMs !== undefined
    ? ((m.endedOffsetMs - m.startedOffsetMs) / 1000).toFixed(1)
    : undefined;
  const sources = run ? [...new Set(run.evidence.map((e) => e.source))] : [];
  return (
    <aside className="cw-drawer" data-testid="drawer">
      <div className="cw-drawer-head">
        <div className="cw-drawer-tabs">
          <button className={tab === 'task' ? 'cw-on' : ''} onClick={() => setTab('task')}>任务</button>
          <button className={tab === 'artifacts' ? 'cw-on' : ''} onClick={() => setTab('artifacts')}>成果</button>
        </div>
        <button className="cw-icon-btn" onClick={onClose} aria-label="关闭抽屉">✕</button>
      </div>
      <div className="cw-drawer-scroll">
        {!run ? (
          <div className="cw-d-note">暂无运行数据。发送问题后，计划、草稿与证据会出现在这里。</div>
        ) : tab === 'task' ? (
          <>
            <section className="cw-d-sec">
              <h4>计划（Codex 内核）</h4>
              {run.plan?.explanation && <div className="cw-d-note">{run.plan.explanation}</div>}
              {run.plan?.steps.length ? <PlanSteps steps={run.plan.steps} /> : <div className="cw-d-note">内核计划尚未到达。</div>}
              {run.planText && <div className="cw-d-note">{run.planText}</div>}
            </section>
            <section className="cw-d-sec">
              <h4>计划（Qoder 执行层）</h4>
              {delegatePlan.length ? <PlanSteps steps={delegatePlan} /> : <div className="cw-d-note">执行层计划尚未到达。</div>}
            </section>
            {run.diffText && (
              <section className="cw-d-sec">
                <h4>本轮变更（Review）</h4>
                <pre className="cw-tool-pre">{run.diffText.slice(0, 4000)}</pre>
              </section>
            )}
            <section className="cw-d-sec">
              <h4>运行指标</h4>
              <div className="cw-kv"><span>状态</span>{run.status}</div>
              {durationS && <div className="cw-kv"><span>总耗时</span>{durationS}s</div>}
              {m?.firstContentOffsetMs !== undefined && <div className="cw-kv"><span>首内容</span>{(m.firstContentOffsetMs / 1000).toFixed(3)}s</div>}
              <div className="cw-kv"><span>最大静默</span>{(m!.maxSilenceMs / 1000).toFixed(2)}s（心跳 {m!.heartbeatCount}）</div>
              <div className="cw-kv"><span>事件</span>{m!.eventCount} 条 · seq ≤ {run.lastSeq}</div>
              {run.tokenUsage && (
                <div className="cw-kv"><span>Tokens</span>{run.tokenUsage.totalTokens.toLocaleString()}（入 {run.tokenUsage.inputTokens} / 出 {run.tokenUsage.outputTokens} / 推理 {run.tokenUsage.reasoningTokens}）</div>
              )}
              {run.credits !== undefined && <div className="cw-kv"><span>Credits</span>{run.credits}</div>}
            </section>
          </>
        ) : (
          <>
            <section className="cw-d-sec">
              <h4>草稿产物</h4>
              {run.artifacts.length ? run.artifacts.map((a) => {
                const p = presentArtifact(a.kind, a.content ?? a.conclusionDetail, a.title);
                return (
                <div key={a.id} className="cw-artifact-card" data-testid="artifact-card">
                  <div className="cw-artifact-title">{p.title}</div>
                  <div className="cw-artifact-meta">{p.kindLabel}</div>
                  {p.sections.map((sec) => (
                    <div key={sec.label} className="cw-artifact-sec">
                      <div className="cw-artifact-sec-t">{sec.label}</div>
                      {sec.text && <div className="cw-artifact-detail"><Markdown text={sec.text} /></div>}
                      {sec.rows?.map((r) => <div key={r.label} className="cw-kv"><span>{r.label}</span>{r.value}</div>)}
                      {sec.items && <ul className="cw-artifact-items">{sec.items.map((i) => <li key={i}>{i}</li>)}</ul>}
                    </div>
                  ))}
                  <span className={`cw-status-badge cw-${a.status === 'draft_awaiting_approval' ? 'waiting_approval' : 'completed'}`}>
                    {a.status === 'draft_awaiting_approval' ? '待审批 · 未发送' : a.status === 'approved' ? '已批准' : a.status}
                  </span>
                  <details className="cw-tech-details">
                    <summary>技术详情</summary>
                    <div className="cw-artifact-meta"><code>{a.id}</code> · {a.kind}</div>
                    <pre className="cw-tool-pre">{p.techJson}</pre>
                  </details>
                </div>
                );
              }) : <div className="cw-d-note">本轮尚未产出草稿。结论生成后，待批草稿会出现在这里。</div>}
            </section>
            <section className="cw-d-sec">
              <h4>证据（{run.evidence.length}）</h4>
              {run.evidence.length ? run.evidence.map((e) => (
                <div key={e.id} className="cw-ev-row">
                  <span className="cw-ev-chip">{e.id}</span>
                  <div className="cw-ev-info">
                    <div className="cw-mono">{e.source}</div>
                    <div className="cw-ev-sub">{e.data_time.slice(0, 19).replace('T', ' ')} · #{e.content_hash}</div>
                  </div>
                </div>
              )) : <div className="cw-d-note">暂无证据引用。工具取证后，证据（来源/时间/哈希）会出现在这里。</div>}
            </section>
            <section className="cw-d-sec">
              <h4>Sources</h4>
              <div className="cw-d-note">{sources.length ? sources.join(' · ') : '暂无来源。'}</div>
            </section>
          </>
        )}
      </div>
    </aside>
  );
}
