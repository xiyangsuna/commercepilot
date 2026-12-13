"""Ollama 客服执行器：微调模型经本地 Ollama 提供客服分流（classify+draft）。

- env：OLLAMA_MODEL（模型名，如 commercepilot-support:v1）、
  OLLAMA_BASE_URL（默认 http://localhost:11434）。
- 接口与规则层兼容：classify(text) -> (category, policy_ids)，
  draft(text) -> 回复草稿文本，triage(text) -> 完整 dict。
- Ollama 不可达/输出不合规时明确降级 Rule 并标注 degraded 与原因，绝不假装模型已执行。
- 版本绑定：backend/finetune/versions.json 记录 adapter/数据/评估报告版本，
  rollback_version() 把 active 指针回滚到上一版本。
"""
import json
import os
from pathlib import Path

import httpx

from ..seed import POLICIES
from ..services.support import DRAFTS, classify as rule_classify

CATEGORIES = ["order_status", "return", "address_change", "complaint", "pre_sale"]
CAT_POLICY = {
    "order_status": "POL-SHIP-01",
    "return": "POL-RETURN-01",
    "address_change": "POL-ADDR-01",
    "complaint": "POL-COMP-01",
    "pre_sale": "POL-PRESALE-01",
}
SYSTEM_PROMPT = (
    "你是电商客服分流助手。根据用户消息判断意图类别，引用对应政策，"
    "只输出 JSON，格式：{\"category\": \"<类别>\", \"policy_ids\": [\"<政策ID>\"], "
    "\"draft_points\": [\"<回复要点1>\", \"<回复要点2>\"]}。"
    "类别只能是 order_status、return、address_change、complaint、pre_sale 之一。"
    "不得做出政策之外的承诺，不得编造订单号。"
)

FINETUNE_DIR = Path(__file__).resolve().parent.parent.parent / "finetune"
DEFAULT_VERSIONS_PATH = FINETUNE_DIR / "versions.json"


class OllamaSupportExecutor:
    name = "ollama"

    def __init__(self, model=None, base_url=None, timeout_s=30.0, client=None):
        self.model = model or os.environ.get("OLLAMA_MODEL", "commercepilot-support:v1")
        self.base_url = (base_url or os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
        self.timeout_s = timeout_s
        self._client = client  # 测试可注入 httpx.Client(MockTransport)

    def _http(self):
        return self._client or httpx.Client(timeout=self.timeout_s)

    def _rule_fallback(self, text, reason):
        cat, _hits, pols, path = rule_classify(text)
        return {
            "category": cat,
            "policy_ids": pols,
            "draft_points": [],
            "draft": DRAFTS[cat],
            "handoff_path": path,
            "executor": "rule",
            "model": None,
            "degraded": True,
            "degrade_reason": reason,
        }

    def triage(self, text: str) -> dict:
        try:
            resp = self._http().post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0},
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": text},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["message"]["content"]
            obj = json.loads(content)
        except Exception as e:
            return self._rule_fallback(text, f"ollama_unreachable_or_bad_response: {type(e).__name__}: {e}")
        cat = obj.get("category")
        pids = obj.get("policy_ids") or []
        points = obj.get("draft_points") or []
        if cat not in CATEGORIES or not pids or any(p not in POLICIES for p in pids) or not points:
            return self._rule_fallback(text, f"model_output_invalid: {content[:200]}")
        _c, _h, _p, path = rule_classify(text)
        return {
            "category": cat,
            "policy_ids": pids,
            "draft_points": points,
            "draft": "；".join(points),
            "handoff_path": path,
            "executor": "ollama",
            "model": self.model,
            "degraded": False,
            "degrade_reason": None,
        }

    def classify(self, text: str):
        r = self.triage(text)
        return r["category"], r["policy_ids"]

    def draft(self, text: str) -> str:
        return self.triage(text)["draft"]


def get_support_executor():
    """env SUPPORT_EXECUTOR=ollama 时用 Ollama 执行器，否则返回 None（调用方走规则层）。"""
    if os.environ.get("SUPPORT_EXECUTOR") == "ollama" or os.environ.get("OLLAMA_MODEL"):
        return OllamaSupportExecutor()
    return None


# ---- 版本绑定与回滚 ----

def load_versions(path=None) -> dict:
    p = Path(path) if path else DEFAULT_VERSIONS_PATH
    if not p.exists():
        return {"active": None, "versions": []}
    return json.loads(p.read_text(encoding="utf-8"))


def save_versions(data: dict, path=None):
    p = Path(path) if path else DEFAULT_VERSIONS_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def register_version(version: str, adapter_path: str, data_version: str,
                     eval_report: str, ollama_model: str, path=None) -> dict:
    data = load_versions(path)
    entry = {
        "version": version,
        "adapter_path": adapter_path,
        "data_version": data_version,
        "eval_report": eval_report,
        "ollama_model": ollama_model,
    }
    data["versions"] = [v for v in data["versions"] if v["version"] != version] + [entry]
    data["active"] = version
    save_versions(data, path)
    return data


def rollback_version(path=None) -> dict:
    """把 active 回滚到 versions 列表中 active 的前一个版本；无前任则报错。"""
    data = load_versions(path)
    versions = data.get("versions") or []
    names = [v["version"] for v in versions]
    if data.get("active") not in names:
        raise ValueError("no active version to rollback from")
    idx = names.index(data["active"])
    if idx == 0:
        raise ValueError("no previous version to rollback to")
    data["active"] = names[idx - 1]
    save_versions(data, path)
    return data
