"""去 Mock 门控（enterprise-pg-demock B 线）：CP_PROFILE / CP_SEED_DEMO 语义。

生产 profile 演示种子默认关（不播种演示工单、演示热点/品牌为空、离线种子
选品拒绝出候选）；开发 profile 默认开；显式 CP_SEED_DEMO 覆盖 profile 默认。
"""
import pytest


@pytest.fixture()
def clean_env(monkeypatch):
    monkeypatch.delenv("CP_PROFILE", raising=False)
    monkeypatch.delenv("CP_SEED_DEMO", raising=False)
    return monkeypatch


def test_development_default_seeds_demo(clean_env):
    from app import config
    assert config.profile() == "development"
    assert config.seed_demo_enabled() is True


def test_production_default_disables_demo(clean_env):
    from app import config
    clean_env.setenv("CP_PROFILE", "production")
    assert config.is_production_profile() is True
    assert config.seed_demo_enabled() is False


def test_explicit_flag_overrides_profile(clean_env):
    from app import config
    clean_env.setenv("CP_PROFILE", "production")
    clean_env.setenv("CP_SEED_DEMO", "1")
    assert config.seed_demo_enabled() is True
    clean_env.setenv("CP_PROFILE", "development")
    clean_env.setenv("CP_SEED_DEMO", "0")
    assert config.seed_demo_enabled() is False


def test_seed_builders_gated_in_production(clean_env):
    from app import seed
    clean_env.setenv("CP_PROFILE", "production")
    assert seed.build_hotspots() == []
    assert seed.build_brands() == []
    assert seed.trend_series() == []
    clean_env.setenv("CP_PROFILE", "development")
    assert seed.build_hotspots()
    assert seed.build_brands()
    assert seed.trend_series()


def test_offline_seed_selection_refused_in_production(clean_env):
    from app.services.selection import analyze
    clean_env.setenv("CP_PROFILE", "production")
    result = analyze("宠物用品", "both", 10000, use_real=False)
    assert result["selection_status"] == "insufficient_data"
    assert result["candidates"] == []


def test_seed_tickets_not_seeded_in_production(clean_env, client):
    from app import db
    from app.services.support import seed_tickets
    # client 启动期已按开发默认播种过；先切生产 profile 再清表重播，应保持为空。
    # 注意：PG 包装连接的 with 退出不提交（close 回滚），与 sqlite3 的
    # with 提交语义不同，DELETE 必须显式 commit，否则清表被回滚（coverage
    # #42 实测 assert 10 == 0；CI 因播种状态差异偶然通过）。
    clean_env.setenv("CP_PROFILE", "production")
    with db.conn() as c:
        c.execute("DELETE FROM tickets")
        c.commit()
    assert db.ticket_count() == 0
    seed_tickets()
    assert db.ticket_count() == 0
    # 开发 profile 下则恢复播种（可开关）。
    clean_env.setenv("CP_PROFILE", "development")
    seed_tickets()
    assert db.ticket_count() > 0
