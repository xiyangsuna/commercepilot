"""客服草稿的 LLM 执行器（services/support 的模块 B 对接点实现）。

``services/support.generate_draft`` 经 ``_discover_draft_executor`` 发现
本模块的 ``get_support_draft_executor``：llm_config 已启用时返回基于
LLMClient 的执行器，草稿由真实模型生成（provider 链与成本口径与主链
一致，当前 qoder 走 call_qoder_cli 网关）；未启用时返回 None，
generate_draft 自动回落规则模板并如实标注 draft_source=template。

候选草稿在 generate_draft 内还要过护栏（apply_guardrail）：编造单号、
超政策承诺会被拦截降级为模板，本执行器只负责产出候选文本。

2026-12-30 紧急修复补线：此前仓库只有 Ollama 执行器（env 门控）与
发现口径，模块本体缺失，LLM 已接通时客服草稿仍只能出模板。
"""

from ..config import llm_config
from .llm_client import LLMClient

_SYSTEM_PROMPT = """你是电商店铺的客服回复草稿撰写员。根据买家消息与工单分类，写一段可以直接发给买家的中文回复草稿。

硬性要求：
1. 先共情确认问题，再给明确处理方案（流程与时限），最后一句给出买家需要配合的下一步。
2. 每个承诺带具体时间点（如「今天内」「24 小时内」），不用「尽快」这类空泛说法。
3. 绝不编造订单号、快递单号、物流状态、签收时间；买家没提供的信息一律不写具体值，只请买家补充。
4. 不承诺政策外内容：不写双倍赔偿、无条件全额退款、绝对到货时间等；运费等口径写成条件式（如「核实为商品质量问题后，退货运费由商家承担」）。
5. 只输出草稿正文，不要标题、不要解释、不要 Markdown 代码块。"""


class LLMSupportDraftExecutor:
    """以 LLMClient 为传输的客服草稿执行器（接口与 _executor_candidate 对齐）。"""

    def __init__(self, client=None):
        cfg = llm_config()
        self._client = client or LLMClient()
        self.provider = cfg.provider
        self.model = cfg.model
        # _executor_candidate 以 out["executor"] 作为 draft_source 落库，
        # 用 provider 名（如 qoder）保证来源可追溯。
        self.name = cfg.provider or "llm"

    def generate_draft(self, text, category=None, policy_ids=None):
        hints = []
        if category:
            hints.append(f"工单分类：{category}")
        if policy_ids:
            hints.append(f"命中政策：{'、'.join(str(p) for p in policy_ids)}")
        user = "\n".join(hints + ["", f"买家消息：{text}"]) if hints else f"买家消息：{text}"
        out = self._client.chat([
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ])
        draft = (out.get("content") or "").strip()
        return {"draft": draft, "executor": self.name, "model": self.model}


def get_support_draft_executor():
    """发现工厂：LLM 已启用才返回执行器，否则 None（调用方回落模板）。"""
    try:
        if not llm_config().enabled:
            return None
    except Exception:
        return None
    return LLMSupportDraftExecutor()
