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
