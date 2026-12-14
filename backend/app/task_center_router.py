"""千问办公式任务中心端点（deep2-taskcenter，Q 线）。

合并指令（协调者）：main.py 增加
  from .task_center_router import router as _task_center_router
  app.include_router(_task_center_router)
另需（IM 平台回调免登录）：auth.py PUBLIC_PREFIXES 增加
  "/api/taskcenter/im/callback/"（回调自带共享令牌校验：
  env TASKCENTER_IM_CALLBACK_TOKEN 设置后请求须带 X-TC-Token 头；
  未设置时仅建议联调环境开放，生产务必设置令牌或平台验签）。
路径均为 /api/taskcenter/*，与既有路由不冲突。零异常外抛：
业务错误映射中文友好文案，技术细节只进控制台日志。
"""
import logging
import os
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .services import task_center as tc

logger = logging.getLogger("commercepilot.taskcenter")
router = APIRouter(tags=["task-center"])


def _err(message, status=422):
    return JSONResponse(status_code=status,
                        content={"error": {"code": "taskcenter_error", "message": message}})


def _actor(request: Request):
    user = getattr(request.state, "user", None) or {}
    return {"username": user.get("username") or "operator", "role": user.get("role") or "operator"}


def _guard(fn):
    try:
        return fn()
    except tc.TaskCenterError as e:
        return _err(e.message, e.status)
    except Exception:
        logger.exception("taskcenter endpoint failed")
        return _err("任务中心暂时不可用，请稍后重试", 500)


# ---------------------------------------------------------------- 模型
class RoutePreviewRequest(BaseModel):
    instruction: str
    template_id: Optional[str] = None
    suite_id: Optional[str] = None
    attachment_names: list = Field(default_factory=list)


class AttachmentIn(BaseModel):
    filename: str
    content_base64: Optional[str] = None
    content_text: Optional[str] = None
    content_type: str = ""


class TaskCreateRequest(BaseModel):
    instruction: str
    template_id: Optional[str] = None
    suite_id: Optional[str] = None
    attachments: list[AttachmentIn] = Field(default_factory=list)
    wait: bool = False


class DecideRequest(BaseModel):
    decision: str


class SuiteCreateRequest(BaseModel):
    label: str
    description: str = ""
    loop_kind: str = "custom"
    agents: list = Field(default_factory=list)
    skills: list = Field(default_factory=list)
    tools: list = Field(default_factory=list)
    model_route: dict = Field(default_factory=lambda: {"mode": "auto"})


class SuiteUpdateRequest(BaseModel):
    label: Optional[str] = None
    description: Optional[str] = None
    agents: Optional[list] = None
    skills: Optional[list] = None
    tools: Optional[list] = None
    model_route: Optional[dict] = None


class ToggleRequest(BaseModel):
    enabled: bool


class SkillImportRequest(BaseModel):
    manifest: object = None
    manifest_text: Optional[str] = None
    filename: str = ""


class ScheduleCreateRequest(BaseModel):
    name: str
    instruction: str
    period_kind: str = "daily"
    period: dict = Field(default_factory=dict)
    suite_id: Optional[str] = None
    template_id: Optional[str] = None
    push_channel: str = "in_site"


class ScheduleUpdateRequest(BaseModel):
    name: Optional[str] = None
    instruction: Optional[str] = None
    period_kind: Optional[str] = None
    period: Optional[dict] = None
    suite_id: Optional[str] = None
    push_channel: Optional[str] = None


class BindingCreateRequest(BaseModel):
    platform: str
    channel_id: str
    channel_name: str = ""
    suite_id: str = "office"
    owner_sender_id: str = ""
    allowed_users: list = Field(default_factory=list)
    require_mention: bool = True
    approval_mode: str = "auto"


class BindingUpdateRequest(BaseModel):
    channel_name: Optional[str] = None
    suite_id: Optional[str] = None
    owner_sender_id: Optional[str] = None
    allowed_users: Optional[list] = None
    require_mention: Optional[bool] = None
    approval_mode: Optional[str] = None
    enabled: Optional[bool] = None


# ---------------------------------------------------------------- 总览/模板/路由
@router.get("/api/taskcenter/overview")
def tc_overview():
    return _guard(lambda: tc.overview())


@router.get("/api/taskcenter/templates")
def tc_templates():
    return _guard(lambda: tc.list_templates())


@router.post("/api/taskcenter/route-preview")
def tc_route_preview(req: RoutePreviewRequest):
    return _guard(lambda: tc.route_task(req.instruction, template_id=req.template_id,
                                        suite_id=req.suite_id,
                                        attachment_names=req.attachment_names))


# ---------------------------------------------------------------- 套件
@router.get("/api/taskcenter/suites")
def tc_suites():
    return _guard(lambda: {"items": tc.list_suites(),
                           "agents": tc.AGENT_IDS, "tools": tc.TOOL_IDS})


@router.post("/api/taskcenter/suites")
def tc_suite_create(req: SuiteCreateRequest, request: Request):
    return _guard(lambda: tc.create_suite(req.label, req.description, req.loop_kind,
                                          req.agents, req.skills, req.tools,
                                          req.model_route, _actor(request)))


@router.patch("/api/taskcenter/suites/{suite_id}")
def tc_suite_update(suite_id: str, req: SuiteUpdateRequest, request: Request):
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    return _guard(lambda: tc.update_suite(suite_id, fields, _actor(request)))


@router.post("/api/taskcenter/suites/{suite_id}/toggle")
def tc_suite_toggle(suite_id: str, req: ToggleRequest, request: Request):
    return _guard(lambda: tc.set_suite_enabled(suite_id, req.enabled, _actor(request)))


@router.delete("/api/taskcenter/suites/{suite_id}")
def tc_suite_delete(suite_id: str, request: Request):
    return _guard(lambda: tc.delete_suite(suite_id, _actor(request)))


# ---------------------------------------------------------------- 任务
@router.get("/api/taskcenter/tasks")
def tc_tasks(status: Optional[str] = None, approval_status: Optional[str] = None,
             limit: int = 50):
    return _guard(lambda: {"items": tc.list_tasks(status=status,
                                                  approval_status=approval_status,
                                                  limit=limit)})


@router.post("/api/taskcenter/tasks")
def tc_task_create(req: TaskCreateRequest, request: Request):
    return _guard(lambda: tc.create_task(
        req.instruction, template_id=req.template_id, suite_id=req.suite_id,
        attachments=[a.model_dump() for a in req.attachments],
        actor=_actor(request), wait=req.wait))


@router.get("/api/taskcenter/tasks/{task_id}")
def tc_task_one(task_id: str):
    def _one():
        task = tc.get_task(task_id)
        if not task:
            raise tc.TaskCenterError("任务不存在", 404)
        task["attachment_details"] = tc.list_attachments(task_id)
        return task
    return _guard(_one)


@router.post("/api/taskcenter/tasks/{task_id}/decide")
def tc_task_decide(task_id: str, req: DecideRequest, request: Request):
    return _guard(lambda: tc.decide_task(task_id, req.decision, _actor(request)))


# ---------------------------------------------------------------- 技能
@router.get("/api/taskcenter/skills")
def tc_skills():
    return _guard(lambda: tc.list_skills_managed())


@router.post("/api/taskcenter/skills/{name}/toggle")
def tc_skill_toggle(name: str, req: ToggleRequest, request: Request):
    return _guard(lambda: tc.set_skill_enabled(name, req.enabled, _actor(request)))


@router.post("/api/taskcenter/skills/{name}/trial")
def tc_skill_trial(name: str):
    return _guard(lambda: tc.trial_skill(name))


@router.post("/api/taskcenter/skills/import")
def tc_skill_import(req: SkillImportRequest, request: Request):
    manifest = req.manifest_text if req.manifest_text else req.manifest
    return _guard(lambda: tc.import_skill(manifest, _actor(request), filename=req.filename))


@router.get("/api/taskcenter/skills/imports")
def tc_skill_imports(status: Optional[str] = None):
    return _guard(lambda: {"items": tc.list_imports(status=status)})


@router.post("/api/taskcenter/skills/imports/{import_id}/decide")
def tc_skill_import_decide(import_id: str, req: DecideRequest, request: Request):
    return _guard(lambda: tc.decide_import(import_id, req.decision, _actor(request)))


# ---------------------------------------------------------------- 连接器目录
@router.get("/api/taskcenter/connectors")
def tc_connectors():
    return _guard(lambda: tc.connector_catalog())


@router.post("/api/taskcenter/connectors/{kind}/{connector_id}/test")
def tc_connector_test(kind: str, connector_id: str, request: Request):
    return _guard(lambda: tc.test_connector(kind, connector_id, _actor(request)))


# ---------------------------------------------------------------- 定时任务
@router.get("/api/taskcenter/schedules")
def tc_schedules():
    return _guard(lambda: {"items": tc.list_schedules()})


@router.post("/api/taskcenter/schedules")
def tc_schedule_create(req: ScheduleCreateRequest, request: Request):
    return _guard(lambda: tc.create_schedule(
        req.name, req.instruction, req.period_kind, req.period,
        suite_id=req.suite_id, template_id=req.template_id,
        push_channel=req.push_channel, actor=_actor(request)))


@router.patch("/api/taskcenter/schedules/{schedule_id}")
def tc_schedule_update(schedule_id: str, req: ScheduleUpdateRequest, request: Request):
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    return _guard(lambda: tc.update_schedule(schedule_id, fields, _actor(request)))


@router.post("/api/taskcenter/schedules/{schedule_id}/toggle")
def tc_schedule_toggle(schedule_id: str, req: ToggleRequest, request: Request):
    return _guard(lambda: tc.set_schedule_enabled(schedule_id, req.enabled, _actor(request)))


@router.post("/api/taskcenter/schedules/{schedule_id}/run-now")
def tc_schedule_run_now(schedule_id: str, request: Request):
    return _guard(lambda: tc.run_schedule_once(schedule_id, trigger="manual",
                                               actor=_actor(request)))


@router.delete("/api/taskcenter/schedules/{schedule_id}")
def tc_schedule_delete(schedule_id: str, request: Request):
    return _guard(lambda: tc.delete_schedule(schedule_id, _actor(request)))


@router.get("/api/taskcenter/schedules/{schedule_id}/runs")
def tc_schedule_runs(schedule_id: str):
    return _guard(lambda: {"items": tc.list_schedule_runs(schedule_id)})


@router.get("/api/taskcenter/schedules/runs/{run_id}/replay")
def tc_schedule_replay(run_id: str):
    return _guard(lambda: tc.schedule_run_replay(run_id))


# ---------------------------------------------------------------- IM 频道
@router.get("/api/taskcenter/im/platforms")
def tc_im_platforms():
    return _guard(lambda: {"items": tc.connector_catalog()["im"]})


@router.get("/api/taskcenter/im/bindings")
def tc_im_bindings():
    return _guard(lambda: {"items": tc.list_bindings()})


@router.post("/api/taskcenter/im/bindings")
def tc_im_binding_create(req: BindingCreateRequest, request: Request):
    return _guard(lambda: tc.create_binding(
        req.platform, req.channel_id, req.channel_name, req.suite_id,
        req.owner_sender_id, req.allowed_users, req.require_mention,
        req.approval_mode, _actor(request)))


@router.patch("/api/taskcenter/im/bindings/{binding_id}")
def tc_im_binding_update(binding_id: str, req: BindingUpdateRequest, request: Request):
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    return _guard(lambda: tc.update_binding(binding_id, fields, _actor(request)))


@router.delete("/api/taskcenter/im/bindings/{binding_id}")
def tc_im_binding_delete(binding_id: str, request: Request):
    return _guard(lambda: tc.delete_binding(binding_id, _actor(request)))


@router.post("/api/taskcenter/im/callback/{platform}")
async def tc_im_callback(platform: str, request: Request):
    token = os.environ.get("TASKCENTER_IM_CALLBACK_TOKEN", "")
    if token and request.headers.get("X-TC-Token") != token:
        return _err("回调令牌校验失败", 403)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    return _guard(lambda: tc.handle_im_callback(platform, payload))


@router.post("/api/taskcenter/im/simulate")
def tc_im_simulate(payload: dict):
    """站内模拟回调（登录态下联调 mock 全链路，与真实回调同处理路径）。"""
    platform = str(payload.get("platform") or "mock")
    return _guard(lambda: tc.handle_im_callback(platform, payload))


@router.get("/api/taskcenter/im/events")
def tc_im_events(limit: int = 50):
    return _guard(lambda: {"items": tc.list_im_events(limit=limit)})


@router.get("/api/taskcenter/im/outbox")
def tc_im_outbox(limit: int = 50):
    return _guard(lambda: {"items": tc.list_im_outbox(limit=limit)})


@router.get("/api/taskcenter/events")
def tc_events(limit: int = 50):
    return _guard(lambda: {"items": tc.list_events(limit=limit)})
