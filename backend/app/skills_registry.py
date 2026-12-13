"""Skill 注册表（v0.3，书 Ch2 Agent Skills / Ch4 Skill Hub）。

Skill = 版本化能力包：backend/skills/<name>/manifest.json
（版本/工具集/提示要点/迷你评估用例 ≥3 条）。渐进式披露：元数据常驻
列表，正文（提示要点+用例）按需加载；分析图加载时 trace 记录名+版本。
"""
import json
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
REQUIRED_FIELDS = ("name", "version", "tools", "prompt_points", "eval_cases")
MIN_EVAL_CASES = 3


def _load_manifest(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return None, f"manifest 解析失败: {e}"
    missing = [f for f in REQUIRED_FIELDS if f not in data]
    if missing:
        return None, f"manifest 缺字段: {missing}"
    if len(data.get("eval_cases", [])) < MIN_EVAL_CASES:
        return None, f"评估用例不足 {MIN_EVAL_CASES} 条"
    return data, None


def list_skills() -> list:
    """元数据列表（渐进披露第一层）：名/版本/标题/工具集/用例数。"""
    out = []
    if not SKILLS_DIR.exists():
        return out
    for d in sorted(SKILLS_DIR.iterdir()):
        mf = d / "manifest.json"
        if not mf.exists():
            continue
        data, err = _load_manifest(mf)
        if data is None:
            out.append({"name": d.name, "valid": False, "error": err})
            continue
        out.append({"name": data["name"], "version": data["version"],
                    "title": data.get("title", ""), "description": data.get("description", ""),
                    "category": data.get("category", ""), "tools": data["tools"],
                    "eval_case_count": len(data["eval_cases"]), "valid": True})
    return out


def load_skill(name: str):
    """按需加载完整 Skill（提示要点 + 评估用例）。不存在返回 None。"""
    mf = SKILLS_DIR / name / "manifest.json"
    if not mf.exists():
        return None
    data, err = _load_manifest(mf)
    if data is None:
        return {"name": name, "valid": False, "error": err}
    return {**data, "valid": True}


def skill_prompt(skill: dict) -> str:
    """把技能提示要点渲染为可注入上下文的文本（正文按需加载）。"""
    if not skill or not skill.get("valid"):
        return ""
    pts = "；".join(skill.get("prompt_points", []))
    return f"[{skill['name']} v{skill['version']}] {pts}"


def run_skill_eval(skill: dict) -> dict:
    """迷你评估：离线确定性执行技能自带用例，返回通过率（供评估报告引用）。

    用例按技能类型分派到确定性服务函数；未知形态记 skipped 不冒充通过。
    """
    if not skill or not skill.get("valid"):
        return {"skill": (skill or {}).get("name"), "passed": 0, "total": 0,
                "skipped": 0, "details": [], "error": "skill 无效"}
    details = []
    passed = skipped = 0
    for case in skill["eval_cases"]:
        inp, exp = case.get("input", {}), case.get("expect", {})
        ok, note = _run_case(skill["name"], inp, exp)
        if ok is None:
            skipped += 1
            details.append({"case": case["id"], "status": "skipped", "note": note})
        elif ok:
            passed += 1
            details.append({"case": case["id"], "status": "passed", "note": note})
        else:
            details.append({"case": case["id"], "status": "failed", "note": note})
    total = len(skill["eval_cases"])
    return {"skill": skill["name"], "version": skill["version"],
            "passed": passed, "total": total, "skipped": skipped,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "details": details}


def _run_case(skill_name, inp, exp):
    try:
        if skill_name == "selection-scoring":
            if "price_cny" in inp:
                from .services.selection import calc_profit
                r = calc_profit(inp["price_cny"], inp["cost_cny"], 5, 0.08, 0.1, 0.08, 0.5, 10000)
                return (r["margin_rate"] > 0) == exp.get("margin_positive", True), f"margin={r['margin_rate']:.3f}"
            from .services.selection import analyze
            # 技能迷你评估走离线种子模式保证确定性；真实路径无数据时返回
            # insufficient_data，不适合作为评分逻辑的回归用例
            r = analyze(inp.get("keyword", ""), inp.get("market", "both"), 10000, use_real=False)
            cands = r.get("candidates", [])
            if exp.get("has_scores") and not (cands and cands[0].get("scores")):
                return False, "无评分"
            if cands and cands[0].get("verdict") not in exp.get("verdict_in", ["go", "watch", "no_go"]):
                return False, f"verdict={cands[0].get('verdict')}"
            return bool(cands), f"candidates={len(cands)}"
        if skill_name == "support-returns":
            from .services.support import classify
            cat, _, _, _ = classify(inp.get("text", ""))
            return cat == exp.get("category"), f"category={cat}"
        if skill_name == "hotspot-interpretation":
            from .services.hotspots import top_hotspots
            items = top_hotspots(inp.get("market", "all"), inp.get("limit", 5))
            if exp.get("has_velocity"):
                return all("velocity" in i for i in items), f"items={len(items)}"
            if exp.get("has_corroboration"):
                return all("corroboration_score" in i for i in items), f"items={len(items)}"
            return bool(items), f"items={len(items)}"
        if skill_name == "competitor-teardown":
            from .agents.analysis_graph import run_analysis
            r = run_analysis(inp.get("question", ""), "both")
            kinds = {c.get("kind") for c in r.get("claims", [])}
            for k in exp.get("claim_kinds_include", []):
                if k not in kinds:
                    return False, f"缺 claim kind {k}，实际 {sorted(kinds)}"
            if exp.get("has_claims") and not r.get("claims"):
                return False, "无 claims"
            return True, f"claims={len(r.get('claims', []))}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    return None, "未知技能用例形态"


# ---- API（router 由协调者在 main.py 接线）----
router = APIRouter(tags=["skills"])


@router.get("/api/skills")
def skills_list():
    items = list_skills()
    return {"items": items, "total": len(items)}


@router.get("/api/skills/{name}")
def skill_one(name: str):
    s = load_skill(name)
    if s is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": f"Skill {name} 不存在"}})
    return s


@router.post("/api/skills/{name}/eval")
def skill_eval(name: str):
    s = load_skill(name)
    if s is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": f"Skill {name} 不存在"}})
    return run_skill_eval(s)
