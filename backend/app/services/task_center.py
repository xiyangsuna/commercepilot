"""千问办公式任务中心（deep2-taskcenter，Q 线）。

五项能力架在既有底座上的薄层（借用决策见 OpenSpec proposal）：
- 新任务：规则分类优先路由（关键词/附件类型→专家套件），LLM 可用时
  辅助分类并明示 route_source/llm_used；执行复用 LoopEngine
  （run_loop_task 三类 + run_loop_custom 办公自定义工具集），产出
  进入待批准（approval_status=pending，人工批准/驳回）。
- 专家套件：配置包（Agent 组合+技能+工具权限+默认模型路由+循环
  类型），预置五套可启停，可自定义（增删 Agent 与技能）。
- 技能：同源复用 skills_registry（只读），启停走叠加状态表，
  样例试运行复用 run_skill_eval，导入走审查流（校验→待审查→批准）。
- 连接器目录：聚合 connectors 注册表（IM）与 sources 注册表（数据源），
  运营端只读状态+连接测试，配置跳转管理后台。
- 定时任务：复用 foundation 的 APScheduler 落库调度器注册 job
  （Interval/Cron Trigger），运行记录经 loop trace 回放。
- IM 频道：入站回调→事件总线（DB 事件日志+路由）→站内任务事件→
  执行→结果经连接器推送接口回推原会话；平台适配器由 M 线提供，
  未就绪平台用 mock 适配器（明示 adapter=mock）；仅所有者/授权
  成员可下任务，越权拒绝并审计。

附件只存服务端受控目录（DB 同目录 taskcenter_attachments/，
env TASKCENTER_ATTACH_DIR 可覆盖），大小与扩展名受限，摘要取证。
零异常外抛：服务层抛 TaskCenterError（中文文案），路由层统一映射。
"""
import base64
import csv
import hashlib
import io
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import audit, db
from ..config import db_path

# ---------------------------------------------------------------- 基础
class TaskCenterError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.message = message
        self.status = status


def _now():
    return datetime.now(timezone.utc).isoformat()


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _dumps(v):
    return json.dumps(v, ensure_ascii=False, default=str)


AGENT_IDS = ["Supervisor", "Scout", "Trend", "Brand", "Selector", "Support",
             "Reporter", "Listing", "Launch", "Critic", "Knowledge"]
TOOL_IDS = ["search_hotspots", "get_brand", "list_brands", "calc_profit",
            "triage_ticket", "analyze_selection", "list_data_sources"]

PRESET_SUITES = [
    {"id": "selection", "label": "电商选品套件", "loop_kind": "analysis",
     "description": "选品调查与竞品拆解：证据侦察→五维评分与利润测算→Critic 质疑→Go/No-Go 结论",
     "agents": ["Scout", "Selector", "Brand", "Critic"],
     "skills": ["selection-scoring", "competitor-teardown"],
     "tools": ["analyze_selection", "calc_profit", "search_hotspots", "get_brand", "list_brands"],
     "model_route": {"mode": "auto", "scene": "analysis", "note": "默认跟随全局模型路由（有 key 走 LLM 规划，无 key 规则循环）"}},
    {"id": "content", "label": "内容运营套件", "loop_kind": "hotspot",
     "description": "热点解读与内容选题：热点速度/佐证解读→品牌竞品信号→选题建议",
     "agents": ["Trend", "Brand", "Listing", "Reporter"],
     "skills": ["hotspot-interpretation", "competitor-teardown"],
     "tools": ["search_hotspots", "list_brands", "get_brand"],
     "model_route": {"mode": "auto", "scene": "hotspot", "note": "默认跟随全局模型路由"}},
    {"id": "support", "label": "客服套件", "loop_kind": "support",
     "description": "客服批量处理：工单分流→政策依据→回复草稿（永不自动发送，人工审批后发送）",
     "agents": ["Support", "Knowledge", "Critic"],
     "skills": ["support-returns"],
     "tools": ["triage_ticket"],
     "model_route": {"mode": "auto", "scene": "support", "note": "默认跟随全局模型路由"}},
    {"id": "data", "label": "数据分析套件", "loop_kind": "analysis",
     "description": "经营数据分析与复盘：趋势/品牌/利润多专家分析→置信度结论",
     "agents": ["Reporter", "Trend", "Selector", "Critic"],
     "skills": ["hotspot-interpretation", "selection-scoring"],
     "tools": ["search_hotspots", "analyze_selection", "calc_profit", "list_data_sources"],
     "model_route": {"mode": "auto", "scene": "analysis", "note": "默认跟随全局模型路由"}},
    {"id": "office", "label": "办公套件", "loop_kind": "custom",
     "description": "办公任务：周报/日报生成、资料整理、数据核对（附件取证+站内快照→草稿待批准）",
     "agents": ["Supervisor", "Reporter", "Knowledge"],
     "skills": [],
     "tools": ["list_data_sources", "search_hotspots"],
     "model_route": {"mode": "auto", "scene": "office", "note": "默认跟随全局模型路由"}},
]

TEMPLATES = [
    {"id": "selection_investigation", "label": "选品调查", "suite_id": "selection",
     "instruction_hint": "调查这个品类现在入场晚不晚，给出 Go/No-Go 结论",
     "scaffold": "选品调查：评估品类入场时机、价格带、竞争与利润空间，给出 Go/No-Go 结论与置信度。"},
    {"id": "competitor_analysis", "label": "竞品分析", "suite_id": "selection",
     "instruction_hint": "拆解主要竞品的价格带、卖点与差评痛点",
     "scaffold": "竞品分析：拆解竞品价格带、集中度、卖点词频与 VOC 痛点，给出差异化切入建议。"},
    {"id": "weekly_report", "label": "周报生成", "suite_id": "office",
     "instruction_hint": "生成本周经营周报草稿",
     "scaffold": "周报生成：汇总站内数据快照与附件数据，生成周报草稿（数字注明来源）。"},
    {"id": "support_batch", "label": "客服批量处理", "suite_id": "support",
     "instruction_hint": "处理这条客服消息并生成回复草稿",
     "scaffold": "客服处理：分流工单类别，引用政策依据生成回复草稿，待人工审批。"},
    {"id": "hotspot_brief", "label": "热点简报", "suite_id": "content",
     "instruction_hint": "解读当前热点，给出可跟进的选题",
     "scaffold": "热点简报：解读热点速度与佐证，区分内容热度与销量信号，给出选题建议。"},
    {"id": "data_check", "label": "数据核对", "suite_id": "office",
     "instruction_hint": "核对附件表格数据并汇总异常",
     "scaffold": "数据核对：核对附件表格的行数、数值汇总与异常项，生成核对草稿。"},
]

# 路由规则：(suite_id, 规则名, 关键词) 按序匹配，先命中先得
ROUTE_RULES = [
    ("support", "客服关键词", ["客服", "工单", "退货", "退款", "投诉", "售后", "回复买家", "差评回复", "物流投诉"]),
    ("selection", "竞品关键词", ["竞品", "竞争对手", "对手", "品牌拆解", "竞品分析"]),
    ("selection", "选品关键词", ["选品", "入场", "卖什么", "品类", "利润", "毛利", "进货", "上架哪个"]),
    ("content", "内容关键词", ["热点", "爆款", "选题", "文案", "种草", "内容运营", "简报"]),
    ("office", "办公关键词", ["周报", "日报", "月报", "纪要", "整理", "核对", "汇总成", "写一份", "报告草稿"]),
    ("data", "数据关键词", ["数据分析", "复盘", "趋势", "报表", "经营分析", "销量分析"]),
]
ATTACHMENT_RULES = [
    (("csv", "xlsx", "xls"), "office", "表格附件→办公套件数据核对"),
    (("png", "jpg", "jpeg", "webp"), "content", "图片附件→内容运营套件"),
    (("md", "txt", "docx", "pdf"), "office", "文档附件→办公套件"),
]

MAX_ATTACH_BYTES = 5 * 1024 * 1024
ALLOWED_EXT = {"csv", "xlsx", "xls", "txt", "md", "json", "png", "jpg", "jpeg", "webp", "pdf", "docx"}


def ensure_schema():
    # deep2-perf 同款：DDL+种子每库每代次只跑一次
    from . import perf_cache
    perf_cache.schema_once("task_center", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS tc_suites(
        id TEXT PRIMARY KEY, label TEXT, description TEXT, loop_kind TEXT,
        agents_json TEXT, skills_json TEXT, tools_json TEXT, model_route_json TEXT,
        enabled INTEGER DEFAULT 1, is_preset INTEGER DEFAULT 0,
        created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_tasks(
        id TEXT PRIMARY KEY, title TEXT, instruction TEXT, template_id TEXT,
        suite_id TEXT, route_json TEXT, status TEXT, loop_run_id TEXT,
        result_json TEXT, approval_status TEXT DEFAULT 'pending',
        decided_by TEXT, decided_at TEXT, source TEXT DEFAULT 'web',
        source_ref TEXT, created_by TEXT, attachments_json TEXT,
        error TEXT, created_at TEXT, finished_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_attachments(
        id TEXT PRIMARY KEY, task_id TEXT, filename TEXT, stored_name TEXT,
        content_type TEXT, size INTEGER, sha256 TEXT, summary_json TEXT,
        created_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_skill_state(
        skill_name TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1,
        updated_at TEXT, updated_by TEXT);
    CREATE TABLE IF NOT EXISTS tc_skill_imports(
        id TEXT PRIMARY KEY, name TEXT, version TEXT, manifest_json TEXT,
        review_json TEXT, status TEXT DEFAULT 'pending_review',
        created_by TEXT, decided_by TEXT, created_at TEXT, decided_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_schedules(
        id TEXT PRIMARY KEY, name TEXT, instruction TEXT, template_id TEXT,
        suite_id TEXT, period_kind TEXT, period_json TEXT, push_channel TEXT,
        enabled INTEGER DEFAULT 1, last_run_at TEXT, last_status TEXT,
        last_task_id TEXT, next_run_at TEXT, run_count INTEGER DEFAULT 0,
        success_count INTEGER DEFAULT 0, fail_count INTEGER DEFAULT 0,
        created_by TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_schedule_runs(
        id TEXT PRIMARY KEY, schedule_id TEXT, task_id TEXT, status TEXT,
        detail_json TEXT, started_at TEXT, finished_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_im_bindings(
        id TEXT PRIMARY KEY, platform TEXT, channel_id TEXT, channel_name TEXT,
        suite_id TEXT, owner_sender_id TEXT, allowed_users_json TEXT,
        require_mention INTEGER DEFAULT 1, approval_mode TEXT DEFAULT 'auto',
        enabled INTEGER DEFAULT 1, created_by TEXT, created_at TEXT,
        UNIQUE(platform, channel_id));
    CREATE TABLE IF NOT EXISTS tc_im_events(
        id TEXT PRIMARY KEY, platform TEXT, channel_id TEXT, sender_id TEXT,
        sender_name TEXT, text TEXT, kind TEXT, task_id TEXT,
        detail_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_im_outbox(
        id TEXT PRIMARY KEY, platform TEXT, channel_id TEXT, task_id TEXT,
        kind TEXT, payload_json TEXT, status TEXT, adapter TEXT,
        created_at TEXT);
    CREATE TABLE IF NOT EXISTS tc_event_log(
        id TEXT PRIMARY KEY, kind TEXT, payload_json TEXT, created_at TEXT);
    """)
    c.commit()
    c.close()
    seed_suites()


def seed_suites():
    c = db.conn()
    for s in PRESET_SUITES:
        c.execute(
            "INSERT OR IGNORE INTO tc_suites(id,label,description,loop_kind,agents_json,"
            "skills_json,tools_json,model_route_json,enabled,is_preset,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,1,1,?,?)",
            (s["id"], s["label"], s["description"], s["loop_kind"], _dumps(s["agents"]),
             _dumps(s["skills"]), _dumps(s["tools"]), _dumps(s["model_route"]), _now(), _now()))
    c.commit()
    c.close()


def _suite_row(r):
    return {"id": r["id"], "label": r["label"], "description": r["description"],
            "loop_kind": r["loop_kind"], "agents": _loads(r["agents_json"], []),
            "skills": _loads(r["skills_json"], []), "tools": _loads(r["tools_json"], []),
            "model_route": _loads(r["model_route_json"], {}),
            "enabled": bool(r["enabled"]), "is_preset": bool(r["is_preset"]),
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def list_suites():
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_suites ORDER BY is_preset DESC, created_at").fetchall()
    c.close()
    return [_suite_row(r) for r in rows]


def get_suite(suite_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_suites WHERE id=?", (suite_id,)).fetchone()
    c.close()
    return _suite_row(r) if r else None


def _validate_suite_parts(agents, skills, tools):
    bad_agents = [a for a in (agents or []) if a not in AGENT_IDS]
    if bad_agents:
        raise TaskCenterError(f"未知 Agent：{'、'.join(bad_agents)}")
    if not agents:
        raise TaskCenterError("套件至少包含一个 Agent")
    known_skills = {s["name"] for s in list_skills_managed()["items"]}
    bad_skills = [s for s in (skills or []) if s not in known_skills]
    if bad_skills:
        raise TaskCenterError(f"未知技能：{'、'.join(bad_skills)}（请先在技能页确认可用技能）")
    bad_tools = [t for t in (tools or []) if t not in TOOL_IDS]
    if bad_tools:
        raise TaskCenterError(f"未知工具：{'、'.join(bad_tools)}")


def create_suite(label, description, loop_kind, agents, skills, tools, model_route, actor):
    ensure_schema()
    label = (label or "").strip()
    if not label:
        raise TaskCenterError("套件名称不能为空")
    if loop_kind not in ("analysis", "hotspot", "support", "custom"):
        raise TaskCenterError("循环类型必须是 analysis/hotspot/support/custom")
    _validate_suite_parts(agents, skills, tools)
    sid = f"suite-{uuid.uuid4().hex[:8]}"
    c = db.conn()
    c.execute("INSERT INTO tc_suites(id,label,description,loop_kind,agents_json,skills_json,"
              "tools_json,model_route_json,enabled,is_preset,created_at,updated_at) "
              "VALUES(?,?,?,?,?,?,?,?,1,0,?,?)",
              (sid, label, description or "", loop_kind, _dumps(agents), _dumps(skills or []),
               _dumps(tools or []), _dumps(model_route or {"mode": "auto"}), _now(), _now()))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.suite.create",
                 "tc_suite", sid, {"label": label})
    return get_suite(sid)


def update_suite(suite_id, fields, actor):
    suite = get_suite(suite_id)
    if not suite:
        raise TaskCenterError("套件不存在", 404)
    agents = fields.get("agents", suite["agents"])
    skills = fields.get("skills", suite["skills"])
    tools = fields.get("tools", suite["tools"])
    _validate_suite_parts(agents, skills, tools)
    c = db.conn()
    c.execute("UPDATE tc_suites SET label=?, description=?, agents_json=?, skills_json=?, "
              "tools_json=?, model_route_json=?, updated_at=? WHERE id=?",
              (fields.get("label", suite["label"]), fields.get("description", suite["description"]),
               _dumps(agents), _dumps(skills), _dumps(tools),
               _dumps(fields.get("model_route", suite["model_route"])), _now(), suite_id))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.suite.update",
                 "tc_suite", suite_id, {"fields": sorted(fields.keys())})
    return get_suite(suite_id)


def set_suite_enabled(suite_id, enabled, actor):
    suite = get_suite(suite_id)
    if not suite:
        raise TaskCenterError("套件不存在", 404)
    c = db.conn()
    c.execute("UPDATE tc_suites SET enabled=?, updated_at=? WHERE id=?",
              (1 if enabled else 0, _now(), suite_id))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"),
                 "taskcenter.suite.enable" if enabled else "taskcenter.suite.disable",
                 "tc_suite", suite_id, {})
    return get_suite(suite_id)


def delete_suite(suite_id, actor):
    suite = get_suite(suite_id)
    if not suite:
        raise TaskCenterError("套件不存在", 404)
    if suite["is_preset"]:
        raise TaskCenterError("预置套件不可删除，可停用")
    c = db.conn()
    c.execute("DELETE FROM tc_suites WHERE id=?", (suite_id,))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.suite.delete",
                 "tc_suite", suite_id, {})
    return {"deleted": suite_id}


def list_templates():
    return {"items": TEMPLATES, "total": len(TEMPLATES)}


def get_template(template_id):
    for t in TEMPLATES:
        if t["id"] == template_id:
            return t
    return None


# ---------------------------------------------------------------- 路由
def _llm_classify(instruction):
    """LLM 辅助分类：仅在 LLM 已配置时调用，失败返回 None（明示降级）。"""
    try:
        from ..config import llm_config
        if not llm_config().enabled:
            return None, "LLM 未配置，仅规则分类"
        from ..agents.llm_client import LLMClient
        client = LLMClient()
        suite_ids = [s["id"] for s in list_suites() if s["enabled"]]
        out = client.chat_json(
            [{"role": "system", "content": "你是任务路由器。只输出 JSON：{\"suite_id\": \"...\", \"reason\": \"...\"}，suite_id 必须取自给定列表。"},
             {"role": "user", "content": f"可选套件：{suite_ids}\n任务：{instruction}"}])
        sid = (out or {}).get("suite_id")
        if sid in suite_ids:
            return sid, str((out or {}).get("reason") or "LLM 分类")
        return None, "LLM 分类结果不在套件列表内，已忽略"
    except Exception as e:
        return None, f"LLM 辅助分类失败（{type(e).__name__}），已降级规则分类"


def route_task(instruction, template_id=None, suite_id=None, attachment_names=None):
    """路由：显式套件 > 模板 > 关键词规则 > 附件类型 > LLM 辅助 > 办公套件兜底。

    规则优先：关键词命中时不被 LLM 覆盖；无规则命中且 LLM 可用时
    采用 LLM 分类并明示。停用套件：显式指定直接拒绝，自动路由
    停用时回退办公套件并明示。
    """
    ensure_schema()
    instruction = (instruction or "").strip()
    suites = {s["id"]: s for s in list_suites()}
    route = {"suite_id": None, "suite_label": None, "template_id": template_id,
             "matched_rule": "", "route_source": "", "llm_used": False,
             "llm_note": "", "confidence": "high", "fallback_note": ""}
    if suite_id:
        suite = suites.get(suite_id)
        if not suite:
            raise TaskCenterError(f"套件 {suite_id} 不存在", 404)
        if not suite["enabled"]:
            raise TaskCenterError(f"套件「{suite['label']}」已停用，无法承接新任务；请先启用或改选其他套件")
        route.update(suite_id=suite_id, matched_rule="用户显式选择套件", route_source="user_selected")
    elif template_id:
        tpl = get_template(template_id)
        if not tpl:
            raise TaskCenterError(f"任务模板 {template_id} 不存在", 404)
        route.update(suite_id=tpl["suite_id"], matched_rule=f"模板「{tpl['label']}」绑定套件",
                     route_source="template")
    else:
        hit = None
        for sid, rule_name, kws in ROUTE_RULES:
            matched = [k for k in kws if k in instruction]
            if matched:
                hit = (sid, f"{rule_name}：命中「{'、'.join(matched)}」")
                break
        if hit:
            route.update(suite_id=hit[0], matched_rule=hit[1], route_source="rule_keyword")
        else:
            for name in (attachment_names or []):
                ext = Path(name).suffix.lower().lstrip(".")
                for exts, sid, rule_name in ATTACHMENT_RULES:
                    if ext in exts:
                        route.update(suite_id=sid, matched_rule=rule_name,
                                     route_source="rule_attachment")
                        break
                if route["suite_id"]:
                    break
        if not route["suite_id"]:
            llm_sid, llm_note = _llm_classify(instruction)
            route["llm_note"] = llm_note
            if llm_sid:
                route.update(suite_id=llm_sid, matched_rule=f"LLM 辅助分类：{llm_note}",
                             route_source="llm_assist", llm_used=True, confidence="medium")
            else:
                route.update(suite_id="office", matched_rule="无规则命中，兜底办公套件",
                             route_source="rule_fallback", confidence="low")
    suite = suites.get(route["suite_id"])
    if suite and not suite["enabled"] and route["route_source"] != "user_selected":
        office = suites.get("office")
        if office and office["enabled"]:
            route["fallback_note"] = f"原路由套件「{suite['label']}」已停用，已回退办公套件"
            route["suite_id"] = "office"
            suite = office
        else:
            raise TaskCenterError(f"套件「{suite['label']}」已停用且办公套件不可用，无法承接任务")
    if suite:
        route["suite_label"] = suite["label"]
        route["loop_kind"] = suite["loop_kind"]
        route["agents"] = suite["agents"]
        route["skills"] = [s for s in suite["skills"] if _skill_enabled(s)]
        route["disabled_skills"] = [s for s in suite["skills"] if not _skill_enabled(s)]
        route["tools"] = suite["tools"]
        route["model_route"] = suite["model_route"]
    return route


# ---------------------------------------------------------------- 附件
def _attach_dir(task_id):
    base = os.environ.get("TASKCENTER_ATTACH_DIR") or str(Path(db_path()).parent / "taskcenter_attachments")
    d = Path(base) / task_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _summarize_attachment(filename, raw):
    ext = Path(filename).suffix.lower().lstrip(".")
    summary = {"ext": ext, "size": len(raw)}
    try:
        if ext == "csv":
            text = raw.decode("utf-8-sig", errors="replace")
            rows = list(csv.reader(io.StringIO(text)))
            summary["rows"] = max(0, len(rows) - 1)
            summary["columns"] = rows[0] if rows else []
            sums = {}
            for col_i, col in enumerate(summary["columns"]):
                total, n = 0.0, 0
                for r in rows[1:]:
                    if col_i < len(r):
                        try:
                            total += float(str(r[col_i]).replace(",", "").replace("¥", ""))
                            n += 1
                        except ValueError:
                            pass
                if n:
                    sums[col] = round(total, 2)
            summary["numeric_sums"] = sums
            summary["excerpt"] = text[:400]
        elif ext in ("xlsx", "xls"):
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
            summary["sheet"] = ws.title
            summary["rows"] = max(0, len(rows) - 1)
            summary["columns"] = [str(c) for c in (rows[0] if rows else [])]
            summary["parser"] = "openpyxl"
        elif ext in ("txt", "md", "json"):
            text = raw.decode("utf-8", errors="replace")
            summary["chars"] = len(text)
            summary["lines"] = text.count("\n") + 1
            summary["excerpt"] = text[:600]
        elif ext in ("png", "jpg", "jpeg", "webp"):
            summary["kind"] = "image"
            summary["note"] = "图片附件仅登记元数据，未做 OCR/识图（如需识图请在任务中说明）"
        else:
            summary["note"] = "该类型附件仅登记元数据，未解析内容"
    except Exception as e:
        summary["parse_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return summary


def store_attachment(task_id, filename, content_b64=None, content_text=None, content_type=""):
    ensure_schema()
    safe_name = Path(filename or "attachment").name
    ext = Path(safe_name).suffix.lower().lstrip(".")
    if ext not in ALLOWED_EXT:
        raise TaskCenterError(f"附件类型 .{ext} 不支持（支持：{'、'.join(sorted(ALLOWED_EXT))}）")
    if content_b64:
        try:
            raw = base64.b64decode(content_b64)
        except Exception:
            raise TaskCenterError("附件内容编码无效")
    elif content_text is not None:
        raw = content_text.encode("utf-8")
    else:
        raise TaskCenterError("附件内容为空")
    if len(raw) > MAX_ATTACH_BYTES:
        raise TaskCenterError(f"附件超过大小上限 {MAX_ATTACH_BYTES // 1024 // 1024}MB")
    aid = f"att-{uuid.uuid4().hex[:10]}"
    stored = f"{aid}-{safe_name}"
    (_attach_dir(task_id) / stored).write_bytes(raw)
    summary = _summarize_attachment(safe_name, raw)
    sha = hashlib.sha256(raw).hexdigest()
    c = db.conn()
    c.execute("INSERT INTO tc_attachments(id,task_id,filename,stored_name,content_type,size,sha256,summary_json,created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)",
              (aid, task_id, safe_name, stored, content_type or "", len(raw), sha, _dumps(summary), _now()))
    c.commit(); c.close()
    return {"id": aid, "filename": safe_name, "size": len(raw), "sha256": sha,
            "summary": summary, "stored_in": "服务端受控目录 taskcenter_attachments"}


def list_attachments(task_id):
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_attachments WHERE task_id=? ORDER BY created_at", (task_id,)).fetchall()
    c.close()
    return [{"id": r["id"], "filename": r["filename"], "size": r["size"],
             "sha256": r["sha256"], "summary": _loads(r["summary_json"], {}),
             "created_at": r["created_at"]} for r in rows]


# ---------------------------------------------------------------- 事件总线
def publish_event(kind, payload):
    """站内事件总线（DB 事件日志落库）：站内事件→路由规则→平台推送。

    M 线统一事件总线就绪后本函数为替换接缝；当前路由规则：
    task_completed 且任务来源 IM → 回推原会话并附审批入口；
    task_completed 且来源定时且推送渠道为 IM 绑定 → 推送结果。
    """
    ensure_schema()
    eid = f"evt-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO tc_event_log(id,kind,payload_json,created_at) VALUES(?,?,?,?)",
              (eid, kind, _dumps(payload), _now()))
    c.commit(); c.close()
    actions = []
    try:
        if kind == "task_completed":
            task = get_task(payload.get("task_id"))
            if task:
                if task["source"] == "im" and task.get("source_ref"):
                    ref = _loads(task["source_ref"], {})
                    actions.append(push_im_result(ref.get("platform"), ref.get("channel_id"), task))
                elif task["source"] == "schedule" and payload.get("push_channel"):
                    actions.append(push_schedule_result(payload["push_channel"], task))
    except Exception as e:
        actions.append({"action": "route_error", "detail": f"{type(e).__name__}: {str(e)[:160]}"})
    return {"event_id": eid, "kind": kind, "actions": actions}


def list_events(limit=50):
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_event_log ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    c.close()
    return [{"id": r["id"], "kind": r["kind"], "payload": _loads(r["payload_json"], {}),
             "created_at": r["created_at"]} for r in rows]


# ---------------------------------------------------------------- 任务执行
def _task_row(r):
    return {"id": r["id"], "title": r["title"], "instruction": r["instruction"],
            "template_id": r["template_id"], "suite_id": r["suite_id"],
            "route": _loads(r["route_json"], {}), "status": r["status"],
            "loop_run_id": r["loop_run_id"], "result": _loads(r["result_json"], None),
            "approval_status": r["approval_status"], "decided_by": r["decided_by"],
            "decided_at": r["decided_at"], "source": r["source"],
            "source_ref": r["source_ref"], "created_by": r["created_by"],
            "attachments": _loads(r["attachments_json"], []),
            "error": r["error"], "created_at": r["created_at"],
            "finished_at": r["finished_at"]}


def get_task(task_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_tasks WHERE id=?", (task_id,)).fetchone()
    c.close()
    return _task_row(r) if r else None


def list_tasks(status=None, approval_status=None, limit=50):
    ensure_schema()
    c = db.conn()
    sql, params = "SELECT * FROM tc_tasks WHERE 1=1", []
    if status:
        sql += " AND status=?"; params.append(status)
    if approval_status:
        sql += " AND approval_status=?"; params.append(approval_status)
    sql += " ORDER BY created_at DESC LIMIT ?"; params.append(int(limit))
    rows = c.execute(sql, params).fetchall()
    c.close()
    return [_task_row(r) for r in rows]


def _compose_question(instruction, template_id, attachments):
    parts = []
    tpl = get_template(template_id) if template_id else None
    if tpl:
        parts.append(tpl["scaffold"])
    parts.append(instruction)
    for a in attachments or []:
        s = a.get("summary") or {}
        desc = f"附件「{a['filename']}」"
        if s.get("rows") is not None:
            desc += f"：{s['rows']} 行，列 {s.get('columns')}"
            if s.get("numeric_sums"):
                desc += f"，数值合计 {s['numeric_sums']}"
        elif s.get("excerpt"):
            desc += f"：{s['excerpt'][:200]}"
        parts.append(desc)
    return "\n".join(parts)


def _office_tools(task):
    """办公套件自定义循环工具集（挂在 LoopEngine 上，不改引擎）。"""
    from ..agents.loop_engine import LoopTool, ToolOutcome, make_evidence
    attachments = task.get("attachments") or []

    def attachment_evidence(state, **_args):
        evs = []
        for a in attachments:
            s = a.get("summary") or {}
            evs.append(make_evidence(
                state.next_ev_seq(), "source", f"附件 {a['filename']}",
                "taskcenter_attachment", tool="tc_attachment_evidence",
                key_numbers={"size": a.get("size"), "rows": s.get("rows")},
                detail={"summary": s, "sha256": a.get("sha256")}))
        if not evs:
            evs.append(make_evidence(
                state.next_ev_seq(), "source", "任务指令（无附件）",
                "taskcenter_instruction", tool="tc_attachment_evidence",
                detail={"instruction": task["instruction"][:300]}))
        return ToolOutcome(ok=True, evidence=evs,
                           summary=f"附件取证 {len(evs)} 条")

    def site_snapshot(state, **_args):
        from ..sources.registry import list_sources
        from .hotspots import top_hotspots
        sources = list_sources()
        items = sources.get("items") or sources.get("sources") or []
        if isinstance(sources, list):
            items = sources
        by_status = {}
        for s in items:
            by_status[s.get("status")] = by_status.get(s.get("status"), 0) + 1
        hot = top_hotspots("all", 5)
        state.ctx["snapshot"] = {"source_total": len(items), "by_status": by_status,
                                 "hotspot_top": [{"title": h.get("topic") or h.get("title"),
                                                  "velocity": h.get("velocity")} for h in hot]}
        ev = make_evidence(state.next_ev_seq(), "trend", "站内数据快照",
                           "commercepilot_site", tool="tc_site_snapshot",
                           key_numbers={"source_total": len(items), "hotspot_count": len(hot)},
                           detail=state.ctx["snapshot"])
        return ToolOutcome(ok=True, evidence=[ev],
                           summary=f"站内快照：数据源 {len(items)} 个，热点 {len(hot)} 条")

    def draft_output(state, **_args):
        snap = state.ctx.get("snapshot") or {}
        lines = [f"# 办公任务草稿：{task['title']}", "",
                 f"任务：{task['instruction']}", ""]
        for a in attachments:
            s = a.get("summary") or {}
            scale = f"{s['rows']} 行数据" if s.get("rows") is not None else f"{s.get('chars', '—')} 字"
            lines.append(f"- 附件「{a['filename']}」：{scale}"
                         + (f"，数值合计 {s['numeric_sums']}" if s.get("numeric_sums") else ""))
        if snap:
            lines += ["", f"站内数据源 {snap.get('source_total')} 个（状态分布 {snap.get('by_status')}），"
                          f"热点 TOP：{'、'.join(str(h.get('title') or '（无标题）') for h in snap.get('hotspot_top') or [])}"]
        lines += ["", "（本草稿由规则版办公循环生成，数字来自站内快照与附件摘要，待人工批准后使用）"]
        draft = "\n".join(lines)
        state.ctx["draft_markdown"] = draft
        ev = make_evidence(state.next_ev_seq(), "draft", "办公草稿已生成",
                           "taskcenter_office", tool="tc_draft_output",
                           detail={"chars": len(draft)})
        return ToolOutcome(ok=True, evidence=[ev], summary="草稿已生成")

    def has_source(state):
        return any(e["kind"] == "source" for e in state.evidence)

    return [
        LoopTool("tc_attachment_evidence", "附件取证（受控目录摘要）", ("source",), attachment_evidence),
        LoopTool("tc_site_snapshot", "站内数据快照（数据源/热点）", ("trend", "source"), site_snapshot),
        LoopTool("tc_draft_output", "生成办公草稿", ("draft",), draft_output, prerequisites=has_source),
    ]


def _office_conclude(state):
    from ..agents.loop_engine import _critic_gate
    draft = state.ctx.get("draft_markdown") or ""
    claims = [{"kind": "office", "agent": "Reporter", "text": draft[:80],
               "evidence_ids": [e["id"] for e in state.evidence]}]
    hard = [] if draft else ["办公草稿未生成"]
    context = {"real_product_count": len(state.evidence), "min_real_products": 1,
               "platforms": [], "distinct_shops": 0, "demo_ratio": 0.0,
               "data_status": "real", "candidate": {}, "breakdown": {}}
    gate = _critic_gate(claims, state.evidence, context, hard, sample_label="证据样本")
    if gate["passed"]:
        verdict, label = "draft_ready", "草稿已生成（待人工批准）"
        text = f"办公任务完成：基于 {len(state.evidence)} 条证据生成草稿，待人工批准后使用。"
    else:
        verdict, label = "insufficient_evidence", "证据不足"
        text = "办公任务未通过门禁：" + "；".join(gate["reasons"])
    conclusion = {"verdict": verdict, "verdict_label": label, "conclusion": text,
                  "gate": gate, "claims": claims, "draft_markdown": draft,
                  "analysis_mode": "loop_custom_office", "mode_label": "办公任务（自主循环）",
                  "missing_items": gate["reasons"],
                  "next_actions": ["人工批准草稿后使用"] if gate["passed"] else ["补齐附件或站内数据后重跑"]}
    return conclusion, gate, "completed" if gate["passed"] else "blocked_by_critic"


def _run_task_loop(task):
    """按套件 loop_kind 分发到 LoopEngine（只读复用，不改引擎）。"""
    from ..agents.loop_engine import (LoopConfig, RulePlanner, make_reflect_fn,
                                      run_loop_custom, run_loop_task)
    route = task["route"]
    kind = route.get("loop_kind") or "custom"
    question = _compose_question(task["instruction"], task.get("template_id"), task.get("attachments"))
    if kind == "analysis":
        q = question if len(question) >= 6 else question + "，请给出结论"
        return run_loop_task("analysis", {"question": q, "market": "both", "budget_cny": 10000},
                             config=LoopConfig(mode="auto"))
    if kind == "hotspot":
        kw = re.sub(r"(热点|简报|解读|分析|帮我|请|一下|的|当前|看看)", "", task["instruction"]).strip()[:20]
        return run_loop_task("hotspot", {"market": "all", "keyword": kw, "question": question},
                             config=LoopConfig(mode="auto"))
    if kind == "support":
        text = task["instruction"]
        for a in task.get("attachments") or []:
            ex = (a.get("summary") or {}).get("excerpt")
            if ex:
                text += f"\n附件内容摘录：{ex[:300]}"
        return run_loop_task("support", {"text": text}, config=LoopConfig(mode="auto"))
    tools = _office_tools(task)
    planner = RulePlanner(tools, priority=["tc_attachment_evidence", "tc_site_snapshot", "tc_draft_output"])
    reflect = make_reflect_fn(["source", "trend", "draft"], tools)
    return run_loop_custom(tools, planner, reflect, _office_conclude,
                           config=LoopConfig(mode="rule"), task_kind="custom",
                           question=question, payload={"task_id": task["id"]})


def _execute_task(task_id, push_channel=None):
    task = get_task(task_id)
    if not task:
        return None
    c = db.conn()
    c.execute("UPDATE tc_tasks SET status='running' WHERE id=?", (task_id,))
    c.commit(); c.close()
    try:
        run = _run_task_loop(task)
        conclusion = run.get("conclusion") or {}
        loop_meta = conclusion.get("loop") or {}
        result = {
            "verdict": conclusion.get("verdict"), "verdict_label": conclusion.get("verdict_label"),
            "conclusion": conclusion.get("conclusion"), "loop_run_id": run.get("run_id"),
            "loop_status": run.get("status"), "mode": run.get("mode"),
            "stop_reason": run.get("stop_reason"), "steps": run.get("steps"),
            "evidence_count": len(run.get("evidence") or []),
            "gate_passed": (run.get("gate") or {}).get("passed"),
            "gate_reasons": (run.get("gate") or {}).get("reasons") or [],
            "draft_excerpt": (conclusion.get("draft") or conclusion.get("draft_markdown") or "")[:400],
            "ticket_id": conclusion.get("ticket_id"),
            "requires_approval": True,
            "approval_note": "产出已进入待批准，人工批准前不作为最终结论使用",
        }
        status = "completed" if run.get("status") in ("completed", "blocked_by_critic") else "failed"
        c = db.conn()
        c.execute("UPDATE tc_tasks SET status=?, loop_run_id=?, result_json=?, finished_at=? WHERE id=?",
                  (status, run.get("run_id"), _dumps(result), _now(), task_id))
        c.commit(); c.close()
    except Exception as e:
        c = db.conn()
        c.execute("UPDATE tc_tasks SET status='failed', error=?, finished_at=? WHERE id=?",
                  (f"{type(e).__name__}: {str(e)[:300]}", _now(), task_id))
        c.commit(); c.close()
        result = {"error": str(e)[:300]}
    publish_event("task_completed", {"task_id": task_id, "push_channel": push_channel})
    return get_task(task_id)


def create_task(instruction, template_id=None, suite_id=None, attachments=None,
                actor=None, source="web", source_ref=None, wait=False, push_channel=None):
    ensure_schema()
    instruction = (instruction or "").strip()
    if len(instruction) < 4:
        raise TaskCenterError("任务指令至少 4 个字，请一句话说清要做什么")
    actor = actor or {"username": "operator", "role": "operator"}
    att_names = [a.get("filename", "") for a in (attachments or [])]
    route = route_task(instruction, template_id=template_id, suite_id=suite_id,
                       attachment_names=att_names)
    task_id = f"task-{uuid.uuid4().hex[:10]}"
    title = instruction[:40]
    c = db.conn()
    c.execute("INSERT INTO tc_tasks(id,title,instruction,template_id,suite_id,route_json,status,"
              "approval_status,source,source_ref,created_by,attachments_json,created_at) "
              "VALUES(?,?,?,?,?,?, 'queued','pending',?,?,?,?,?)",
              (task_id, title, instruction, template_id, route["suite_id"], _dumps(route),
               source, _dumps(source_ref) if isinstance(source_ref, dict) else source_ref,
               actor.get("username"), "[]", _now()))
    c.commit(); c.close()
    stored = []
    for a in attachments or []:
        stored.append(store_attachment(task_id, a.get("filename", "attachment.txt"),
                                       content_b64=a.get("content_base64"),
                                       content_text=a.get("content_text"),
                                       content_type=a.get("content_type", "")))
    c = db.conn()
    c.execute("UPDATE tc_tasks SET attachments_json=? WHERE id=?", (_dumps(stored), task_id))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.task.create",
                 "tc_task", task_id, {"suite_id": route["suite_id"], "source": source,
                                      "route_source": route["route_source"]})
    if wait:
        return _execute_task(task_id, push_channel=push_channel)
    # actor 传播（桥接守卫）：后台任务执行继承创建者的操作者身份
    from ..config import current_actor
    _actor = current_actor.get() or actor

    def _bg_with_actor():
        if _actor:
            current_actor.set(_actor)
        _execute_task(task_id, push_channel)

    threading.Thread(target=_bg_with_actor, daemon=True).start()
    return get_task(task_id)


def decide_task(task_id, decision, actor):
    task = get_task(task_id)
    if not task:
        raise TaskCenterError("任务不存在", 404)
    if decision not in ("approve", "reject"):
        raise TaskCenterError("决策必须是 approve 或 reject")
    if task["status"] in ("queued", "running"):
        raise TaskCenterError("任务尚未执行完成，暂不能批准")
    new_status = "approved" if decision == "approve" else "rejected"
    c = db.conn()
    c.execute("UPDATE tc_tasks SET approval_status=?, decided_by=?, decided_at=? WHERE id=?",
              (new_status, actor.get("username"), _now(), task_id))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"),
                 f"taskcenter.task.{decision}", "tc_task", task_id, {})
    return get_task(task_id)


# ---------------------------------------------------------------- 技能
def _skill_enabled(name):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT enabled FROM tc_skill_state WHERE skill_name=?", (name,)).fetchone()
    c.close()
    return True if r is None else bool(r["enabled"])


def list_skills_managed():
    """技能市场列表：同源 skills_registry + 启停叠加 + 已批准导入技能。"""
    ensure_schema()
    from ..skills_registry import list_skills
    items = []
    for s in list_skills():
        items.append({**s, "source": "registry", "source_label": "技能注册表（与管理后台同源）",
                      "enabled": _skill_enabled(s["name"]) if s.get("valid") else False})
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_skill_imports WHERE status='approved' ORDER BY created_at").fetchall()
    c.close()
    for r in rows:
        m = _loads(r["manifest_json"], {})
        items.append({"name": r["name"], "version": r["version"],
                      "title": m.get("title", ""), "description": m.get("description", ""),
                      "category": m.get("category", ""), "tools": m.get("tools", []),
                      "eval_case_count": len(m.get("eval_cases", [])), "valid": True,
                      "source": "imported", "source_label": "文件导入（已审查批准）",
                      "enabled": _skill_enabled(r["name"])})
    return {"items": items, "total": len(items),
            "enabled_count": sum(1 for i in items if i.get("enabled")),
            "source_note": "已装技能与管理后台 Skill 管理同源（skills_registry）；启停为任务中心叠加状态"}


def set_skill_enabled(name, enabled, actor):
    known = {s["name"] for s in list_skills_managed()["items"]}
    if name not in known:
        raise TaskCenterError(f"技能 {name} 不存在", 404)
    c = db.conn()
    c.execute("INSERT INTO tc_skill_state(skill_name,enabled,updated_at,updated_by) VALUES(?,?,?,?) "
              "ON CONFLICT(skill_name) DO UPDATE SET enabled=excluded.enabled, "
              "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
              (name, 1 if enabled else 0, _now(), actor.get("username")))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"),
                 "taskcenter.skill.enable" if enabled else "taskcenter.skill.disable",
                 "skill", name, {})
    return {"name": name, "enabled": bool(enabled)}


def trial_skill(name):
    """样例试运行：注册表技能走 run_skill_eval 确定性执行自带用例；
    导入技能无注册表执行器时逐条校验用例形态并明示 skipped。"""
    from ..skills_registry import load_skill, run_skill_eval
    skill = load_skill(name)
    if skill is not None:
        if not skill.get("valid"):
            return {"skill": name, "source": "registry", "error": skill.get("error"),
                    "passed": 0, "total": 0, "details": []}
        out = run_skill_eval(skill)
        out["source"] = "registry"
        out["trial_note"] = "样例试运行：确定性执行技能自带评估用例（非真实业务数据）"
        return out
    c = db.conn()
    r = c.execute("SELECT * FROM tc_skill_imports WHERE name=? AND status='approved'", (name,)).fetchone()
    c.close()
    if not r:
        raise TaskCenterError(f"技能 {name} 不存在", 404)
    m = _loads(r["manifest_json"], {})
    details = [{"case": case.get("id"), "status": "skipped",
                "note": "导入技能尚无注册表执行器，用例形态已校验（input/expect 齐备），待并入注册表后可确定性执行"}
               if case.get("input") is not None and case.get("expect") is not None
               else {"case": case.get("id"), "status": "failed", "note": "用例缺 input/expect"}
               for case in m.get("eval_cases", [])]
    return {"skill": name, "version": r["version"], "source": "imported",
            "passed": 0, "total": len(details),
            "skipped": sum(1 for d in details if d["status"] == "skipped"),
            "pass_rate": 0.0, "details": details,
            "trial_note": "导入技能试运行：仅校验用例形态，未冒充执行通过"}


def import_skill(manifest, actor, filename=""):
    """从文件导入审查：manifest 校验（字段/用例数/工具已知性）→待审查。"""
    ensure_schema()
    if isinstance(manifest, str):
        try:
            manifest = json.loads(manifest)
        except Exception:
            raise TaskCenterError("导入文件不是合法 JSON（技能 manifest 须为 JSON）")
    if not isinstance(manifest, dict):
        raise TaskCenterError("技能 manifest 必须是 JSON 对象")
    checks = []
    required = ("name", "version", "tools", "prompt_points", "eval_cases")
    missing = [f for f in required if f not in manifest]
    checks.append({"check": "必填字段", "ok": not missing,
                   "detail": f"缺字段：{missing}" if missing else "name/version/tools/prompt_points/eval_cases 齐备"})
    cases = manifest.get("eval_cases") or []
    checks.append({"check": "评估用例数 ≥3", "ok": len(cases) >= 3, "detail": f"共 {len(cases)} 条"})
    unknown_tools = [t for t in (manifest.get("tools") or []) if t not in TOOL_IDS]
    checks.append({"check": "工具均在工具注册表内", "ok": not unknown_tools,
                   "detail": f"未知工具：{unknown_tools}" if unknown_tools else "工具均可识别"})
    name = str(manifest.get("name") or "").strip()
    existing = {s["name"] for s in list_skills_managed()["items"]}
    checks.append({"check": "名称不与已装技能冲突", "ok": bool(name) and name not in existing,
                   "detail": "名称为空或与已装技能重名" if (not name or name in existing) else "名称可用"})
    valid = all(ch["ok"] for ch in checks)
    imp_id = f"imp-{uuid.uuid4().hex[:10]}"
    review = {"checks": checks, "valid": valid, "filename": filename,
              "note": "审查通过仅代表 manifest 形态合法；批准后进入可用技能列表，执行器并入注册表需协调者合并"}
    c = db.conn()
    c.execute("INSERT INTO tc_skill_imports(id,name,version,manifest_json,review_json,status,created_by,created_at) "
              "VALUES(?,?,?,?,?,'pending_review',?,?)",
              (imp_id, name or "(未命名)", str(manifest.get("version") or ""), _dumps(manifest),
               _dumps(review), actor.get("username"), _now()))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.skill.import",
                 "tc_skill_import", imp_id, {"name": name, "valid": valid})
    return get_import(imp_id)


def get_import(import_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_skill_imports WHERE id=?", (import_id,)).fetchone()
    c.close()
    if not r:
        return None
    return {"id": r["id"], "name": r["name"], "version": r["version"],
            "manifest": _loads(r["manifest_json"], {}), "review": _loads(r["review_json"], {}),
            "status": r["status"], "created_by": r["created_by"],
            "decided_by": r["decided_by"], "created_at": r["created_at"],
            "decided_at": r["decided_at"]}


def list_imports(status=None):
    ensure_schema()
    c = db.conn()
    if status:
        rows = c.execute("SELECT id FROM tc_skill_imports WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
    else:
        rows = c.execute("SELECT id FROM tc_skill_imports ORDER BY created_at DESC").fetchall()
    c.close()
    return [get_import(r["id"]) for r in rows]


def decide_import(import_id, decision, actor):
    imp = get_import(import_id)
    if not imp:
        raise TaskCenterError("导入记录不存在", 404)
    if imp["status"] != "pending_review":
        raise TaskCenterError("该导入已审查完成，不可重复决策")
    if decision == "approve" and not imp["review"].get("valid"):
        raise TaskCenterError("审查未通过的技能不可批准（请按审查明细修正后重新导入）")
    new_status = "approved" if decision == "approve" else "rejected"
    c = db.conn()
    c.execute("UPDATE tc_skill_imports SET status=?, decided_by=?, decided_at=? WHERE id=?",
              (new_status, actor.get("username"), _now(), import_id))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"),
                 f"taskcenter.skill.import_{decision}", "tc_skill_import", import_id,
                 {"name": imp["name"]})
    return get_import(import_id)


# ---------------------------------------------------------------- 连接器目录
IM_PLATFORMS = [
    {"id": "dingtalk", "label": "钉钉", "adapter_source": "connectors_registry"},
    {"id": "feishu", "label": "飞书", "adapter_source": "connectors_registry"},
    {"id": "wecom", "label": "企业微信", "adapter_source": "connectors_registry"},
    {"id": "generic_webhook", "label": "通用 Webhook", "adapter_source": "connectors_registry"},
    {"id": "slack", "label": "Slack", "adapter_source": "notify_dispatch"},
    {"id": "telegram", "label": "Telegram", "adapter_source": "notify_dispatch"},
    {"id": "mock", "label": "Mock 频道（联调）", "adapter_source": "mock"},
]


def connector_catalog():
    """统一连接器目录：IM 平台连接器 + 数据源连接器（运营端只读）。"""
    from ..connectors.registry import list_connector_status
    from ..sources.registry import list_sources
    im_status = {c["id"]: c for c in list_connector_status()["connectors"]}
    im_items = []
    for p in IM_PLATFORMS:
        st = im_status.get(p["id"])
        if p["adapter_source"] == "connectors_registry" and st:
            im_items.append({"id": p["id"], "label": p["label"], "kind": "im",
                             "status": st["status"], "configured": st["configured"],
                             "missing_env": st["missing_env"],
                             "supports_approval_card": st["supports_approval_card"],
                             "supports_callback": st["supports_callback"],
                             "adapter": "real", "adapter_note": "既有连接器适配器（M 线持续扩展）",
                             "config_entry": "管理后台「连接器」页配置（运营端只读）",
                             "last_result": st.get("last_result")})
        elif p["adapter_source"] == "notify_dispatch":
            # M 线通知适配器已落地：状态读通知连接器注册表（needs_config 如实）
            try:
                from ..connectors import notify_dispatch
                nst = notify_dispatch.platform_status(p["id"])
            except Exception:
                nst = {}
            caps = nst.get("capabilities") or {}
            im_items.append({"id": p["id"], "label": p["label"], "kind": "im",
                             "status": nst.get("status") or "needs_config",
                             "configured": bool(nst.get("configured")),
                             "missing_env": nst.get("missing") or [],
                             "supports_approval_card": bool(caps.get("approval_card")),
                             "supports_callback": bool(caps.get("callback")),
                             "adapter": "real",
                             "adapter_note": "通知平台适配器（M 线），配置在管理后台「通知连接器」",
                             "config_entry": "管理后台「通知连接器」页配置（运营端只读）",
                             "last_result": nst.get("last_delivery_at")})
        elif p["id"] == "mock":
            im_items.append({"id": "mock", "label": p["label"], "kind": "im",
                             "status": "connected", "configured": True, "missing_env": [],
                             "supports_approval_card": True, "supports_callback": True,
                             "adapter": "mock", "adapter_note": "mock 适配器：回推落站内 outbox，用于全链路联调",
                             "config_entry": "无需配置", "last_result": None})
        else:
            im_items.append({"id": p["id"], "label": p["label"], "kind": "im",
                             "status": "adapter_pending", "configured": False,
                             "missing_env": [], "supports_approval_card": False,
                             "supports_callback": False, "adapter": "mock",
                             "adapter_note": "M 线适配器未就绪：频道层以 mock 适配器验证全链路（借用候选 octop-gateway / 官方 SDK）",
                             "config_entry": "管理后台「连接器」页（适配器就绪后配置）",
                             "last_result": None})
    src = list_sources()
    src_items = src.get("items") or src.get("sources") or (src if isinstance(src, list) else [])
    ds_items = [{"id": s.get("id"), "label": s.get("name"), "kind": "data_source",
                 "platform": s.get("platform"), "status": s.get("status"),
                 "detail": s.get("detail"), "last_checked": s.get("last_checked"),
                 "config_entry": "管理后台「数据源」页配置（运营端只读）"} for s in src_items]
    return {"im": im_items, "data_sources": ds_items,
            "im_configured_count": sum(1 for i in im_items if i["configured"]),
            "data_source_total": len(ds_items),
            "note": "运营端只读状态：配置修改在管理后台完成；连接测试结果如实呈现，不冒充连通"}


def test_connector(kind, connector_id, actor):
    if kind == "im":
        if connector_id == "mock":
            return {"id": "mock", "kind": "im", "ok": True, "status": "connected",
                    "adapter": "mock", "detail": "mock 适配器自检通过（回推落站内 outbox）"}
        meta = next((p for p in IM_PLATFORMS if p["id"] == connector_id), None)
        if not meta:
            raise TaskCenterError(f"IM 平台 {connector_id} 不存在", 404)
        if meta["adapter_source"] == "notify_dispatch":
            from ..connectors import notify_dispatch
            result = notify_dispatch.send_test(connector_id)
            audit.record(actor.get("username"), actor.get("role"),
                         "taskcenter.connector.test", "connector",
                         connector_id, {"ok": bool(result.get("ok"))})
            return {"id": connector_id, "kind": "im",
                    "ok": bool(result.get("ok")),
                    "status": result.get("status") or "needs_config",
                    "adapter": "real",
                    "detail": result.get("detail") or result.get("message") or "连接测试已执行"}
        from ..connectors.base import NotifyMessage
        from ..connectors.registry import get_connector
        conn = get_connector(connector_id)
        if not conn.is_configured():
            return {"id": connector_id, "kind": "im", "ok": False, "status": "needs_config",
                    "adapter": "real",
                    "detail": f"未配置，缺失 env：{', '.join(conn.missing_env())}（请到管理后台配置）"}
        result = conn.notify(NotifyMessage(title="CommercePilot 连接测试",
                                           body="任务中心连接器目录发起的连接测试", kind="test"))
        audit.record(actor.get("username"), actor.get("role"), "taskcenter.connector.test",
                     "connector", connector_id, {"ok": result.ok})
        return {"id": connector_id, "kind": "im", "ok": result.ok, "status": result.status,
                "adapter": "real", "detail": result.detail, "target": result.target}
    if kind == "data_source":
        from ..sources.registry import list_sources
        src = list_sources()
        items = src.get("items") or src.get("sources") or (src if isinstance(src, list) else [])
        item = next((s for s in items if s.get("id") == connector_id), None)
        if not item:
            raise TaskCenterError(f"数据源 {connector_id} 不存在", 404)
        return {"id": connector_id, "kind": "data_source",
                "ok": item.get("status") in ("available", "connected"),
                "status": item.get("status"), "adapter": "registry",
                "detail": item.get("detail"), "last_checked": item.get("last_checked"),
                "note": "数据源测试以注册表状态为准（真实刷新在管理后台数据源页执行）"}
    raise TaskCenterError("连接器类型必须是 im 或 data_source")


# ---------------------------------------------------------------- 定时任务
def _schedule_row(r):
    return {"id": r["id"], "name": r["name"], "instruction": r["instruction"],
            "template_id": r["template_id"], "suite_id": r["suite_id"],
            "period_kind": r["period_kind"], "period": _loads(r["period_json"], {}),
            "push_channel": r["push_channel"], "enabled": bool(r["enabled"]),
            "last_run_at": r["last_run_at"], "last_status": r["last_status"],
            "last_task_id": r["last_task_id"], "next_run_at": r["next_run_at"],
            "run_count": r["run_count"], "success_count": r["success_count"],
            "fail_count": r["fail_count"], "created_by": r["created_by"],
            "created_at": r["created_at"],
            "period_label": _period_label(r["period_kind"], _loads(r["period_json"], {}))}


def _period_label(kind, period):
    if kind == "interval":
        return f"每 {period.get('seconds')} 秒"
    if kind == "daily":
        return f"每天 {period.get('time', '09:00')}"
    if kind == "weekly":
        names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        return f"每{names[int(period.get('weekday', 0)) % 7]} {period.get('time', '09:00')}"
    return kind


def _validate_period(kind, period):
    period = period or {}
    if kind == "interval":
        seconds = int(period.get("seconds") or 0)
        if seconds < 5:
            raise TaskCenterError("间隔周期至少 5 秒")
        return {"seconds": seconds}
    if kind in ("daily", "weekly"):
        t = str(period.get("time") or "09:00")
        m = re.match(r"^(\d{1,2}):(\d{2})$", t)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise TaskCenterError("时间格式须为 HH:MM（如 09:00）")
        out = {"time": f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"}
        if kind == "weekly":
            wd = int(period.get("weekday") or 0)
            if wd < 0 or wd > 6:
                raise TaskCenterError("weekday 须为 0-6（周一至周日）")
            out["weekday"] = wd
        return out
    raise TaskCenterError("周期类型必须是 interval/daily/weekly")


def _build_trigger(kind, period):
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    if kind == "interval":
        return IntervalTrigger(seconds=int(period["seconds"]))
    hh, mm = period["time"].split(":")
    if kind == "daily":
        return CronTrigger(hour=int(hh), minute=int(mm))
    return CronTrigger(day_of_week=int(period["weekday"]), hour=int(hh), minute=int(mm))


def job_run_schedule(schedule_id):
    """APScheduler job 函数（模块级，供 jobstore 持久化引用）。"""
    return run_schedule_once(schedule_id, trigger="scheduler")


def _get_scheduler():
    from .. import foundation
    if foundation._scheduler is None or not foundation._scheduler.running:
        foundation.start_foundation()
    return foundation._scheduler


def sync_schedule_job(schedule):
    """把定时任务注册/更新到既有 APScheduler（foundation 落库调度器）。"""
    ensure_schema()
    try:
        scheduler = _get_scheduler()
        job_id = f"taskcenter-{schedule['id']}"
        if not schedule["enabled"]:
            if scheduler.get_job(job_id):
                scheduler.remove_job(job_id)
            _set_next_run(schedule["id"], None)
            return {"registered": False, "reason": "已停用，job 已移除"}
        trigger = _build_trigger(schedule["period_kind"], schedule["period"])
        job = scheduler.add_job(job_run_schedule, trigger, args=[schedule["id"]],
                                id=job_id, replace_existing=True)
        nxt = job.next_run_time.isoformat() if job.next_run_time else None
        _set_next_run(schedule["id"], nxt)
        return {"registered": True, "job_id": job_id, "next_run_at": nxt,
                "scheduler": "apscheduler (foundation SQLAlchemyJobStore)"}
    except Exception as e:
        return {"registered": False, "reason": f"{type(e).__name__}: {str(e)[:160]}"}


def _set_next_run(schedule_id, nxt):
    c = db.conn()
    c.execute("UPDATE tc_schedules SET next_run_at=? WHERE id=?", (nxt, schedule_id))
    c.commit(); c.close()


def get_schedule(schedule_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_schedules WHERE id=?", (schedule_id,)).fetchone()
    c.close()
    return _schedule_row(r) if r else None


def list_schedules():
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_schedules ORDER BY created_at DESC").fetchall()
    c.close()
    out = []
    for r in rows:
        s = _schedule_row(r)
        suite = get_suite(s["suite_id"]) if s["suite_id"] else None
        s["suite_label"] = suite["label"] if suite else s["suite_id"]
        out.append(s)
    return out


def create_schedule(name, instruction, period_kind, period, suite_id=None,
                    template_id=None, push_channel="in_site", actor=None):
    ensure_schema()
    actor = actor or {"username": "operator", "role": "operator"}
    if not (name or "").strip():
        raise TaskCenterError("定时任务名称不能为空")
    if len((instruction or "").strip()) < 4:
        raise TaskCenterError("任务内容至少 4 个字")
    period = _validate_period(period_kind, period)
    route = route_task(instruction, template_id=template_id, suite_id=suite_id)
    sid = f"sched-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO tc_schedules(id,name,instruction,template_id,suite_id,period_kind,"
              "period_json,push_channel,enabled,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,1,?,?)",
              (sid, name.strip(), instruction.strip(), template_id, route["suite_id"],
               period_kind, _dumps(period), push_channel or "in_site",
               actor.get("username"), _now()))
    c.commit(); c.close()
    sync = sync_schedule_job(get_schedule(sid))
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.schedule.create",
                 "tc_schedule", sid, {"period_kind": period_kind, "sync": sync})
    return {**get_schedule(sid), "scheduler_sync": sync, "route": route}


def update_schedule(schedule_id, fields, actor):
    sched = get_schedule(schedule_id)
    if not sched:
        raise TaskCenterError("定时任务不存在", 404)
    period_kind = fields.get("period_kind", sched["period_kind"])
    period = _validate_period(period_kind, fields.get("period", sched["period"]))
    c = db.conn()
    c.execute("UPDATE tc_schedules SET name=?, instruction=?, suite_id=?, period_kind=?, "
              "period_json=?, push_channel=? WHERE id=?",
              (fields.get("name", sched["name"]), fields.get("instruction", sched["instruction"]),
               fields.get("suite_id", sched["suite_id"]), period_kind, _dumps(period),
               fields.get("push_channel", sched["push_channel"]), schedule_id))
    c.commit(); c.close()
    sync = sync_schedule_job(get_schedule(schedule_id))
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.schedule.update",
                 "tc_schedule", schedule_id, {"sync": sync})
    return {**get_schedule(schedule_id), "scheduler_sync": sync}


def set_schedule_enabled(schedule_id, enabled, actor):
    sched = get_schedule(schedule_id)
    if not sched:
        raise TaskCenterError("定时任务不存在", 404)
    c = db.conn()
    c.execute("UPDATE tc_schedules SET enabled=? WHERE id=?", (1 if enabled else 0, schedule_id))
    c.commit(); c.close()
    sync = sync_schedule_job(get_schedule(schedule_id))
    audit.record(actor.get("username"), actor.get("role"),
                 "taskcenter.schedule.enable" if enabled else "taskcenter.schedule.disable",
                 "tc_schedule", schedule_id, {"sync": sync})
    return {**get_schedule(schedule_id), "scheduler_sync": sync}


def delete_schedule(schedule_id, actor):
    sched = get_schedule(schedule_id)
    if not sched:
        raise TaskCenterError("定时任务不存在", 404)
    try:
        scheduler = _get_scheduler()
        if scheduler.get_job(f"taskcenter-{schedule_id}"):
            scheduler.remove_job(f"taskcenter-{schedule_id}")
    except Exception:
        pass
    c = db.conn()
    c.execute("DELETE FROM tc_schedules WHERE id=?", (schedule_id,))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.schedule.delete",
                 "tc_schedule", schedule_id, {})
    return {"deleted": schedule_id}


def run_schedule_once(schedule_id, trigger="manual", actor=None):
    sched = get_schedule(schedule_id)
    if not sched:
        raise TaskCenterError("定时任务不存在", 404)
    run_id = f"srun-{uuid.uuid4().hex[:10]}"
    started = _now()
    c = db.conn()
    c.execute("INSERT INTO tc_schedule_runs(id,schedule_id,status,started_at) VALUES(?,?,'running',?)",
              (run_id, schedule_id, started))
    c.commit(); c.close()
    actor = actor or {"username": sched["created_by"] or "scheduler", "role": "operator"}
    try:
        task = create_task(sched["instruction"], template_id=sched["template_id"],
                           suite_id=sched["suite_id"], actor=actor, source="schedule",
                           source_ref={"schedule_id": schedule_id, "run_id": run_id},
                           wait=True, push_channel=sched["push_channel"])
        ok = task["status"] == "completed"
        detail = {"trigger": trigger, "task_id": task["id"], "loop_run_id": task.get("loop_run_id"),
                  "verdict": (task.get("result") or {}).get("verdict"),
                  "push_channel": sched["push_channel"]}
        status = "success" if ok else "failed"
    except Exception as e:
        task, ok = None, False
        detail = {"trigger": trigger, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        status = "failed"
    finished = _now()
    c = db.conn()
    c.execute("UPDATE tc_schedule_runs SET task_id=?, status=?, detail_json=?, finished_at=? WHERE id=?",
              (task["id"] if task else None, status, _dumps(detail), finished, run_id))
    c.execute("UPDATE tc_schedules SET last_run_at=?, last_status=?, last_task_id=?, "
              "run_count=run_count+1, success_count=success_count+?, fail_count=fail_count+? WHERE id=?",
              (finished, status, task["id"] if task else None, 1 if ok else 0, 0 if ok else 1, schedule_id))
    c.commit(); c.close()
    sync_schedule_job(get_schedule(schedule_id))
    return {"run_id": run_id, "schedule_id": schedule_id, "status": status,
            "task": task, "detail": detail, "started_at": started, "finished_at": finished}


def list_schedule_runs(schedule_id, limit=20):
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_schedule_runs WHERE schedule_id=? ORDER BY started_at DESC LIMIT ?",
                     (schedule_id, int(limit))).fetchall()
    c.close()
    return [{"id": r["id"], "schedule_id": r["schedule_id"], "task_id": r["task_id"],
             "status": r["status"], "detail": _loads(r["detail_json"], {}),
             "started_at": r["started_at"], "finished_at": r["finished_at"]} for r in rows]


def schedule_run_replay(run_id):
    """运行记录回放：复用 LoopEngine trace 回放（build_replay）。"""
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_schedule_runs WHERE id=?", (run_id,)).fetchone()
    c.close()
    if not r:
        raise TaskCenterError("运行记录不存在", 404)
    task = get_task(r["task_id"]) if r["task_id"] else None
    replay = None
    if task and task.get("loop_run_id"):
        from ..agents.loop_engine import build_replay
        replay = build_replay(task["loop_run_id"])
    return {"run": {"id": r["id"], "status": r["status"], "task_id": r["task_id"],
                    "detail": _loads(r["detail_json"], {}),
                    "started_at": r["started_at"], "finished_at": r["finished_at"]},
            "task": task, "replay": replay,
            "replay_note": "回放数据来自 LoopEngine trace（与运行回放页同源）" if replay else "该运行未产生 loop trace"}


def push_schedule_result(push_channel, task):
    if not push_channel or push_channel == "in_site":
        return {"action": "push_in_site", "detail": "结果已落站内任务列表（推送渠道：站内）"}
    if push_channel.startswith("im:"):
        binding_id = push_channel[3:]
        binding = get_binding(binding_id)
        if not binding:
            return {"action": "push_failed", "detail": f"IM 绑定 {binding_id} 不存在"}
        return push_im_result(binding["platform"], binding["channel_id"], task)
    if push_channel.startswith("connector:"):
        cid = push_channel.split(":", 1)[1]
        return _push_via_connector(cid, task, channel_id="")
    return {"action": "push_unknown", "detail": f"未知推送渠道 {push_channel}"}


# ---------------------------------------------------------------- IM 频道
def _binding_row(r):
    return {"id": r["id"], "platform": r["platform"], "channel_id": r["channel_id"],
            "channel_name": r["channel_name"], "suite_id": r["suite_id"],
            "owner_sender_id": r["owner_sender_id"],
            "allowed_users": _loads(r["allowed_users_json"], []),
            "require_mention": bool(r["require_mention"]),
            "approval_mode": r["approval_mode"], "enabled": bool(r["enabled"]),
            "created_by": r["created_by"], "created_at": r["created_at"]}


def get_binding(binding_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_im_bindings WHERE id=?", (binding_id,)).fetchone()
    c.close()
    return _binding_row(r) if r else None


def find_binding(platform, channel_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM tc_im_bindings WHERE platform=? AND channel_id=?",
                  (platform, channel_id)).fetchone()
    c.close()
    return _binding_row(r) if r else None


def list_bindings():
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_im_bindings ORDER BY created_at DESC").fetchall()
    c.close()
    out = []
    for r in rows:
        b = _binding_row(r)
        suite = get_suite(b["suite_id"]) if b["suite_id"] else None
        b["suite_label"] = suite["label"] if suite else b["suite_id"]
        meta = next((p for p in IM_PLATFORMS if p["id"] == b["platform"]), {})
        b["adapter"] = "real" if meta.get("adapter_source") == "connectors_registry" else "mock"
        b["adapter_note"] = ("既有连接器适配器" if b["adapter"] == "real"
                             else "mock 适配器（M 线真实适配器未就绪，回推落站内 outbox）")
        out.append(b)
    return out


def create_binding(platform, channel_id, channel_name, suite_id, owner_sender_id,
                   allowed_users, require_mention, approval_mode, actor):
    ensure_schema()
    if platform not in {p["id"] for p in IM_PLATFORMS}:
        raise TaskCenterError(f"IM 平台 {platform} 不支持")
    if not (channel_id or "").strip():
        raise TaskCenterError("频道/群 ID 不能为空")
    suite = get_suite(suite_id) if suite_id else None
    if suite_id and not suite:
        raise TaskCenterError(f"套件 {suite_id} 不存在", 404)
    if find_binding(platform, channel_id.strip()):
        raise TaskCenterError("该平台频道已绑定，请直接编辑既有绑定")
    bid = f"bind-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO tc_im_bindings(id,platform,channel_id,channel_name,suite_id,"
              "owner_sender_id,allowed_users_json,require_mention,approval_mode,enabled,created_by,created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?,1,?,?)",
              (bid, platform, channel_id.strip(), channel_name or "", suite_id or "office",
               owner_sender_id or "", _dumps(allowed_users or []),
               1 if require_mention else 0, approval_mode or "auto",
               actor.get("username"), _now()))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.im.binding_create",
                 "tc_im_binding", bid, {"platform": platform, "channel_id": channel_id})
    return get_binding(bid)


def update_binding(binding_id, fields, actor):
    binding = get_binding(binding_id)
    if not binding:
        raise TaskCenterError("频道绑定不存在", 404)
    c = db.conn()
    c.execute("UPDATE tc_im_bindings SET channel_name=?, suite_id=?, owner_sender_id=?, "
              "allowed_users_json=?, require_mention=?, approval_mode=?, enabled=? WHERE id=?",
              (fields.get("channel_name", binding["channel_name"]),
               fields.get("suite_id", binding["suite_id"]),
               fields.get("owner_sender_id", binding["owner_sender_id"]),
               _dumps(fields.get("allowed_users", binding["allowed_users"])),
               1 if fields.get("require_mention", binding["require_mention"]) else 0,
               fields.get("approval_mode", binding["approval_mode"]),
               1 if fields.get("enabled", binding["enabled"]) else 0, binding_id))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.im.binding_update",
                 "tc_im_binding", binding_id, {"fields": sorted(fields.keys())})
    return get_binding(binding_id)


def delete_binding(binding_id, actor):
    if not get_binding(binding_id):
        raise TaskCenterError("频道绑定不存在", 404)
    c = db.conn()
    c.execute("DELETE FROM tc_im_bindings WHERE id=?", (binding_id,))
    c.commit(); c.close()
    audit.record(actor.get("username"), actor.get("role"), "taskcenter.im.binding_delete",
                 "tc_im_binding", binding_id, {})
    return {"deleted": binding_id}


def _record_im_event(platform, channel_id, sender_id, sender_name, text, kind, task_id, detail):
    eid = f"imev-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO tc_im_events(id,platform,channel_id,sender_id,sender_name,text,kind,task_id,detail_json,created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?,?)",
              (eid, platform, channel_id, sender_id, sender_name, text, kind, task_id, _dumps(detail), _now()))
    c.commit(); c.close()
    return eid


def list_im_events(limit=50):
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_im_events ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    c.close()
    return [{"id": r["id"], "platform": r["platform"], "channel_id": r["channel_id"],
             "sender_id": r["sender_id"], "sender_name": r["sender_name"], "text": r["text"],
             "kind": r["kind"], "task_id": r["task_id"], "detail": _loads(r["detail_json"], {}),
             "created_at": r["created_at"]} for r in rows]


def list_im_outbox(limit=50):
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM tc_im_outbox ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    c.close()
    return [{"id": r["id"], "platform": r["platform"], "channel_id": r["channel_id"],
             "task_id": r["task_id"], "kind": r["kind"], "payload": _loads(r["payload_json"], {}),
             "status": r["status"], "adapter": r["adapter"], "created_at": r["created_at"]} for r in rows]


def _record_outbox(platform, channel_id, task_id, kind, payload, status, adapter):
    oid = f"out-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO tc_im_outbox(id,platform,channel_id,task_id,kind,payload_json,status,adapter,created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)",
              (oid, platform, channel_id, task_id, kind, _dumps(payload), status, adapter, _now()))
    c.commit(); c.close()
    return oid


def _approval_link(task_id):
    base = os.environ.get("TASKCENTER_PUBLIC_BASE", "")
    return f"{base}/ops/team?tab=taskcenter&task={task_id}"


def _push_via_connector(connector_id, task, channel_id=""):
    """经既有连接器推送接口回推（真实适配器）；未配置时如实记 needs_config 并落 outbox。"""
    from ..connectors.base import ApprovalRequest, NotifyMessage
    from ..connectors.registry import get_connector
    result = task.get("result") or {}
    body = (f"任务「{task['title']}」已完成：{result.get('verdict_label') or task['status']}。"
            f"{(result.get('conclusion') or '')[:200]}")
    try:
        conn = get_connector(connector_id)
    except KeyError:
        oid = _record_outbox(connector_id, channel_id, task["id"], "result",
                             {"title": task["title"], "body": body}, "failed", "real")
        return {"action": "push_failed", "outbox_id": oid, "adapter": "real",
                "detail": f"连接器 {connector_id} 不存在"}
    if not conn.is_configured():
        oid = _record_outbox(connector_id, channel_id, task["id"], "result",
                             {"title": task["title"], "body": body,
                              "approval_link": _approval_link(task["id"])},
                             "needs_config", "real")
        return {"action": "push_needs_config", "outbox_id": oid, "adapter": "real",
                "detail": f"连接器未配置（缺 {', '.join(conn.missing_env())}），结果已落 outbox 待配置后补发"}
    if task.get("approval_status") == "pending" and conn.supports_approval_card:
        req = ApprovalRequest(id=task["id"], kind="custom", ref_id=task["id"],
                              title=f"任务待批准：{task['title']}", summary=body[:300])
        sent = conn.send_approval_card(req, approve_url=_approval_link(task["id"]),
                                       reject_url=_approval_link(task["id"]))
        mode = "card"
    else:
        sent = conn.notify(NotifyMessage(title=f"任务完成：{task['title']}", body=body,
                                         link_url=_approval_link(task["id"]), kind="notice"))
        mode = "link"
    oid = _record_outbox(connector_id, channel_id, task["id"],
                         "approval_card" if mode == "card" else "result",
                         {"title": task["title"], "body": body, "approval_mode": mode,
                          "approval_link": _approval_link(task["id"])},
                         "sent" if sent.ok else "failed", "real")
    return {"action": "push_sent" if sent.ok else "push_failed", "outbox_id": oid,
            "adapter": "real", "approval_mode": mode, "detail": sent.detail,
            "approval_note": "审批卡片已发出，可在 IM 内完成审批" if mode == "card"
                             else "该平台不支持卡片审批，已降级为链接跳转审批（明示）"}


def push_im_result(platform, channel_id, task):
    """结果回推原会话：真实适配器走连接器推送接口，mock 落 outbox 明示。"""
    if not platform or not channel_id:
        return {"action": "push_skipped", "detail": "无回推目标（平台/频道缺失）"}
    meta = next((p for p in IM_PLATFORMS if p["id"] == platform), None)
    if meta and meta["adapter_source"] == "connectors_registry":
        return _push_via_connector(platform, task, channel_id=channel_id)
    binding = find_binding(platform, channel_id)
    result = task.get("result") or {}
    body = (f"任务「{task['title']}」已完成：{result.get('verdict_label') or task['status']}。"
            f"{(result.get('conclusion') or '')[:200]}")
    mode = "card" if (binding and binding["approval_mode"] in ("auto", "card")) else "link"
    if platform in ("slack", "telegram") and binding and binding["approval_mode"] == "link":
        mode = "link"
    payload = {"title": task["title"], "body": body, "approval_mode": mode,
               "approval_link": _approval_link(task["id"]),
               "approval_note": "mock 卡片：可在频道页模拟卡片按钮完成审批" if mode == "card"
                                else "该频道审批模式为链接跳转（平台不支持卡片审批时降级，明示）"}
    oid = _record_outbox(platform, channel_id, task["id"],
                         "approval_card" if mode == "card" else "result",
                         payload, "sent_mock", "mock")
    return {"action": "push_sent_mock", "outbox_id": oid, "adapter": "mock",
            "approval_mode": mode,
            "detail": "mock 适配器已回推（落站内 outbox，M 线真实适配器就绪后切换真实推送）"}


def _normalize_inbound(platform, payload):
    """入站归一化（对齐 octop-gateway InboundMessage 形态）：
    兼容归一化字段与钉钉/飞书常见回调形状的文本提取。"""
    p = payload or {}
    text = p.get("text") or ""
    if not text and isinstance(p.get("text"), dict):
        text = p["text"].get("content") or ""
    if not text:
        ev = p.get("event") or {}
        msg = ev.get("message") or {}
        content = msg.get("content") or ""
        try:
            text = json.loads(content).get("text", "") if content else ""
        except Exception:
            text = content
    if not text and isinstance(p.get("content"), dict):
        text = p["content"].get("text") or ""
    channel_id = str(p.get("channel_id") or p.get("chat_id") or p.get("conversationId")
                     or ((p.get("event") or {}).get("message") or {}).get("chat_id") or "")
    sender_id = str(p.get("sender_id") or p.get("senderId") or p.get("user_id")
                    or ((p.get("event") or {}).get("sender") or {}).get("sender_id", {}).get("open_id", "")
                    if isinstance(((p.get("event") or {}).get("sender") or {}).get("sender_id"), dict)
                    else p.get("sender_id") or "")
    mentioned = bool(p.get("mentioned_bot") or p.get("isInAtList") or p.get("atUsers")
                     or "@机器人" in text or "@bot" in text.lower() or "@CommercePilot" in text)
    clean = re.sub(r"@机器人|@bot|@CommercePilot", "", text, flags=re.I).strip()
    return {"platform": platform, "channel_id": channel_id, "sender_id": str(sender_id),
            "sender_name": p.get("sender_name") or p.get("senderNick") or "",
            "sender_role": p.get("sender_role") or "", "text": clean or text,
            "raw_text": text, "mentioned_bot": mentioned,
            "kind": p.get("kind") or "message",
            "task_id": p.get("task_id"), "decision": p.get("decision"),
            "message_id": p.get("message_id") or p.get("msgId") or ""}


def _sender_authorized(binding, msg):
    if msg.get("sender_role") == "owner":
        return True, "所有者（sender_role=owner）"
    if binding.get("owner_sender_id") and msg["sender_id"] == binding["owner_sender_id"]:
        return True, "频道所有者"
    if msg["sender_id"] and msg["sender_id"] in (binding.get("allowed_users") or []):
        return True, "授权成员"
    return False, "非所有者且不在授权成员名单"


def handle_im_callback(platform, payload, wait=True):
    """IM 入站回调→事件总线→站内任务事件→执行→回推（权限门禁+审计）。"""
    ensure_schema()
    msg = _normalize_inbound(platform, payload)
    binding = find_binding(platform, msg["channel_id"]) if msg["channel_id"] else None
    if not binding:
        _record_im_event(platform, msg["channel_id"], msg["sender_id"], msg["sender_name"],
                         msg["text"], "unbound", None, {"reason": "频道未绑定任务中心"})
        audit.record(msg["sender_id"] or "im-anonymous", "im", "taskcenter.im.unbound",
                     "tc_im_channel", msg["channel_id"], {"platform": platform})
        return {"accepted": False, "reason": "频道未绑定任务中心，请先在 IM 频道页完成绑定",
                "platform": platform, "channel_id": msg["channel_id"]}
    if not binding["enabled"]:
        _record_im_event(platform, msg["channel_id"], msg["sender_id"], msg["sender_name"],
                         msg["text"], "denied", None, {"reason": "绑定已停用"})
        return {"accepted": False, "reason": "该频道绑定已停用", "binding_id": binding["id"]}
    authorized, why = _sender_authorized(binding, msg)
    if not authorized:
        _record_im_event(platform, msg["channel_id"], msg["sender_id"], msg["sender_name"],
                         msg["text"], "denied", None, {"reason": why})
        audit.record(msg["sender_id"] or "im-anonymous", "im", "taskcenter.im.denied",
                     "tc_im_binding", binding["id"],
                     {"platform": platform, "channel_id": msg["channel_id"], "reason": why})
        oid = _record_outbox(platform, msg["channel_id"], None, "denied_notice",
                             {"body": "你不在该频道的授权名单内，任务未创建。如需下任务请联系频道所有者授权。"},
                             "sent_mock" if platform not in ("dingtalk", "feishu", "wecom", "generic_webhook") else "recorded",
                             "mock" if platform not in ("dingtalk", "feishu", "wecom", "generic_webhook") else "real")
        return {"accepted": False, "reason": f"权限拒绝：{why}（已审计）",
                "binding_id": binding["id"], "outbox_id": oid}
    # 审批卡片决策回调
    if msg["kind"] == "approval_decision" and msg.get("task_id"):
        decision = "approve" if msg.get("decision") in ("approve", "approved", "同意") else "reject"
        actor = {"username": msg["sender_name"] or msg["sender_id"], "role": "im"}
        task = decide_task(msg["task_id"], decision, actor)
        _record_im_event(platform, msg["channel_id"], msg["sender_id"], msg["sender_name"],
                         msg["text"], "approval_decision", task["id"],
                         {"decision": decision, "via": "im_card"})
        audit.record(actor["username"], "im", f"taskcenter.im.approval_{decision}",
                     "tc_task", task["id"], {"platform": platform})
        push = push_im_result(platform, msg["channel_id"], task)
        return {"accepted": True, "kind": "approval_decision", "task": task, "push": push,
                "authorized_by": why}
    if binding["require_mention"] and not msg["mentioned_bot"]:
        _record_im_event(platform, msg["channel_id"], msg["sender_id"], msg["sender_name"],
                         msg["text"], "ignored", None, {"reason": "未 @机器人（绑定要求 @ 触发）"})
        return {"accepted": False, "reason": "未 @机器人：该绑定要求群内 @机器人 触发",
                "binding_id": binding["id"]}
    if len(msg["text"].strip()) < 4:
        return {"accepted": False, "reason": "任务内容太短，请一句话说清要做什么"}
    publish_event("im_message_received", {"platform": platform, "channel_id": msg["channel_id"],
                                          "sender_id": msg["sender_id"], "binding_id": binding["id"]})
    actor = {"username": msg["sender_name"] or msg["sender_id"], "role": "im"}
    task = create_task(msg["text"], suite_id=binding["suite_id"], actor=actor, source="im",
                       source_ref={"platform": platform, "channel_id": msg["channel_id"],
                                   "binding_id": binding["id"], "sender_id": msg["sender_id"]},
                       wait=wait)
    _record_im_event(platform, msg["channel_id"], msg["sender_id"], msg["sender_name"],
                     msg["text"], "message", task["id"], {"authorized_by": why})
    audit.record(actor["username"], "im", "taskcenter.im.task_create", "tc_task",
                 task["id"], {"platform": platform, "channel_id": msg["channel_id"]})
    outbox = list_im_outbox(20)
    push = next((o for o in outbox if o["task_id"] == task["id"]), None)
    return {"accepted": True, "kind": "message", "task": task, "authorized_by": why,
            "push": push, "binding_id": binding["id"],
            "adapter": "real" if platform in ("dingtalk", "feishu", "wecom", "generic_webhook") else "mock"}


def overview():
    ensure_schema()
    suites = list_suites()
    skills = list_skills_managed()
    catalog = connector_catalog()
    tasks = list_tasks(limit=200)
    schedules = list_schedules()
    bindings = list_bindings()
    return {
        "suites": {"total": len(suites), "enabled": sum(1 for s in suites if s["enabled"])},
        "skills": {"total": skills["total"], "enabled": skills["enabled_count"]},
        "tasks": {"total": len(tasks),
                  "pending_approval": sum(1 for t in tasks if t["approval_status"] == "pending" and t["status"] == "completed"),
                  "running": sum(1 for t in tasks if t["status"] in ("queued", "running"))},
        "schedules": {"total": len(schedules), "enabled": sum(1 for s in schedules if s["enabled"])},
        "im_bindings": {"total": len(bindings), "enabled": sum(1 for b in bindings if b["enabled"])},
        "connectors": {"im_configured": catalog["im_configured_count"],
                       "data_source_total": catalog["data_source_total"]},
        "templates": len(TEMPLATES),
    }
