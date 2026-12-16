// 业务页顶部「让 Agent 处理」紧凑入口（定版去拥挤，见 docs/module-fusion-review.md）。
// 默认只占一行：域标签 + 首选模板 chip + 待处理/成果计数 + 展开按钮；
// 自定义指令、其余模板、成果回落与批量审批入口全部收进可展开区，不再常驻占高。
// 行为口径不变：带结构化上下文一键建线程并进入工作台运行现场；计数与成果
// 全部来自 getWorkspace（与工作台边栏角标、待我处理页同一数据源），不新造队列。
// 定版去向：待处理日常审批在工作台线程内（filter=waiting），成果在线程列表
// 已交付筛选（filter=delivered）；批量审批与历史队列保留在待我处理深链页。
import { useCallback, useEffect, useState } from 'react';
import { Bot, ChevronDown, FileOutput, Inbox, Loader2, Send } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import { useLiveEvent } from '../live/hooks';
import { fmtTime, toast } from './shared';
import {
  PENDING_CHANGED_EVENT, artifactKindLabel, createThreadHandoff, handoffErrorText,
  loadDomainAgentSummary, openApprovalsPage, openHandoffResult, openRunDeepLink,
  openWorkbenchFilter, presetsForDomain, type DomainAgentSummary, type HandoffContext, type HandoffPreset,
} from './agentHandoff';

export interface AgentHandoffBarProps extends HandoffContext {
  /** 页面自定义模板（指令已带入页面参数）；缺省用域默认模板。 */
  presets?: HandoffPreset[];
  className?: string;
}

export default function AgentHandoffBar(props: AgentHandoffBarProps) {
  const { domain, domainLabel, route, resourceIds, selection, contextSummary, timeRangeDays } = props;
  const presets = props.presets ?? presetsForDomain(domain);
  const [summary, setSummary] = useState<DomainAgentSummary | null>(null);
  const [summaryError, setSummaryError] = useState('');
  const [busy, setBusy] = useState('');
  const [custom, setCustom] = useState('');
  const [expanded, setExpanded] = useState(false);

  const load = useCallback(async () => {
    try {
      setSummary(await loadDomainAgentSummary(domain));
      setSummaryError('');
    } catch (err) {
      setSummary(null);
      setSummaryError(handoffErrorText(err));
    }
  }, [domain]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const onPending = () => { void load(); };
    window.addEventListener(PENDING_CHANGED_EVENT, onPending);
    return () => window.removeEventListener(PENDING_CHANGED_EVENT, onPending);
  }, [load]);
  useLiveEvent('agent.progress', () => { void load(); });
  useLiveEvent('tasks.changed', () => { void load(); });
  useLiveEvent('approvals.count_changed', () => { void load(); });

  const waitingCount = summary ? summary.waitingInput.length + summary.waitingApproval.length : 0;
  const artifactCount = summary?.artifacts.length ?? 0;
  const resourceCount = resourceIds?.length ?? 0;
  const primaryPreset = presets[0];
  const extraPresets = presets.slice(1);

  const submit = async (instruction: string, artifacts: string[], key: string, title?: string) => {
    const text = instruction.trim();
    if (!text || busy) return;
    setBusy(key);
    try {
      const result = await createThreadHandoff(
        { domain, domainLabel, route, resourceIds, selection, contextSummary, timeRangeDays },
        text,
        artifacts,
        title,
      );
      toast.success(result.via === 'threads' ? '线程已创建，正在进入工作台' : '任务已受理，正在进入工作台');
      setCustom('');
      openHandoffResult(result);
    } catch (err) {
      toast.error(handoffErrorText(err));
    } finally {
      setBusy('');
    }
  };

  return (
    <div className={cn('mb-3 rounded-lg border border-primary/20 bg-primary/[0.03] px-3 py-2', props.className)}>
      {/* 紧凑一行：默认常驻高度只有这一行 */}
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
        <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-semibold">
          <Bot className="h-4 w-4 text-primary" /> 让 Agent 处理
        </span>
        <Badge variant="secondary" className="shrink-0">{domainLabel}</Badge>
        {resourceCount > 0 && <Badge variant="outline" className="shrink-0">已带入 {resourceCount} 个对象</Badge>}
        {contextSummary && <span className="hidden max-w-[260px] truncate text-xs text-muted-foreground lg:inline">{contextSummary}</span>}
        {primaryPreset && (
          <Button
            size="sm"
            variant="outline"
            className="h-7 shrink-0 px-2.5 text-xs"
            disabled={busy === primaryPreset.label}
            onClick={() => void submit(primaryPreset.instruction, primaryPreset.artifacts, primaryPreset.label, primaryPreset.title)}
          >
            {busy === primaryPreset.label && <Loader2 className="animate-spin" />} {primaryPreset.label}
          </Button>
        )}
        <span className="ml-auto flex shrink-0 flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant={waitingCount > 0 ? 'default' : 'ghost'}
            className="h-7 px-2.5 text-xs"
            onClick={() => openWorkbenchFilter('waiting', domain)}
            aria-label={`在工作台处理待办${waitingCount > 0 ? `，本域 ${waitingCount} 项` : ''}`}
            title="日常审批在工作台线程内完成"
          >
            <Inbox /> 待处理{waitingCount > 0 ? ` ${waitingCount}` : ''}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2.5 text-xs"
            onClick={() => openWorkbenchFilter('delivered', domain)}
            aria-label={`在工作台看本域成果${artifactCount > 0 ? `，最近 ${artifactCount} 项` : ''}`}
            title="成果在工作台线程列表的已交付筛选里"
          >
            <FileOutput /> 成果{artifactCount > 0 ? ` ${artifactCount}` : ''}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-xs"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? '收起' : '更多'} <ChevronDown className={cn('transition-transform', expanded && 'rotate-180')} />
          </Button>
        </span>
      </div>
      {summaryError && !expanded && (
        <p className="mt-1 text-xs text-muted-foreground">Agent 状态暂不可用：{summaryError}（业务数据不受影响）</p>
      )}

      {/* 展开区：自定义指令、其余模板、成果回落、二级入口 */}
      {expanded && (
        <div className="mt-2.5 space-y-2.5 border-t border-primary/10 pt-2.5">
          <p className="text-xs text-muted-foreground">
            一键建线程进入工作台，批准前不会对外发送、改价、采购或上架。
            {summaryError ? ` Agent 状态暂不可用：${summaryError}` : ''}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            {extraPresets.map((preset) => (
              <Button
                key={preset.label}
                size="sm"
                variant="outline"
                disabled={busy === preset.label}
                onClick={() => void submit(preset.instruction, preset.artifacts, preset.label, preset.title)}
              >
                {busy === preset.label && <Loader2 className="animate-spin" />} {preset.label}
              </Button>
            ))}
            <div className="flex min-w-[240px] flex-1 items-center gap-2">
              <Input
                value={custom}
                onChange={(e) => setCustom(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') void submit(custom, [], 'custom'); }}
                placeholder={`在「${domainLabel}」上下文里交代一件事…`}
                aria-label="自定义 Agent 指令"
                className="h-8"
              />
              <Button size="sm" disabled={!custom.trim() || busy === 'custom'} onClick={() => void submit(custom, [], 'custom')}>
                {busy === 'custom' ? <Loader2 className="animate-spin" /> : <Send />} 交给 Agent
              </Button>
            </div>
          </div>

          {summary && summary.artifacts.length > 0 ? (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs" aria-label="本域最近 Agent 成果">
              <span className="inline-flex items-center gap-1 text-muted-foreground"><FileOutput className="h-3.5 w-3.5" /> 最近成果：</span>
              {summary.artifacts.slice(0, 4).map(({ runId, artifact }) => (
                <button
                  key={`${runId}-${artifact.artifact_id}@${artifact.version}`}
                  type="button"
                  className="inline-flex max-w-full items-center gap-1.5 rounded-md border bg-white/70 px-2 py-1 text-left hover:border-primary/40"
                  onClick={() => openRunDeepLink(runId)}
                  title="进入工作台运行现场查看证据与回执"
                >
                  <Badge variant="muted" className="shrink-0">{artifactKindLabel(artifact.kind)}</Badge>
                  <span className="max-w-[220px] truncate">{artifact.title || artifact.summary || '未命名成果'}</span>
                  {(artifact.updated_at || artifact.created_at) && (
                    <span className="shrink-0 text-muted-foreground">{fmtTime(artifact.updated_at ?? artifact.created_at)}</span>
                  )}
                </button>
              ))}
              <button type="button" className="text-primary hover:underline" onClick={() => openWorkbenchFilter('delivered', domain)}>
                全部成果 →
              </button>
            </div>
          ) : summary && !summaryError ? (
            <p className="text-xs text-muted-foreground">本域暂无 Agent 成果；交给 Agent 后，结论与草稿会回落到这里，也可在工作台已交付筛选中查看。</p>
          ) : null}

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span>批量审批与历史队列：</span>
            <button type="button" className="text-primary hover:underline" onClick={() => openApprovalsPage(domain)}>
              打开待我处理页 →
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
