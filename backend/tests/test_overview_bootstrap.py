"""首屏聚合接口：bootstrap 四件套一次返回；status 对 operator 隐藏管理段。"""


def test_bootstrap_returns_core_sections(client):
    r = client.get("/api/overview/bootstrap")
    assert r.status_code == 200, r.text
    data = r.json()
    for key in ("summary", "tickets", "runs", "hotspots"):
        assert key in data, f"bootstrap 缺少 {key}"
    assert "kpis" in data["summary"]
    assert "items" in data["tickets"]
    assert "items" in data["runs"]
    assert "items" in data["hotspots"]
    assert len(data["hotspots"]["items"]) <= 30


def test_status_admin_sections_present(client):
    r = client.get("/api/overview/status")
    assert r.status_code == 200, r.text
    data = r.json()
    assert "items" in data["proposals"]
    assert data["connectors"] is not None
    assert data["sources"] is not None


def test_status_operator_sections_hidden(operator_client):
    r = operator_client.get("/api/overview/status")
    assert r.status_code == 200, r.text
    data = r.json()
    assert "items" in data["proposals"]
    assert data["connectors"] is None
    assert data["sources"] is None


def test_bootstrap_requires_auth(anon_client):
    r = anon_client.get("/api/overview/bootstrap")
    assert r.status_code == 401


def test_dashboard_candidates_cached(client):
    from app.main import _dashboard_sel_cache

    _dashboard_sel_cache.clear()
    r1 = client.get("/api/dashboard/summary")
    assert r1.status_code == 200
    # 非阻塞重算：首请求触发后台计算，等待缓存填充后第二次命中缓存
    import time as _time
    deadline = _time.time() + 120
    while "all" not in _dashboard_sel_cache and _time.time() < deadline:
        _time.sleep(0.5)
    assert "all" in _dashboard_sel_cache
    cached_at, cached_sel = _dashboard_sel_cache["all"]
    r2 = client.get("/api/dashboard/summary")
    assert r2.status_code == 200
    # 第二次命中缓存：时间戳与对象不变，go 计数一致
    assert _dashboard_sel_cache["all"][0] == cached_at
    assert _dashboard_sel_cache["all"][1] is cached_sel
    r3 = client.get("/api/dashboard/summary")
    assert r2.json()["kpis"]["go_candidates"] == r3.json()["kpis"]["go_candidates"]
