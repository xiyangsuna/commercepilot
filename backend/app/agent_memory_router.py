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
    # M3 owner 键统一：canonical=users.id；无 id 时经 owner_keys
    # 映射 username/operator（双读兼容存量文本写法）
    u = _user(request)
    if u.get("id") is not None:
        return str(u["id"])
    from . import owner_keys
    return owner_keys.canonical_owner_id(u.get("username") or "")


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


@router.put("/api/admin/agent/memories/{memory_id}")
def admin_update_memory(request: Request, memory_id: str,
                        req: MemoryUpdate, owner_id: str = ""):
    """管理端纠正记忆（审计留痕，actor=管理员）。"""
    if not _is_admin(request):
        return _err("记忆治理限管理员（admin/owner）", 403, "forbidden")
    target = owner_id or _owner_id(request)
    r = mem.update_memory(target, memory_id, content=req.content,
                          value=req.value, category=req.category,
                          actor=f"admin:{_owner_id(request)}")
    if not r.get("ok"):
        return _err(r.get("reason", "纠正失败"),
                    404 if "不存在" in r.get("reason", "") else 422)
    return r


@router.delete("/api/admin/agent/memories/{memory_id}")
def admin_delete_memory(request: Request, memory_id: str,
                        owner_id: str = ""):
    if not _is_admin(request):
        return _err("记忆治理限管理员（admin/owner）", 403, "forbidden")
    target = owner_id or _owner_id(request)
    r = mem.set_status(target, memory_id, "deleted",
                       actor=f"admin:{_owner_id(request)}")
    return r if r.get("ok") else _err(r.get("reason", "删除失败"), 404)


# ---- M2 决策记忆治理：decision_records 可查可删可纠正 + 回填 ----
class DecisionCorrect(BaseModel):
    hypothesis: str | None = None
    lesson: str | None = None
    title: str | None = None
    product: str | None = None
    scene: str | None = None
    status: str | None = None
    expected_metrics: dict | None = None
    valid_until: str | None = None
    observe_until: str | None = None
    superseded_by: str | None = None


class DecisionBackfill(BaseModel):
    manual_actual: dict | None = None


def _decisions():
    from . import decision_records
    return decision_records


@router.get("/api/admin/decisions")
def admin_list_decisions(request: Request, owner_id: str = "",
                         status: str = "", scene: str = ""):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    dr = _decisions()
    items = dr.list_decisions(owner_id or None, status=status or None,
                              scene=scene or None)
    return {"decisions": items, "total": len(items),
            "stats": dr.registration_stats(owner_id or None),
            "scenes": [{"key": k, "label": v}
                       for k, v in dr.SCENE_LABELS.items()],
            "statuses": [{"key": k, "label": v}
                         for k, v in dr.STATUS_LABELS.items()],
            "note": "决策经验带出处/置信度/有效期；已验证且未过期才供"
                    "后续反哺（M3 接点），证伪/过期零注入"}


@router.get("/api/admin/decisions/stats")
def admin_decision_stats(request: Request, owner_id: str = ""):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    return _decisions().registration_stats(owner_id or None)


@router.get("/api/admin/decisions/audit")
def admin_decision_audit(request: Request, owner_id: str = "",
                         limit: int = 200):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    items = _decisions().list_audit(owner_id=owner_id or None, limit=limit)
    return {"audit": items, "total": len(items),
            "note": "含登记/回填/纠正/删除/过期/存量回填审计"}


@router.post("/api/admin/decisions/backfill-sweep")
def admin_decision_sweep(request: Request):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    return _decisions().sweep_due_outcomes(
        actor=f"admin:{_owner_id(request)}")


@router.post("/api/admin/decisions/backfill-legacy")
def admin_decision_backfill_legacy(request: Request):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    return _decisions().backfill_legacy_links(
        actor=f"admin:{_owner_id(request)}")


@router.get("/api/admin/decisions/injections")
def admin_decision_injections(request: Request, owner_id: str = "",
                              limit: int = 100):
    """M3 注入记录视图：每轮注入的 run/目标/被注入决策出处。"""
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    items = _decisions().list_injections(owner_id or None, limit=limit)
    return {"injections": items, "total": len(items),
            "note": "历史决策参考注入记录（非证据）；仅已验证且未过期"
                    "经验可注入，证伪/过期零注入"}


class OwnerMigration(BaseModel):
    dry_run: bool = True


class OwnerMigrationRollback(BaseModel):
    batch_id: str


@router.post("/api/admin/decisions/owner-migration")
def admin_owner_migration(request: Request, req: OwnerMigration):
    """owner 键统一迁移（dry_run 预览/执行+双读校验报告）。"""
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    from . import owner_keys
    return owner_keys.migrate_owner_keys(
        actor=f"admin:{_owner_id(request)}", dry_run=req.dry_run)


@router.post("/api/admin/decisions/owner-migration/rollback")
def admin_owner_migration_rollback(request: Request,
                                   req: OwnerMigrationRollback):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    from . import owner_keys
    r = owner_keys.rollback_owner_migration(
        req.batch_id, actor=f"admin:{_owner_id(request)}")
    return r if r.get("ok") else _err(r.get("reason", "回滚失败"), 404)


@router.get("/api/admin/decisions/owner-migration/batches")
def admin_owner_migration_batches(request: Request):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    from . import owner_keys
    return {"batches": owner_keys.migration_batches(),
            "note": "owner 迁移批次（可按 batch 回滚恢复原值）"}


@router.get("/api/admin/decisions/{decision_id}")
def admin_get_decision(request: Request, decision_id: str):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    dec = _decisions().get_decision(decision_id, include_deleted=False)
    return dec or _err("决策不存在或已删除", 404, "not_found")


@router.post("/api/admin/decisions/{decision_id}/backfill")
def admin_decision_backfill(request: Request, decision_id: str,
                            req: DecisionBackfill):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    r = _decisions().backfill_outcome(
        decision_id, actor=f"admin:{_owner_id(request)}",
        manual_actual=req.manual_actual)
    return r if r.get("ok") else _err(r.get("reason", "回填失败"), 404)


@router.put("/api/admin/decisions/{decision_id}")
def admin_correct_decision(request: Request, decision_id: str,
                           req: DecisionCorrect):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    r = _decisions().correct_decision(
        decision_id, actor=f"admin:{_owner_id(request)}",
        **req.model_dump(exclude_none=True))
    return r if r.get("ok") else _err(r.get("reason", "纠正失败"), 422)


@router.delete("/api/admin/decisions/{decision_id}")
def admin_delete_decision(request: Request, decision_id: str):
    if not _is_admin(request):
        return _err("决策治理限管理员（admin/owner）", 403, "forbidden")
    r = _decisions().delete_decision(
        decision_id, actor=f"admin:{_owner_id(request)}")
    return r if r.get("ok") else _err(r.get("reason", "删除失败"), 404)
