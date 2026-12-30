// ModelSelector（方案 §1.10）：Qoder 挂靠默认可选中；百炼/Kimi/GLM/火山
// Responses profile 显示「待接入」诚实空态且禁用；effort 四档。
import { useEffect, useRef, useState } from 'react';

export interface ModelChoice {
  model: string;
  effort: string;
}

const MODELS = [
  { name: 'Qoder 挂靠', note: 'delegate_qoder · 当前默认', ready: true },
  { name: '百炼 Qwen（Responses）', note: '待接入 key', ready: false },
  { name: 'Kimi（Responses）', note: '待接入 key', ready: false },
  { name: 'GLM（Responses）', note: '待接入 key', ready: false },
  { name: '火山方舟（Responses）', note: '待接入 key', ready: false },
];
const EFFORTS = ['Low', 'Medium', 'High', 'XHigh'];

export default function ModelSelector({
  value,
  onChange,
  openSignal,
}: {
  value: ModelChoice;
  onChange: (v: ModelChoice) => void;
  openSignal?: number;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (openSignal) setOpen(true);
  }, [openSignal]);
  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);
  return (
    <div className="cw-model-sel" data-testid="model-selector" ref={ref}>
      <button className="cw-model-btn" onClick={() => setOpen(!open)} aria-haspopup="menu" aria-expanded={open}>
        {value.model} <span className="cw-muted">{value.effort}</span> <span className="cw-chev cw-open">›</span>
      </button>
      {open && (
        <div className="cw-model-menu" role="menu">
          <div className="cw-model-menu-t">模型（执行后端）</div>
          {MODELS.map((m) => (
            <button
              key={m.name}
              className={`cw-model-item${value.model === m.name ? ' cw-on' : ''}`}
              disabled={!m.ready}
              onClick={() => onChange({ ...value, model: m.name })}
            >
              <span>{m.name}</span>
              <span className="cw-muted">{m.note}</span>
              {value.model === m.name && <span className="cw-check">✓</span>}
            </button>
          ))}
          <div className="cw-model-menu-t">Reasoning effort</div>
          <div className="cw-effort-row">
            {EFFORTS.map((e) => (
              <button key={e} className={`cw-effort${value.effort === e ? ' cw-on' : ''}`} onClick={() => onChange({ ...value, effort: e })}>
                {e}
              </button>
            ))}
          </div>
          <div className="cw-model-note">Responses 模型接入 key 并通过验收后启用；切换模型将开启新会话。</div>
        </div>
      )}
    </div>
  );
}
