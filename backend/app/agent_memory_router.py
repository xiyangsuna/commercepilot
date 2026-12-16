"""商家记忆 API（运营端 CRUD/清空/停用 + 管理端审计）。

运营端：登录用户管理自己的商家记忆（owner 作用域隔离，角色矩阵：
operator/admin/owner 均可管理自身记忆；admin/owner 可查全部审计）。
记忆引用带来源与时间；记忆是上下文不是证据。
"""
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import agent_memory as mem

logger = logging.getLogger("commercepilot.agent_memory")
router = APIRouter(tags=["agent-memory"])


def _err(message, status=422, code="memory_error"):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _user(request: Request) -> dict:
    return getattr(request.state, "user", None) or {}


def _owner_id(request: Request) -> str:
    u = _user(request)
    return str(u.get("username") or u.get("id") or "operator")


def _is_admin(request: Request) -> bool:
    u = _user(request)
    return bool(u.get("is_superuser")) or u.get("role") in ("admin", "owner")


class MemoryCreate(BaseModel):
    category: str
    content: str
    value: dict | None = None
    basis: str = ""


class MemoryUpdate(BaseModel):
    content: str | None = None
    value: dict | None = None
    category: str | None = None


class RecallRequest(BaseModel):
    query: str
    k: int = 5


@router.get("/api/agent/memories")
def list_memories(request: Request, category: str = "", status: str = ""):
    items = mem.list_memories(_owner_id(request), category=category or None,
                              status=status or None)
    grouped = {}
    for it in items:
        grouped.setdefault(it["category"], []).append(it)
    return {"memories": items, "grouped": grouped, "total": len(items),
            "categories": [{"key": k, "label": v}
                           for k, v in mem.CATEGORY_LABELS.items()],
            "note": "记忆为上下文引用（非业务证据），结论证据仍需真实数据源"}


@router.post("/api/agent/memories")
def create_memory(request: Request, req: MemoryCreate):
    r = mem.write_memory(_owner_id(request), req.category, req.content,
                         value=req.value, source_kind="correction",
                         basis=req.basis or "运营端手动录入（商家确认）",
                         actor=_owner_id(request))
    if not r.get("ok"):
        return _err(r.get("reason", "记忆写入被拦截"), 422,
                    "memory_blocked_sensitive" if r.get("blocked_sensitive")
                    else "memory_gate")
    return r


@router.put("/api/agent/memories/{memory_id}")
def update_memory(request: Request, memory_id: str, req: MemoryUpdate):
    r = mem.update_memory(_owner_id(request), memory_id, content=req.content,
                          value=req.value, category=req.category,
                          actor=_owner_id(request))
    if not r.get("ok"):
        return _err(r.get("reason", "更新失败"),
                    404 if "不存在" in r.get("reason", "") else 422)
    return r


@router.post("/api/agent/memories/{memory_id}/disable")
def disable_memory(request: Request, memory_id: str):
    r = mem.set_status(_owner_id(request), memory_id, "disabled",
                       actor=_owner_id(request))
    return r if r.get("ok") else _err(r.get("reason", "停用失败"), 404)


@router.post("/api/agent/memories/{memory_id}/enable")
def enable_memory(request: Request, memory_id: str):
    r = mem.set_status(_owner_id(request), memory_id, "active",
                       actor=_owner_id(request))
    return r if r.get("ok") else _err(r.get("reason", "启用失败"), 404)


@router.delete("/api/agent/memories/{memory_id}")
def delete_memory(request: Request, memory_id: str):
    r = mem.set_status(_owner_id(request), memory_id, "deleted",
                       actor=_owner_id(request))
    return r if r.get("ok") else _err(r.get("reason", "删除失败"), 404)


@router.post("/api/agent/memories/clear")
def clear_memories(request: Request):
    return mem.clear_memories(_owner_id(request), actor=_owner_id(request))


@router.post("/api/agent/memories/recall")
def recall_memories(request: Request, req: RecallRequest):
    return mem.recall(_owner_id(request), req.query, k=req.k)


@router.get("/api/agent/threads/{thread_id}/memory-context")
def thread_memory_context(request: Request, thread_id: str):
    return mem.thread_context(thread_id)


@router.get("/api/agent/runs/{run_id}/memory-citations")
def run_memory_citations(request: Request, run_id: str):
    return mem.citations_for_run(run_id)


# ---- 管理端治理：记忆审计（来源/写入者/拦截记录），限 admin/owner ----
@router.get("/api/admin/agent/memories/audit")
def memory_audit(request: Request, owner_id: str = "", limit: int = 200):
    if not _is_admin(request):
        return _err("记忆治理审计限管理员（admin/owner）", 403, "forbidden")
    items = mem.list_audit(owner_id=owner_id or None, limit=limit)
    blocked = [i for i in items if i["action"].startswith("blocked")]
    return {"audit": items, "total": len(items),
            "blocked_count": len(blocked),
            "note": "含写入/冲突更新/召回/停用/删除/清空与敏感拦截记录"}


@router.get("/api/admin/agent/memories")
def admin_list_memories(request: Request, owner_id: str = ""):
    if not _is_admin(request):
        return _err("记忆治理限管理员（admin/owner）", 403, "forbidden")
    target = owner_id or _owner_id(request)
    return {"memories": mem.list_memories(target), "owner_id": target}
