// 批 4 巨型文件拆分：AnalysisStudio 的子视图组件迁入本文件。
import { AGENT_LABELS } from '../types';
import type { ChainEvidence, EvidenceChain } from './analysisStudioModel';
import { AGENT_FLOW, evDetailLabel, evValueLabel, hasCjk } from './analysisStudioModel';
export function DetailValue({ value }: { value: unknown }) {
  if (value == null) return <span>—</span>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span>无</span>;
    if (value.every((x) => x == null || typeof x !== 'object')) {
      return <span>{value.map((x) => evValueLabel(x)).join('；')}</span>;
    }
    return (
      <ul className="mt-1 space-y-1">
        {value.slice(0, 8).map((x, i) => (
          <li key={i} className="rounded bg-muted/40 px-2 py-1"><DetailValue value={x} /></li>
        ))}
        {value.length > 8 && <li>等共 {value.length} 项</li>}
      </ul>
    );
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return <span>无</span>;
    return (
      <dl className="mt-1 space-y-1">
        {entries.map(([k, v]) => (
          <div key={k} className="flex gap-2">
            <dt className="shrink-0 font-medium text-foreground">{evDetailLabel(k)}</dt>
            <dd className="min-w-0"><DetailValue value={v} /></dd>
          </div>
        ))}
      </dl>
    );
  }
  return <span>{evValueLabel(value)}</span>;
}

export function AgentStrip({ activeAgent, doneAgents }: { activeAgent: string | null; doneAgents: Set<string> }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {AGENT_FLOW.map((agent, index) => {
        const active = activeAgent === agent;
        const done = doneAgents.has(agent);
        return (
          <span key={agent} className="flex items-center gap-2">
            <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm font-medium transition-colors ${active ? 'border-primary bg-info-subtle text-primary' : done ? 'border-success-border bg-success-subtle text-success' : 'bg-background text-muted-foreground'}`}>
              <span className={`h-2 w-2 rounded-full ${active ? 'animate-pulse bg-primary' : done ? 'bg-success' : 'bg-muted-foreground/40'}`} />
              {agent} · {AGENT_LABELS[agent] ?? agent}
            </span>
            {index < AGENT_FLOW.length - 1 && <span className="h-px w-4 bg-border" />}
          </span>
        );
      })}
    </div>
  );
}

const CONFIDENCE_LABELS: Record<string, string> = {
  evidence_volume: '证据量',
  source_diversity: '来源多样性',
  real_ratio: '真实数据占比',
  sample_adequacy: '样本充足度',
  challenge_penalty: '质疑扣分',
  corroboration: '佐证强度',
  counter_evidence: '反证压力',
  calibration: '校准度',
};

export function confidenceLabel(key: string, label: string) {
  return CONFIDENCE_LABELS[key] ?? CONFIDENCE_LABELS[label] ?? (hasCjk(label) ? label : '其他构成');
}

export function polishConclusion(text: string) {
  return text
    .replaceAll('unknown', '未知')
    .replaceAll('判定 go', '判定：建议做')
    .replaceAll('判定 watch', '判定：观察')
    .replaceAll('判定 no_go', '判定：不建议做');
}

export function EvidenceChainGraph({ chain, selectedClaim, onSelect }: { chain: EvidenceChain; selectedClaim: string; onSelect: (id: string) => void }) {
  const citedEvidence: ChainEvidence[] = [];
  chain.claims.forEach((c) => c.evidence.forEach((e) => { if (!citedEvidence.some((x) => x.id === e.id)) citedEvidence.push(e); }));
  const shownEvidence = citedEvidence.slice(0, 24);
  const evY = new Map(shownEvidence.map((e, i) => [e.id, 56 + i * 34]));
  const claimY = new Map<string, number>();
  chain.claims.forEach((c, i) => {
    const ys = c.evidence_ids.map((id) => evY.get(id)).filter((v): v is number => v != null);
    claimY.set(c.id, ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 56 + i * 34);
  });
  const height = Math.max(120, 56 + Math.max(shownEvidence.length, chain.claims.length) * 34 + 16);
  const trunc = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}…` : s);
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 920 ${height}`} className="min-w-[720px] w-full" role="img" aria-label="证据链连线图">
        <text x={10} y={20} fontSize={12} fill="#5B5E75">专家断言（点击高亮证据）</text>
        <text x={610} y={20} fontSize={12} fill="#5B5E75">证据条目（置信贡献）</text>
        {chain.claims.map((c) => c.evidence_ids.filter((id) => evY.has(id)).map((eid) => {
          const y1 = claimY.get(c.id) ?? 56; const y2 = evY.get(eid) ?? 56;
          const active = !selectedClaim || selectedClaim === c.id;
          return <path key={`${c.id}-${eid}`} d={`M 300 ${y1} C 450 ${y1}, 460 ${y2}, 600 ${y2}`} fill="none" stroke={selectedClaim === c.id ? '#6C5AF1' : '#8E90A6'} strokeWidth={selectedClaim === c.id ? 2.5 : 1.2} opacity={active ? 0.9 : 0.12} />;
        }))}
        {chain.claims.map((c) => {
          const y = claimY.get(c.id) ?? 56;
          const active = selectedClaim === c.id;
          return (
            <g key={c.id} onClick={() => onSelect(active ? '' : c.id)} className="cursor-pointer">
              <rect x={10} y={y - 15} width={290} height={30} rx={6} fill={active ? '#EFECFE' : '#ffffff'} stroke={c.speculated ? '#dc6803' : active ? '#6C5AF1' : '#D9DBE6'} strokeDasharray={c.speculated ? '4 3' : undefined} />
              <text x={18} y={y + 4} fontSize={11} fill="#17182B">{trunc(`[${AGENT_LABELS[c.agent] ?? '专家'}] ${c.text}`, 30)}{c.speculated ? '（推测）' : ''}</text>
            </g>
          );
        })}
        {shownEvidence.map((e) => {
          const y = evY.get(e.id) ?? 56;
          const linked = !selectedClaim || chain.claims.find((c) => c.id === selectedClaim)?.evidence_ids.includes(e.id);
          return (
            <g key={e.id} opacity={linked ? 1 : 0.25}>
              <rect x={600} y={y - 14} width={310} height={28} rx={6} fill={e.is_demo ? '#fff4e5' : '#ecfdf3'} stroke="#D9DBE6" />
              <text x={608} y={y + 4} fontSize={11} fill="#17182B">{trunc(`${e.title || e.id}`, 22)} · {(e.confidence_contribution * 100).toFixed(1)}%{e.is_demo ? ' 演示' : ''}</text>
            </g>
          );
        })}
      </svg>
      <p className="mt-1 text-xs text-muted-foreground">
        覆盖 {chain.summary.cited_claim_count}/{chain.summary.claim_count} 条断言有引用；未被引用证据 {chain.summary.orphan_evidence_ids.length} 条
        {citedEvidence.length > shownEvidence.length ? `；图示前 ${shownEvidence.length} 条被引用证据，其余见下表` : ''}。{chain.summary.contribution_basis}
      </p>
    </div>
  );
}

