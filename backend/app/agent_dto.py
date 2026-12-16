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
    verified = "verified"
    partial = "partial"
    insufficient_evidence = "insufficient_evidence"
    not_applicable = "not_applicable"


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
    max_credits: float = Field(default=3.0, ge=0, le=1000)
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


class CreateTaskRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=8000)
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
    "plan.created", "plan.confirmed", "plan.revised",
    "agent.delegated", "agent.started", "agent.completed", "agent.handoff",
    "tool.started", "tool.completed", "tool.failed", "tool.outcome_unknown",
    "evidence.added", "critic.completed",
    "approval.required", "approval.decided", "approval.expired",
    "artifact.created", "artifact.revised", "action.receipt",
    "budget.updated",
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
