"""护城河宿主层（P1 方案 §1.9，P1c）：预算缰绳 / Critic 终检 / 置信度分级。

平移口径（复用既有逻辑，不重写）：
- 预算缰绳：宿主监听 thread/tokenUsage/updated（token 口径，事件即时
  判定）+ delegate credits 入账（真实成本口径，delegate 工具门 +
  宿主轮询 credits_so_far）；任一超限 turn/interrupt 硬停 + 诚实收尾。
  预算上限可配置（cost_ledger.budget_limits）。
- Critic 终检：结论文本 [ev_id] 引用 + delegate evidence_refs +
  claims 引用必须存在于证据账本（agent_run_store 证据表）；复用
  guardrails.validate_claims（无有效引用断言降级推测）与
  check_draft（超政策承诺/编造订单号 tripwire）。打回后重做上限
  1 次，重做仍不过则降级。宿主裁决为准（hooks Stop 仅辅助通道，
  本期不依赖）。
- 置信度分级：verified=被引用证据 ≥3 且独立来源 ≥2、Critic 通过、
  无预算打断、结论非空；partial=缺口逐项明示。证据不足拒绝=0
  （与 Harness 轮两档终态同口径，永不死胡同收尾）。
- 各件独立开关：CP_CODEX_MOAT_BUDGET / _CRITIC / _ROUTE / _HEAL
  （默认开；关=回退 P1b 同件行为，model_loop 同件不受影响）。
"""
from __future__ import annotations

import os
import re
import threading

from . import cost_ledger

_REF_RE = re.compile(r"\[(ev_[A-Za-z0-9]{8,})\]")
_BARE_REF_RE = re.compile(r"\b(ev_[A-Za-z0-9]{16})\b")


def _switch(name: str) -> bool:
    return os.environ.get(name, "1").strip() not in ("0", "false", "no")


def budget_enabled() -> bool:
    return _switch("CP_CODEX_MOAT_BUDGET")


def critic_enabled() -> bool:
    return _switch("CP_CODEX_MOAT_CRITIC")


def route_enabled() -> bool:
    return _switch("CP_CODEX_MOAT_ROUTE")


def heal_enabled() -> bool:
    return _switch("CP_CODEX_MOAT_HEAL")


def switches() -> dict:
    return {"budget": budget_enabled(), "critic": critic_enabled(),
            "route": route_enabled(), "heal": heal_enabled()}


# ------------------------------------------------------------ 故障注入
_fault_bad_ref = {"on": False}


def set_fault_bad_ref(on: bool) -> None:
    """故障注入（验收③）：终检前向结论注入不存在的 evidence_ref，
    验证 Critic 打回链路。默认关，验收后须关闭。"""
    _fault_bad_ref["on"] = bool(on)


def fault_bad_ref() -> bool:
    return _fault_bad_ref["on"] or os.environ.get(
        "CP_CODEX_FAULT_BAD_EVIDENCE_REF", "").strip() in ("1", "true")


# ------------------------------------------------------------ 预算缰绳
class BudgetReins:
    """单 run 预算状态：token 事件即时判定 + credits 累计判定。

    token 口径：token_totals 累计 total 超上限即 trip（token）。
    credits 口径：delegate credits_so_far（sink turn 边界/完成）超
    上限即 trip（credits）。trip 后 supervisor 执行 turn/interrupt
    硬停并以 partial + 预算说明收尾。
    """

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.limits = cost_ledger.budget_limits()
        self.token_events: list[dict] = []
        self.credits_so_far = 0.0
        self.tripped = False
        self.trip_kind = ""       # token | credits
        self.trip_detail = ""
        self._lock = threading.Lock()

    def _trip(self, kind: str, detail: str) -> bool:
        if self.tripped:
            return True
        self.tripped = True
        self.trip_kind = kind
        self.trip_detail = detail
        return True

    def on_token_usage(self, usage: dict) -> bool:
        """tokenUsage 事件到达即判定；返回是否已超限。"""
        with self._lock:
            self.token_events.append(usage or {})
            if not budget_enabled() or self.tripped:
                return self.tripped
            tok = cost_ledger.token_totals(self.token_events)
            limit = int(self.limits["tokens"])
            if limit > 0 and tok["total"] > limit:
                return self._trip(
                    "token",
                    f"token 累计 {tok['total']} 超预算上限 {limit}")
            return False

    def on_credits(self, credits: float) -> bool:
        """delegate credits 累计判定；返回是否已超限。"""
        with self._lock:
            self.credits_so_far = max(self.credits_so_far,
                                      float(credits or 0))
            if not budget_enabled() or self.tripped:
                return self.tripped
            limit = float(self.limits["credits"])
            if limit > 0 and self.credits_so_far > limit:
                return self._trip(
                    "credits",
                    f"credits 累计 {self.credits_so_far:.4f} "
                    f"超预算上限 {limit}")
            return False

    def token_totals(self) -> dict:
        with self._lock:
            return cost_ledger.token_totals(list(self.token_events))

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "limits": dict(self.limits),
                "credits_so_far": self.credits_so_far,
                "tokens": cost_ledger.token_totals(list(self.token_events)),
                "tripped": self.tripped, "trip_kind": self.trip_kind,
                "trip_detail": self.trip_detail,
            }


_reins: dict[str, BudgetReins] = {}
_reins_lock = threading.Lock()


def reins_for(run_id: str) -> BudgetReins:
    with _reins_lock:
        r = _reins.get(run_id)
        if r is None:
            r = BudgetReins(run_id)
            _reins[run_id] = r
        return r


def drop_reins(run_id: str) -> None:
    with _reins_lock:
        _reins.pop(run_id, None)


def budget_gap(reins: BudgetReins) -> dict:
    """预算超限缺口项（partial 收尾明示，口径同 Harness budget_exceeded）。"""
    snap = reins.snapshot()
    return {
        "item": "预算耗尽，未执行步骤的结论缺失",
        "cause": (f"预算缰绳硬停（{snap['trip_kind']}）："
                  f"{snap['trip_detail']}"),
        "attempted_routes": ["delegate_qoder 取证（预算内部分）"],
        "entry": "调高预算上限（CP_CODEX_BUDGET_CREDITS/_TOKENS 或"
                 "成本账本配置）后可复跑补齐深度",
        "budget": snap,
    }


# ------------------------------------------------------------ Critic 终检
def extract_cited_refs(conclusion: str, delegate: dict | None,
                       claims: list | None) -> list[str]:
    """结论引用全集：文本 [ev_id] + 裸 ev_id + delegate evidence_refs
    + claims evidence_ids（去重保序）。"""
    refs: list[str] = []
    seen = set()

    def _add(r):
        r = str(r or "").strip()
        if r and r not in seen:
            seen.add(r)
            refs.append(r)

    text = conclusion or ""
    for m in _REF_RE.findall(text):
        _add(m)
    for m in _BARE_REF_RE.findall(text):
        _add(m)
    for r in (delegate or {}).get("evidence_refs") or []:
        _add(r)
    for e in (delegate or {}).get("evidence") or []:
        if isinstance(e, dict):
            _add(e.get("id"))
    for c in claims or []:
        for r in (c or {}).get("evidence_ids") or []:
            _add(r)
    return refs


def critic_check(conclusion: str, delegate: dict | None,
                 claims: list | None, ledger_ids) -> dict:
    """Critic 终检裁决：引用必须存在于证据账本。

    返回 {passed, cited_refs, invalid_refs, valid_refs, downgraded_claims,
    guardrail_reasons, verdict}。passed=False 即打回（引用不存在或
    内容护栏 tripwire）；调用方打回重做（上限 1 次）或降级。
    """
    from ..agents.guardrails import check_draft, validate_claims
    ledger = set(ledger_ids or [])
    cited = extract_cited_refs(conclusion, delegate, claims)
    invalid = [r for r in cited if r not in ledger]
    valid = [r for r in cited if r in ledger]
    checked = validate_claims(list(claims or []), ledger)
    guard = check_draft(conclusion or "")
    passed = not invalid and not guard["tripped"]
    verdict = "pass" if passed else "reject"
    reasons = []
    if invalid:
        reasons.append(f"结论引用了证据账本中不存在的 evidence_ref："
                       f"{'、'.join(invalid)}")
    reasons.extend(guard["reasons"])
    return {
        "passed": passed, "verdict": verdict,
        "cited_refs": cited, "invalid_refs": invalid,
        "valid_refs": valid,
        "downgraded_claims": checked["downgraded"],
        "claims_checked": checked["claims"],
        "cited_evidence_ids": checked["cited_evidence_ids"],
        "guardrail_reasons": guard["reasons"],
        "reasons": reasons,
    }


def strip_invalid_refs(conclusion: str, invalid_refs: list[str]) -> str:
    """降级收尾：剔除结论中的无效引用标注（不改结论语义，只去伪引）。"""
    text = conclusion or ""
    for r in invalid_refs or []:
        text = text.replace(f"[{r}]", "").replace(r, "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ------------------------------------------------------------ 置信度分级
def grade(*, evidence: list[dict], cited_refs: list[str],
          critic: dict | None, budget_tripped: bool,
          conclusion: str, delegate_ok: bool,
          extra_gaps: list | None = None) -> dict:
    """置信度分级：verified / partial（证据不足拒绝=0）。

    verified 条件：被引用证据 ≥3 且独立来源 ≥2、Critic 通过、无
    预算打断、委托成功且结论非空。其余一律 partial 并逐项明示
    缺口（缺什么/已尝试路线/补齐入口）。
    """
    ledger_ids = [e.get("evidence_id") or e.get("id")
                  for e in evidence or []]
    ledger_ids = [i for i in ledger_ids if i]
    cited_valid = [r for r in (cited_refs or []) if r in set(ledger_ids)]
    sources = {str(e.get("source") or "") for e in evidence or []
               if (e.get("evidence_id") or e.get("id")) in set(cited_valid)}
    sources.discard("")
    gaps: list[dict] = list(extra_gaps or [])
    critic_ok = True if critic is None else bool(critic.get("passed"))
    if budget_tripped:
        gaps.append({
            "item": "预算耗尽，未执行步骤的结论缺失",
            "cause": "预算缰绳硬停，结论深度受限",
            "attempted_routes": ["delegate_qoder 取证（预算内部分）"],
            "entry": "调高预算上限后可复跑补齐深度"})
    if critic is not None and not critic_ok:
        gaps.append({
            "item": "Critic 终检未通过",
            "cause": "；".join(critic.get("reasons") or [])[:300],
            "attempted_routes": ["Critic 打回重做（上限 1 次）"],
            "entry": "基于账本内证据复跑可恢复 verified"})
    if len(cited_valid) < 3:
        gaps.append({
            "item": "被引用真实证据条数",
            "cause": f"结论有效引用 {len(cited_valid)} 条（<3），"
                     f"账本证据共 {len(ledger_ids)} 条，结论降级 partial",
            "attempted_routes": ["delegate_qoder 取证"],
            "entry": "补齐数据源连接后可复跑提升证据深度"})
    elif len(sources) < 2:
        gaps.append({
            "item": "独立证据来源",
            "cause": f"被引用证据独立来源 {len(sources)} 个（<2），"
                     "单源结论降级 partial",
            "attempted_routes": ["delegate_qoder 取证"],
            "entry": "补齐第二数据源后可复跑交叉验证"})
    if not delegate_ok:
        gaps.append({
            "item": "委托执行",
            "cause": "delegate 未成功返回结构化结论",
            "attempted_routes": ["delegate_qoder"],
            "entry": "查看 delegate_guardrail_tripped 事件后重试"})
    if not (conclusion or "").strip():
        gaps.append({
            "item": "结论文本",
            "cause": "委托未返回结论文本",
            "attempted_routes": ["delegate_qoder"],
            "entry": "复跑本轮任务"})
    verified = (len(cited_valid) >= 3 and len(sources) >= 2
                and critic_ok and not budget_tripped
                and delegate_ok and bool((conclusion or "").strip()))
    quality = "verified" if verified else "partial"
    return {
        "quality": quality,
        "cited_valid": cited_valid,
        "cited_count": len(cited_valid),
        "independent_sources": len(sources),
        "evidence_count": len(ledger_ids),
        "gaps": gaps,
        "confidence": {
            "level": "high" if verified else "medium",
            "basis": (f"被引用证据 {len(cited_valid)} 条、独立来源 "
                      f"{len(sources)} 个、账本证据 {len(ledger_ids)} 条"
                      + ("，Critic 通过" if critic_ok
                         else "，Critic 未通过已降级"))},
    }
