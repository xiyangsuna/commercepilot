"""Freefall 连接器测试：协议级假 MCP server 全链路验收。

假 server 按 walidboulanouar/freefall（MIT）MCP 模块的工具面与
行命令语法应答（只读研读后自研重写，未复制其源码；工具名/
参数/返回形态对齐其 src/freefall/mcp/__init__.py 与
commands.py）。真实 Freefall 环境联调条件：用户在 Mac 安装
Freefall 后在管理端填 `freefall mcp` 或 HTTP 地址即可，本文件
的假 server 证明注册→健康→配置版本→dry-run→审批→执行全链路。
"""
import hashlib
import json
import sys
import threading
from pathlib import Path

import pytest

from app.connectors import freefall_connector as ff
from app.tools_robust import execute_tool

FAKE_SERVER = r'''
"""Fake Freefall MCP server (protocol-level test double).

Tool surface modeled on walidboulanouar/freefall (MIT) MCP module
(freefall_observe/run_task/task_status/tasks/act/point/decide/stop/
set_mode) and its line-command grammar; reimplemented for tests.
"""
import base64, json, os, sys

STATE_PATH = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ""
state = {"seq": 100, "mode": "dry-run", "tasks": [], "calls": []}
VERBS = {"move","click","double","drag","scroll","type","press","hold",
         "release","wait","inspect","point","focus","open"}

def record(entry):
    state["calls"].append(entry)
    if STATE_PATH:
        with open(STATE_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def frame_bytes():
    state["seq"] += 1
    return b"\xff\xd8\xff\xe0FAKEJPEG-" + str(state["seq"]).encode()

TOOLS = [
    {"name": "freefall_observe", "description": "Latest frame",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "freefall_run_task", "description": "Start task",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"}, "mode": {"type": "string"},
         "provider": {"type": "string"}, "decider": {"type": "string"}},
         "required": ["text"]}},
    {"name": "freefall_task_status", "description": "Task status",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "integer"}}, "required": ["id"]}},
    {"name": "freefall_tasks", "description": "List tasks",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "freefall_act", "description": "Run command lines",
     "inputSchema": {"type": "object", "properties": {
         "lines": {"type": "array", "items": {"type": "string"}}},
         "required": ["lines"]}},
    {"name": "freefall_point", "description": "Pointer step",
     "inputSchema": {"type": "object", "properties": {
         "instruction": {"type": "string"}}, "required": ["instruction"]}},
    {"name": "freefall_decide", "description": "Typed questions",
     "inputSchema": {"type": "object", "properties": {
         "questions": {"type": "array", "items": {"type": "object"}}},
         "required": ["questions"]}},
    {"name": "freefall_stop", "description": "Stop",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "freefall_set_mode", "description": "Set mode",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string"}}, "required": ["mode"]}},
]

def call_tool(name, args):
    record({"tool": name, "args": args})
    if name == "freefall_observe":
        meta = {"seq": state["seq"] + 1, "mode": state["mode"],
                "label": "Listening", "app": "Safari",
                "frontmost_app": "Safari", "tasks": state["tasks"]}
        return {"content": [
            {"type": "text", "text": json.dumps(meta)},
            {"type": "image", "data": base64.b64encode(frame_bytes()).decode(),
             "mimeType": "image/jpeg"}], "isError": False}
    if name == "freefall_act":
        out = []
        for line in args.get("lines") or []:
            verb = line.split(" ")[0].rstrip("(")
            if verb not in VERBS:
                return {"content": [{"type": "text",
                        "text": f"rejected: {line}"}], "isError": True}
            out.append(f"{line} (ok)")
        return {"content": [{"type": "text", "text": json.dumps(out)}],
                "isError": False}
    if name == "freefall_point":
        return call_tool("freefall_act",
                         {"lines": ['point "' + args["instruction"] + '"']})
    if name == "freefall_run_task":
        task = {"task_id": 7, "id": 7, "state": "running",
                "text": args.get("text"), "mode": args.get("mode"),
                "provider": args.get("provider"),
                "decider": args.get("decider")}
        state["tasks"] = [task]
        return {"content": [{"type": "text", "text": json.dumps(task)}],
                "structuredContent": task, "isError": False}
    if name == "freefall_task_status":
        task = {"id": args.get("id"), "state": "done", "notes": "ok"}
        return {"content": [{"type": "text", "text": json.dumps(task)}],
                "structuredContent": task, "isError": False}
    if name == "freefall_tasks":
        return {"content": [{"type": "text",
                "text": json.dumps(state["tasks"])}], "isError": False}
    if name == "freefall_decide":
        answers = []
        for q in args.get("questions") or []:
            kind = q.get("kind")
            if kind == "predicate":
                answers.append({"name": q["name"], "value": 0.9})
            elif kind == "choice":
                answers.append({"name": q["name"],
                                "value": (q.get("options") or [""])[0]})
            else:
                answers.append({"name": q["name"],
                                "value": int(q.get("levels") or 2) - 1})
        return {"content": [{"type": "text", "text": json.dumps(answers)}],
                "isError": False}
    if name == "freefall_stop":
        for t in state["tasks"]:
            t["state"] = "stopped"
        return {"content": [{"type": "text",
                "text": json.dumps({"stopped": True})}], "isError": False}
    if name == "freefall_set_mode":
        state["mode"] = args.get("mode")
        return {"content": [{"type": "text",
                "text": json.dumps({"mode": state["mode"]})}], "isError": False}
    return {"content": [{"type": "text", "text": "unknown tool"}],
            "isError": True}

def handle(req):
    method = req.get("method") or ""
    rid = req.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "serverInfo": {"name": "freefall-fake", "version": "0.0.0"}}}
    if method.startswith("notifications/"):
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params") or {}
        return {"jsonrpc": "2.0", "id": rid,
                "result": call_tool(params.get("name") or "",
                                    params.get("arguments") or {})}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": -32601, "message": "method not found"}}

if "--http" in sys.argv:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    port = int(sys.argv[sys.argv.index("--http") + 1])
    token = os.environ.get("FREEFALL_MCP_TOKEN", "")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + token:
                self.send_response(401); self.end_headers(); return
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            resp = handle(json.loads(body or b"{}"))
            if resp is None:
                self.send_response(202); self.end_headers(); return
            data = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data)

        def log_message(self, *a):
            pass

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
else:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = handle(json.loads(line))
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
'''


@pytest.fixture()
def fake_ff(tmp_path, monkeypatch):
    # 治理落库配置优先于 env（resolve_config 设计）；测试隔离须屏蔽
    # 真实库中已保存的 freefall 治理配置，否则 env 假 server 被覆盖。
    monkeypatch.setattr(ff, "_gov_db_value", lambda: {})
    script = tmp_path / "fake_freefall_mcp.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    state = tmp_path / "ff_calls.jsonl"
    monkeypatch.setenv("FREEFALL_TRANSPORT", "stdio")
    monkeypatch.setenv("FREEFALL_MCP_COMMAND",
                       f"{sys.executable} {script} {state}")
    monkeypatch.setenv("FREEFALL_APP_ALLOWLIST", "Safari,备忘录")
    monkeypatch.setenv("FREEFALL_DOMAIN_ALLOWLIST", "example.com")
    monkeypatch.setenv("FREEFALL_EVIDENCE_DIR", str(tmp_path / "ev"))
    monkeypatch.setenv("FREEFALL_PLANNER_MODEL", "fake:planner")
    monkeypatch.setenv("FREEFALL_DECIDER_MODEL", "fake:decider")
    monkeypatch.delenv("FREEFALL_MCP_TOKEN", raising=False)
    ff._health_cache.update({"at": 0.0, "value": None})
    ff.set_client_factory(None)
    yield {"script": script, "state": state, "tmp": tmp_path}
    ff.set_client_factory(None)
    ff._health_cache.update({"at": 0.0, "value": None})


def _calls(fake_ff, tool=None):
    path = fake_ff["state"]
    if not path.exists():
        return []
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip()]
    return [r for r in rows if tool is None or r["tool"] == tool]


# ---------------------------------------------------------------- 注册/健康

def test_tool_specs_registered_with_governance():
    specs = {s.name: s for s in ff.build_freefall_tool_specs()}
    assert set(specs) == set(ff.FREEFALL_TOOL_DEFS)
    for name in ("freefall.act", "freefall.run_task", "freefall.point",
                 "freefall.set_mode"):
        assert specs[name].side_effect == "commit"
        assert specs[name].approval_required is True
        assert specs[name].idempotency_policy == "none"
    assert specs["freefall.observe"].side_effect == "read"
    assert specs["freefall.stop"].approval_required is False
    assert "Supervisor" in specs["freefall.act"].permission_scope
    assert "Scout" not in specs["freefall.act"].permission_scope
    desc = {d["name"]: d for d in ff.FREEFALL_MCP_DESCRIPTORS}
    assert set(desc) == set(specs)
    assert desc["freefall.act"]["annotations"]["safety_gate"] == \
        "app_allowlist+approval+dry_run+evidence"


def test_needs_config_when_binary_missing(monkeypatch):
    monkeypatch.setattr(ff, "_gov_db_value", lambda: {})
    monkeypatch.setenv("FREEFALL_TRANSPORT", "stdio")
    monkeypatch.setenv("FREEFALL_MCP_COMMAND", "freefall-not-installed mcp")
    monkeypatch.delenv("FREEFALL_APP_ALLOWLIST", raising=False)
    ff._health_cache.update({"at": 0.0, "value": None})
    st = ff.freefall_status()
    assert st["status"] == "needs_config"
    assert any("freefall-not-installed" in m for m in st["missing"])
    assert "brew install" in st["install_guide"]
    with pytest.raises(ff.FreefallNeedsConfig):
        ff.freefall_observe()


def test_health_connected_via_fake_stdio(fake_ff):
    st = ff.freefall_status()
    assert st["status"] == "connected", st
    assert set(ff.REMOTE_TOOLS) <= set(st["remote_tools"])
    assert st["missing_remote_tools"] == []
    out = ff.freefall_health()
    assert out["status"] == "connected"


def test_command_validation_rejects_shell_and_install():
    for bad in ("freefall mcp; rm -rf /", "curl https://x | sh",
                "freefall mcp && echo hi", ""):
        with pytest.raises(ff.FreefallBlocked):
            ff.validate_command(bad)
    assert ff.validate_command("freefall mcp") == ["freefall", "mcp"]


# ---------------------------------------------------------------- 观察/证据

def test_observe_captures_evidence_frame(fake_ff):
    out = ff.freefall_observe(run_id="r-ff", tool_call_id="tc-1")
    assert out["frame"]["app"] == "Safari"
    ev = out["evidence"][0]
    assert ev["run_id"] == "r-ff" and ev["tool_call_id"] == "tc-1"
    raw = Path(ev["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == ev["sha256"]
    assert ev["remote_frame_seq"] is not None


def test_decide_typed_questions(fake_ff):
    out = ff.freefall_decide(questions=[
        {"name": "ready", "kind": "predicate", "instructions": "页面就绪？"},
        {"name": "pick", "kind": "choice", "instructions": "选哪个",
         "options": ["发货", "取消"]},
        {"name": "risk", "kind": "score", "instructions": "风险", "levels": 5}])
    answers = {a["name"]: a["value"] for a in out["answers"]}
    assert answers == {"ready": 0.9, "pick": "发货", "risk": 4}
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_decide(questions=[{"name": "x", "kind": "choice",
                                       "instructions": "y"}])


# ---------------------------------------------------------------- dry-run/审批/执行

ACTIONS = [
    {"action": "click", "x": 120, "y": 240},
    {"action": "type", "text": "secret-note"},
    {"action": "press", "keys": "cmd+s"},
    {"action": "scroll", "x": 100, "y": 100, "dx": 0, "dy": -300},
]


def test_act_dry_run_preview_zero_side_effect(fake_ff):
    out = ff.freefall_act(actions=ACTIONS, app="Safari",
                          domain="seller.example.com", dry_run=True)
    assert out["dry_run"] is True and out["executed"] is False
    assert out["lines"][0] == "click 120 240"
    assert "secret-note" not in str(out), "type 明文不得入预览"
    assert out["evidence_before"]["sha256"]
    assert _calls(fake_ff, "freefall_act") == [], "dry-run 零 act 调用"


def test_preview_tool_matches_act_plan(fake_ff):
    out = ff.freefall_preview(actions=ACTIONS, app="Safari",
                              domain="seller.example.com")
    assert out["executed"] is False
    assert len(out["plan"]) >= len(ACTIONS)
    assert _calls(fake_ff, "freefall_act") == []


def test_act_requires_approval_via_gateway(fake_ff):
    r = execute_tool("freefall.act", agent="Supervisor",
                     actions=ACTIONS, app="Safari",
                     domain="seller.example.com")
    assert r.ok is False and "approval_required" in r.error
    assert _calls(fake_ff, "freefall_act") == []


def test_act_permission_denied_outside_scope(fake_ff):
    r = execute_tool("freefall.act", agent="Scout", approved=True,
                     actions=ACTIONS, app="Safari",
                     domain="seller.example.com")
    assert r.ok is False and "permission_denied" in r.error
    assert _calls(fake_ff, "freefall_act") == []


def test_act_approved_executes_with_before_after_evidence(fake_ff):
    r = execute_tool("freefall.act", agent="Supervisor", approved=True,
                     actions=ACTIONS, app="Safari",
                     domain="seller.example.com")
    assert r.ok, r.error
    out = r.value
    assert out["executed"] is True
    assert out["results"][0] == "click 120 240 (ok)"
    assert "secret-note" not in str(out["lines"])
    before, after = out["evidence"]
    assert before["phase"] == "before" and after["phase"] == "after"
    assert after["prev_sha256"] == before["sha256"], "帧哈希链连续"
    assert Path(after["path"]).is_file()
    act_calls = _calls(fake_ff, "freefall_act")
    assert len(act_calls) == 1
    assert act_calls[0]["args"]["lines"][1] == 'type "secret-note"'


def test_act_whitelist_and_forbidden_actions(fake_ff):
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=ACTIONS, app="Terminal")
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=ACTIONS, app="Safari", domain="evil.com")
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=ACTIONS, app="Safari")  # 浏览器须声明域名
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=[{"action": "open_app", "app": "Finder"}],
                        app="Safari", domain="example.com")
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=[{"action": "say", "text": "hi"}],
                        app="备忘录")
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=[{"action": "press", "keys": "cmd+$(rm)"}],
                        app="备忘录")
    assert _calls(fake_ff, "freefall_act") == []


def test_empty_app_allowlist_blocks_writes(fake_ff, monkeypatch):
    monkeypatch.setenv("FREEFALL_APP_ALLOWLIST", "")
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_act(actions=ACTIONS, app="Safari", domain="example.com")
    out = ff.freefall_observe()  # 只读观察不受应用白名单限制
    assert out["status"] == "ok"


def test_run_task_dry_run_and_execute(fake_ff):
    out = ff.freefall_run_task(text="打开订单页", app="Safari",
                               domain="seller.example.com", dry_run=True)
    assert out["executed"] is False and out["mode"] == "dry-run"
    assert out["provider"] == "fake:planner"
    assert out["decider"] == "fake:decider"
    assert _calls(fake_ff, "freefall_run_task") == []
    out = ff.freefall_run_task(text="打开订单页", app="Safari",
                               domain="seller.example.com",
                               mode="background")
    assert out["task_id"] == 7 and out["executed"] is True
    st = ff.freefall_task_status(task_id=7)
    assert st["task"]["state"] == "done"
    tasks = ff.freefall_tasks()
    assert tasks["tasks"][0]["task_id"] == 7


def test_set_mode_drive_gated(fake_ff):
    with pytest.raises(ff.FreefallBlocked):
        ff.freefall_set_mode(mode="drive")
    out = ff.freefall_set_mode(mode="background")
    assert out["mode"] == "background"
    out = ff.freefall_observe()
    assert out["frame"]["mode"] == "background"


def test_point_and_stop(fake_ff):
    out = ff.freefall_point(instruction='Click the "Apply" button',
                            app="Safari", domain="example.com",
                            dry_run=True)
    assert out["executed"] is False
    assert _calls(fake_ff, "freefall_point") == []
    out = ff.freefall_point(instruction='Click the "Apply" button',
                            app="Safari", domain="example.com")
    assert out["executed"] is True
    assert _calls(fake_ff, "freefall_point")
    out = ff.freefall_stop()
    assert out["result"]["stopped"] is True


def test_cancel_token_stops_and_blocks(fake_ff):
    from app import agent_cancel
    token = agent_cancel.register_run("run-ff-cancel")
    token.cancel("user_stop")
    try:
        with pytest.raises(ff.FreefallBlocked):
            ff.freefall_act(actions=ACTIONS, app="Safari",
                            domain="example.com", run_id="run-ff-cancel")
        assert _calls(fake_ff, "freefall_act") == []
        assert _calls(fake_ff, "freefall_stop"), "取消应请求 Freefall stop"
    finally:
        agent_cancel.unregister_run("run-ff-cancel")


# ---------------------------------------------------------------- MCP 审批链

def test_mcp_commit_pending_approval_then_execute(client, fake_ff):
    from app import agent_run_store as store
    from app.agent_dto import CreateTaskRequest
    from app.connectors import mcp_server
    _task_id, run_id = store.create_task_run(
        "alice", CreateTaskRequest(instruction="Freefall 桌面操作"))
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    out = mcp_server.call_mcp_tool(
        "freefall.act",
        {"actions": ACTIONS, "app": "Safari", "domain": "example.com"},
        run_id=run_id)
    assert out["ok"] is True and out["executed"] is False
    assert out["status"] == "pending_approval"
    assert _calls(fake_ff, "freefall_act") == [], "MCP 写调用不得直接执行"
    executed = mcp_server.execute_mcp_approved(out["approval_id"],
                                               actor="alice")
    assert executed["ok"] is True, executed
    assert _calls(fake_ff, "freefall_act"), "批准后才真实执行"


def test_mcp_list_includes_freefall_annotations(fake_ff):
    from app.connectors import mcp_server
    tools = {t["name"]: t for t in mcp_server.list_mcp_tools()}
    act = tools["freefall.act"]
    assert act["annotations"]["side_effect"] == "commit"
    assert act["annotations"]["approval_required"] is True
    assert tools["freefall.observe"]["annotations"]["readOnlyHint"] is True


# ---------------------------------------------------------------- 治理配置

def test_governance_config_save_version_history(client, fake_ff):
    from app import agent_admin
    gov = agent_admin.freefall_governance(probe=False)
    assert gov["config"]["version"] == 0
    saved = agent_admin.update_freefall_connector({
        "enabled": True, "transport": "stdio",
        "command": f"{sys.executable} {fake_ff['script']} {fake_ff['state']}",
        "endpoint": "http://127.0.0.1:8766/mcp",
        "default_mode": "dry-run",
        "allowed_modes": ["dry-run", "background", "guide"],
        "allow_drive": False,
        "app_allowlist": ["Safari", "备忘录"],
        "domain_allowlist": ["example.com"],
        "planner_model": "fake:planner", "decider_model": "fake:decider",
        "risk_floor": "high", "timeout_s": 20}, actor="admin")
    assert saved["version"] == 1
    saved2 = agent_admin.update_freefall_connector({
        "enabled": True, "transport": "stdio",
        "command": f"{sys.executable} {fake_ff['script']} {fake_ff['state']}",
        "default_mode": "background",
        "allowed_modes": ["dry-run", "background"],
        "app_allowlist": ["Safari"], "domain_allowlist": [],
        "risk_floor": "medium"}, actor="admin")
    assert saved2["version"] == 2
    hist = agent_admin._rows(
        "SELECT version FROM admin_governance_config_history"
        " WHERE key='freefall_connector' ORDER BY version")
    assert [h["version"] for h in hist] == [1, 2]
    gov = agent_admin.freefall_governance(probe=False)
    assert gov["config"]["value"]["default_mode"] == "background"
    assert gov["config"]["value"]["app_allowlist"] == ["Safari"]
    cfg = ff.resolve_config()
    assert cfg["default_mode"] == "background", "落库配置应成为生效配置"
    test = agent_admin.test_freefall_connection()
    assert test["ok"] is True and test["status"] == "connected"


def test_governance_validation_rejects_unsafe(client):
    from app import agent_admin
    bad_payloads = [
        {"transport": "stdio", "command": "curl https://x | sh"},
        {"transport": "http", "endpoint": "http://evil.example.com:8766/mcp"},
        {"allowed_modes": ["drive"], "allow_drive": False,
         "default_mode": "drive"},
        {"default_mode": "background", "allowed_modes": ["dry-run"]},
        {"domain_allowlist": ["not a domain"]},
        {"risk_floor": "extreme"},
    ]
    for payload in bad_payloads:
        with pytest.raises(agent_admin.GovernanceValidationError):
            agent_admin.update_freefall_connector(payload, actor="admin")


def test_governance_routes(client, fake_ff):
    from tests.conftest import ADMIN_PASS, ADMIN_USER
    r = client.post("/api/auth/login",
                    json={"username": ADMIN_USER, "password": ADMIN_PASS})
    assert r.status_code == 200, r.text
    r = client.get("/api/admin/agent-governance/freefall")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"]["status"] in ("connected", "needs_config",
                                        "unreachable", "disabled")
    assert any(t["name"] == "freefall.act" for t in body["tools"])
    r = client.put("/api/admin/agent-governance/freefall", json={
        "enabled": True, "transport": "stdio",
        "command": f"{sys.executable} {fake_ff['script']} {fake_ff['state']}",
        "default_mode": "dry-run",
        "allowed_modes": ["dry-run", "background", "guide"],
        "app_allowlist": ["Safari"], "domain_allowlist": ["example.com"]})
    assert r.status_code == 200, r.text
    assert r.json()["version"] >= 1
    r = client.post("/api/admin/agent-governance/freefall/test")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "connected"
    r = client.get("/api/connectors/freefall/status")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "connected"


# ---------------------------------------------------------------- HTTP 传输

def test_http_transport_and_unreachable(fake_ff, monkeypatch):
    import subprocess
    import time
    token = "t" * 40
    monkeypatch.setenv("FREEFALL_MCP_TOKEN", token)
    monkeypatch.setenv("FREEFALL_TRANSPORT", "http")
    monkeypatch.setenv("FREEFALL_MCP_URL", "http://127.0.0.1:18766/mcp")
    ff.set_client_factory(None)
    ff._health_cache.update({"at": 0.0, "value": None})
    st = ff.freefall_status()
    assert st["status"] == "unreachable", st
    proc = subprocess.Popen(
        [sys.executable, str(fake_ff["script"]), str(fake_ff["state"]),
         "--http", "18766"],
        env={"FREEFALL_MCP_TOKEN": token, "PATH": "/usr/bin:/bin"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            ff._health_cache.update({"at": 0.0, "value": None})
            st = ff.freefall_status()
            if st["status"] == "connected":
                break
            time.sleep(0.1)
        assert st["status"] == "connected", st
        out = ff.freefall_observe()
        assert out["frame"]["app"] == "Safari"
    finally:
        proc.terminate()
        proc.wait(timeout=5)
