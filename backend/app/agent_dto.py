# Agent-first 平台统一契约：Task/Run DTO、四类状态、事件与计划协议。
# 依据 docs/agent-first-platform-technical-proposal.md §6.1/§6.3/§7/§9。
# 本模块只定义契约与纯校验，不含执行逻辑；执行在 agent_coordinator /
# agent_supervisor，持久化在 agent_run_store，事件在 agent_events。
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class RunStatus(str, Enum):
    queued = "queued"
    planning = "planning"
    running = "running"
    waiting_input = "waiting_input"
    waiting_approval = "waiting_approval"
    pausing = "pausing"
    paused = "paused"
    cancelling = "cancelling"
    cancelled = "cancelled"
    completed = "completed"
    failed = "failed"
    interrupted = "interrupted"


class ResultQuality(str, Enum):
    # 终态质量两档制（evidence-gate-downgrade）：证据缺项只降级为
    # partial 并以缺口节+置信度等级呈现，不再有 insufficient_evidence
    # 终态。not_applicable 供非结论类运行（取消/纯执行）使用。
    verified = "verified"
    partial = "partial"
    not_applicable = "not_applicable"


class ClaimLevel(str, Enum):
    """结论主张置信度三级（确定性规则判定，非模型自报）。"""
    high = "high"
    medium = "medium"
    low = "low"


class ApprovalStatus(str, Enum):
    not_required = "not_required"
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    expired = "expired"


class ExecutionStatus(str, Enum):
    not_requested = "not_requested"
    pending = "pending"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    unknown = "unknown"


# 状态机合法迁移（方案 §7.1）。终态：cancelled/completed/failed。
RUN_TRANSITIONS: dict[RunStatus, set[RunStatus]] = {
    RunStatus.queued: {RunStatus.planning, RunStatus.cancelling, RunStatus.failed},
    RunStatus.planning: {
        RunStatus.waiting_input, RunStatus.running, RunStatus.cancelling,
        RunStatus.failed, RunStatus.completed,
    },
    RunStatus.waiting_input: {
        RunStatus.planning, RunStatus.cancelling, RunStatus.failed,
    },
    RunStatus.running: {
        RunStatus.waiting_input, RunStatus.waiting_approval, RunStatus.pausing,
        RunStatus.cancelling, RunStatus.completed, RunStatus.failed,
        RunStatus.interrupted, RunStatus.planning,
    },
    RunStatus.waiting_approval: {
        RunStatus.running, RunStatus.planning, RunStatus.cancelling,
        RunStatus.failed,
    },
    RunStatus.pausing: {RunStatus.paused, RunStatus.cancelling, RunStatus.failed},
    RunStatus.paused: {RunStatus.running, RunStatus.cancelling, RunStatus.failed},
    RunStatus.cancelling: {RunStatus.cancelled, RunStatus.failed},
    RunStatus.interrupted: {RunStatus.queued, RunStatus.cancelling, RunStatus.failed},
    RunStatus.cancelled: set(),
    RunStatus.completed: set(),
    RunStatus.failed: set(),
}

TERMINAL_RUN_STATUSES = {RunStatus.cancelled, RunStatus.completed, RunStatus.failed}


def can_transition(frm: RunStatus, to: RunStatus) -> bool:
    return to in RUN_TRANSITIONS.get(frm, set())


class SideEffect(str, Enum):
    read = "read"
    draft = "draft"
    commit = "commit"


class BudgetSpec(BaseModel):
    max_steps: int = Field(default=12, ge=1, le=200)
    max_wall_seconds: int = Field(default=300, ge=10, le=7200)
    # 模型驱动循环单 run 实测 credits 约 7-8（意图+多轮取证），
    # 默认预算按此校准；3.0 会使每个真实模型 run 都因预算降级
    max_credits: float = Field(default=12.0, ge=0, le=1000)
    max_tool_calls: int = Field(default=40, ge=1, le=500)


class TaskContext(BaseModel):
    domain: str = "general"
    shop_id: Optional[str] = None
    resource_ids: list[str] = Field(default_factory=list)
    time_range: Optional[dict[str, Any]] = None
    selection: Optional[dict[str, Any]] = None


class TaskConstraints(BaseModel):
    allow_external_send: bool = False
    allow_purchase: bool = False
    allow_listing: bool = False
    forbidden_actions: list[str] = Field(default_factory=list)
    llm_only: bool = False


# 触发源登记表（kernel-workflow-design §1.6 契约 1 / 差异 D10）：
# 建 Run 必须登记来源，未登记（None）或表外值一律不许建 Run。
# page=页面手动 / schedule=定时 / api=外部 API / ask_agent=问 Agent 抽屉 /
# loop_internal=链间交接（如热点日报点选热点交接选品链）。
TRIGGER_SOURCES = ("page", "schedule", "api", "ask_agent", "loop_internal")


class CreateTaskRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=8000)
    # 触发源登记（D10）：HTTP 建 Run 入口强制校验，见 agent_runs_router。
    trigger_source: Optional[str] = None
    # None=默认引擎（P1 验收后 codex）；model_loop 为显式回退开关。
    engine: Optional[str] = None
    # 审批模式 per_item|session|off（None=取持久化档位，默认逐项）
    approval_mode: Optional[str] = None
    context: TaskContext = Field(default_factory=TaskContext)
    constraints: TaskConstraints = Field(default_factory=TaskConstraints)
    budget: BudgetSpec = Field(default_factory=BudgetSpec)
    expected_artifacts: list[str] = Field(default_factory=list)
    suite_id: Optional[str] = None
    idempotency_key: Optional[str] = None


class CreateTaskResponse(BaseModel):
    task_id: str
    run_id: str
    status: RunStatus = RunStatus.queued
    version: int = 1
    next_action: str = "wait_for_plan"


class PlanStep(BaseModel):
    step_id: str
    title: str = ""
    agent_role: str
    depends_on: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    expected_output: str = ""
    required_evidence: list[str] = Field(default_factory=list)
    side_effect: SideEffect = SideEffect.read
    approval_required: bool = False
    resource_ids: list[str] = Field(default_factory=list)
    budget_allocation: Optional[dict[str, Any]] = None


class Plan(BaseModel):
    goal: str
    success_criteria: list[str] = Field(default_factory=list)
    scope: dict[str, Any] = Field(default_factory=dict)
    constraints: dict[str, Any] = Field(default_factory=dict)
    unknowns: list[str] = Field(default_factory=list)
    clarifications: list[str] = Field(default_factory=list)
    plan_version: int = 1
    steps: list[PlanStep] = Field(default_factory=list)

    @model_validator(mode="after")
    def _dag_acyclic(self) -> "Plan":
        ids = [s.step_id for s in self.steps]
        if len(ids) != len(set(ids)):
            raise ValueError("plan step_id duplicated")
        known = set(ids)
        for s in self.steps:
            for dep in s.depends_on:
                if dep not in known:
                    raise ValueError(f"step {s.step_id} depends on unknown {dep}")
        # Kahn 拓扑排序查环
        indeg = {i: 0 for i in ids}
        adj: dict[str, list[str]] = {i: [] for i in ids}
        for s in self.steps:
            for dep in s.depends_on:
                adj[dep].append(s.step_id)
                indeg[s.step_id] += 1
        queue = [i for i, d in indeg.items() if d == 0]
        seen = 0
        while queue:
            n = queue.pop()
            seen += 1
            for m in adj[n]:
                indeg[m] -= 1
                if indeg[m] == 0:
                    queue.append(m)
        if seen != len(ids):
            raise ValueError("plan DAG has a cycle")
        return self


class PlanConfirmRequest(BaseModel):
    expected_version: int
    plan: Optional[Plan] = None
    idempotency_key: Optional[str] = None


class RunCommand(str, Enum):
    pause = "pause"
    resume = "resume"
    cancel = "cancel"
    retry = "retry"


class CommandRequest(BaseModel):
    command: RunCommand
    expected_version: Optional[int] = None
    idempotency_key: Optional[str] = None
    reason: str = ""


class TaskMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    attachment_ids: list[str] = Field(default_factory=list)
    idempotency_key: Optional[str] = None


# ---------------------------------------------------------------- Codex 工作台
class CreateThreadRequest(CreateTaskRequest):
    """建线程 + 首轮（Thread=Task、Turn=Run；与 /api/agent/tasks 同口径）。"""
    title: Optional[str] = Field(default=None, max_length=200)


class CreateTurnRequest(BaseModel):
    """同线程新轮次：继承上一轮结论/成果引用进入计划上下文。

    前端 threadApi.postTurn 发送 message/text 别名，与 instruction
    等价（instruction 优先）；model_preference 记录进运行快照。
    """
    instruction: Optional[str] = Field(default=None, max_length=8000)
    message: Optional[str] = Field(default=None, max_length=8000)
    text: Optional[str] = Field(default=None, max_length=8000)
    model_preference: Optional[str] = Field(default=None, max_length=200)
    engine: Optional[str] = None
    # 审批模式 per_item|session|off（None=取持久化档位，默认逐项）
    approval_mode: Optional[str] = None
    context: Optional[TaskContext] = None
    constraints: Optional[TaskConstraints] = None
    budget: Optional[BudgetSpec] = None
    expected_artifacts: list[str] = Field(default_factory=list)
    idempotency_key: Optional[str] = None

    @model_validator(mode="after")
    def _resolve_instruction(self) -> "CreateTurnRequest":
        resolved = (self.instruction or self.message or self.text or "").strip()
        if not resolved:
            raise ValueError("instruction/message 不能为空")
        self.instruction = resolved
        return self


class SteerRequest(BaseModel):
    """运行中转向消息：在下一步边界注入计划上下文。"""
    message: str = Field(min_length=1, max_length=8000)
    idempotency_key: Optional[str] = None


class SessionGrantRequest(BaseModel):
    """两级安全会话授权：仅对 commit 类工具的审批门生效。

    scope 为前端兼容字段（当前仅 "thread" 作用域，跨线程不生效）。
    """
    tool_name: str = Field(min_length=1, max_length=200)
    scope: Optional[str] = Field(default=None, max_length=50)
    ttl_seconds: Optional[int] = Field(default=None, ge=1, le=86400 * 30)
    expires_at: Optional[str] = None


class ApprovalDecision(str, Enum):
    approve = "approve"
    reject = "reject"
    edit = "edit"


class ApprovalDecisionRequest(BaseModel):
    decision: ApprovalDecision
    expected_artifact_version: Optional[int] = None
    expected_artifact_hash: Optional[str] = None
    edited_content: Optional[Any] = None
    reason: str = ""
    idempotency_key: Optional[str] = None


class RunEvent(BaseModel):
    schema_version: int = 1
    event_id: str
    seq: int
    task_id: str
    run_id: str
    attempt_id: str = ""
    step_id: Optional[str] = None
    agent_role: Optional[str] = None
    type: str
    occurred_at: str
    payload: dict[str, Any] = Field(default_factory=dict)


EVENT_TYPES = {
    "run.queued", "run.started", "run.completed", "run.failed",
    "run.paused", "run.cancelled", "run.interrupted", "run.degraded",
    "input.required", "input.received",
    "plan.created", "plan.confirmed", "plan.revised", "plan.updated",
    "agent.delegated", "agent.started", "agent.completed", "agent.handoff",
    "tool.started", "tool.completed", "tool.failed", "tool.outcome_unknown",
    "tool.cancelled",
    "evidence.added", "critic.completed",
    # Codex 式真实回答链路（契约见 agent_events.EVENT_CONTRACT）
    "plan.round", "reflection.round", "requery.started",
    "critic.challenge", "critic.revision", "conclusion.emitted",
    "approval.required", "approval.decided", "approval.expired",
    "artifact.created", "artifact.revised", "action.receipt",
    "budget.updated",
    # Codex 工作台：线程轮次 / Steer / 流式输出 / 会话授权审计
    "thread.turn_created",
    "steer.received", "steer.applied",
    "message.delta", "message.status",
    "session_grant.created", "session_grant.revoked", "session_grant.used",
    # 思考链连贯性（thinking-chain-coherence）：流式推理摘要与步骤降级
    "reasoning.delta", "reasoning.completed", "step.degraded",
}


class EvidenceRef(BaseModel):
    evidence_id: str
    run_id: str
    tool_call_id: Optional[str] = None
    source: str
    domain: str = ""
    resource_ref: str = ""
    fetched_at: Optional[str] = None
    content_hash: str = ""
    is_demo: bool = False
    quality_scope: str = ""
    summary: str = ""


def content_hash_of(obj: Any) -> str:
    raw = obj if isinstance(obj, str) else json.dumps(
        obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def artifact_hash(content: Any) -> str:
    return content_hash_of(content)
