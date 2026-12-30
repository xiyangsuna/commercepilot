// ContextRing：上下文用量环（thread/tokenUsage/updated 驱动）+ credits。
import type { RunState } from '../types';

export default function ContextRing({ run }: { run: RunState | null }) {
  const tu = run?.tokenUsage;
  if (!tu) return <div className="cw-ring-wrap cw-muted">上下文 —</div>;
  const window_ = tu.contextWindow && tu.contextWindow > 0 ? tu.contextWindow : undefined;
  const pct = window_ ? Math.min(1, tu.totalTokens / window_) : 0;
  const r = 7;
  const c = 2 * Math.PI * r;
  return (
    <div className="cw-ring-wrap" title={`上下文 ${tu.totalTokens.toLocaleString()}${window_ ? ` / ${window_.toLocaleString()}` : ''} tokens`}>
      <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden>
        <circle cx="9" cy="9" r={r} className="cw-ring-bg" />
        <circle cx="9" cy="9" r={r} className="cw-ring-fg" strokeDasharray={`${Math.max(c * pct, 1.2)} ${c}`} transform="rotate(-90 9 9)" />
      </svg>
      <span className="cw-ring-label">
        {tu.totalTokens.toLocaleString()} tokens{run?.credits !== undefined ? ` · ${run.credits.toFixed(2)} credits` : ''}
      </span>
    </div>
  );
}
