"""候选评分模型：许可证 / 活跃度 / 契合度 / 安全风险（满分 100）。

规则落代码并在提案卡明示各维度分与扣分原因：
- 许可证 25：MIT/Apache-2.0/BSD/ISC/PSF 等宽松许可满分；MPL/EPL 中等；
  GPL/AGPL/LGPL 标红（0 分 + requires_manual_license_confirm）；无许可证低分。
- 活跃度 25：以 pushed_at 距今衰减（30 天内满分，90 天内高分，
  365 天以上 0）；archived 直接 0 并标红。
- 契合度 30：类别关键词命中（名称/描述/topics）+ 星数梯度 +
  与本产品现有缺口的类别权重；已集成项目契合度封顶并标注。
- 安全风险 20：起步满分，按信号扣分——仓库含安装脚本（install.sh 等）、
  包依赖数过多、open issues 占比异常、fork 仓库、维护者为个人且星数低。
风险等级：low（宽松许可+安全≥14+总分≥70）/ high（任一红标）/ medium。
"""
from __future__ import annotations

from datetime import datetime, timezone

PERMISSIVE = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC",
              "PSF-2.0", "Unlicense", "0BSD", "BSL-1.0", "Zlib", "MIT-0"}
COPYLEFT_STRONG = {"GPL-2.0", "GPL-3.0", "AGPL-3.0", "LGPL-2.1", "LGPL-3.0",
                   "GPL-2.0-only", "GPL-3.0-only", "AGPL-3.0-only",
                   "LGPL-2.1-only", "LGPL-3.0-only", "EUPL-1.2", "SSPL-1.0"}
COPYLEFT_WEAK = {"MPL-2.0", "EPL-1.0", "EPL-2.0", "LGPL-2.0"}

# 六类需求：关键词（契合度）+ 本产品缺口说明（提案卡「解决什么问题」）
CATEGORIES = {
    "agent_framework": {
        "label": "Agent 框架",
        "query": "LLM agent framework language:python stars:>3000",
        "keywords": ["agent", "langgraph", "multi-agent", "orchestration",
                     "workflow", "llm"],
        "gap": "自主循环调度与多专家协作仍在演进，成熟编排框架的"
               "检查点/人机中断/子图模式可降低自研调度成本",
    },
    "tools": {
        "label": "工具与协议",
        "query": "model context protocol tools language:python stars:>1000",
        "keywords": ["mcp", "tools", "tool", "protocol", "cache", "retry",
                     "sdk", "browser"],
        "gap": "工具注册表与 MCP 工具面需要标准协议与通用工具库"
               "（缓存/重试/限流）支撑，避免每类工具重复造轮子",
    },
    "data_sources": {
        "label": "数据源",
        "query": "web scraping extraction language:python stars:>3000",
        "keywords": ["scraping", "crawl", "extraction", "web", "data",
                     "price", "rss"],
        "gap": "选品与比价依赖真实公开数据，结构化抽取与公开接口"
               "聚合的质量直接决定结论可信度",
    },
    "memory": {
        "label": "记忆系统",
        "query": "agent memory language:python stars:>1000",
        "keywords": ["memory", "mem0", "letta", "long-term", "recall",
                     "knowledge"],
        "gap": "商家长期记忆（类目/成本/偏好/否决）需要成熟的"
               "提取-更新-召回模式，支撑跨会话连续运营",
    },
    "eval": {
        "label": "评测体系",
        "query": "LLM evaluation framework stars:>1000",
        "keywords": ["eval", "evaluation", "testing", "benchmark",
                     "promptfoo", "deepeval", "ragas"],
        "gap": "黄金评测集与回归门禁需要更丰富的断言与红队能力，"
               "防止 Agent 能力改动悄悄退化",
    },
    "ui_components": {
        "label": "UI 组件",
        "query": "AI chat UI components language:typescript stars:>1000",
        "keywords": ["chat", "ui", "assistant", "react", "components",
                     "streaming"],
        "gap": "Agent 工作台需要官方级对话/工具调用/审批卡 UI 模式，"
               "成熟组件库可直接提升交互质感与流式体验",
    },
}

# 重点观察清单：与本产品直接相关的成熟项目，每轮侦察必评（真实数据）
WATCHLIST = {
    "langchain-ai/langgraph": "agent_framework",
    "modelcontextprotocol/python-sdk": "tools",
    "tkem/cachetools": "tools",
    "jd/tenacity": "tools",
    "unclecode/crawl4ai": "data_sources",
    "mem0ai/mem0": "memory",
    "letta-ai/letta": "memory",
    "promptfoo/promptfoo": "eval",
    "confident-ai/deepeval": "eval",
    "assistant-ui/assistant-ui": "ui_components",
}

# 仓库 → 官方包管理器包名（沙箱只装这些官方发布的包）
PYPI_PACKAGES = {
    "tkem/cachetools": "cachetools",
    "jd/tenacity": "tenacity",
    "langchain-ai/langgraph": "langgraph",
    "modelcontextprotocol/python-sdk": "mcp",
    "unclecode/crawl4ai": "crawl4ai",
    "mem0ai/mem0": "mem0ai",
    "letta-ai/letta": "letta",
    "confident-ai/deepeval": "deepeval",
}
NPM_PACKAGES = {
    "assistant-ui/assistant-ui": "@assistant-ui/react",
    "promptfoo/promptfoo": "promptfoo",
}

# 本产品已集成（侦察标注 already_integrated，避免重复提案）
KNOWN_INTEGRATED = {
    "langchain-ai/langgraph": "已作为编排底座集成（requirements langgraph）",
    "unclecode/crawl4ai": "已作为公开网页抽取源集成（惰性导入）",
    "assistant-ui/assistant-ui": "本轮已集成 Tool UI 原语（前端工作台）",
    "walidboulanouar/freefall": "本轮已集成 Freefall 模式与连接器（MCP 治理）",
}

INSTALL_SCRIPT_NAMES = {"install.sh", "setup.sh", "install.ps1", "bootstrap.sh",
                        "get-pip.py", "install.py"}


def _days_since(iso: str) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() / 86400
    except Exception:
        return None


def score_candidate(repo: dict, category: str, *,
                    tree_names: list | None = None,
                    dep_count: int | None = None) -> dict:
    """对单个仓库元数据评分。repo 为 GitHub API 仓库对象（规范化后）。"""
    flags: list[str] = []
    reasons: dict[str, list[str]] = {"license": [], "activity": [],
                                     "fit": [], "security": []}
    spdx = (repo.get("license_spdx") or "").strip()

    # 许可证 25
    if spdx in PERMISSIVE:
        lic = 25.0
        reasons["license"].append(f"{spdx} 宽松许可，可商用集成")
    elif spdx in COPYLEFT_WEAK:
        lic = 12.0
        reasons["license"].append(f"{spdx} 弱 copyleft，集成需隔离边界")
        flags.append("weak_copyleft")
    elif spdx in COPYLEFT_STRONG or spdx.startswith(("GPL", "AGPL", "LGPL")):
        lic = 0.0
        reasons["license"].append(f"{spdx} 强 copyleft 标红：引入代码需人工确认")
        flags.append("copyleft_red")
        flags.append("requires_manual_license_confirm")
    elif not spdx or spdx in ("NOASSERTION", "NONE"):
        lic = 5.0
        reasons["license"].append("未声明标准许可证，法律风险不明")
        flags.append("license_unknown")
        flags.append("requires_manual_license_confirm")
    else:
        lic = 10.0
        reasons["license"].append(f"{spdx} 非主流许可证，需人工核查")
        flags.append("requires_manual_license_confirm")

    # 活跃度 25
    if repo.get("archived"):
        act = 0.0
        reasons["activity"].append("仓库已归档（archived）")
        flags.append("archived")
    else:
        days = _days_since(repo.get("pushed_at") or "")
        if days is None:
            act = 5.0
            reasons["activity"].append("无最近提交时间数据")
        elif days <= 30:
            act = 25.0
            reasons["activity"].append(f"近 30 天有提交（{days:.0f} 天前）")
        elif days <= 90:
            act = 20.0
            reasons["activity"].append(f"近 90 天有提交（{days:.0f} 天前）")
        elif days <= 180:
            act = 12.0
            reasons["activity"].append(f"半年内有提交（{days:.0f} 天前）")
        elif days <= 365:
            act = 6.0
            reasons["activity"].append(f"一年内有提交（{days:.0f} 天前）")
        else:
            act = 0.0
            reasons["activity"].append(f"超过一年无提交（{days:.0f} 天前）")
            flags.append("stale")

    # 契合度 30：关键词 18 + 星数梯度 7 + 类别缺口权重 5
    cat = CATEGORIES.get(category, {})
    hay = " ".join([repo.get("full_name") or "", repo.get("description") or "",
                    " ".join(repo.get("topics") or [])]).lower()
    hits = [k for k in cat.get("keywords", []) if k in hay]
    kw_score = min(18.0, len(hits) * 6.0)
    reasons["fit"].append(f"类别关键词命中 {len(hits)} 个：{', '.join(hits[:5]) or '无'}")
    stars = repo.get("stars") or 0
    if stars >= 20000:
        star_score = 7.0
    elif stars >= 5000:
        star_score = 5.5
    elif stars >= 1000:
        star_score = 4.0
    elif stars >= 200:
        star_score = 2.5
    else:
        star_score = 1.0
    reasons["fit"].append(f"星数 {stars}（社区采用度梯度分 {star_score}）")
    gap_score = 5.0 if category in CATEGORIES else 0.0
    reasons["fit"].append(f"对应本产品缺口：{cat.get('gap', '无')[:40]}…")
    fit = kw_score + star_score + gap_score
    full = repo.get("full_name") or ""
    if full in KNOWN_INTEGRATED:
        fit = min(fit, 10.0)
        reasons["fit"].append(f"已集成：{KNOWN_INTEGRATED[full]}（契合度封顶）")
        flags.append("already_integrated")

    # 安全风险 20（扣分制）
    sec = 20.0
    if tree_names:
        bad = [n for n in tree_names
               if n.split("/")[-1].lower() in INSTALL_SCRIPT_NAMES]
        if bad:
            sec -= 6.0
            reasons["security"].append(f"仓库含安装脚本 {bad[:3]}（沙箱禁止执行）")
            flags.append("has_install_script")
    if dep_count is not None:
        if dep_count > 30:
            sec -= 5.0
            reasons["security"].append(f"直接依赖 {dep_count} 个，供应链面大")
        elif dep_count > 15:
            sec -= 3.0
            reasons["security"].append(f"直接依赖 {dep_count} 个")
        else:
            reasons["security"].append(f"直接依赖 {dep_count} 个，面可控")
    issues = repo.get("open_issues") or 0
    if stars and issues / max(stars, 1) > 0.05:
        sec -= 3.0
        reasons["security"].append(f"open issues {issues} 相对星数偏高")
    if repo.get("fork"):
        sec -= 4.0
        reasons["security"].append("fork 仓库，非上游源头")
        flags.append("is_fork")
    owner_type = repo.get("owner_type") or ""
    if owner_type == "User" and stars < 500:
        sec -= 3.0
        reasons["security"].append("个人维护且星数低，维护连续性弱")
    sec = max(0.0, sec)
    if not reasons["security"]:
        reasons["security"].append("未发现明显安全扣分信号")

    total = round(lic + act + fit + sec, 1)
    red = any(f in flags for f in ("copyleft_red", "archived"))
    if red:
        risk = "high"
    elif lic >= 25 and sec >= 14 and total >= 70:
        risk = "low"
    else:
        risk = "medium"
    return {"total": total, "license": lic, "activity": act, "fit": fit,
            "security": sec, "risk_level": risk, "flags": flags,
            "reasons": reasons,
            "requires_manual_license_confirm":
                "requires_manual_license_confirm" in flags}
