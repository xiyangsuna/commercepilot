"""订阅与用量 + 数据统计（deep2-governance）。

用量数据源：trace_events 的 llm_usage 台账（与 /api/llm/costs 同源）。
按用户归集：取 payload.usage.actor / payload.actor / payload.username
（新调用链可写入）；无归属的条目归「系统/未归集」并明示，不伪造归属。
组织归集：用户 → gov_memberships 部门。配额三档 scope（org/dept/user），
超限策略 warn（提醒）/ throttle（限流标记）/ disable_bridge（停用
桥接标记）；本模块输出超限标记与策略，实际限流/桥接停用由调用链
读取标记执行（对齐点见汇报）。规则引擎模式 cost=0 如实呈现。
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

from .. import db
from .governance_org import dept_name, dept_of_user
from .governance_store import ensure_schema, month_prefix, now_iso, today_prefix

OVER_ACTIONS = ("warn", "throttle", "disable_bridge")
OVER_ACTION_LABELS = {"warn": "提醒", "throttle": "限流",
                      "disable_bridge": "停用桥接"}


def _usage_rows(limit=5000):
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT run_id, agent, model, tokens_in, tokens_out, cost_usd, "
            "payload_json, created_at FROM trace_events "
            "WHERE event_type='llm_usage' ORDER BY id DESC LIMIT ?",
            (int(limit),)).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        try:
            payload = json.loads(r[6] or "{}")
        except ValueError:
            payload = {}
        usage = payload.get("usage") or {}
        actor = (usage.get("actor") or payload.get("actor")
                 or payload.get("username") or "")
        out.append({
            "run_id": r[0], "agent": r[1] or "", "model": r[2] or "",
            "tokens_in": r[3] or 0, "tokens_out": r[4] or 0,
            "cost_usd": r[5] or 0.0,
            "cost_cny": float(payload.get("cost_cny") or 0.0),
            "actor": actor, "created_at": r[7] or "",
            "degraded": bool(payload.get("degraded")),
        })
    return out


def _blank():
    return {"calls": 0, "tokens_in": 0, "tokens_out": 0, "tokens": 0,
            "cost_cny": 0.0, "cost_usd": 0.0}


def _add(bucket, e):
    bucket["calls"] += 1
    bucket["tokens_in"] += e["tokens_in"]
    bucket["tokens_out"] += e["tokens_out"]
    bucket["tokens"] += e["tokens_in"] + e["tokens_out"]
    bucket["cost_cny"] = round(bucket["cost_cny"] + e["cost_cny"], 6)
    bucket["cost_usd"] = round(bucket["cost_usd"] + e["cost_usd"], 6)


def usage_summary(period="month"):
    rows = _usage_rows()
    prefix = month_prefix() if period == "month" else today_prefix()
    scoped = [e for e in rows if e["created_at"].startswith(prefix)]
    total, by_user, by_agent, by_model = _blank(), {}, {}, {}
    users = {u["username"]: u for u in db.list_users()}
    for e in scoped:
        _add(total, e)
        uname = e["actor"] if e["actor"] in users else "系统/未归集"
        _add(by_user.setdefault(uname, _blank()), e)
        _add(by_agent.setdefault(e["agent"] or "未知", _blank()), e)
        _add(by_model.setdefault(e["model"] or "未知", _blank()), e)
    by_dept = {}
    for uname, agg in by_user.items():
        if uname == "系统/未归集":
            dname = "系统/未归集"
        else:
            dname = dept_name(dept_of_user(users[uname]["id"]))
        b = by_dept.setdefault(dname, _blank())
        for k in b:
            b[k] = round(b[k] + agg[k], 6) if isinstance(b[k], float) \
                else b[k] + agg[k]
    today = _blank()
    for e in rows:
        if e["created_at"].startswith(today_prefix()):
            _add(today, e)
    return {
        "period": period, "period_prefix": prefix,
        "total": total, "today": today,
        "by_user": [{"username": k, **v} for k, v in
                    sorted(by_user.items(), key=lambda x: -x[1]["calls"])],
        "by_dept": [{"dept": k, **v} for k, v in
                    sorted(by_dept.items(), key=lambda x: -x[1]["calls"])],
        "by_agent": [{"agent": k, **v} for k, v in
                     sorted(by_agent.items(), key=lambda x: -x[1]["calls"])],
        "by_model": [{"model": k, **v} for k, v in
                     sorted(by_model.items(), key=lambda x: -x[1]["calls"])],
        "basis": "trace_events.llm_usage 台账；按用户取 payload actor 归属，无归属归「系统/未归集」；规则引擎 cost=0 如实呈现",
        "attributed_ratio": (round(
            (total["calls"] - by_user.get("系统/未归集", _blank())["calls"])
            / total["calls"], 4) if total["calls"] else 0.0),
    }


def user_usage(username, period="month"):
    summary = usage_summary(period)
    for item in summary["by_user"]:
        if item["username"] == username:
            return {**item, "period": period}
    return {"username": username, **_blank(), "period": period}


# ---- 配额 ----
def list_quotas():
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute("SELECT * FROM gov_quotas ORDER BY scope_type, "
                         "scope_id").fetchall()
    finally:
        c.close()
    summary = usage_summary("month")
    by_user = {i["username"]: i for i in summary["by_user"]}
    by_dept = {i["dept"]: i for i in summary["by_dept"]}
    items = []
    for r in rows:
        d = dict(r)
        if d["scope_type"] == "user":
            used = by_user.get(d["scope_id"], _blank())
        elif d["scope_type"] == "dept":
            used = by_dept.get(dept_name(_dept_id(d["scope_id"])), _blank())
        else:
            used = summary["total"]
        status = _quota_status(d, used)
        items.append({**d, "used": used, **status,
                      "over_action_label": OVER_ACTION_LABELS.get(
                          d["over_action"], d["over_action"])})
    return {"items": items, "total": len(items),
            "month_total": summary["total"],
            "note": "超限标记由本页计算；限流/停用桥接由调用链读取标记执行"}


def _dept_id(scope_id):
    try:
        return int(scope_id)
    except (TypeError, ValueError):
        return 0


def _quota_status(quota, used):
    checks = []
    if quota.get("monthly_calls"):
        checks.append(("calls", used["calls"], quota["monthly_calls"]))
    if quota.get("monthly_tokens"):
        checks.append(("tokens", used["tokens"], quota["monthly_tokens"]))
    if quota.get("monthly_cost_cny"):
        checks.append(("cost_cny", used["cost_cny"],
                       quota["monthly_cost_cny"]))
    exceeded = [c for c in checks if c[1] >= c[2]]
    near = [c for c in checks if c[1] >= c[2] * 0.8 and c[1] < c[2]]
    return {
        "exceeded": bool(exceeded),
        "near_limit": bool(near) and not exceeded,
        "exceeded_dims": [c[0] for c in exceeded],
        "bridge_disabled": bool(exceeded
                                and quota.get("over_action") == "disable_bridge"),
        "throttled": bool(exceeded
                          and quota.get("over_action") == "throttle"),
    }


def quota_gate(username="", provider=""):
    """配额执行门禁（调用链读取）：返回 (allowed, reason_zh)。

    超限策略：warn 放行；throttle 拒绝全部模型调用；disable_bridge
    仅拒绝 Muse 桥接 provider（自有密钥调用不受影响）。无配额或
    未超限一律放行。判定基于当月用量归集（与配额页同一口径）。"""
    try:
        data = list_quotas()
    except Exception:
        return True, ""
    for item in data["items"]:
        if not item.get("exceeded"):
            continue
        scope_type, scope_id = item["scope_type"], item["scope_id"]
        if scope_type == "user" and scope_id != username:
            continue
        if scope_type == "dept":
            try:
                user = db.get_user_by_name(username) if username else None
                dept_id = 0
                if user:
                    c = db.conn()
                    try:
                        row = c.execute(
                            "SELECT dept_id FROM gov_memberships "
                            "WHERE user_id=?", (user["id"],)).fetchone()
                        dept_id = row[0] if row else 0
                    finally:
                        c.close()
                if dept_id != _dept_id(scope_id):
                    continue
            except Exception:
                continue
        action = item.get("over_action") or "warn"
        dims = "、".join({"calls": "调用次数", "tokens": "Token 用量",
                          "cost_cny": "成本"}.get(d, d)
                         for d in item.get("exceeded_dims", []))
        if action == "throttle":
            return False, (f"本月模型用量已达配额上限（{dims}），"
                           "当前处于限流状态，请联系管理员调整配额")
        if action == "disable_bridge" and provider == "muse_bridge":
            return False, (f"本月模型用量已达配额上限（{dims}），"
                           "Muse 桥接已被配额策略停用，请配置自己的模型密钥或联系管理员")
    return True, ""


def set_quota(scope_type, scope_id, monthly_calls=None, monthly_tokens=None,
              monthly_cost_cny=None, over_action="warn", actor=""):
    if scope_type not in ("org", "dept", "user"):
        raise ValueError("配额范围须为 org/dept/user")
    scope_id = str(scope_id or "").strip()
    if scope_type == "org":
        scope_id = "org"
    if not scope_id:
        raise ValueError("请指定配额对象")
    if scope_type == "user" and not db.get_user_by_name(scope_id):
        raise ValueError("用户不存在")
    if scope_type == "dept":
        ensure_schema()
        c = db.conn()
        try:
            ok = c.execute("SELECT 1 FROM gov_departments WHERE id=?",
                           (_dept_id(scope_id),)).fetchone()
        finally:
            c.close()
        if not ok:
            raise ValueError("部门不存在")
    if over_action not in OVER_ACTIONS:
        raise ValueError("超限策略须为 warn/throttle/disable_bridge")
    for label, v in (("月调用上限", monthly_calls),
                     ("月 Token 上限", monthly_tokens)):
        if v is not None and int(v) < 0:
            raise ValueError(f"{label} 不能为负")
    if monthly_cost_cny is not None and float(monthly_cost_cny) < 0:
        raise ValueError("月成本上限不能为负")
    ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO gov_quotas(scope_type,scope_id,monthly_calls,"
            "monthly_tokens,monthly_cost_cny,over_action,updated_by,"
            "updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(scope_type,"
            "scope_id) DO UPDATE SET monthly_calls=excluded.monthly_calls, "
            "monthly_tokens=excluded.monthly_tokens, "
            "monthly_cost_cny=excluded.monthly_cost_cny, "
            "over_action=excluded.over_action, "
            "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
            (scope_type, scope_id,
             int(monthly_calls) if monthly_calls is not None else None,
             int(monthly_tokens) if monthly_tokens is not None else None,
             float(monthly_cost_cny) if monthly_cost_cny is not None else None,
             over_action, actor, now_iso()))
        c.commit()
    finally:
        c.close()
    return {"scope_type": scope_type, "scope_id": scope_id,
            "over_action": over_action}


def delete_quota(scope_type, scope_id):
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute("DELETE FROM gov_quotas WHERE scope_type=? AND "
                        "scope_id=?", (scope_type, str(scope_id)))
        c.commit()
        if not cur.rowcount:
            raise ValueError("配额不存在")
    finally:
        c.close()
    return {"deleted": True}


def usage_report_csv(period="month"):
    summary = usage_summary(period)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["维度", "对象", "调用次数", "输入Token", "输出Token",
                "总Token", "成本CNY", "成本USD"])
    for dim, key, label in (("by_user", "username", "用户"),
                            ("by_dept", "dept", "部门"),
                            ("by_agent", "agent", "Agent"),
                            ("by_model", "model", "模型")):
        for item in summary[dim]:
            w.writerow([label, item[key], item["calls"], item["tokens_in"],
                        item["tokens_out"], item["tokens"], item["cost_cny"],
                        item["cost_usd"]])
    return buf.getvalue()


# ---- 数据统计 ----
def stats_overview(days=14):
    days = max(1, min(int(days or 14), 90))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    c = db.conn()
    try:
        active = c.execute(
            "SELECT COUNT(DISTINCT actor) FROM audit_log WHERE "
            "action='login_success' AND created_at>=?", (since,)).fetchone()[0]
        feature_rows = c.execute(
            "SELECT action, COUNT(*) n FROM audit_log WHERE created_at>=? "
            "GROUP BY action ORDER BY n DESC LIMIT 15", (since,)).fetchall()
        run_rows = c.execute(
            "SELECT substr(created_at,1,10) d, COUNT(*) n FROM runs "
            "WHERE created_at>=? GROUP BY d ORDER BY d", (since,)).fetchall()
        analysis_rows = c.execute(
            "SELECT substr(created_at,1,10) d, COUNT(*) n FROM analysis_runs "
            "WHERE created_at>=? GROUP BY d ORDER BY d", (since,)).fetchall()
        total_users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_runs = c.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    finally:
        c.close()
    rows = _usage_rows()
    cost_by_day = {}
    calls_by_day = {}
    for e in rows:
        d = e["created_at"][:10]
        if d >= since[:10]:
            cost_by_day[d] = round(cost_by_day.get(d, 0.0) + e["cost_cny"], 6)
            calls_by_day[d] = calls_by_day.get(d, 0) + 1
    series = []
    for i in range(days - 1, -1, -1):
        d = (datetime.now(timezone.utc) - timedelta(days=i)).strftime("%Y-%m-%d")
        series.append({"date": d, "cost_cny": cost_by_day.get(d, 0.0),
                       "calls": calls_by_day.get(d, 0),
                       "runs": dict(run_rows).get(d, 0),
                       "analyses": dict(analysis_rows).get(d, 0)})
    return {
        "days": days, "since": since[:10],
        "active_users": active, "total_users": total_users,
        "total_runs": total_runs,
        "feature_usage": [{"action": a, "count": n} for a, n in feature_rows],
        "series": series,
        "basis": "活跃用户=窗口内 login_success 去重；功能使用=审计动作计数；成本=llm_usage 台账按日",
    }


def stats_csv(days=14):
    stats = stats_overview(days)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日期", "模型调用", "成本CNY", "团队运行", "深度分析"])
    for s in stats["series"]:
        w.writerow([s["date"], s["calls"], s["cost_cny"], s["runs"],
                    s["analyses"]])
    w.writerow([])
    w.writerow(["功能动作", "次数"])
    for f in stats["feature_usage"]:
        w.writerow([f["action"], f["count"]])
    return buf.getvalue()
