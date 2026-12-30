// Codex 工作台（P1d）类型层：PG 事件形状（方案 §1.3/§1.6/§1.7）与视图模型。
// 事件 type 与 P1a 事件映射器对齐；未知 type 一律忽略不崩溃（§1.3 容错口径）。

export type PgEventType =
  | 'turn_started'
  | 'plan_updated'
  | 'item_started'
  | 'item_completed'
  | 'message_delta'
  | 'reasoning_delta'
  | 'plan_delta'
  | 'tool_progress'
  | 'token_usage'
  | 'turn_diff'
  | 'turn_completed'
  | 'engine_error'
  | 'engine_warning'
  | 'host_heartbeat'
  | 'delegate_commentary'
  | 'delegate_tool_started'
  | 'delegate_tool_completed'
  | 'delegate_turn_boundary'
  | 'delegate_completed'
  | 'gap_recovered'
  | 'approval_requested'
  | 'approval_decided'
  | 'conclusion.emitted'
  | 'run.completed'
  | 'run.failed'
  | 'run.interrupted'
  | 'thread_started'
  | 'delegate_guardrail_tripped'
  | 'unknown_passthrough';

export interface PgEvent {
  run_id: string;
  seq: number;
  type: string;
  ts_ms?: number;
  offset_ms?: number;
  payload: Record<string, unknown>;
}

export type RunStatus = 'idle' | 'running' | 'waiting_approval' | 'completed' | 'interrupted' | 'failed';

export interface PlanStep {
  step: string;
  status: 'pending' | 'inProgress' | 'completed' | 'in_progress';
}

export interface DelegateToolState {
  toolName: string;
  argsSummary: string;
  status: 'running' | 'completed' | 'failed' | 'denied';
  evidenceRefs: string[];
  startedSeq: number;
}

export interface DelegateState {
  commentaries: { text: string; turn?: number; seq: number }[];
  tools: DelegateToolState[];
  plan: PlanStep[];
  credits?: number;
  turns?: number;
  completed: boolean;
}

export type Block =
  | { kind: 'user'; id: string; text: string; steer?: boolean }
  | { kind: 'reasoning'; id: string; channel: 'codex' | 'delegate'; text: string; startedOffsetMs: number; completedOffsetMs?: number; streaming: boolean }
  | { kind: 'tool'; id: string; toolName: string; server: string; args: Record<string, unknown>; status: 'running' | 'completed' | 'failed'; resultText: string; durationMs?: number; startedOffsetMs: number; delegate?: DelegateState; progressText?: string }
  | { kind: 'text'; id: string; text: string; streaming: boolean }
  | { kind: 'approval'; id: string; approvalId: string; approvalKind: string; title: string; message?: string; artifactId?: string; artifactKind?: string; artifactStatus?: string; evidenceRefs: string[]; decision?: string; decisionNote?: string; p0Decision?: string }
  | { kind: 'notice'; id: string; tone: 'info' | 'warn' | 'error' | 'gap'; text: string };

export interface EvidenceItem {
  id: string;
  source: string;
  data_time: string;
  content_hash: string;
}

export interface ArtifactItem {
  id: string;
  kind: string;
  status: string;
  title?: string;
  conclusion?: string;
  conclusionDetail?: string;
  content?: unknown;
}

export interface RunState {
  runId: string;
  threadKey: string;
  status: RunStatus;
  blocks: Block[];
  plan: { explanation?: string; steps: PlanStep[] } | null;
  planText: string;
  tokenUsage: { totalTokens: number; inputTokens: number; outputTokens: number; reasoningTokens: number; contextWindow?: number } | null;
  credits?: number;
  heartbeat: { phase: string; activeTool?: string; waitedS?: number; lastSeq: number } | null;
  artifacts: ArtifactItem[];
  evidence: EvidenceItem[];
  metrics: {
    eventCount: number;
    firstContentOffsetMs?: number;
    maxSilenceMs: number;
    startedOffsetMs?: number;
    endedOffsetMs?: number;
    lastOffsetMs: number;
    heartbeatCount: number;
  };
  lastSeq: number;
  seenSeqs: Set<number>;
  errorText?: string;
  diffText?: string;
}

export interface ThreadInfo {
  key: string;
  runId: string;
  title: string;
  domain: string | null;
  status: RunStatus;
  credits?: number;
  durationS?: number;
  pinned?: boolean;
  source: 'replay' | 'live' | 'local';
  caseId?: string;
}

export interface ReplayFixture {
  case: string;
  run_id: string;
  thread_id: string;
  title: string;
  domain: string | null;
  user_text: string;
  terminal_state: string;
  total_s: number;
  first_content_s: number;
  max_silence_effective_s: number;
  heartbeat_count: number;
  notification_count: number;
  credits: number;
  final_text: string;
  evidence: EvidenceItem[];
  drafts: ArtifactItem[];
  token_usage: { total?: { totalTokens: number; inputTokens: number; outputTokens: number; reasoningOutputTokens: number }; modelContextWindow?: number } | null;
  source_files: string[];
  events: PgEvent[];
}
