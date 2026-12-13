from pydantic import BaseModel, Field
from app import structured


class DemoOut(BaseModel):
    name: str = ""
    count: int = 0
    rate: float = 0.0
    tags: list = Field(default_factory=list)


def test_valid_passthrough(client):
    r = structured.validate_and_repair({"name": "x", "count": 3, "rate": 0.5, "tags": ["a"]}, DemoOut)
    assert r.ok and not r.repaired and r.attempts == 1


def test_repair_fills_and_coerces(client):
    # 缺字段 + 字符串数字 + 单值列表 -> 规则修正
    r = structured.validate_and_repair({"count": "12", "rate": "0.25", "tags": "solo"}, DemoOut)
    assert r.ok and r.repaired and r.attempts == 2
    assert r.value.count == 12 and r.value.rate == 0.25 and r.value.tags == ["solo"] and r.value.name == ""


def test_repair_json_string_and_failure_rate(client):
    r = structured.validate_and_repair('{"name": "y", "count": "7"}', DemoOut)
    assert r.ok and r.value.count == 7
    structured.validate_and_repair({"count": "bad"}, DemoOut)  # 纠正为 0 后通过或失败均计入
    m = structured.get_metrics()
    assert "DemoOut" in m and m["DemoOut"]["total"] >= 2
    assert 0.0 <= structured.failure_rate("DemoOut") <= 1.0
    assert m["DemoOut"]["first_failures"] >= 1  # 首次失败被计数


def test_unrepairable_after_limit(client):
    class Strict(BaseModel):
        nested: dict
    r = structured.validate_and_repair({"nested": 123}, Strict, max_repair_attempts=2,
                                       repair_fn=lambda d, m, e: d)  # 修正器不作为 -> 失败
    assert not r.ok and r.attempts == 3 and r.errors


def test_deliberate_bad_output_counted_and_surfaces_in_run_metrics(client):
    """模块B复核：故意不合规输出→首次失败计数→修正→运行指标失败率真实产出。"""
    before = structured.get_metrics().get("Claim", {"total": 0, "first_failures": 0})
    # evidence_ids 给字符串（应为 list）：首次校验失败，规则修正后通过
    bad = {"kind": "price_band", "agent": "Brand", "text": "价格带结论", "evidence_ids": "ev-1"}
    r = structured.validate_and_repair(bad, structured.Claim, schema_name="Claim")
    assert r.ok and r.repaired and r.attempts == 2
    after = structured.get_metrics()["Claim"]
    assert after["total"] == before["total"] + 1
    assert after["first_failures"] == before["first_failures"] + 1
    assert structured.failure_rate("Claim") > 0
    # 与 analysis_graph 相同的事件形态写入轨迹后，运行指标失败率 = 1.0（首次口径）
    from app import db
    from app.services.metrics import compute_run_metrics
    run_id = "run-structured-demo"
    db.add_trace(run_id, 1, "structured_output", "Brand",
                 {"structured": True, "schema": "Claim",
                  "structured_valid": bool(r.ok and r.attempts == 1),
                  "final_ok": bool(r.ok), "repaired": bool(r.repaired),
                  "attempts": r.attempts, "claim_kind": "price_band"},
                 "2026-12-13T00:00:00+00:00", node="analyze")
    m = compute_run_metrics("generic", run_id)
    assert m["structured_attempts"] == 1 and m["structured_failures"] == 1
    assert m["structured_validation_failure_rate"] == 1.0
