// item-to-parts.ts：PG 事件 → 工作台视图模型的核心薄层（P1d 映射核心）。
// 口径：方案 §1.3 类型映射表 + §1.7 delegate_* 双通道 + §1.6 心跳。
// 纪律：未知 type 忽略不崩溃；事件到达即渲染（reducer 纯函数，无节流/防抖）；
// item/completed 为权威终态，delta 只做渐进呈现（研究 §7.4）。
import type { Block, DelegateState, PgEvent, PlanStep, RunState } from './types';

export function createRunState(runId: string, threadKey: string): RunState {
  return {
    runId,
    threadKey,
    status: 'idle',
    blocks: [],
    plan: null,
    planText: '',
    tokenUsage: null,
    heartbeat: null,
    artifacts: [],
    evidence: [],
    metrics: { eventCount: 0, maxSilenceMs: 0, lastOffsetMs: 0, heartbeatCount: 0 },
    lastSeq: 0,
    seenSeqs: new Set(),
  };
}

const asObj = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
const asStr = (v: unknown): string => (typeof v === 'string' ? v : '');
const asNum = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined);

function offsetOf(state: RunState, ev: PgEvent): number {
  if (typeof ev.offset_ms === 'number') return ev.offset_ms;
  if (typeof ev.ts_ms === 'number') {
    const base = state.metrics.startedOffsetMs;
    return base === undefined ? ev.ts_ms : ev.ts_ms - base + (state.metrics.lastOffsetMs ? 0 : 0);
  }
  return state.metrics.lastOffsetMs;
}

function upsertBlock(blocks: Block[], next: Block): Block[] {
  const i = blocks.findIndex((b) => b.id === next.id);
  if (i < 0) return [...blocks, next];
  const copy = blocks.slice();
  copy[i] = next;
  return copy;
}

function getBlock<T extends Block['kind']>(blocks: Block[], id: string, kind: T): Extract<Block, { kind: T }> | undefined {
  const b = blocks.find((x) => x.id === id);
  return b && b.kind === kind ? (b as Extract<Block, { kind: T }>) : undefined;
}

function activeDelegateTool(blocks: Block[]): Extract<Block, { kind: 'tool' }> | undefined {
  for (let i = blocks.length - 1; i >= 0; i--) {
    const b = blocks[i];
    if (b.kind === 'tool' && b.toolName === 'delegate_qoder') return b;
  }
  return undefined;
}

function withDelegate(block: Extract<Block, { kind: 'tool' }>, fn: (d: DelegateState) => DelegateState): Block {
  const base: DelegateState = block.delegate ?? { commentaries: [], tools: [], plan: [], completed: false };
  return { ...block, delegate: fn({ ...base, commentaries: [...base.commentaries], tools: [...base.tools], plan: [...base.plan] }) };
}

function normalizeSteps(raw: unknown): PlanStep[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((s) => {
    const o = asObj(s);
    const status = asStr(o.status);
    return {
      step: asStr(o.step) || asStr(o.title),
      status: (status === 'in_progress' ? 'inProgress' : status === 'completed' ? 'completed' : status === 'inProgress' ? 'inProgress' : 'pending') as PlanStep['status'],
    };
  }).filter((s) => s.step);
}

const CONTENT_TYPES = new Set(['reasoning_delta', 'message_delta', 'plan_updated', 'item_started', 'delegate_commentary', 'host_heartbeat']);

/** 应用一条 PG 事件，返回新状态（不可变更新）。未知 type 原样返回（仅计数）。 */
export function applyEvent(prev: RunState, ev: PgEvent): RunState {
  if (prev.seenSeqs.has(ev.seq)) return prev;
  const seenSeqs = new Set(prev.seenSeqs);
  seenSeqs.add(ev.seq);
  const p = asObj(ev.payload);
  const offset = offsetOf(prev, ev);
  const metrics = { ...prev.metrics };
  metrics.eventCount += 1;
  if (metrics.startedOffsetMs === undefined && ev.type === 'turn_started') metrics.startedOffsetMs = offset;
  if (metrics.startedOffsetMs !== undefined) {
    const silence = offset - metrics.lastOffsetMs;
    if (metrics.eventCount > 1 && silence > metrics.maxSilenceMs) metrics.maxSilenceMs = silence;
  }
  metrics.lastOffsetMs = Math.max(metrics.lastOffsetMs, offset);
  if (metrics.firstContentOffsetMs === undefined && CONTENT_TYPES.has(ev.type)) {
    metrics.firstContentOffsetMs = metrics.startedOffsetMs !== undefined ? offset - metrics.startedOffsetMs : offset;
  }

  let state: RunState = { ...prev, seenSeqs, lastSeq: Math.max(prev.lastSeq, ev.seq), metrics };
  const item = asObj(p.item);
  const itemType = asStr(item.type);
  const itemId = asStr(item.id) || asStr(p.itemId);

  switch (ev.type) {
    case 'turn_started':
      state = { ...state, status: 'running' };
      break;
    case 'plan_updated':
      state = { ...state, plan: { explanation: asStr(p.explanation) || undefined, steps: normalizeSteps(p.plan) } };
      break;
    case 'plan_delta':
      state = { ...state, planText: state.planText + asStr(p.delta) };
      break;
    case 'item_started': {
      if (itemType === 'userMessage') {
        const content = Array.isArray(item.content) ? item.content : [];
        const text = content.map((c) => asStr(asObj(c).text)).join('');
        // 本地发送已乐观渲染同一条用户消息（applyUserMessage）：后端回声去重，避免双气泡
        const dupLocal = text && state.blocks.some((b) => b.kind === 'user' && b.text === text && b.id !== `user-${itemId}`);
        if (text && !dupLocal) state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'user', id: `user-${itemId}`, text }) };
      } else if (itemType === 'reasoning') {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'reasoning', id: `rs-${itemId}`, channel: 'codex', text: '', startedOffsetMs: offset, streaming: true }) };
      } else if (itemType === 'mcpToolCall' || itemType === 'dynamicToolCall') {
        const toolName = asStr(item.tool) || 'tool';
        state = {
          ...state,
          blocks: upsertBlock(state.blocks, {
            kind: 'tool', id: `tool-${itemId}`, toolName, server: asStr(item.server),
            args: asObj(item.arguments), status: 'running', resultText: '', startedOffsetMs: offset,
            delegate: toolName === 'delegate_qoder' ? { commentaries: [], tools: [], plan: [], completed: false } : undefined,
          }),
        };
      } else if (itemType === 'agentMessage') {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'text', id: `msg-${itemId}`, text: '', streaming: true }) };
      } else if (itemType === 'contextCompaction') {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `compact-${itemId}`, tone: 'info', text: '上下文已压缩，继续执行' }) };
      } else if (itemType === 'webSearch') {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'tool', id: `tool-${itemId}`, toolName: 'web_search', server: '', args: { query: asStr(item.query) }, status: 'running', resultText: '', startedOffsetMs: offset }) };
      } else if (itemType === 'fileChange') {
        const changes = Array.isArray(item.changes) ? item.changes : [];
        const summary = changes.map((c) => `${asStr(asObj(c).kind)} ${asStr(asObj(c).path)}`).join('\n');
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'tool', id: `tool-${itemId}`, toolName: 'file_change', server: '', args: { changes: summary }, status: 'running', resultText: summary, startedOffsetMs: offset }) };
      } else if (itemType === 'commandExecution') {
        // 剥离集下不应出现；出现即告警呈现（不执行、不美化）
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `cmd-${itemId}`, tone: 'warn', text: '引擎尝试执行命令，已按安全策略拦截（电商场景不开放命令执行）' }) };
      }
      break;
    }
    case 'reasoning_delta': {
      const id = `rs-${itemId}`;
      const existing = getBlock(state.blocks, id, 'reasoning');
      const delta = asStr(p.delta);
      if (existing) {
        state = { ...state, blocks: upsertBlock(state.blocks, { ...existing, text: existing.text + delta, streaming: true }) };
      } else if (delta) {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'reasoning', id, channel: 'codex', text: delta, startedOffsetMs: offset, streaming: true }) };
      }
      break;
    }
    case 'message_delta': {
      const id = `msg-${itemId}`;
      const existing = getBlock(state.blocks, id, 'text');
      const delta = asStr(p.delta);
      if (existing) state = { ...state, blocks: upsertBlock(state.blocks, { ...existing, text: existing.text + delta, streaming: true }) };
      else if (delta) state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'text', id, text: delta, streaming: true }) };
      break;
    }
    case 'tool_progress': {
      const tool = activeDelegateTool(state.blocks) ?? [...state.blocks].reverse().find((b): b is Extract<Block, { kind: 'tool' }> => b.kind === 'tool' && b.status === 'running');
      if (tool) state = { ...state, blocks: upsertBlock(state.blocks, { ...tool, progressText: asStr(p.message) || asStr(p.progress) || tool.progressText }) };
      break;
    }
    case 'item_completed': {
      if (itemType === 'reasoning') {
        const id = `rs-${itemId}`;
        const existing = getBlock(state.blocks, id, 'reasoning');
        const summary = Array.isArray(item.summary)
          ? item.summary.map((s) => (typeof s === 'string' ? s : asStr(asObj(s).text))).filter(Boolean).join('\n')
          : asStr(item.summary);
        const text = summary || existing?.text || '';
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'reasoning', id, channel: 'codex', text, startedOffsetMs: existing?.startedOffsetMs ?? offset, completedOffsetMs: offset, streaming: false }) };
      } else if (itemType === 'mcpToolCall' || itemType === 'dynamicToolCall' || itemType === 'webSearch') {
        const id = `tool-${itemId}`;
        const existing = getBlock(state.blocks, id, 'tool');
        const failed = asStr(item.status) === 'failed' || Boolean(item.error);
        const resultText = asStr(item.result_preview) || (item.result !== undefined ? safeStringify(item.result) : existing?.resultText ?? '');
        state = {
          ...state,
          blocks: upsertBlock(state.blocks, {
            kind: 'tool', id, toolName: asStr(item.tool) || existing?.toolName || 'tool',
            server: asStr(item.server) || existing?.server || '', args: existing?.args ?? asObj(item.arguments),
            status: failed ? 'failed' : 'completed', resultText, durationMs: asNum(item.durationMs),
            startedOffsetMs: existing?.startedOffsetMs ?? offset, delegate: existing?.delegate,
          }),
        };
      } else if (itemType === 'agentMessage') {
        const id = `msg-${itemId}`;
        const existing = getBlock(state.blocks, id, 'text');
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'text', id, text: asStr(item.text) || existing?.text || '', streaming: false }) };
      }
      break;
    }
    case 'delegate_commentary': {
      const tool = activeDelegateTool(state.blocks);
      if (tool) {
        state = { ...state, blocks: upsertBlock(state.blocks, withDelegate(tool, (d) => { d.commentaries.push({ text: asStr(p.text), turn: asNum(p.qoder_turn), seq: ev.seq }); return d; })) };
      }
      break;
    }
    case 'delegate_tool_started': {
      const tool = activeDelegateTool(state.blocks);
      if (tool) {
        const planSteps = normalizeSteps(p.plan_steps);
        state = {
          ...state,
          blocks: upsertBlock(state.blocks, withDelegate(tool, (d) => {
            d.tools.push({ toolName: asStr(p.tool_name), argsSummary: asStr(p.args_summary), status: 'running', evidenceRefs: [], startedSeq: ev.seq });
            if (planSteps.length) d.plan = planSteps;
            return d;
          })),
        };
      }
      break;
    }
    case 'delegate_tool_completed': {
      const tool = activeDelegateTool(state.blocks);
      if (tool) {
        const name = asStr(p.tool_name);
        const refs = Array.isArray(p.evidence_refs) ? p.evidence_refs.map((r) => asStr(r)).filter(Boolean) : [];
        state = {
          ...state,
          blocks: upsertBlock(state.blocks, withDelegate(tool, (d) => {
            const idx = [...d.tools].map((t, i) => ({ t, i })).filter(({ t }) => t.toolName === name && t.status === 'running').pop()?.i;
            if (idx !== undefined) {
              d.tools[idx] = { ...d.tools[idx], status: asStr(p.status) === 'failed' ? 'failed' : 'completed', evidenceRefs: refs };
            }
            return d;
          })),
        };
      }
      break;
    }
    case 'delegate_turn_boundary': {
      const tool = activeDelegateTool(state.blocks);
      if (tool) state = { ...state, blocks: upsertBlock(state.blocks, withDelegate(tool, (d) => { d.turns = asNum(p.qoder_turn) ?? d.turns; return d; })) };
      break;
    }
    case 'delegate_completed': {
      const tool = activeDelegateTool(state.blocks);
      const credits = asNum(p.total_credits);
      if (tool) state = { ...state, blocks: upsertBlock(state.blocks, withDelegate(tool, (d) => { d.completed = true; d.credits = credits; d.turns = asNum(p.num_turns) ?? d.turns; return d; })) };
      state = { ...state, credits: credits ?? state.credits };
      break;
    }
    case 'host_heartbeat': {
      metrics.heartbeatCount += 1;
      const waited = asNum(p.waited_s);
      state = {
        ...state,
        metrics,
        heartbeat: {
          phase: asStr(p.phase) || '委托执行中',
          activeTool: asStr(p.active_tool) || undefined,
          waitedS: waited ?? (state.metrics.startedOffsetMs !== undefined ? Math.round((offset - state.metrics.startedOffsetMs) / 1000) : undefined),
          lastSeq: ev.seq,
        },
      };
      break;
    }
    case 'token_usage': {
      const tu = asObj(p.tokenUsage);
      const total = asObj(tu.total);
      state = {
        ...state,
        tokenUsage: {
          totalTokens: asNum(total.totalTokens) ?? 0,
          inputTokens: asNum(total.inputTokens) ?? 0,
          outputTokens: asNum(total.outputTokens) ?? 0,
          reasoningTokens: asNum(total.reasoningOutputTokens) ?? 0,
          contextWindow: asNum(tu.modelContextWindow),
        },
      };
      break;
    }
    case 'approval_requested': {
      // P1a 实际 payload：approval_id/artifact_id/artifact_hash/artifact_version/
      // artifact_summary/kind(draft_publish|write_proposal|mcp_elicitation)/tool/risk_level，
      // elicitation 另带 message。草稿审批在 turn_completed 之后落库，状态须能从
      // completed 转入 waiting_approval（终态 interrupted/failed 不回退）。
      const approvalId = asStr(p.approval_id) || `approval-${ev.seq}`;
      const kind = asStr(p.kind) || 'generic';
      const title = asStr(p.title)
        || (kind === 'draft_publish' ? '草稿发布审批'
          : kind === 'write_proposal' ? '写动作审批'
          : kind === 'mcp_elicitation' ? '工具执行放行' : '需要你的批准');
      state = {
        ...state,
        status: state.status === 'interrupted' || state.status === 'failed' ? state.status : 'waiting_approval',
        blocks: upsertBlock(state.blocks, {
          kind: 'approval', id: `ap-${approvalId}`, approvalId,
          approvalKind: kind,
          title,
          message: asStr(p.message) || asStr(p.artifact_summary) || undefined,
          artifactId: asStr(p.artifact_id) || undefined,
          artifactKind: asStr(p.artifact_kind) || kind,
          artifactStatus: asStr(p.artifact_status) || (kind === 'mcp_elicitation' ? undefined : 'draft_awaiting_approval'),
          evidenceRefs: Array.isArray(p.evidence_refs) ? p.evidence_refs.map((r) => asStr(r)).filter(Boolean) : [],
          p0Decision: asStr(p.p0_decision) || undefined,
        }),
      };
      break;
    }
    case 'conclusion.emitted': {
      // P1a 结论事件：agentMessage 已有正文时以其为准；无正文时用结论首条 claim 兜底呈现，
      // 保证终态必有可用结论（完整草稿在成果抽屉）。
      const hasText = state.blocks.some((b) => b.kind === 'text' && b.text.trim());
      if (!hasText) {
        const claims = Array.isArray(p.claims) ? p.claims : [];
        const first = claims.length ? asStr(asObj(claims[0]).text) : '';
        const text = first || asStr(p.verdict);
        if (text) state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'text', id: `conclusion-${ev.seq}`, text, streaming: false }) };
      }
      if (asStr(p.status) === 'awaiting_approval' && state.status !== 'interrupted' && state.status !== 'failed') {
        state = { ...state, status: 'waiting_approval' };
      }
      break;
    }
    case 'run.completed':
    case 'run.failed':
    case 'run.interrupted': {
      // 底座终态事件（草稿审批决定后由后端推进）：校准前端终态呈现。
      const next: RunState['status'] = ev.type === 'run.completed' ? 'completed' : ev.type === 'run.failed' ? 'failed' : 'interrupted';
      const hasPendingApproval = state.blocks.some((b) => b.kind === 'approval' && !b.decision);
      state = { ...state, status: next === 'completed' && hasPendingApproval ? 'waiting_approval' : next, heartbeat: null };
      break;
    }
    case 'approval_decided': {
      const approvalId = asStr(p.approval_id);
      const existing = getBlock(state.blocks, `ap-${approvalId}`, 'approval');
      if (existing) {
        state = {
          ...state,
          status: state.status === 'waiting_approval' ? 'running' : state.status,
          blocks: upsertBlock(state.blocks, { ...existing, decision: asStr(p.decision), decisionNote: asStr(p.note) || undefined }),
        };
      }
      break;
    }
    case 'memory.recalled': {
      // M1 记忆注入可见：条数 + 条目摘要（友好文案，零裸 JSON）；
      // 零条诚实标注不伪造注入。记忆为上下文非证据。
      const count = asNum(p.count) ?? 0;
      const summary = asStr(p.summary);
      const text = count > 0
        ? `已引用商家记忆 ${count} 条（上下文，非证据）${summary ? `：${summary}` : ''}`
        : '暂无商家记忆，本轮无记忆注入';
      state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `mem-recall-${ev.seq}`, tone: 'info', text }) };
      break;
    }
    case 'memory.sedimented': {
      const summary = asStr(p.summary);
      if (summary) {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `mem-sediment-${ev.seq}`, tone: 'info', text: `记忆沉淀：${summary}` }) };
      }
      break;
    }
    case 'memory.conflict':
      state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `mem-conflict-${ev.seq}`, tone: 'warn', text: '记忆冲突已识别，按最新事实处理' }) };
      break;
    case 'gap_recovered':
      state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `gap-${ev.seq}`, tone: 'gap', text: '连接已恢复，缺口事件已补齐' }) };
      break;
    case 'engine_warning': {
      const msg = asStr(p.message) || asStr(p.summary);
      if (msg && !msg.includes('deprecated')) {
        state = { ...state, blocks: upsertBlock(state.blocks, { kind: 'notice', id: `warn-${ev.seq}`, tone: 'warn', text: '引擎提示：部分配置已更新，不影响本次运行' }) };
      }
      break;
    }
    case 'engine_error':
      state = {
        ...state, status: 'failed', errorText: '引擎运行出错，本轮已停止。你可以重新发送问题重试。',
        blocks: upsertBlock(state.blocks, { kind: 'notice', id: `err-${ev.seq}`, tone: 'error', text: '引擎运行出错，本轮已停止。你可以重新发送问题重试。' }),
      };
      break;
    case 'turn_completed': {
      const turn = asObj(p.turn);
      const tStatus = asStr(turn.status) || asStr(p.status);
      const hasPendingApproval = state.blocks.some((b) => b.kind === 'approval' && !b.decision);
      // 后端口径：中断但有待批草稿 → waiting_approval（interrupted_with_draft）
      const next: RunState['status'] = tStatus === 'failed' ? 'failed' : hasPendingApproval ? 'waiting_approval' : tStatus === 'interrupted' ? 'interrupted' : 'completed';
      state = { ...state, status: next, metrics: { ...state.metrics, endedOffsetMs: offset }, heartbeat: null };
      break;
    }
    case 'turn_diff': {
      const diff = asStr(p.diff);
      if (diff) state = { ...state, diffText: diff };
      break;
    }
    default:
      // unknown_passthrough / 未知 type：忽略渲染，不崩溃（§1.3）
      break;
  }
  return state;
}

function safeStringify(v: unknown): string {
  try {
    const s = typeof v === 'string' ? v : JSON.stringify(v);
    return s.length > 700 ? `${s.slice(0, 700)}…` : s;
  } catch {
    return '';
  }
}

/** 本地动作：steer 注入（用户补充指令在 turn 边界进入流）。 */
export function applySteerInjection(prev: RunState, text: string, seqHint: number): RunState {
  return {
    ...prev,
    blocks: [
      ...prev.blocks,
      { kind: 'user', id: `steer-${seqHint}`, text, steer: true },
      { kind: 'notice', id: `steer-note-${seqHint}`, tone: 'info', text: '补充指令已注入当前运行' },
    ],
  };
}

/** 本地动作：interrupt 终态。 */
export function applyInterrupt(prev: RunState): RunState {
  return {
    ...prev,
    status: 'interrupted',
    heartbeat: null,
    blocks: [...prev.blocks, { kind: 'notice', id: `interrupt-${Date.now()}`, tone: 'info', text: '已中断本轮运行' }],
  };
}

/** 本地动作：新一轮用户发问（live/回放新线程）。 */
export function applyUserMessage(prev: RunState, text: string): RunState {
  return {
    ...prev,
    status: 'running',
    blocks: [...prev.blocks, { kind: 'user', id: `user-local-${Date.now()}`, text }],
  };
}
