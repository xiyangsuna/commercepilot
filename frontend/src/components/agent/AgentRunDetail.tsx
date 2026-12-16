// 运行现场（方案 §5.2）：三栏统一任务详情。
// 左：计划与协作；中：实时时间线；右：证据与结果。
// 状态由单个 reducer 合并快照+事件（按 seq）；刷新凭 run_id 恢复同一运行。
// 移动端分区 Tab：过程 / 计划 / 证据 / 结果，审批在移动端可完成。
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import {
  Bot, Coins, Footprints, Loader2, MessageSquare, Pause, Play, RefreshCw,
  Send, ShieldAlert, Square, Timer,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Progress } from '@/components/ui/progress';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import {
  confirmPlan, friendlyError, getRun, getTaskDetail, isVersionConflict,
  listArtifacts, listEvidence, sendCommand, sendTaskMessage,
} from '../../api';
import { RUN_CONNECTION_TEXT, useRunSubscription } from '../../live';
import type { AgentPlan, AgentTaskDetail, RunCommand } from '../../types';
import ActionApprovalCard from './ActionApprovalCard';
import ArtifactPreview from './ArtifactPreview';
import EvidencePanel from './EvidencePanel';
import PlanView, { CollaborationGraph, roleLabel } from './PlanView';
import RunTimeline from './RunTimeline';
import { initialRunState, runReducer, stepProgress } from './runReducer';
import { FourStatusBadges, domainLabel, executionModeLabel } from './statusMeta';
import { toast } from '../shared';

const TERMINAL = ['completed', 'failed', 'cancelled'];

function actionAllowed(allowed: string[], keys: string[], fallback: boolean): boolean {
  if (!allowed.length) return fallback;
  return keys.some((k) => allowed.includes(k));
}

export default function AgentRunDetail({ runId, onBack }: {
  runId: string;
  onBack?: () => void;
}) {
  const [state, dispatch] = useReducer(runReducer, initialRunState);
  const [task, setTask] = useState<AgentTaskDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [busyCommand, setBusyCommand] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [planConflict, setPlanConflict] = useState('');
  const [message, setMessage] = useState('');
  const [sending, setSending] = useState(false);
  const [messageNote, setMessageNote] = useState('');
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [leftTab, setLeftTab] = useState<'plan' | 'actual'>('plan');
  const evidenceOffsetRef = useRef(0);
  const snapshotSeqRef = useRef(0);

  const snapshot = state.snapshot;
  const taskId = snapshot?.task_id || task?.task_id || '';

  const loadSnapshot = useCallback(async () => {
    const snap = await getRun(runId);
    snapshotSeqRef.current = snap.last_event_seq;
    dispatch({ type: 'snapshot', snapshot: snap });
    return snap;
  }, [runId]);

  const loadEvidence = useCallback(async (reset = false) => {
    setEvidenceLoading(true);
    try {
      const offset = reset ? 0 : evidenceOffsetRef.current;
      const result = await listEvidence(runId, { limit: 50, offset });
      evidenceOffsetRef.current = offset + result.items.length;
      dispatch({ type: 'evidence', items: result.items, total: result.total });
    } catch {
      // 证据加载失败不阻塞运行现场；证据区保持已有数据。
    } finally {
      setEvidenceLoading(false);
    }
  }, [runId]);

  const loadArtifacts = useCallback(async () => {
    try {
      const result = await listArtifacts(runId);
      dispatch({ type: 'artifacts', items: result.items });
    } catch {
      // 产物加载失败时保留快照中的产物摘要。
    }
  }, [runId]);

  const initialLoad = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const snap = await loadSnapshot();
      if (snap.task_id) {
        getTaskDetail(snap.task_id).then(setTask).catch(() => setTask(null));
      }
      evidenceOffsetRef.current = 0;
      void loadEvidence(true);
      void loadArtifacts();
    } catch (err) {
      setLoadError(friendlyError(err, '运行详情加载失败'));
    } finally {
      setLoading(false);
    }
  }, [loadSnapshot, loadEvidence, loadArtifacts]);

  useEffect(() => {
    dispatch({ type: 'reset' });
    evidenceOffsetRef.current = 0;
    snapshotSeqRef.current = 0;
    void initialLoad();
  }, [initialLoad]);

  const connectionState = useRunSubscription(runId, {
    afterSeq: snapshotSeqRef.current,
    onEvent: (event) => {
      dispatch({ type: 'event', event });
      if (event.type === 'evidence.added') void loadEvidence(true);
      if (event.type === 'artifact.created' || event.type === 'artifact.revised' || event.type === 'action.receipt') void loadArtifacts();
      if (event.type === 'approval.required' || event.type === 'plan.revised' || event.type === 'run.completed' || event.type === 'run.failed') {
        void loadSnapshot().catch(() => undefined);
      }
    },
    onSnapshotNeeded: () => {
      void loadSnapshot().then(() => { void loadEvidence(true); void loadArtifacts(); }).catch(() => undefined);
    },
  });

  const progress = useMemo(() => stepProgress(state), [state]);
  const pendingApprovals = state.approvals.filter((a) => a.status === 'pending');
  // 快照产物中待批准但无独立审批对象时，合成审批卡（绑定产物版本/hash）。
  const artifactApprovals = useMemo(() => {
    const covered = new Set(state.approvals.map((a) => a.artifact_id).filter(Boolean));
    return state.artifacts
      .filter((a) => a.approval_status === 'pending' && a.approval_id && !covered.has(a.artifact_id))
      .map((a) => ({
        approval_id: a.approval_id as string,
        run_id: runId,
        artifact_id: a.artifact_id,
        artifact_version: a.version,
        artifact_hash: a.content_hash,
        kind: a.kind,
        title: a.title || '待批准产物',
        content: a.content,
        risk_level: 'medium',
        status: 'pending' as const,
        execution_status: a.execution_status,
        created_at: a.created_at,
        business_ref: a.business_ref,
      }));
  }, [state.approvals, state.artifacts, runId]);
  const allPendingApprovals = [...pendingApprovals, ...artifactApprovals];

  const evidenceById = useMemo(() => new Map(state.evidence.map((e) => [e.evidence_id, e])), [state.evidence]);

  const goal = task?.goal || snapshot?.goal || snapshot?.plan?.goal || '经营任务';
  const runStatus = snapshot?.run_status ?? 'queued';
  const active = !TERMINAL.includes(runStatus);
  const allowed = snapshot?.allowed_actions ?? [];
  const canPause = actionAllowed(allowed, ['pause'], runStatus === 'running' || runStatus === 'planning');
  const canResume = actionAllowed(allowed, ['resume'], runStatus === 'paused');
  const canCancel = actionAllowed(allowed, ['cancel'], active);
  const canRetry = actionAllowed(allowed, ['retry'], ['failed', 'interrupted', 'cancelled'].includes(runStatus));
  const planEditable = actionAllowed(allowed, ['confirm_plan', 'plan.confirm', 'plan_confirm'], runStatus === 'planning' || runStatus === 'waiting_input')
    && !state.planConfirmed;

  // aria-live 节制：只播报关键状态变化，不逐事件播报。
  const announceText = runStatus === 'waiting_input'
    ? '运行等待你补充信息'
    : runStatus === 'waiting_approval'
      ? '运行等待你批准'
      : runStatus === 'completed'
        ? '运行已完成'
        : runStatus === 'failed'
          ? '运行失败，可查看原因后继续'
          : '';

  const runCommand = async (command: RunCommand) => {
    setBusyCommand(command);
    try {
      const snap = await sendCommand(runId, command, { expected_version: snapshot?.version });
      dispatch({ type: 'snapshot', snapshot: snap });
      toast.success(command === 'pause' ? '已请求暂停，将在安全边界停下' : command === 'resume' ? '已继续执行' : command === 'cancel' ? '已请求取消，后续动作不会再执行' : '已请求重新执行');
    } catch (err) {
      if (isVersionConflict(err)) {
        toast.error('状态已变化，已刷新到最新状态，请重新确认操作');
        void loadSnapshot().catch(() => undefined);
      } else {
        toast.error(friendlyError(err, '操作失败，请稍后重试'));
      }
    } finally {
      setBusyCommand('');
    }
  };

  const handleConfirmPlan = async (plan: AgentPlan) => {
    if (!snapshot) return;
    setConfirming(true);
    setPlanConflict('');
    try {
      const snap = await confirmPlan(runId, { expected_version: snapshot.version, plan });
      dispatch({ type: 'snapshot', snapshot: snap });
      toast.success('计划已确认，开始执行');
    } catch (err) {
      if (isVersionConflict(err)) {
        setPlanConflict('计划或运行状态已被更新（版本冲突），你的修改没有生效。请刷新查看最新计划后重新确认。');
        void loadSnapshot().catch(() => undefined);
      } else {
        toast.error(friendlyError(err, '计划确认失败，请稍后重试'));
      }
    } finally {
      setConfirming(false);
    }
  };

  const sendMessage = async () => {
    const text = message.trim();
    if (!text || !taskId) return;
    setSending(true);
    setMessageNote('');
    try {
      const result = await sendTaskMessage(taskId, { text });
      setMessage('');
      setMessageNote(result.message_version
        ? `已发送（消息版本 v${result.message_version}）。补充只影响后续步骤；若需要调整计划，会先在左侧展示变更再继续。`
        : '已发送。补充只影响后续步骤；若需要调整计划，会先在左侧展示变更再继续。');
      void loadSnapshot().catch(() => undefined);
    } catch (err) {
      toast.error(friendlyError(err, '发送失败，请稍后重试'));
    } finally {
      setSending(false);
    }
  };

  const refreshAll = () => {
    void loadSnapshot().then(() => { void loadEvidence(true); void loadArtifacts(); }).catch((err) => {
      toast.error(friendlyError(err, '刷新失败'));
    });
  };

  if (loading && !snapshot) {
    return (
      <div className="page-shell">
        <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Loader2 className="h-4 w-4 animate-spin" /> 正在恢复运行现场…</p>
      </div>
    );
  }

  if (loadError && !snapshot) {
    return (
      <div className="page-shell">
        <Card className="mx-auto max-w-2xl">
          <CardHeader><CardTitle className="text-base">运行详情暂时不可用</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            <p className="text-sm text-muted-foreground">{loadError}。运行本身不会因页面刷新而重新执行；服务恢复后用同一链接即可回到现场。</p>
            <div className="flex gap-2">
              <Button size="sm" onClick={() => void initialLoad()}><RefreshCw /> 重试</Button>
              {onBack && <Button size="sm" variant="outline" onClick={onBack}>返回工作台</Button>}
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  const constraints = snapshot?.constraints ?? task?.constraints;
  const constraintChips: string[] = [];
  if (constraints) {
    constraintChips.push(constraints.allow_external_send ? '允许对外发送（仍需批准）' : '不发消息');
    constraintChips.push(constraints.allow_purchase ? '允许采购（仍需批准）' : '不采购');
    constraintChips.push(constraints.allow_listing ? '允许上架（仍需批准）' : '不上架');
    for (const f of constraints.forbidden_actions ?? []) constraintChips.push(`禁止：${f}`);
  }
  const budget = snapshot?.budget;
  const used = state.budgetUsed;
  const creditsUsed = used.credits_used;
  const stepsUsed = used.steps_used ?? progress.done;

  const planColumn = (
    <div className="space-y-3">
      <div className="flex gap-2" role="tablist" aria-label="计划与协作视图切换">
        <Button size="sm" variant={leftTab === 'plan' ? 'default' : 'outline'} onClick={() => setLeftTab('plan')} aria-pressed={leftTab === 'plan'}>规划图</Button>
        <Button size="sm" variant={leftTab === 'actual' ? 'default' : 'outline'} onClick={() => setLeftTab('actual')} aria-pressed={leftTab === 'actual'}>实际运行图</Button>
      </div>
      {leftTab === 'plan' ? (
        <PlanView
          plan={snapshot?.plan ?? null}
          stepStates={state.steps}
          editable={planEditable}
          confirming={confirming}
          conflict={planConflict}
          onConfirm={(plan) => void handleConfirmPlan(plan)}
          onRefresh={refreshAll}
        />
      ) : (
        <CollaborationGraph delegations={state.delegations} handoffs={state.handoffs} currentRole={state.currentRole} />
      )}
      <div className="rounded-lg border p-3 text-sm">
        <p className="font-medium">协作状态</p>
        <p className="mt-1 text-muted-foreground">当前角色：{roleLabel(state.currentRole ?? snapshot?.current_role)}</p>
        <p className="text-muted-foreground">当前步骤：{snapshot?.current_step || '—'}</p>
        {state.blockingReason && <p className="mt-1 text-amber-700">阻塞原因：{state.blockingReason}</p>}
        {snapshot?.stop_reason && <p className="mt-1 text-muted-foreground">停止原因：{snapshot.stop_reason}</p>}
      </div>
    </div>
  );

  const timelineColumn = (
    <RunTimeline
      events={state.events}
      toolCalls={state.toolCalls}
      modelWaitSince={state.modelWaitSince}
      active={active}
      replanNotes={state.replanNotes}
    />
  );

  const evidenceColumn = (
    <div className="space-y-4">
      <EvidencePanel
        evidence={state.evidence}
        total={state.evidenceTotal}
        loading={evidenceLoading}
        onLoadMore={() => void loadEvidence(false)}
        onRefresh={() => void loadEvidence(true)}
      />
      {state.criticNotes.length > 0 && (
        <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-sm">
          <p className="flex items-center gap-1.5 font-medium text-amber-800"><ShieldAlert className="h-4 w-4" />审查质疑</p>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-amber-900/80">
            {state.criticNotes.map((n, i) => <li key={i}>{n}</li>)}
          </ul>
        </div>
      )}
    </div>
  );

  const resultsColumn = (
    <div className="space-y-4">
      {allPendingApprovals.length > 0 && (
        <div className="space-y-3">
          <p className="flex items-center gap-2 text-sm font-medium"><ShieldAlert className="h-4 w-4 text-amber-600" />待批准动作 {allPendingApprovals.length}</p>
          {allPendingApprovals.map((approval) => (
            <ActionApprovalCard
              key={approval.approval_id}
              approval={approval}
              onDecided={() => refreshAll()}
              onRefresh={refreshAll}
            />
          ))}
        </div>
      )}
      {state.artifacts.length ? (
        state.artifacts.map((artifact) => (
          <Card key={`${artifact.artifact_id}@${artifact.version}`}>
            <CardContent className="p-4">
              <ArtifactPreview
                artifact={artifact}
                versions={state.artifacts.filter((a) => a.artifact_id === artifact.artifact_id)}
                evidenceById={evidenceById}
              />
            </CardContent>
          </Card>
        ))
      ) : (
        <EmptyState title="暂无成果" description="成果生成后会出现在这里，可完整预览、对比版本并下载；未批准的草稿不会对外执行。" compact />
      )}
    </div>
  );

  return (
    <div className="page-shell space-y-4">
      <div className="sr-only" aria-live="polite">{announceText}</div>

      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex flex-wrap items-start gap-3">
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-2 text-base font-semibold"><Bot className="h-5 w-5 shrink-0" /><span className="min-w-0">{goal}</span></p>
              <p className="mt-1.5 flex flex-wrap items-center gap-1.5">
                {snapshot && (
                  <FourStatusBadges
                    runStatus={snapshot.run_status}
                    resultQuality={snapshot.result_quality}
                    approvalStatus={snapshot.approval_status}
                    executionStatus={snapshot.execution_status}
                  />
                )}
                {snapshot?.domain && <Badge variant="secondary">{domainLabel(snapshot.domain)}</Badge>}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {canPause && <Button size="sm" variant="outline" disabled={busyCommand === 'pause'} onClick={() => void runCommand('pause')}><Pause /> 暂停</Button>}
              {canResume && <Button size="sm" disabled={busyCommand === 'resume'} onClick={() => void runCommand('resume')}><Play /> 继续</Button>}
              {canRetry && <Button size="sm" disabled={busyCommand === 'retry'} onClick={() => void runCommand('retry')}><RefreshCw /> 重新执行</Button>}
              {canCancel && <Button size="sm" variant="destructive" disabled={busyCommand === 'cancel'} onClick={() => void runCommand('cancel')}><Square /> 取消</Button>}
              <Button size="sm" variant="ghost" onClick={refreshAll}><RefreshCw /> 刷新</Button>
            </div>
          </div>

          <div className="grid gap-3 md:grid-cols-3">
            <div className="rounded-lg border p-3">
              <p className="flex items-center gap-1.5 text-sm font-medium"><Footprints className="h-4 w-4" />步骤进度</p>
              <p className="mt-1 text-sm text-muted-foreground">
                已完成 {progress.done} / {progress.total} 个已知步骤{progress.failed ? ` · 失败 ${progress.failed}` : ''}
              </p>
              <Progress value={progress.total ? (progress.done / progress.total) * 100 : 0} className="mt-2" aria-label={`已完成 ${progress.done} / ${progress.total} 个已知步骤`} />
              <p className="mt-1 text-[11px] text-muted-foreground">按真实完成步骤计数；重规划会更新总步数并说明原因。</p>
            </div>
            <div className="rounded-lg border p-3">
              <p className="flex items-center gap-1.5 text-sm font-medium"><Coins className="h-4 w-4" />预算</p>
              <p className="mt-1 text-sm text-muted-foreground">
                步数 {stepsUsed} / {budget?.max_steps ?? '—'} · credits {creditsUsed == null ? '不可得' : creditsUsed} / {budget?.max_credits ?? '—'}
              </p>
              <Progress value={budget?.max_steps ? Math.min(100, (stepsUsed / budget.max_steps) * 100) : 0} className="mt-2" aria-label="步数预算使用" />
              <p className="mt-1 flex items-center gap-1 text-[11px] text-muted-foreground"><Timer className="h-3 w-3" />墙钟上限 {budget?.max_wall_seconds ?? '—'} 秒；credits 不可得时不按 0 计算。</p>
            </div>
            <div className="rounded-lg border p-3">
              <p className="text-sm font-medium">模型与连接</p>
              <p className="mt-1 text-sm text-muted-foreground">
                {executionModeLabel(snapshot?.config_snapshot.execution_mode)}
                {snapshot?.config_snapshot.model ? ` · ${snapshot.config_snapshot.model}` : ''}
                {snapshot?.config_snapshot.provider ? ` · ${snapshot.config_snapshot.provider}` : ''}
              </p>
              <p className={`mt-1 text-xs ${connectionState === 'connected' ? 'text-emerald-700' : 'text-amber-700'}`} role="status">
                {RUN_CONNECTION_TEXT[connectionState]}
              </p>
              {constraintChips.length > 0 && (
                <p className="mt-1 flex flex-wrap gap-1">{constraintChips.map((c) => <Badge key={c} variant="outline" className="text-[11px]">{c}</Badge>)}</p>
              )}
            </div>
          </div>
        </CardContent>
      </Card>

      {runStatus === 'waiting_input' && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm" role="alert">
          <p className="font-medium text-amber-900">需要你补充信息后才能继续</p>
          <p className="mt-1 leading-6 text-amber-900/80">{state.clarificationQuestion || state.blockingReason || 'Agent 缺少关键条件，请在下方补充。'}</p>
        </div>
      )}

      {/* 桌面三栏 */}
      <div className="hidden gap-4 lg:grid lg:grid-cols-[340px_minmax(0,1fr)_380px]">
        <Card><CardHeader className="pb-3"><CardTitle className="text-[15px]">计划与协作</CardTitle></CardHeader><CardContent>{planColumn}</CardContent></Card>
        <Card><CardHeader className="pb-3"><CardTitle className="text-[15px]">实时执行</CardTitle></CardHeader><CardContent>{timelineColumn}</CardContent></Card>
        <Card><CardHeader className="pb-3"><CardTitle className="text-[15px]">证据与结果</CardTitle></CardHeader><CardContent className="space-y-4">{evidenceColumn}{resultsColumn}</CardContent></Card>
      </div>

      {/* 移动端分区 Tab */}
      <div className="lg:hidden">
        <Tabs defaultValue="process">
          <TabsList className="w-full" aria-label="运行现场分区">
            <TabsTrigger value="process" className="flex-1">过程</TabsTrigger>
            <TabsTrigger value="plan" className="flex-1">计划</TabsTrigger>
            <TabsTrigger value="evidence" className="flex-1">证据</TabsTrigger>
            <TabsTrigger value="results" className="flex-1">结果{allPendingApprovals.length ? `（待批 ${allPendingApprovals.length}）` : ''}</TabsTrigger>
          </TabsList>
          <TabsContent value="process">{timelineColumn}</TabsContent>
          <TabsContent value="plan">{planColumn}</TabsContent>
          <TabsContent value="evidence">{evidenceColumn}</TabsContent>
          <TabsContent value="results">{resultsColumn}</TabsContent>
        </Tabs>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-[15px]"><MessageSquare className="h-4 w-4" />补充约束 / 回复澄清</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {task && task.messages.length > 0 && (
            <ul className="space-y-1.5">
              {task.messages.slice(-4).map((m, i) => (
                <li key={m.message_id ?? i} className="rounded-md border px-2.5 py-1.5 text-sm">
                  <span className="text-xs text-muted-foreground">{m.role === 'user' ? '你' : 'Agent'}{m.version ? ` · v${m.version}` : ''}：</span>{m.text}
                </li>
              ))}
            </ul>
          )}
          <Textarea
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            rows={3}
            placeholder={runStatus === 'waiting_input' ? '回复上面的澄清问题…' : '补充条件、纠正范围，或追加要求…'}
            aria-label="补充约束或回复澄清"
          />
          {messageNote && <p className="text-sm text-emerald-700" role="status">{messageNote}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" disabled={!message.trim() || sending || !taskId} onClick={() => void sendMessage()}>
              {sending ? <Loader2 className="animate-spin" /> : <Send />} 发送补充
            </Button>
            <span className="text-xs text-muted-foreground">补充形成新消息版本，只影响后续步骤；影响计划时会先预览变更。</span>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
