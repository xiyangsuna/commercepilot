"""集成提案卡生成与状态机。

状态机：candidate → testing → pending_approval → approved → integrating
→ integrated / rejected / failed / rolled_back。非法迁移抛 ValueError，
审批门硬约束：integrate 只能从 approved 进入。

提案卡必须说清：解决什么问题 → 怎么集成（装包/移植/模式+落点）→
测试证据（沙箱结果注入）→ 成本与风险 → 替代现有哪块 → 回滚方式。
"""
from __future__ import annotations

from . import store
from .scoring import CATEGORIES, NPM_PACKAGES, PYPI_PACKAGES

TRANSITIONS = {
    "candidate": {"testing", "rejected"},
    "testing": {"pending_approval", "failed", "candidate"},
    "pending_approval": {"approved", "rejected"},
    "approved": {"integrating", "rejected"},
    "integrating": {"integrated", "failed", "rolled_back"},
    "integrated": {"rolled_back"},
    "rejected": set(),
    "failed": {"testing", "rejected"},
    "rolled_back": {"testing", "rejected"},
}

# 每类集成的落点与替代关系（提案卡「怎么集成/替代哪块」的具体化）
INTEGRATION_GUIDE = {
    "agent_framework": {
        "landing": "backend/app/agents/ 编排层薄适配，不替换既有 LoopEngine 缰绳",
        "replaces": "部分自研调度胶水（检查点/中断模式借鉴）",
        "mode": "pattern"},
    "tools": {
        "landing": "backend/app/self_update/github_client.py 等工具层直接使用",
        "replaces": "进程内手写缓存/重试胶水",
        "mode": "package"},
    "data_sources": {
        "landing": "backend/app/sources/ 数据源注册表新增抽取源（惰性导入）",
        "replaces": "手写网页解析逻辑",
        "mode": "package"},
    "memory": {
        "landing": "backend/app/agent_memory.py 借提取-更新-召回模式（薄适配）",
        "replaces": "记忆写入决策的启发式规则（模式层）",
        "mode": "pattern"},
    "eval": {
        "landing": "backend/eval/ 黄金评测体系新增断言/红队套件",
        "replaces": "部分手写断言逻辑",
        "mode": "pattern"},
    "ui_components": {
        "landing": "frontend/src/components/agent/ 工作台组件原语",
        "replaces": "手写对话/工具卡渲染逻辑",
        "mode": "package"},
}


def transition(proposal: dict, target: str) -> None:
    cur = proposal["status"]
    if target not in TRANSITIONS.get(cur, set()):
        raise ValueError(f"非法状态迁移：{cur} → {target}")
    store.update_proposal(proposal["id"], status=target)
    proposal["status"] = target


def build_card(candidate: dict) -> dict:
    """由候选评分生成提案卡（沙箱证据后注入 sandbox 字段）。"""
    repo = candidate["repo_full_name"]
    category = candidate["category"]
    cat = CATEGORIES.get(category, {})
    guide = INTEGRATION_GUIDE.get(category, {})
    score = candidate.get("score") or {}
    pypi = PYPI_PACKAGES.get(repo)
    npm = NPM_PACKAGES.get(repo)
    if pypi:
        mode, package = "package", pypi
        steps = [f"沙箱验证 PyPI 官方包 {pypi}（隔离 venv 安装+功能探针）",
                 f"requirements.txt 登记 {pypi} 锁定版本",
                 f"薄适配接入落点：{guide.get('landing', '')}",
                 "跑回归子集（自我更新+健康检查）并记录借用清单"]
    elif npm:
        mode, package = "package", npm
        steps = [f"核查 npm 官方包 {npm} 元数据与安装脚本信号",
                 "frontend/package.json 登记依赖并锁定版本",
                 f"组件薄封装接入落点：{guide.get('landing', '')}",
                 "前端构建回归（tsc+vite build）并记录借用清单"]
    else:
        mode, package = "pattern", ""
        steps = ["只读研读仓库设计模式（不引入其运行时/二进制）",
                 f"模式薄适配落点：{guide.get('landing', '')}",
                 "为适配层补单元测试并跑回归子集",
                 "借用清单记录模式来源与许可证"]
    problem = (f"本产品在「{cat.get('label', category)}」的缺口：{cat.get('gap', '')}。"
               f"候选 {repo}（★{candidate.get('stars', 0)}，"
               f"{candidate.get('license') or '许可证未声明'}，"
               f"最近提交 {str(candidate.get('pushed_at') or '')[:10]}）："
               f"{candidate.get('description') or '（无描述）'}")
    return {
        "repo": repo, "category": category,
        "category_label": cat.get("label", category),
        "problem": problem,
        "integration": {"mode": mode, "package": package, "steps": steps,
                        "landing": guide.get("landing", "")},
        "scores": {"total": score.get("total"), "license": score.get("license"),
                   "activity": score.get("activity"), "fit": score.get("fit"),
                   "security": score.get("security"),
                   "reasons": score.get("reasons", {})},
        "risk_level": candidate.get("risk_level") or score.get("risk_level"),
        "flags": candidate.get("flags") or score.get("flags", []),
        "cost_risk": {
            "license": candidate.get("license") or "未声明",
            "requires_manual_license_confirm":
                score.get("requires_manual_license_confirm", False),
            "maintenance": f"最近提交 {str(candidate.get('pushed_at') or '')[:10]}，"
                           f"open issues {candidate.get('open_issues', 0)}",
            "integration_cost": "低（包依赖+薄适配）" if mode == "package"
                                else "中（模式移植+自研适配层）"},
        "replaces": guide.get("replaces", "新增能力（不替代现有模块）"),
        "rollback": {"steps": [
            "集成记录置 rolled_back，停用开关/移除依赖登记",
            "requirements/package.json 移除该包锁定行",
            "借用清单移除对应条目（保留回滚记录）",
            "重跑回归子集确认恢复"]},
        "capability_summary": f"新增{cat.get('label', category)}能力：{repo}",
    }
