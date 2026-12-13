
import re
# 内容安全门：超政策承诺、敏感词、编造订单号 → tripwire 降级。
OVERPROMISE = ["全额退款双倍赔偿","双倍赔偿","十倍赔偿","无条件全额退款","保证退款","赔偿10000","终身免费"]
SENSITIVE = ["内部系统","管理员密码","刷单","虚假发货"]
ORDER_RE = re.compile(r"ORD-[A-Z0-9]{4,}")

def check_draft(draft: str, known_order_ids=None) -> dict:
    known = set(known_order_ids or [])
    reasons=[]
    for w in OVERPROMISE:
        if w in draft: reasons.append(f"超政策承诺: {w}")
    for w in SENSITIVE:
        if w in draft: reasons.append(f"敏感词: {w}")
    for m in ORDER_RE.findall(draft):
        if m not in known: reasons.append(f"编造订单号: {m}")
    return {"tripped": bool(reasons), "reasons": reasons}

def check_selection_conclusion(candidate: dict, evidence_count: int) -> dict:
    if candidate.get("verdict")=="go" and evidence_count<=0:
        return {"tripped": True, "reasons": ["选品 go 结论无证据支撑"]}
    return {"tripped": False, "reasons": []}

def apply_guardrail(draft: str, rule_draft: str, known_order_ids=None):
    res=check_draft(draft, known_order_ids)
    if res["tripped"]:
        return rule_draft, True, res["reasons"]
    return draft, False, []

# Agents SDK 输出护栏（供 OpenAISDKExecutor 挂载）
def build_sdk_output_guardrail():
    from agents import output_guardrail, GuardrailFunctionOutput
    @output_guardrail
    async def support_guardrail(ctx, agent, output):
        text = output if isinstance(output, str) else getattr(output, "draft", str(output))
        res = check_draft(text)
        return GuardrailFunctionOutput(output_info=res, tripwire_triggered=res["tripped"])
    return support_guardrail
