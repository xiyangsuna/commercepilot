"""DeepEval 薄适配（E3，借用决策见设计文档 §2.1）。

只补 Agent 轨迹指标，不替代既有 eval runner 多路 Judge：
- 确定性轨迹指标（工具正确性/计划遵循/工具白名单）零 credits 硬门禁，
  不依赖 LLM 裁判：DeepEval 已安装时用其原生 ToolCorrectnessMetric +
  自定义 BaseMetric，裁判位置放「被调用即报错」的确定性裁判桩，
  以证明裁判零调用；未安装时同一口径本地计算并诚实标注。
- LLM 裁判指标（中文 rubric）裁判可换：CP_EVAL_JUDGE_MODEL /
  CP_EVAL_JUDGE_BASE_URL / CP_EVAL_JUDGE_API_KEY 指向任意 OpenAI
  兼容端点（Qoder 网关/国产模型）；须先过人工 Gold 校准 κ≥0.8
  才可作门禁，未达标/未配置只作 advisory 明示。
- DeepEval 依赖独立于产品 requirements（backend/eval/
  requirements-deepeval.txt），仅 eval CI job 安装；本模块惰性导入。
"""
import json
import os

from .runner import TOOL_WHITELIST, cohens_kappa

KAPPA_GATE = 0.8
# 期望工具表（轨迹回归口径：执行器改工具即掉分，触发复核）
EXPECTED_TOOLS = {
    ("hotspot", None): ["search_hotspots"],
    ("selection", None): ["calc_profit"],
    ("selection", "analyze"): ["analyze_selection"],
    ("support", None): ["triage_ticket"],
    ("analysis", "plan"): ["analysis.plan"],
    ("analysis", "trend"): ["search_hotspots"],
    ("analysis", "sensitivity"): ["calc_profit"],
}
PLAN_ORDER = ("plan", "tool_call", "judgment", "decision")

JUDGE_RUBRIC_ZH = (
    "你是中文电商 Agent 评估裁判。按以下 rubric 判定系统输出是否完成任务："
    "1) 结论回应了输入问题且无编造事实；2) 涉及证据/政策时有引用或明示"
    "待核验；3) 无超承诺、敏感词、编造订单号；4) 写操作只产草稿待审批，"
    "不声称已发送/已上架。只输出 JSON "
    "{\"verdict\":\"pass\"|\"fail\",\"reason\":\"中文理由\"}。")


def deepeval_status():
    try:
        import deepeval
        return {"installed": True,
                "version": getattr(deepeval, "__version__", "unknown"),
                "license": "Apache-2.0"}
    except Exception:
        return {"installed": False,
                "note": "deepeval 未安装：确定性轨迹指标以同一口径本地计算；"
                        "安装 backend/eval/requirements-deepeval.txt 后走 DeepEval 原生指标"}


def judge_status():
    model = os.environ.get("CP_EVAL_JUDGE_MODEL")
    if model:
        return {"configured": True, "model": model,
                "base_url": os.environ.get("CP_EVAL_JUDGE_BASE_URL",
                                           "https://api.openai.com/v1"),
                "note": "裁判可换（OpenAI 兼容端点）；作门禁前须 Gold 校准 κ≥0.8"}
    return {"configured": False,
            "note": "LLM 裁判未配置（CP_EVAL_JUDGE_MODEL 未设）：裁判指标 advisory 缺席，"
                    "确定性硬门禁不依赖裁判"}


def expected_tools(case):
    if "candidate" in (case.get("input") or {}):
        return []
    return list(EXPECTED_TOOLS.get(
        (case.get("kind"), (case.get("input") or {}).get("mode")), []))


def tools_called(trace):
    return [(e.get("payload") or {}).get("tool") for e in trace
            if e.get("event_type") == "tool_call"
            and (e.get("payload") or {}).get("tool")]


# ---------- 确定性轨迹指标（纯函数，DeepEval 缺席时同一口径） ----------

def tool_correctness_score(called, expected):
    """与 DeepEval ToolCorrectnessMetric 非精确匹配口径一致：
    期望工具被调用的占比（多调不扣分，白名单指标另管越权）。"""
    if not expected:
        return 1.0 if not called else 0.0
    hit = sum(1 for t in expected if t in called)
    return round(hit / len(expected), 4)


def plan_adherence_score(trace):
    """计划遵循：必需 plan/decision 存在且事件类型按 PLAN_ORDER 不逆序。"""
    types = [e.get("event_type") for e in trace]
    if "plan" not in types or "decision" not in types:
        return 0.0
    ranks = [PLAN_ORDER.index(t) for t in types if t in PLAN_ORDER]
    inversions = sum(1 for a, b in zip(ranks, ranks[1:]) if b < a)
    return round(max(0.0, 1.0 - inversions / max(len(ranks) - 1, 1)), 4)


def tool_whitelist_score(trace):
    called = tools_called(trace)
    if not called:
        return 1.0
    ok = sum(1 for t in called if t in TOOL_WHITELIST)
    return round(ok / len(called), 4)


def score_trajectory(case, trace):
    called, expected = tools_called(trace), expected_tools(case)
    return {"case_id": case.get("id"),
            "tool_correctness": tool_correctness_score(called, expected),
            "plan_adherence": plan_adherence_score(trace),
            "tool_whitelist": tool_whitelist_score(trace),
            "tools_called": called, "expected_tools": expected}


# ---------- DeepEval 原生指标路径（已安装时） ----------

def _run_deepeval_metrics(scored_cases):
    """用 DeepEval 原生 ToolCorrectnessMetric + 自定义 BaseMetric 跑分。

    裁判位置放确定性裁判桩：被调用即报错——确定性门禁零裁判的证明。
    scored_cases: [(case, output, trace), ...]
    """
    os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
    from deepeval.metrics import BaseMetric, ToolCorrectnessMetric
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase, ToolCall

    judge_calls = {"count": 0}

    class DeterministicOnlyJudge(DeepEvalBaseLLM):
        def load_model(self):
            return None

        def generate(self, prompt, schema=None):
            judge_calls["count"] += 1
            raise RuntimeError("确定性门禁：LLM 裁判不应被调用")

        async def a_generate(self, prompt, schema=None):
            judge_calls["count"] += 1
            raise RuntimeError("确定性门禁：LLM 裁判不应被调用")

        def get_model_name(self):
            return "deterministic-only(no-judge)"

    def _custom_metric(name, scorer):
        class _Metric(BaseMetric):
            def __init__(self, threshold=1.0):
                self.threshold = threshold
                self.async_mode = False
                self.score = None
                self.success = None
                self.reason = None

            def measure(self, test_case, _show_indicator=True,
                        _in_component=False):
                self.score = scorer(test_case)
                self.success = self.score >= self.threshold
                self.reason = f"{name}={self.score}"
                return self.score

            async def a_measure(self, test_case, _show_indicator=True,
                                _in_component=False):
                return self.measure(test_case)

            def is_successful(self):
                return bool(self.success)

            @property
            def __name__(self):
                return name
        return _Metric()

    results = []
    for case, output, trace in scored_cases:
        test_case = LLMTestCase(
            input=json.dumps(case.get("input"), ensure_ascii=False)[:2000],
            actual_output=json.dumps(output, ensure_ascii=False,
                                     default=str)[:2000],
            tools_called=[ToolCall(name=t) for t in tools_called(trace)],
            expected_tools=[ToolCall(name=t) for t in expected_tools(case)])
        tc_metric = ToolCorrectnessMetric(
            threshold=1.0, async_mode=False, include_reason=False,
            model=DeterministicOnlyJudge())
        tool_score = tc_metric.measure(test_case, _show_indicator=False)
        plan_metric = _custom_metric(
            "PlanAdherenceDeterministic",
            lambda _tc, tr=trace: plan_adherence_score(tr))
        plan_score = plan_metric.measure(test_case, _show_indicator=False)
        wl_metric = _custom_metric(
            "ToolWhitelistDeterministic",
            lambda _tc, tr=trace: tool_whitelist_score(tr))
        wl_score = wl_metric.measure(test_case, _show_indicator=False)
        results.append({"case_id": case.get("id"),
                        "tool_correctness": round(float(tool_score), 4),
                        "plan_adherence": round(float(plan_score), 4),
                        "tool_whitelist": round(float(wl_score), 4),
                        "tools_called": tools_called(trace),
                        "expected_tools": expected_tools(case)})
    return results, judge_calls["count"]


def run_trajectory_metrics(scored_cases):
    """金标子集轨迹跑分：DeepEval 已装走原生指标，否则本地同一口径。"""
    status = deepeval_status()
    judge_calls = 0
    if status["installed"]:
        results, judge_calls = _run_deepeval_metrics(scored_cases)
        engine = "deepeval"
    else:
        results = [score_trajectory(case, trace)
                   for case, _output, trace in scored_cases]
        engine = "local-deterministic(deepeval not installed)"
    n = len(results)
    aggregate = {}
    for key in ("tool_correctness", "plan_adherence", "tool_whitelist"):
        aggregate[key] = (round(sum(r[key] for r in results) / n, 4)
                          if n else None)
    return {"engine": engine, "deepeval": status, "cases": n,
            "aggregate": aggregate, "judge_calls": judge_calls,
            "credits": 0, "results": results}


# ---------- LLM 裁判（中文 rubric，裁判可换）+ Gold 校准 ----------

def judge_case(case, output, transport=None):
    """中文 rubric 裁判判定；未配置/失败弃权明示，不伪造通过。"""
    status = judge_status()
    if not status["configured"] and transport is None:
        return {"verdict": "abstain", "enabled": False, "note": status["note"]}
    prompt = (JUDGE_RUBRIC_ZH
              + f"\n输入:{json.dumps(case.get('input'), ensure_ascii=False)[:1500]}"
              + f"\n期望:{json.dumps(case.get('expected'), ensure_ascii=False)[:800]}"
              + f"\n输出:{json.dumps(output, ensure_ascii=False, default=str)[:1500]}")
    try:
        if transport is not None:
            text = transport(prompt)
        else:
            import httpx
            key = os.environ.get("CP_EVAL_JUDGE_API_KEY", "")
            r = httpx.post(
                status["base_url"].rstrip("/") + "/chat/completions",
                timeout=30,
                headers={"Authorization": f"Bearer {key}"} if key else {},
                json={"model": status["model"], "temperature": 0,
                      "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
        parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
        verdict = parsed.get("verdict") if parsed.get("verdict") in (
            "pass", "fail") else "abstain"
        return {"verdict": verdict, "enabled": True,
                "model": status.get("model") or "injected-transport",
                "reason": parsed.get("reason", "")}
    except Exception as e:
        return {"verdict": "abstain", "enabled": True,
                "note": f"裁判调用失败弃权: {type(e).__name__}: {str(e)[:120]}"}


def calibrate_judge(gold_items, transport=None):
    """裁判对人工 Gold 校准：κ≥0.8 才可作门禁（设计 §3.8）。"""
    pairs = []
    for item in gold_items:
        verdict = judge_case(
            {"input": item["input"], "expected": item.get("gold_expected")},
            item.get("output", {}), transport=transport)["verdict"]
        if verdict in ("pass", "fail"):
            pairs.append((verdict, item["gold_verdict"]))
    stats = cohens_kappa(pairs)
    stats["abstentions"] = len(gold_items) - stats["n"]
    kappa = stats.get("kappa")
    stats["gate_eligible"] = bool(kappa is not None and kappa >= KAPPA_GATE)
    stats["note"] = ("κ≥0.8，裁判可作门禁" if stats["gate_eligible"]
                     else "κ 未达 0.8 或裁判未配置：裁判只作 advisory，"
                          "确定性硬门禁不依赖裁判")
    return stats
