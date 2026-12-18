"""办公能力注册（deep2-office，架构定版对齐）：工具+技能形态挂循环引擎。

- 工具：OFFICE_TOOLS 采用与 agents.tools_registry.LOCAL_TOOLS 相同的
  声明形态（fn/description/timeout/retries/idempotent/permission_scope/
  category）与 TOOL_PARAM_SCHEMAS 相同的参数 schema；register_office_tools()
  在运行时幂等合并进现有注册表（只读复用注册接口，不改注册表文件），
  合并后 build_openai_tool_schemas / build_robust_specs / 循环引擎均可消费。
- 技能：OFFICE_SKILLS 采用 skills_registry 的 manifest 形态
  （name/version/tools/prompt_points/eval_cases≥3）；register_office_skills()
  把 manifest 落到 backend/skills/office-*/ 后即被现有 Skill 注册表发现。
  扩展点：协调者可在 main.py 启动时调用 register_all() 一次性注册；
  本线路由导入时亦调用（幂等），保证试用实例合并后即生效。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import office_core, office_meeting, office_qa, office_tables


def _tool_generate_report(kind: str = "weekly", keyword: str = "宠物用品",
                          market: str = "both", budget_cny: float = 10000,
                          days: int = 7) -> dict:
    rep = office_core.generate_report(kind, keyword=keyword, market=market,
                                      budget_cny=budget_cny, days=days)
    return {"report_id": rep["id"], "title": rep["title"], "metrics": rep["metrics"],
            "downloads": [f"/api/office/reports/{rep['id']}/download?format={f}"
                          for f in ("md", "docx", "pdf")]}


def _tool_office_qa(question: str) -> dict:
    return office_qa.office_qa(question)


def _tool_extract_minutes(text: str, title: str = "") -> dict:
    return office_meeting.extract_minutes(text, title)


def _tool_analyze_sheet_text(csv_text: str = "") -> dict:
    if not str(csv_text or "").strip():
        # 缺 CSV 输入时诚实返回缺输入结果，不以 TypeError 崩溃
        # （线 4 验收 Q4 实测：LLM 无 CSV 上下文误调本工具）。
        return {"ok": False, "status": "insufficient_input",
                "note": "缺少 csv_text 输入：无可分析的表格文本，"
                        "请提供 CSV 内容或改用站内数据快照工具",
                "missing": ["csv_text"]}
    parsed = office_tables.parse_sheet(str(csv_text).encode("utf-8"), "inline.csv")
    return office_tables.analyze_sheet(parsed["headers"], parsed["rows"])


def _tool_data_snapshot(days: int = 7) -> dict:
    return office_core.data_snapshot(int(days))


OFFICE_TOOLS = {
    "office_generate_report": {
        "fn": _tool_generate_report,
        "description": "生成办公报告（经营周报/选品分析/复盘），数字溯源站内数据，可下载 Markdown/Word/PDF",
        "timeout_s": 30.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Analyst"), "category": "execution"},
    "office_qa": {
        "fn": _tool_office_qa,
        "description": "办公问答：基于站内知识库与数据快照回答并引用来源",
        "timeout_s": 15.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Analyst", "Support"), "category": "perception"},
    "office_extract_minutes": {
        "fn": _tool_extract_minutes,
        "description": "会议纪要提取：决议/待办/负责人/截止时间结构化（规则版）",
        "timeout_s": 10.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Analyst"), "category": "execution"},
    "office_analyze_sheet": {
        "fn": _tool_analyze_sheet_text,
        "description": "表格分析：CSV 清洗统计/透视汇总/异常标注/图表建议（零写入）",
        "timeout_s": 15.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Analyst"), "category": "perception"},
    "office_data_snapshot": {
        "fn": _tool_data_snapshot,
        "description": "站内数据快照：销售/订单/商品/库存/客户/复盘六域聚合（办公任务取证）",
        "timeout_s": 15.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Analyst", "Scout"), "category": "perception"},
}

OFFICE_TOOL_SCHEMAS = {
    "office_generate_report": {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["weekly", "selection", "review"],
                 "description": "报告类型"},
        "keyword": {"type": "string", "description": "选品关键词（选品报告用）"},
        "market": {"type": "string", "enum": ["both", "domestic", "cross_border"]},
        "budget_cny": {"type": "number", "description": "选品预算（元）"},
        "days": {"type": "integer", "description": "数据窗口天数"}},
        "required": ["kind"]},
    "office_qa": {"type": "object", "properties": {
        "question": {"type": "string", "description": "办公问题"}},
        "required": ["question"]},
    "office_extract_minutes": {"type": "object", "properties": {
        "text": {"type": "string", "description": "会议文本"},
        "title": {"type": "string", "description": "纪要标题"}},
        "required": ["text"]},
    "office_analyze_sheet": {"type": "object", "properties": {
        "csv_text": {"type": "string", "description": "CSV 文本"}},
        "required": ["csv_text"]},
    "office_data_snapshot": {"type": "object", "properties": {
        "days": {"type": "integer", "description": "窗口天数"}},
        "required": []},
}

OFFICE_SKILLS = [
    {"name": "office-weekly-report", "version": "1.0.0", "title": "经营周报生成",
     "description": "用站内销售/订单/库存/客户/复盘数据生成可下载周报（Markdown/Word/PDF），数字可溯源",
     "category": "execution", "tools": ["office_generate_report", "office_data_snapshot"],
     "prompt_points": ["所有数字必须来自站内数据快照，空域明示缺项不编造",
                       "报告注明数据窗口与来源，关键结论留人工复核",
                       "无大模型密钥时标注规则版模板口径"],
     "eval_cases": [
         {"id": "ow-1", "input": {"kind": "weekly"}, "expect": {"has_report_id": True}},
         {"id": "ow-2", "input": {"kind": "review"}, "expect": {"has_report_id": True}},
         {"id": "ow-3", "input": {"kind": "selection", "keyword": "宠物用品"}, "expect": {"has_report_id": True}}]},
    {"name": "office-sheet-analysis", "version": "1.0.0", "title": "表格分析与回填",
     "description": "上传订单/库存/竞品表格后清洗、透视、异常标注、图表建议，人工确认后走既有导入路径回填",
     "category": "execution", "tools": ["office_analyze_sheet"],
     "prompt_points": ["分析零写入，回填必须人工确认",
                       "异常用 IQR 与负数/缺失规则标注并说明处置",
                       "回填只走订单/库存/销售既有导入路径"],
     "eval_cases": [
         {"id": "os-1", "input": {"csv_text": "商品,金额\nA,10\nB,20"}, "expect": {"has_pivots": True}},
         {"id": "os-2", "input": {"csv_text": "日期,销量\n2026-12-01,5"}, "expect": {"has_charts": True}},
         {"id": "os-3", "input": {"csv_text": "SKU,库存\nX1,-3"}, "expect": {"has_anomalies": True}}]},
    {"name": "office-meeting-minutes", "version": "1.0.0", "title": "会议纪要与行动队列",
     "description": "会议文本提取决议/待办/负责人/截止时间，确认后转站内行动队列",
     "category": "collaboration", "tools": ["office_extract_minutes"],
     "prompt_points": ["负责人与截止时间以原文为准，未指定明示",
                       "待办转队列必须人工确认",
                       "规则版提取结果提示人工核对人名与时间"],
     "eval_cases": [
         {"id": "om-1", "input": {"text": "决定：周五上新。张三负责整理素材，周四前完成。"}, "expect": {"has_actions": True}},
         {"id": "om-2", "input": {"text": "会议确认采用方案B。李四跟进供应商对接。"}, "expect": {"has_decisions": True}},
         {"id": "om-3", "input": {"text": "待办：王五提交报价单，12月20日前。"}, "expect": {"has_actions": True}}]},
    {"name": "office-qa", "version": "1.0.0", "title": "办公问答助手",
     "description": "基于站内知识库与数据快照的引用式问答，无依据时明示",
     "category": "perception", "tools": ["office_qa", "office_data_snapshot"],
     "prompt_points": ["每条事实带引用（playbook 标题/来源或数据口径）",
                       "无命中明示无依据，不编造",
                       "复杂任务转循环引擎办公任务进入待批准集合"],
     "eval_cases": [
         {"id": "oq-1", "input": {"question": "退款售后怎么回复"}, "expect": {"grounded_or_honest": True}},
         {"id": "oq-2", "input": {"question": "近7天销售金额多少"}, "expect": {"grounded_or_honest": True}},
         {"id": "oq-3", "input": {"question": "火星基地怎么建"}, "expect": {"grounded_or_honest": True}}]},
]


def register_office_tools() -> dict:
    """幂等合并进现有工具注册表（运行时注册，不改注册表文件）。"""
    from ..agents import tools_registry
    added = []
    for name, spec in OFFICE_TOOLS.items():
        if name not in tools_registry.LOCAL_TOOLS:
            tools_registry.LOCAL_TOOLS[name] = spec
            added.append(name)
        tools_registry.TOOL_PARAM_SCHEMAS.setdefault(name, OFFICE_TOOL_SCHEMAS[name])
    for name, spec in OFFICE_TOOLS.items():
        for agent in spec["permission_scope"]:
            allow = tools_registry.AGENT_TOOL_ALLOWLIST.setdefault(agent, [])
            if name not in allow:
                allow.append(name)
    return {"registered_tools": sorted(OFFICE_TOOLS), "newly_added": added}


def register_office_skills() -> dict:
    """把技能 manifest 落盘后即被现有 Skill 注册表发现（幂等）。"""
    skills_dir = Path(__file__).resolve().parent.parent.parent / "skills"
    written = []
    for skill in OFFICE_SKILLS:
        d = skills_dir / skill["name"]
        d.mkdir(parents=True, exist_ok=True)
        mf = d / "manifest.json"
        payload = json.dumps(skill, ensure_ascii=False, indent=2)
        if not mf.exists() or mf.read_text(encoding="utf-8") != payload:
            mf.write_text(payload, encoding="utf-8")
            written.append(skill["name"])
    return {"registered_skills": [s["name"] for s in OFFICE_SKILLS], "written": written}


def register_all() -> dict:
    return {"tools": register_office_tools(), "skills": register_office_skills()}


def registry_view() -> dict:
    """注册表视图：办公工具在全站注册表中的位置 + 办公技能清单。"""
    register_all()  # 幂等自愈：技能目录被外部清理后自动补注册
    from ..agents import tools_registry
    from ..skills_registry import list_skills
    office_in_registry = [n for n in OFFICE_TOOLS if n in tools_registry.LOCAL_TOOLS]
    skills = list_skills()
    office_skills = [s for s in skills if s.get("name") in {x["name"] for x in OFFICE_SKILLS}]
    return {"office_tools_in_registry": office_in_registry,
            "total_tools_in_registry": len(tools_registry.LOCAL_TOOLS),
            "office_skills": office_skills,
            "tool_schemas": {n: OFFICE_TOOL_SCHEMAS[n] for n in OFFICE_TOOLS},
            "extension_point": "协调者在 main.py 启动时调用 app.services.office_registry.register_all()；"
                               "办公路由导入时已幂等调用。新增办公工具只需往 OFFICE_TOOLS/OFFICE_SKILLS 追加声明。"}
