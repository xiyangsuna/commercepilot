"""办公会议纪要（deep2-office）：规则提取决议/待办/负责人/截止时间。

无 LLM key 时为规则版（关键词+句式提取），在结果中诚实标注 mode；
待办转站内行动队列必须人工确认。录音转写不在本包范围（文本输入）。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from .. import db
from .office_core import ensure_office_schema

_DECISION_HINTS = ("决定", "决议", "确认", "通过", "定为", "采用", "拍板", "结论是", "一致同意")
_ACTION_HINTS = ("负责", "跟进", "完成", "提交", "整理", "安排", "对接", "推进", "落实", "处理", "准备", "输出", "跟进")
_OWNER_PATTERNS = [
    re.compile(r"负责人[：:]\s*([^\s，,；;。]{1,12})"),
    re.compile(r"由\s*([^\s，,；;。]{1,12})\s*(?:负责|跟进|牵头)"),
    re.compile(r"@([^\s，,；;。]{1,12})"),
    re.compile(r"^([^\s，,；;。：:]{2,8})\s*(?:负责|跟进|牵头)"),
    re.compile(r"([^\s，,；;。]{2,8})\s*(?:负责|跟进|牵头)"),
]
_DUE_PATTERNS = [
    re.compile(r"(\d{4}[-/]\d{1,2}[-/]\d{1,2})"),
    re.compile(r"(\d{1,2}月\d{1,2}日)"),
    re.compile(r"((?:本周|下周|本月|下月)(?:[一二三四五六日天]|末|底)?)"),
    re.compile(r"(\d{1,2}:\d{2}\s*(?:前|之前))"),
    re.compile(r"(周[一二三四五六日天]\s*(?:前|之前)?)"),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _split_lines(text: str) -> list:
    lines = []
    for raw in str(text or "").splitlines():
        line = raw.strip().lstrip("-*•0123456789.、)） ").strip()
        if line:
            lines.append(line)
    if len(lines) <= 1 and text:
        lines = [s.strip() for s in re.split(r"[。；;\n]", str(text)) if s.strip()]
    return lines


def _extract_owner(line: str) -> str:
    for pat in _OWNER_PATTERNS:
        m = pat.search(line)
        if m:
            owner = m.group(1).strip()
            if owner and owner not in ("会议", "大家", "团队"):
                return owner
    return "未指定"


def _extract_due(line: str) -> str:
    for pat in _DUE_PATTERNS:
        m = pat.search(line)
        if m:
            return m.group(1).strip()
    return ""


def extract_minutes(text: str, title: str = "") -> dict:
    if not str(text or "").strip():
        raise ValueError("会议文本为空，请粘贴会议记录或上传文本文件后重试。")
    lines = _split_lines(text)
    decisions, actions, risks = [], [], []
    in_action_block = False
    for line in lines:
        if any(k in line for k in ("待办", "行动项", "下一步", "TODO", "todo")) and len(line) <= 12:
            in_action_block = True
            continue
        if any(k in line for k in ("风险", "问题", "阻塞", "待确认")) and not any(h in line for h in _ACTION_HINTS):
            risks.append(line)
            continue
        if any(h in line for h in _DECISION_HINTS):
            decisions.append(line)
            continue
        if in_action_block or any(h in line for h in _ACTION_HINTS):
            owner = _extract_owner(line)
            actions.append({"title": line, "owner": owner, "due": _extract_due(line)})
    result = {"id": f"min-{uuid.uuid4().hex[:12]}",
              "title": title or f"会议纪要 {_now()[:10]}",
              "decisions": decisions, "actions": actions, "risks": risks,
              "line_count": len(lines),
              "mode": "rule",
              "mode_label": "规则版提取（关键词与句式匹配，非大模型理解；人名/时间以原文为准，请人工核对）",
              "created_at": _now()}
    ensure_office_schema()
    c = db.conn()
    c.execute("INSERT INTO office_minutes VALUES(?,?,?,?,?)",
              (result["id"], result["title"], str(text)[:20000],
               json.dumps(result, ensure_ascii=False), result["created_at"]))
    c.commit()
    c.close()
    return result


def get_minutes(minutes_id: str) -> dict | None:
    ensure_office_schema()
    c = db.conn()
    row = c.execute("SELECT result_json FROM office_minutes WHERE id=?",
                    (minutes_id,)).fetchone()
    c.close()
    return json.loads(row[0]) if row else None


def confirm_actions(minutes_id: str, indexes: list | None = None) -> dict:
    """人工确认后把待办转入行动队列（indexes 缺省为全部）。"""
    minutes = get_minutes(minutes_id)
    if minutes is None:
        raise ValueError("纪要不存在，请重新提取后再确认待办。")
    actions = minutes.get("actions") or []
    chosen = actions if indexes is None else [actions[i] for i in indexes
                                               if 0 <= i < len(actions)]
    if not chosen:
        raise ValueError("没有可转入队列的待办，请先确认提取结果。")
    created = []
    c = db.conn()
    for a in chosen:
        aid = f"act-{uuid.uuid4().hex[:12]}"
        c.execute("INSERT INTO office_actions VALUES(?,?,?,?,?,?,?,?)",
                  (aid, a["title"], a.get("owner") or "未指定", a.get("due") or "",
                   f"会议纪要 {minutes['title']}", "pending", _now(), None))
        created.append({"id": aid, **a, "status": "pending"})
    c.commit()
    c.close()
    return {"created": created, "count": len(created)}


def list_actions(status: str = "") -> list:
    ensure_office_schema()
    c = db.conn()
    if status:
        rows = c.execute("SELECT id,title,owner,due,source,status,created_at,done_at "
                         "FROM office_actions WHERE status=? ORDER BY created_at DESC",
                         (status,)).fetchall()
    else:
        rows = c.execute("SELECT id,title,owner,due,source,status,created_at,done_at "
                         "FROM office_actions ORDER BY created_at DESC").fetchall()
    c.close()
    return [{"id": r[0], "title": r[1], "owner": r[2], "due": r[3], "source": r[4],
             "status": r[5], "created_at": r[6], "done_at": r[7]} for r in rows]


def complete_action(action_id: str) -> dict:
    ensure_office_schema()
    c = db.conn()
    cur = c.execute("UPDATE office_actions SET status='done', done_at=? WHERE id=?",
                    (_now(), action_id))
    c.commit()
    c.close()
    if not cur.rowcount:
        raise ValueError("待办不存在，可能已被处理。")
    return {"id": action_id, "status": "done"}
