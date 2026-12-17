"""韧性治理接口测试（协调者集成）：指标/策略/审计聚合。"""
import sys
sys.path.insert(0, "backend")

from app import agent_resilience_admin as m


def test_default_policy_matches_contract():
    p = m.default_policy()
    assert p["max_total_attempts"] == 8
    assert p["deadline_s"] == 180.0
    assert p["min_route_score"] == 0.08
    assert p["exhausted_policy"] == "conclude_insufficient"


def test_metrics_shape_with_denominators():
    r = m.metrics()
    for k in ("detour_success_rate", "detour_attempts", "tool_hit_rate",
              "tool_calls", "param_first_try_rate", "avg_routes_per_run",
              "gap_distribution", "kind_distribution"):
        assert k in r
    if r["detour_attempts"] == 0:
        assert r["detour_success_rate"] is None


def test_policy_roundtrip_versioned():
    before = m.policy_response()
    saved = m.save_policy({**m.default_policy(), "max_total_attempts": 6},
                          "test-admin")
    assert saved["saved"]["version"] == before["config"]["version"] + 1
    assert saved["effective"]["max_total_attempts"] == 6
    assert saved["effective"]["source"] == "db"
    assert m.executor_kwargs()["max_total_attempts"] == 6
    # 恢复默认口径，避免污染其他测试
    m.save_policy(m.default_policy(), "test-admin")


def test_route_switches_list_shape():
    r = m.route_switches(page=1, page_size=5)
    assert r["available"] is True
    assert isinstance(r["items"], list)
    assert r["total"] >= len(r["items"])
