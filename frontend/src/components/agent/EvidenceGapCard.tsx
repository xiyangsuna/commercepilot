/**
 * 证据不足状态卡（16:05 A）：证据不足不是红色死胡同。
 * 三态：补查中（缺因+正在修复动作+已用秒数）→ 已补到（标注来源，继续推进）
 * → 待你一步（仅用户侧缺项：选项卡式行动卡，推荐项置顶+一键完成）。
 * 数据全部来自后端 evidence.* 事件与真实缺项（runReducer EvidenceGap），不编造修复动作。
 */
import { useEffect, useState } from 'react';
import { CheckCircle2, CornerDownLeft, ExternalLink, Loader2, Search, Sparkles } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { EvidenceGap } from './runReducer';
import { cn } from '@/lib/utils';

function useElapsedSec(startedAt: string, active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return undefined;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [active]);
  const start = new Date(startedAt).getTime();
  return Number.isFinite(start) ? Math.max(0, Math.floor((now - start) / 1000)) : 0;
}

const CONFIG_TARGETS: Record<string, { route: string; label: string }> = {
  costs: { route: 'costs', label: '商家成本配置' },
  'shop-settings': { route: 'shop-settings', label: '店铺设置' },
  'gov-open': { route: 'gov-open', label: '开放平台' },
  llm: { route: 'llm', label: 'LLM 配置状态' },
  platform: { route: 'platform', label: 'Agent 平台' },
};

/** 按缺项文本分类配置目标（后端未给 config_target 时的诚实分类）。 */
export function configTargetOf(gap: EvidenceGap): { route: string; label: string } {
  if (gap.configTarget && CONFIG_TARGETS[gap.configTarget]) return CONFIG_TARGETS[gap.configTarget];
  const text = `${gap.missing.join(' ')} ${gap.cause}`;
  if (/成本|售价|价格参数/.test(text)) return CONFIG_TARGETS.costs;
  if (/店铺|shop/i.test(text)) return CONFIG_TARGETS['shop-settings'];
  if (/授权|密钥|api|开放平台|联盟/i.test(text)) return CONFIG_TARGETS['gov-open'];
  if (/模型|llm/i.test(text)) return CONFIG_TARGETS.llm;
  return CONFIG_TARGETS.costs;
}

export function isCostLike(gap: EvidenceGap): boolean {
  return gap.actionKind === 'cost_input' || /成本|售价|进价/.test(`${gap.missing.join(' ')} ${gap.cause}`);
}

export function EvidenceGapCard({
  gap,
  onFillCost,
  onBoundedConclusion,
}: {
  gap: EvidenceGap;
  onFillCost: (text: string) => void;
  onBoundedConclusion: () => void;
}) {
  const elapsed = useElapsedSec(gap.startedAt, gap.status === 'repairing');
  const [costText, setCostText] = useState('');
  const [fieldValues, setFieldValues] = useState<Record<string, string>>({});
  const [filling, setFilling] = useState(false);

  if (gap.status === 'repaired') {
    return (
      <div className="my-2 rounded-lg border border-emerald-500/30 bg-emerald-500/5 px-3 py-2" role="status">
        <p className="flex flex-wrap items-center gap-1.5 text-sm">
          <CheckCircle2 className="size-4 text-emerald-600 dark:text-emerald-400" aria-hidden />
          <span className="font-medium">已补到</span>
          {gap.repairedSource && <span className="text-muted-foreground">来源：{gap.repairedSource}</span>}
          <span className="text-muted-foreground">· 继续推进</span>
        </p>
        {gap.missing.length > 0 && (
          <p className="mt-1 text-xs text-muted-foreground">此前缺：{gap.missing.join('、')}</p>
        )}
      </div>
    );
  }

  if (gap.status === 'repairing') {
    return (
      <div className="my-2 rounded-xl border border-sky-500/30 bg-sky-500/5 p-3.5" role="status" aria-label="证据补查中">
        <div className="flex flex-wrap items-center gap-2">
          <Loader2 className="size-4 animate-spin text-sky-600 dark:text-sky-400" aria-hidden />
          <span className="text-sm font-medium">证据补查中</span>
          <Badge variant="outline" className="text-muted-foreground">Agent 正在自动修复，无需你操作</Badge>
          <span className="ml-auto font-mono text-xs tabular-nums text-muted-foreground">已用 {elapsed}s</span>
        </div>
        {gap.missing.length > 0 && (
          <p className="mt-2 text-sm">缺：{gap.missing.join('、')}</p>
        )}
        {gap.cause && <p className="mt-1 text-xs text-muted-foreground">缺因：{gap.cause}</p>}
        <p className="mt-2 flex items-center gap-1.5 text-sm">
          <Search className="size-3.5 text-sky-600 dark:text-sky-400" aria-hidden />
          正在：{gap.repairAction || '自动补查真实证据'}
        </p>
        {gap.attempts.length > 1 && (
          <ul className="mt-1.5 space-y-0.5 text-xs text-muted-foreground">
            {gap.attempts.map((a, i) => <li key={i}>· 已尝试：{a}</li>)}
          </ul>
        )}
      </div>
    );
  }

  // action_required：待你一步（选项卡，推荐置顶+一键完成）
  const target = configTargetOf(gap);
  const costLike = isCostLike(gap);
  const entryLabel = gap.entryLabel || target.label;
  const entryRoute = gap.entryRoute || target.route;
  const entryIsAdmin = gap.entryApp === 'admin' || (!gap.entryApp && Boolean(entryRoute));
  const fillFields = gap.quickFill.filter((f) => f.type !== 'secret');
  const hasSecretField = gap.quickFill.some((f) => f.type === 'secret');
  const backendOpts = gap.backendOptions.length
    ? [...gap.backendOptions].sort((a, b) => Number(b.recommended) - Number(a.recommended)).map((o) => ({
      key: o.action === 'quick_fill' || o.value === 'quick_fill' ? 'fill'
        : o.action === 'configure_and_retry' || o.value === 'configure_and_retry' ? 'config' : 'bounded',
      label: o.label,
      desc: o.description || (o.action === 'bounded_conclusion' ? '不补充，按已有证据给出带边界的结论并明示缺失'
        : o.action === 'configure_and_retry' ? '跳管理端对应页，配置后回来继续' : '填完立即按新参数继续判断'),
      recommended: o.recommended,
    }))
    : null;
  const options = backendOpts ?? [
    ...(costLike ? [{ key: 'fill', label: '快捷填写成本/售价', desc: '填完立即按新参数继续判断', recommended: true }] : []),
    { key: 'config', label: `一键去配置（${entryLabel}）`, desc: '跳管理端对应页，配置后回来继续', recommended: !costLike },
    { key: 'bounded', label: '按现有证据给有界结论', desc: '不补充，按已有证据给出带边界的结论并明示缺失', recommended: false },
  ];
  return (
    <div className="my-2 rounded-xl border border-amber-500/40 bg-amber-500/5 p-3.5" role="group" aria-label="待你一步">
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="size-4 text-amber-600 dark:text-amber-400" aria-hidden />
        <span className="text-sm font-medium">待你一步</span>
        <Badge variant="outline" className="text-muted-foreground">自动补查已尽力，只差你这一步</Badge>
      </div>
      {gap.missing.length > 0 && <p className="mt-2 text-sm">缺：{gap.missing.join('、')}</p>}
      {gap.cause && <p className="mt-1 text-xs text-muted-foreground">为什么：{gap.cause}</p>}
      {gap.attempts.length > 0 && (
        <p className="mt-1 text-xs text-muted-foreground">已尝试：{gap.attempts.join('；')}</p>
      )}
      <div className="mt-3 space-y-2">
        {options.map((opt, idx) => (
          <div key={opt.key}>
            <button
              type="button"
              aria-label={`选项 ${idx + 1}：${opt.label}${opt.recommended ? '（推荐）' : ''}`}
              onClick={() => {
                if (opt.key === 'fill') setFilling(true);
                else if (opt.key === 'config') {
                  if (entryIsAdmin && entryRoute) window.open(`admin.html#${entryRoute}`, '_blank', 'noopener');
                  else setFilling(true);
                } else onBoundedConclusion();
              }}
              className={cn(
                'flex w-full items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50',
                filling && opt.key === 'fill' ? 'border-primary/60 bg-primary/5' : 'border-border hover:border-primary/40 hover:bg-muted/50',
              )}
            >
              <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border border-border text-[11px] font-medium text-muted-foreground">
                {idx + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className="text-sm">{opt.label}</span>
                  {opt.recommended && (
                    <Badge className="gap-0.5 bg-primary/15 text-primary hover:bg-primary/15">
                      <Sparkles className="size-3" aria-hidden />推荐
                    </Badge>
                  )}
                  {opt.key === 'config' && <ExternalLink className="size-3.5 text-muted-foreground" aria-hidden />}
                </span>
                <span className="mt-0.5 block text-xs text-muted-foreground">{opt.desc}</span>
              </span>
            </button>
            {opt.key === 'fill' && filling && (
              <div className="ml-7 mt-2">
                {fillFields.length > 0 ? (
                  <div className="flex flex-wrap items-end gap-2">
                    {fillFields.map((f) => (
                      <label key={f.field} className="flex min-w-36 flex-1 flex-col gap-1 text-xs text-muted-foreground">
                        {f.label}
                        <Input
                          value={fieldValues[f.field] ?? ''}
                          onChange={(e) => setFieldValues((v) => ({ ...v, [f.field]: e.target.value }))}
                          placeholder={f.type === 'number' ? '如：60' : '填写…'}
                          inputMode={f.type === 'number' ? 'decimal' : undefined}
                          className="text-sm"
                          aria-label={f.label}
                        />
                      </label>
                    ))}
                    <Button
                      type="button"
                      size="sm"
                      disabled={!fillFields.some((f) => (fieldValues[f.field] ?? '').trim())}
                      onClick={() => onFillCost(fillFields.map((f) => `${f.label}：${(fieldValues[f.field] ?? '').trim()}`).filter((s) => !s.endsWith('：')).join('，'))}
                    >
                      <CornerDownLeft className="size-3.5" aria-hidden />
                      按此继续
                    </Button>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center gap-2">
                    <Input
                      autoFocus
                      value={costText}
                      onChange={(e) => setCostText(e.target.value)}
                      onKeyDown={(e) => { if (e.key === 'Enter' && costText.trim()) onFillCost(costText.trim()); }}
                      placeholder="如：售价 129 元，成本 60 元"
                      className="min-w-0 flex-1 text-sm"
                      aria-label="成本售价"
                    />
                    <Button type="button" size="sm" disabled={!costText.trim()} onClick={() => onFillCost(costText.trim())}>
                      <CornerDownLeft className="size-3.5" aria-hidden />
                      按此继续
                    </Button>
                  </div>
                )}
                {hasSecretField && (
                  <p className="mt-1.5 text-xs text-muted-foreground">密钥类参数不在对话里填写，请走「一键去配置」到管理端安全录入。</p>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
