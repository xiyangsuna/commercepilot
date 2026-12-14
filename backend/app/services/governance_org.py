"""组织管理（deep2-governance）：单商家轻量组织/部门/成员/角色。

边界（页面与文档明示）：单商家单组织，仅做部门归属、角色权限点与
部门数据可见范围标注；不做多租户计费与数据隔离。内置角色
owner/admin/operator 权限点不可削减（owner 全量锁定）；自定义角色为
权限点模板，可指派给成员并在治理接口层按权限点放行对应端点。
"""
import json

from .. import db
from .governance_store import (ALL_POINTS, BUILTIN_ROLE_POINTS,
                               PERMISSION_POINTS, ensure_schema, now_iso)

ORG_NAME_DEFAULT = "本店组织（单商家）"
DATA_SCOPES = ("all", "dept", "self")
DATA_SCOPE_LABELS = {"all": "全店可见", "dept": "本部门可见", "self": "仅本人可见"}


def _rows(sql, args=()):
    ensure_schema()
    c = db.conn()
    try:
        return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def _exec(sql, args=()):
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid
    finally:
        c.close()


def org_overview():
    depts = _rows("SELECT * FROM gov_departments ORDER BY sort, id")
    members = _rows("SELECT * FROM gov_memberships")
    users = db.list_users()
    by_dept = {}
    for m in members:
        by_dept.setdefault(m["dept_id"] or 0, []).append(m["user_id"])
    dept_items = []
    for d in depts:
        dept_items.append({
            "id": d["id"], "name": d["name"], "parent_id": d["parent_id"] or 0,
            "member_count": len(by_dept.get(d["id"], [])),
            "created_at": d["created_at"]})
    unassigned = [u for u in users
                  if u["id"] not in {m["user_id"] for m in members
                                     if (m["dept_id"] or 0) > 0}]
    return {
        "org_name": ORG_NAME_DEFAULT,
        "boundary": "单商家轻量：仅部门归属与可见范围标注，不做多租户计费与隔离",
        "departments": dept_items,
        "total_users": len(users),
        "unassigned_count": len(unassigned),
        "dept_count": len(dept_items),
    }


def create_department(name, parent_id=0, actor=""):
    name = str(name or "").strip()
    if not name:
        raise ValueError("请填写部门名称")
    if len(name) > 40:
        raise ValueError("部门名称过长（最多 40 字）")
    parent_id = int(parent_id or 0)
    if parent_id:
        if not _rows("SELECT id FROM gov_departments WHERE id=?", (parent_id,)):
            raise ValueError("上级部门不存在")
    if _rows("SELECT id FROM gov_departments WHERE name=? AND parent_id=?",
             (name, parent_id)):
        raise ValueError("同级已有同名部门")
    did = _exec("INSERT INTO gov_departments(name,parent_id,sort,created_by,"
                "created_at) VALUES(?,?,0,?,?)",
                (name, parent_id, actor, now_iso()))
    return {"id": did, "name": name, "parent_id": parent_id}


def delete_department(dept_id, actor=""):
    dept_id = int(dept_id)
    rows = _rows("SELECT * FROM gov_departments WHERE id=?", (dept_id,))
    if not rows:
        raise ValueError("部门不存在")
    if _rows("SELECT id FROM gov_departments WHERE parent_id=?", (dept_id,)):
        raise ValueError("该部门下还有子部门，请先处理子部门")
    _exec("UPDATE gov_memberships SET dept_id=0, updated_by=?, updated_at=? "
          "WHERE dept_id=?", (actor, now_iso(), dept_id))
    _exec("DELETE FROM gov_departments WHERE id=?", (dept_id,))
    return {"deleted": True, "id": dept_id, "name": rows[0]["name"]}


def list_members():
    users = {u["id"]: u for u in db.list_users()}
    memberships = {m["user_id"]: m for m in _rows("SELECT * FROM gov_memberships")}
    depts = {d["id"]: d["name"] for d in _rows("SELECT * FROM gov_departments")}
    items = []
    for uid, u in sorted(users.items()):
        m = memberships.get(uid, {})
        dept_id = m.get("dept_id") or 0
        items.append({
            "user_id": uid, "username": u["username"], "role": u["role"],
            "is_active": bool(u["is_active"]),
            "dept_id": dept_id, "dept_name": depts.get(dept_id, "未分配"),
            "custom_role": m.get("custom_role") or "",
            "data_scope": m.get("data_scope") or "dept",
            "data_scope_label": DATA_SCOPE_LABELS.get(
                m.get("data_scope") or "dept", "本部门可见"),
            "created_at": u.get("created_at")})
    return {"items": items, "total": len(items)}


def assign_member(user_id, dept_id=None, custom_role=None, data_scope=None,
                  actor=""):
    user = db.get_user_by_id(int(user_id))
    if not user:
        raise ValueError("用户不存在")
    cur = _rows("SELECT * FROM gov_memberships WHERE user_id=?", (int(user_id),))
    cur = cur[0] if cur else {"dept_id": 0, "custom_role": "",
                              "data_scope": "dept"}
    if dept_id is not None:
        dept_id = int(dept_id)
        if dept_id and not _rows("SELECT id FROM gov_departments WHERE id=?",
                                 (dept_id,)):
            raise ValueError("部门不存在")
        cur["dept_id"] = dept_id
    if custom_role is not None:
        custom_role = str(custom_role or "").strip()
        if custom_role and not _rows(
                "SELECT id FROM gov_custom_roles WHERE name=?", (custom_role,)):
            raise ValueError("自定义角色不存在")
        cur["custom_role"] = custom_role
    if data_scope is not None:
        if data_scope not in DATA_SCOPES:
            raise ValueError("数据可见范围须为 all/dept/self")
        cur["data_scope"] = data_scope
    _exec("INSERT INTO gov_memberships(user_id,dept_id,custom_role,data_scope,"
          "updated_by,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) "
          "DO UPDATE SET dept_id=excluded.dept_id, "
          "custom_role=excluded.custom_role, data_scope=excluded.data_scope, "
          "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
          (int(user_id), cur["dept_id"], cur["custom_role"],
           cur["data_scope"], actor, now_iso()))
    return {"user_id": int(user_id), "username": user["username"],
            "dept_id": cur["dept_id"], "custom_role": cur["custom_role"],
            "data_scope": cur["data_scope"]}


def role_matrix():
    customs = []
    for r in _rows("SELECT * FROM gov_custom_roles ORDER BY id"):
        customs.append({
            "id": r["id"], "name": r["name"],
            "permissions": json.loads(r["permissions_json"] or "[]"),
            "created_by": r["created_by"], "created_at": r["created_at"],
            "builtin": False})
    builtins = [
        {"name": "owner", "label": "所有者", "builtin": True, "locked": True,
         "permissions": BUILTIN_ROLE_POINTS["owner"]},
        {"name": "admin", "label": "管理员", "builtin": True, "locked": True,
         "permissions": BUILTIN_ROLE_POINTS["admin"]},
        {"name": "operator", "label": "运营", "builtin": True, "locked": True,
         "permissions": BUILTIN_ROLE_POINTS["operator"],
         "note": "运营账号不进入治理平面；指派自定义角色后按权限点放行对应治理端点"},
    ]
    return {"points": PERMISSION_POINTS, "builtin_roles": builtins,
            "custom_roles": customs,
            "boundary": "单商家轻量：自定义角色为权限点模板，不改变 owner>admin>operator 主矩阵"}


def create_custom_role(name, permissions, actor=""):
    name = str(name or "").strip()
    if not name:
        raise ValueError("请填写角色名称")
    if len(name) > 30:
        raise ValueError("角色名称过长（最多 30 字）")
    if name in ("owner", "admin", "operator"):
        raise ValueError("角色名与内置角色冲突")
    perms = [p for p in (permissions or []) if p in ALL_POINTS]
    if permissions and len(perms) != len(permissions):
        raise ValueError("包含未知权限点")
    if _rows("SELECT id FROM gov_custom_roles WHERE name=?", (name,)):
        raise ValueError("同名自定义角色已存在")
    rid = _exec("INSERT INTO gov_custom_roles(name,permissions_json,created_by,"
                "created_at) VALUES(?,?,?,?)",
                (name, json.dumps(perms, ensure_ascii=False), actor, now_iso()))
    return {"id": rid, "name": name, "permissions": perms}


def update_custom_role(role_id, permissions, actor=""):
    rows = _rows("SELECT * FROM gov_custom_roles WHERE id=?", (int(role_id),))
    if not rows:
        raise ValueError("自定义角色不存在")
    perms = [p for p in (permissions or []) if p in ALL_POINTS]
    if permissions and len(perms) != len(permissions):
        raise ValueError("包含未知权限点")
    _exec("UPDATE gov_custom_roles SET permissions_json=? WHERE id=?",
          (json.dumps(perms, ensure_ascii=False), int(role_id)))
    return {"id": int(role_id), "name": rows[0]["name"], "permissions": perms}


def delete_custom_role(role_id, actor=""):
    rows = _rows("SELECT * FROM gov_custom_roles WHERE id=?", (int(role_id),))
    if not rows:
        raise ValueError("自定义角色不存在")
    name = rows[0]["name"]
    _exec("UPDATE gov_memberships SET custom_role='', updated_by=?, "
          "updated_at=? WHERE custom_role=?", (actor, now_iso(), name))
    _exec("DELETE FROM gov_custom_roles WHERE id=?", (int(role_id),))
    return {"deleted": True, "id": int(role_id), "name": name}


def user_permission_points(user_id, role):
    """用户治理权限点：内置角色 ∪ 自定义角色（owner 恒全量）。"""
    points = set(BUILTIN_ROLE_POINTS.get(role, []))
    if role == "owner":
        return list(ALL_POINTS)
    m = _rows("SELECT custom_role FROM gov_memberships WHERE user_id=?",
              (int(user_id or 0),))
    if m and m[0]["custom_role"]:
        r = _rows("SELECT permissions_json FROM gov_custom_roles WHERE name=?",
                  (m[0]["custom_role"],))
        if r:
            points |= set(json.loads(r[0]["permissions_json"] or "[]"))
    return sorted(points)


def dept_of_user(user_id):
    m = _rows("SELECT dept_id FROM gov_memberships WHERE user_id=?",
              (int(user_id or 0),))
    return (m[0]["dept_id"] or 0) if m else 0


def dept_name(dept_id):
    r = _rows("SELECT name FROM gov_departments WHERE id=?", (int(dept_id or 0),))
    return r[0]["name"] if r else "未分配"
