"""app-shell：已登录注入 bootstrap、未登录普通 HTML、转义防 script 破坏。"""
import json
import re

import pytest


@pytest.fixture()
def dist_env(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>CP</title></head>"
        "<body><div id=\"root\"></div></body></html>",
        encoding="utf-8",
    )
    monkeypatch.setenv("CP_FRONTEND_DIST", str(dist))
    from app import main

    main._index_html_cache.clear()
    return dist


def _extract_payload(html: str):
    m = re.search(r"window\.__CP_BOOTSTRAP__=(\{.*?\})</script>", html, re.S)
    assert m, "未找到注入的 bootstrap"
    return json.loads(m.group(1).replace("<\\/", "</"))


def test_app_shell_signed_in_embeds_bootstrap(client, dist_env):
    r = client.get("/app-shell")
    assert r.status_code == 200, r.text
    assert "text/html" in r.headers["content-type"]
    assert r.headers.get("cache-control") == "no-cache"
    assert "Cookie" in (r.headers.get("vary") or "")
    payload = _extract_payload(r.text)
    assert payload["path"] == "/api/overview/bootstrap?market="
    for key in ("summary", "tickets", "runs", "hotspots"):
        assert key in payload["data"], f"bootstrap 缺少 {key}"


def test_app_shell_anonymous_plain_html(anon_client, dist_env):
    r = anon_client.get("/app-shell")
    assert r.status_code == 200, r.text
    assert "__CP_BOOTSTRAP__" not in r.text
    assert "<title>CP</title>" in r.text


def test_app_shell_escapes_script_breakout(client, dist_env, monkeypatch):
    from app import main

    evil = {"summary": {"note": "</script><script>alert(1)</script>"}, "tickets": {}, "runs": {}, "hotspots": {}}
    monkeypatch.setattr(main, "overview_bootstrap", lambda market="all": evil)
    r = client.get("/app-shell")
    assert r.status_code == 200
    assert "</script><script>alert(1)" not in r.text
    assert "<\\/script>" in r.text
    payload = _extract_payload(r.text)
    assert payload["data"]["summary"]["note"] == "</script><script>alert(1)</script>"


def test_app_shell_missing_dist_503(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CP_FRONTEND_DIST", str(tmp_path / "nope"))
    from app import main

    main._index_html_cache.clear()
    r = client.get("/app-shell")
    assert r.status_code == 503
