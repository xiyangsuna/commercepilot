"""PM 连接器 mock 全链路测试（deep2-pm）：每家鉴权→建任务→状态回同步→评论。

离线 MockTransport 按平台官方端点形状应答；断言覆盖：配置脱敏、
needs_config 诚实、幂等建任务、冲突策略（外部为准/站内为准）、
失败重试与中文原因、Webhook 回调、Asana 握手/Monday challenge。
"""
import json

import httpx
import pytest

from app.connectors import pm_base
from app.connectors.pm_registry import (get_pm_adapter, pm_platform_catalog,
                                        reset_pm_registry, set_pm_http_client)

PLATFORMS = ["teambition", "feishu_project", "dingtalk_pm", "wecom_pm",
             "notion", "trello", "asana", "jira", "clickup", "monday",
             "zentao", "ones", "worktile", "tower"]

CONFIGS = {
    "teambition": {"app_id": "tb-app", "app_secret": "tb-secret-1234",
                   "tenant_id": "org-1", "operator_id": "user-1",
                   "default_project_id": "proj-1"},
    "feishu_project": {"app_id": "cli_x", "app_secret": "fs-secret-1234",
                       "default_project_id": "tl-1"},
    "dingtalk_pm": {"app_key": "dingkey", "app_secret": "ding-secret-1234",
                    "union_id": "union-1", "default_project_id": "dingtalk-todo"},
    "wecom_pm": {"corp_id": "ww123", "corp_secret": "wc-secret-1234",
                 "agent_id": "1000002", "default_project_id": "default",
                 "assignee_userid": "zhangsan"},
    "notion": {"token": "ntn_testtoken1234", "default_project_id": "db-1"},
    "trello": {"api_key": "trellokey1234", "token": "trellotoken1234",
               "default_project_id": "list-1"},
    "asana": {"token": "asana-pat-1234", "default_project_id": "proj-gid-1",
              "workspace_gid": "ws-1"},
    "jira": {"base_url": "https://demo.atlassian.net", "email": "ops@example.com",
             "token": "jira-token-1234", "default_project_id": "OPS"},
    "clickup": {"token": "pk_test1234", "team_id": "team-1",
                "default_project_id": "list-1"},
    "monday": {"token": "monday-token-1234", "default_project_id": "12345"},
    "zentao": {"base_url": "https://zentao.example.com", "account": "admin",
               "password": "zentao-pass-1234", "default_project_id": "16",
               "assigned_to": "admin"},
    "ones": {"base_url": "https://demo.ones.cn", "team_uuid": "team-uuid-1",
             "token": "ones-token-1234", "default_project_id": "proj-uuid-1",
             "issue_type_uuid": "type-uuid-1"},
    "worktile": {"token": "wt-token-1234", "default_project_id": "proj-1"},
    "tower": {"token": "tower-token-1234", "default_project_id": "proj-1:list-1"},
}

# 每平台外部状态序列：建任务后轮询返回完成态
DONE = {
    "teambition": {"status": "done"},
    "feishu_project": {"completed_at": "1700000000000"},
    "dingtalk_pm": {"isDone": True},
    "wecom_pm": {"end_time": 1},
    "notion": {"status_name": "Done"},
    "trello": {"dueComplete": True, "list_name": "Done"},
    "asana": {"completed": True},
    "jira": {"status_name": "Done"},
    "clickup": {"status": "complete", "type": "closed"},
    "monday": {"status_text": "Done"},
    "zentao": {"status": "done"},
    "ones": {"status_name": "已完成"},
    "worktile": {"status": "done"},
    "tower": {"completed_at": "2026-12-14T00:00:00Z"},
}


class FakePm:
    """按平台官方形状应答的内存假平台（任务状态可变）。"""

    def __init__(self):
        self.tasks = {}
        self.seq = 0
        self.fail_next = 0
        self.seen = []

    def _new_id(self, platform):
        self.seq += 1
        return f"{platform}-task-{self.seq}"

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        path = request.url.path
        method = request.method
        host = request.url.host
        body = {}
        if request.content:
            try:
                body = json.loads(request.content)
            except Exception:
                body = {}
        self.seen.append((method, url, dict(request.headers), body))
        if self.fail_next > 0:
            self.fail_next -= 1
            return httpx.Response(503, json={"message": "upstream down"})
        # ---- 鉴权端点 ----
        if "tenant_access_token" in path:
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t-tenant"})
        if path.endswith("/app/token"):
            return httpx.Response(200, json={"data": {"appAccessToken": "tb-token"}})
        if "oauth2/accessToken" in path:
            return httpx.Response(200, json={"accessToken": "ding-token"})
        if path.endswith("/gettoken"):
            return httpx.Response(200, json={"errcode": 0, "access_token": "wc-token"})
        if path.endswith("/tokens"):
            return httpx.Response(200, json={"token": "zt-token"})
        # ---- Notion ----
        if host == "api.notion.com":
            if path.endswith("/users/me"):
                return httpx.Response(200, json={"id": "u1", "name": "Ops"})
            if path.endswith("/search"):
                return httpx.Response(200, json={"results": [
                    {"id": "db-1", "title": [{"plain_text": "运营任务"}], "url": "https://notion.so/db-1"}]})
            if path.endswith("/query"):
                return httpx.Response(200, json={"results": [self._notion_page("notion-task-1", "Done")]})
            if path.endswith("/pages") and method == "POST":
                tid = self._new_id("notion")
                self.tasks[tid] = "Not started"
                return httpx.Response(200, json=self._notion_page(tid, "Not started"))
            if "/pages/" in path:
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json=self._notion_page(tid, self.tasks.get(tid, "Done")))
            if path.endswith("/comments"):
                return httpx.Response(200, json={"id": "cmt-1"})
        # ---- Trello ----
        if host == "api.trello.com":
            if path.endswith("/members/me"):
                return httpx.Response(200, json={"username": "ops"})
            if path.endswith("/members/me/boards"):
                return httpx.Response(200, json=[{"id": "board-1", "name": "运营看板", "url": ""}])
            if path.endswith("/lists") and "/boards/" in path:
                return httpx.Response(200, json=[{"id": "list-1", "name": "待处理"}])
            if path.endswith("/cards") and method == "POST":
                tid = self._new_id("trello")
                self.tasks[tid] = "todo"
                return httpx.Response(200, json={"id": tid, "url": f"https://trello.com/c/{tid}", "dueComplete": False, "idList": "list-1"})
            if "/cards/" in path and path.endswith("/comments"):
                return httpx.Response(200, json={"id": "cmt-1"})
            if "/lists/" in path and path.endswith("/cards"):
                return httpx.Response(200, json=[{"id": "trello-task-1", "name": "示例卡", "dueComplete": True, "idList": "list-1"}])
            if "/lists/" in path:
                return httpx.Response(200, json={"id": "list-1", "name": "待处理"})
            if "/cards/" in path:
                tid = path.rsplit("/", 1)[-1]
                done = self.tasks.get(tid) == "done"
                return httpx.Response(200, json={"id": tid, "dueComplete": done, "idList": "list-1"})
        # ---- Asana ----
        if host == "app.asana.com":
            if path.endswith("/users/me"):
                return httpx.Response(200, json={"data": {"gid": "u1", "name": "Ops"}})
            if path.endswith("/projects"):
                return httpx.Response(200, json={"data": [{"gid": "proj-gid-1", "name": "运营项目"}]})
            if path.endswith("/tasks") and method == "POST":
                tid = self._new_id("asana")
                self.tasks[tid] = False
                return httpx.Response(200, json={"data": {"gid": tid, "completed": False}})
            if path.endswith("/stories"):
                return httpx.Response(200, json={"data": {"gid": "story-1"}})
            if "/projects/" in path and path.endswith("/tasks"):
                return httpx.Response(200, json={"data": [{"gid": "asana-task-1", "name": "示例", "completed": True}]})
            if "/tasks/" in path:
                tid = path.rsplit("/", 1)[-1]
                if method == "PUT":
                    self.tasks[tid] = bool((body.get("data") or {}).get("completed"))
                return httpx.Response(200, json={"data": {"gid": tid, "completed": bool(self.tasks.get(tid))}})
        # ---- Jira ----
        if host.endswith("atlassian.net"):
            if path.endswith("/myself"):
                return httpx.Response(200, json={"displayName": "Ops"})
            if path.endswith("/project/search"):
                return httpx.Response(200, json={"values": [{"key": "OPS", "name": "运营"}]})
            if path.endswith("/search"):
                return httpx.Response(200, json={"issues": [
                    {"key": "OPS-1", "fields": {"summary": "示例", "status": {"name": "Done"}}}]})
            if path.endswith("/issue") and method == "POST":
                tid = f"OPS-{100 + self.seq}"
                self.seq += 1
                self.tasks[tid] = "To Do"
                return httpx.Response(200, json={"id": "10001", "key": tid})
            if path.endswith("/comment"):
                return httpx.Response(200, json={"id": "cmt-1"})
            if "/issue/" in path:
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"key": tid, "fields": {"status": {"name": self.tasks.get(tid, "Done")}}})
        # ---- ClickUp ----
        if host == "api.clickup.com":
            if path.endswith("/user"):
                return httpx.Response(200, json={"user": {"id": 1, "username": "ops"}})
            if path.endswith("/team"):
                return httpx.Response(200, json={"teams": [{"id": "team-1"}]})
            if "/space" in path and path.endswith("/space"):
                return httpx.Response(200, json={"spaces": [{"id": "sp-1", "name": "运营"}]})
            if path.endswith("/list"):
                return httpx.Response(200, json={"lists": [{"id": "list-1", "name": "待办"}]})
            if path.endswith("/task") and method == "POST":
                tid = self._new_id("clickup")
                self.tasks[tid] = ("to do", "open")
                return httpx.Response(200, json={"id": tid, "status": {"status": "to do", "type": "open"}})
            if path.endswith("/task") and method == "GET":
                return httpx.Response(200, json={"tasks": [
                    {"id": "clickup-task-1", "name": "示例", "status": {"status": "complete", "type": "closed"}}]})
            if path.endswith("/comment"):
                return httpx.Response(200, json={"id": "cmt-1"})
            if "/task/" in path:
                tid = path.rsplit("/", 1)[-1]
                st, tp = self.tasks.get(tid, ("complete", "closed"))
                return httpx.Response(200, json={"id": tid, "status": {"status": st, "type": tp}})
        # ---- Monday GraphQL ----
        if host == "api.monday.com":
            q = body.get("query") or ""
            if "me {" in q:
                return httpx.Response(200, json={"data": {"me": {"id": "1", "name": "Ops"}}})
            if "create_item" in q:
                tid = self._new_id("monday")
                self.tasks[tid] = ""
                return httpx.Response(200, json={"data": {"create_item": {"id": tid, "name": "x"}}})
            if "create_update" in q:
                return httpx.Response(200, json={"data": {"create_update": {"id": "upd-1"}}})
            if "items_page" in q:
                return httpx.Response(200, json={"data": {"boards": [{"items_page": {"items": [
                    {"id": "monday-task-1", "name": "示例",
                     "column_values": [{"id": "status", "text": "Done", "type": "status"}]}]}}]}})
            if "items(ids" in q:
                tid = ((body.get("variables") or {}).get("itemId") or ["monday-task-1"])[0]
                return httpx.Response(200, json={"data": {"items": [
                    {"id": tid, "name": "x",
                     "column_values": [{"id": "status", "text": self.tasks.get(tid, "Done"), "type": "status"}]}]}})
            if "boards(limit" in q:
                return httpx.Response(200, json={"data": {"boards": [{"id": "12345", "name": "运营板"}]}})
        # ---- Teambition ----
        if host == "open.teambition.com":
            if path.endswith("/org/info"):
                return httpx.Response(200, json={"data": {"id": "org-1", "name": "测试企业"}})
            if path.endswith("/project/search"):
                return httpx.Response(200, json={"data": {"result": [{"id": "proj-1", "name": "运营项目"}]}})
            if path.endswith("/task/search"):
                return httpx.Response(200, json={"data": {"result": [
                    {"id": "teambition-task-1", "content": "示例", "status": "done"}]}})
            if path.endswith("/task/create"):
                tid = self._new_id("teambition")
                self.tasks[tid] = "todo"
                return httpx.Response(200, json={"data": {"id": tid, "status": "todo"}})
            if path.endswith("/comment"):
                return httpx.Response(200, json={"data": {"id": "cmt-1"}})
            if "/task/" in path:
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"data": {"id": tid, "status": self.tasks.get(tid, "done")}})
        # ---- 飞书 ----
        if host == "open.feishu.cn":
            if path.endswith("/tasklists"):
                return httpx.Response(200, json={"code": 0, "data": {"items": [{"guid": "tl-1", "name": "运营清单"}]}})
            if path.endswith("/tasks") and method == "POST":
                tid = self._new_id("feishu")
                self.tasks[tid] = None
                return httpx.Response(200, json={"code": 0, "data": {"task": {"guid": tid, "summary": "x"}}})
            if path.endswith("/comments"):
                return httpx.Response(200, json={"code": 0, "data": {"guid": "cmt-1"}})
            if "/tasks" in path and method == "GET":
                if "/tasklists/" in path:
                    return httpx.Response(200, json={"code": 0, "data": {"items": [
                        {"guid": "feishu-task-1", "summary": "示例", "completed_at": "1700000000000"}]}})
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"code": 0, "data": {"task": {
                    "guid": tid, "completed_at": self.tasks.get(tid)}}})
        # ---- 钉钉 ----
        if host == "api.dingtalk.com":
            if path.endswith("/tasks") and method == "POST":
                tid = self._new_id("dingtalk")
                self.tasks[tid] = False
                return httpx.Response(200, json={"taskId": tid, "isDone": False})
            if path.endswith("/tasks") and method == "GET":
                return httpx.Response(200, json={"todoCards": [
                    {"taskId": "dingtalk-task-1", "subject": "示例", "isDone": True}]})
            if "/tasks/" in path:
                tid = path.rsplit("/", 1)[-1]
                if method == "PUT":
                    if "isDone" in body:
                        self.tasks[tid] = bool(body["isDone"])
                    return httpx.Response(200, json={"taskId": tid, "isDone": bool(self.tasks.get(tid))})
                return httpx.Response(200, json={"taskId": tid, "description": "d",
                                                  "isDone": bool(self.tasks.get(tid))})
        # ---- 企业微信 ----
        if host == "qyapi.weixin.qq.com":
            if path.endswith("/schedule/add"):
                tid = self._new_id("wecom")
                self.tasks[tid] = 9999999999
                return httpx.Response(200, json={"errcode": 0, "schedule_id": tid})
            if path.endswith("/schedule/get_by_calendar"):
                return httpx.Response(200, json={"errcode": 0, "schedule_list": [
                    {"schedule_id": "wecom-task-1", "summary": "示例", "end_time": 1}]})
            if path.endswith("/schedule/get"):
                tid = (body.get("schedule_id_list") or ["wecom-task-1"])[0]
                return httpx.Response(200, json={"errcode": 0, "schedule_list": [
                    {"schedule_id": tid, "end_time": self.tasks.get(tid, 1)}]})
            if path.endswith("/schedule/update"):
                return httpx.Response(200, json={"errcode": 0})
            if path.endswith("/message/send"):
                return httpx.Response(200, json={"errcode": 0})
        # ---- 禅道 ----
        if host == "zentao.example.com":
            if path.endswith("/projects"):
                return httpx.Response(200, json=[{"id": 4, "name": "运营项目"}])
            if path.endswith("/executions"):
                return httpx.Response(200, json=[{"id": 16, "name": "迭代1"}])
            if path.endswith("/tasks") and method == "POST":
                tid = self._new_id("zentao")
                self.tasks[tid] = "wait"
                return httpx.Response(200, json={"id": tid, "status": "wait"})
            if path.endswith("/tasks") and method == "GET":
                return httpx.Response(200, json=[{"id": "zentao-task-1", "name": "示例", "status": "done"}])
            if "/tasks/" in path:
                tid = path.rsplit("/", 1)[-1]
                if method == "PUT":
                    return httpx.Response(200, json={"id": tid, "status": self.tasks.get(tid, "done")})
                return httpx.Response(200, json={"id": tid, "status": self.tasks.get(tid, "done")})
        # ---- ONES ----
        if host == "demo.ones.cn":
            if path.endswith("/projects/list"):
                return httpx.Response(200, json={"projects": [{"uuid": "proj-uuid-1", "name": "运营"}]})
            if path.endswith("/issues/search"):
                return httpx.Response(200, json={"issues": [
                    {"uuid": "ones-task-1", "name": "示例", "status": {"name": "已完成"}}]})
            if path.endswith("/issues/add"):
                tid = self._new_id("ones")
                self.tasks[tid] = "待处理"
                return httpx.Response(200, json={"issue": {"uuid": tid, "status": {"name": "待处理"}}})
            if path.endswith("/comments/add"):
                return httpx.Response(200, json={"uuid": "cmt-1"})
            if "/issue/" in path:
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"issue": {"uuid": tid,
                    "status": {"name": self.tasks.get(tid, "已完成")}}})
        # ---- Worktile ----
        if host == "api.worktile.com":
            if path.endswith("/users/me"):
                return httpx.Response(200, json={"id": "u1", "name": "Ops"})
            if path.endswith("/projects"):
                return httpx.Response(200, json=[{"id": "proj-1", "name": "运营"}])
            if path.endswith("/tasks") and method == "POST":
                tid = self._new_id("worktile")
                self.tasks[tid] = "todo"
                return httpx.Response(200, json={"id": tid, "status": "todo"})
            if path.endswith("/tasks") and method == "GET":
                return httpx.Response(200, json=[{"id": "worktile-task-1", "name": "示例", "status": "done"}])
            if path.endswith("/comments"):
                return httpx.Response(200, json={"id": "cmt-1"})
            if "/tasks/" in path:
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"id": tid, "status": self.tasks.get(tid, "done")})
        # ---- Tower ----
        if host == "tower.im":
            if path.endswith("/teams"):
                return httpx.Response(200, json=[{"id": "team-1"}])
            if path.endswith("/projects"):
                return httpx.Response(200, json=[{"id": "proj-1", "name": "运营"}])
            if path.endswith("/todolists"):
                return httpx.Response(200, json=[{"id": "list-1", "name": "待办"}])
            if path.endswith("/todos") and method == "POST":
                tid = self._new_id("tower")
                self.tasks[tid] = None
                return httpx.Response(200, json={"id": tid})
            if path.endswith("/todos") and method == "GET":
                return httpx.Response(200, json=[{"id": "tower-task-1", "content": "示例",
                                                  "completed_at": "2026-12-14T00:00:00Z"}])
            if path.endswith("/comments"):
                return httpx.Response(200, json={"id": "cmt-1"})
            if "/todos/" in path:
                tid = path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={"id": tid, "completed_at": self.tasks.get(tid)})
        return httpx.Response(404, json={"message": f"unhandled {method} {url}"})

    def _notion_page(self, tid, status_name):
        return {"id": tid, "url": f"https://notion.so/{tid}",
                "properties": {"Name": {"title": [{"plain_text": "任务"}]},
                               "Status": {"status": {"name": status_name}}}}

    def mark_done(self, platform, external_id):
        if platform == "notion":
            self.tasks[external_id] = "Done"
        elif platform == "trello":
            self.tasks[external_id] = "done"
        elif platform == "asana":
            self.tasks[external_id] = True
        elif platform == "jira":
            self.tasks[external_id] = "Done"
        elif platform == "clickup":
            self.tasks[external_id] = ("complete", "closed")
        elif platform == "monday":
            self.tasks[external_id] = "Done"
        elif platform == "teambition":
            self.tasks[external_id] = "done"
        elif platform == "feishu_project":
            self.tasks[external_id] = "1700000000000"
        elif platform == "dingtalk_pm":
            self.tasks[external_id] = True
        elif platform == "wecom_pm":
            self.tasks[external_id] = 1
        elif platform == "zentao":
            self.tasks[external_id] = "done"
        elif platform == "ones":
            self.tasks[external_id] = "已完成"
        elif platform == "worktile":
            self.tasks[external_id] = "done"
        elif platform == "tower":
            self.tasks[external_id] = "2026-12-14T00:00:00Z"


@pytest.fixture()
def fake():
    # 隔离：清空 PM 三表，避免跨测试/跨次运行残留配置与链接污染断言
    c = pm_base._conn()
    c.execute("DELETE FROM pm_sync_logs")
    c.execute("DELETE FROM pm_links")
    c.execute("DELETE FROM pm_configs")
    c.commit()
    c.close()
    f = FakePm()
    client = httpx.Client(transport=httpx.MockTransport(f.handler))
    set_pm_http_client(client)
    reset_pm_registry()
    yield f
    set_pm_http_client(None)
    reset_pm_registry()


def _save(platform):
    adapter = get_pm_adapter(platform)
    pm_base.save_config(platform, dict(CONFIGS[platform]), adapter.secret_keys())
    return adapter


def _action(aid="ACT-1"):
    return {"id": aid, "kind": "selection_todo", "title": "选品待办：座椅缝隙收纳盒核价",
            "detail": "核对 1688 报价与运费后出 go/no-go", "agent": "Selection"}


# ---------------------------------------------------------------- 目录与配置

def test_catalog_covers_14_platforms():
    items = pm_platform_catalog()
    assert [i["id"] for i in items] == PLATFORMS or set(i["id"] for i in items) == set(PLATFORMS)
    assert len(items) == 14
    for i in items:
        assert i["borrow"] and i["docs_url"] and i["sync_mode"] in ("webhook", "polling", "both")


def test_unconfigured_is_needs_config(fake):
    adapter = get_pm_adapter("notion")
    pub = pm_base.public_config("notion", adapter)
    assert pub["status"] == "needs_config" and pub["missing"]
    result = pm_base.create_from_action("notion", _action("ACT-NC"))
    assert result["ok"] is False
    assert result["error"]["category"] == "needs_config"
    assert fake.seen == []  # 未配置不发任何请求


def test_token_masked_and_not_leaked(fake):
    _save("notion")
    adapter = get_pm_adapter("notion")
    pub = pm_base.public_config("notion", adapter)
    blob = json.dumps(pub, ensure_ascii=False)
    assert "ntn_testtoken1234" not in blob
    assert "••••1234" in blob
    # 落库为加密形态
    c = pm_base._conn()
    row = c.execute("SELECT config_json FROM pm_configs WHERE platform='notion'").fetchone()
    c.close()
    assert "ntn_testtoken1234" not in row["config_json"]
    assert pm_base.get_config("notion")["token"] == "ntn_testtoken1234"


# ---------------------------------------------------------------- 每家全链路

@pytest.mark.parametrize("platform", PLATFORMS)
def test_full_chain_per_platform(fake, platform):
    adapter = _save(platform)
    cfg = pm_base.get_config(platform)
    # 鉴权
    test_r = adapter.connect_test(cfg)
    assert test_r.ok, f"{platform} connect_test: {test_r.detail} {test_r.error}"
    # 项目列表
    proj_r = adapter.list_projects(cfg)
    assert proj_r.ok, f"{platform} list_projects: {proj_r.detail}"
    assert (proj_r.data or {}).get("items"), f"{platform} projects empty"
    # 建任务（经同步引擎，幂等）
    created = pm_base.create_from_action(platform, _action(f"ACT-{platform}"))
    assert created["ok"] and created["created"], f"{platform} create: {created}"
    link = created["link"]
    assert link["external_id"]
    again = pm_base.create_from_action(platform, _action(f"ACT-{platform}"))
    assert again["ok"] and again["created"] is False
    assert again["link"]["id"] == link["id"]
    # 任务列表
    tasks_r = adapter.list_tasks(cfg, CONFIGS[platform]["default_project_id"])
    assert tasks_r.ok, f"{platform} list_tasks: {tasks_r.detail}"
    assert (tasks_r.data or {}).get("items"), f"{platform} tasks empty"
    # 外部完成 → 回同步
    fake.mark_done(platform, link["external_id"])
    synced = pm_base.sync_link(link["id"], via="poll")
    assert synced["ok"], f"{platform} sync: {synced}"
    expected = "doing" if platform == "wecom_pm" else "done"
    assert synced["link"]["station_status"] == expected, (
        f"{platform} station={synced['link']['station_status']}")
    # 评论回写
    comment = pm_base.post_comment(link["id"], "Agent 摘要：利润测算完成，建议 go")
    assert comment["ok"], f"{platform} comment: {comment}"
    # 同步日志留痕
    logs = pm_base.list_sync_logs(platform)
    actions = {l["action"] for l in logs}
    assert {"create_task", "sync_status", "comment"} <= actions


# ---------------------------------------------------------------- 冲突与重试

def test_conflict_external_wins_by_default(fake):
    _save("asana")
    created = pm_base.create_from_action("asana", _action("ACT-CONFLICT"))
    link = created["link"]
    pm_base.set_station_status(link["id"], "doing")  # 站内改动
    fake.mark_done("asana", link["external_id"])     # 外部也改动
    synced = pm_base.sync_link(link["id"], via="poll")
    assert synced["ok"] and synced["conflict"] is True
    assert synced["policy"] == "external_wins"
    assert synced["link"]["station_status"] == "done"
    logs = pm_base.list_sync_logs("asana")
    assert any("按外部为准并留痕" in l["detail"] for l in logs)


def test_conflict_station_wins_pushes_back(fake):
    adapter = _save("asana")
    cfg = dict(CONFIGS["asana"], conflict_policy="station_wins")
    pm_base.save_config("asana", cfg, adapter.secret_keys())
    created = pm_base.create_from_action("asana", _action("ACT-SW"))
    link = created["link"]
    pm_base.set_station_status(link["id"], "doing")
    fake.mark_done("asana", link["external_id"])
    synced = pm_base.sync_link(link["id"], via="poll")
    assert synced["ok"] and synced["conflict"] is True
    assert synced["link"]["station_status"] == "doing"
    assert fake.tasks[link["external_id"]] is False  # 已回写外部为未完成


def test_retry_on_transient_failure(fake):
    _save("clickup")
    fake.fail_next = 2  # 前两次 503，第三次成功
    created = pm_base.create_from_action("clickup", _action("ACT-RETRY"))
    assert created["ok"], created
    logs = pm_base.list_sync_logs("clickup")
    create_logs = [l for l in logs if l["action"] == "create_task"]
    assert create_logs and create_logs[0]["attempts"] == 3


def test_failure_chinese_reason_visible(fake):
    _save("jira")
    fake.fail_next = 10
    created = pm_base.create_from_action("jira", _action("ACT-FAIL"))
    assert created["ok"] is False
    assert created["error"]["category"] == "平台服务端错误"
    assert "服务端" in created["detail"]
    logs = pm_base.list_sync_logs("jira")
    assert logs and logs[0]["ok"] is False and logs[0]["error"]["recovery"]


def test_invalid_token_classification(fake):
    adapter = _save("notion")
    cfg = pm_base.get_config("notion")

    def bad_handler(request):
        return httpx.Response(401, json={"message": "API token is invalid"})

    set_pm_http_client(httpx.Client(transport=httpx.MockTransport(bad_handler)))
    reset_pm_registry()
    adapter = get_pm_adapter("notion")
    result = adapter.connect_test(cfg)
    assert result.ok is False
    assert result.error["category"] == "密钥无效或权限不足"
    assert "ntn_testtoken1234" not in json.dumps(result.to_dict())


# ---------------------------------------------------------------- Webhook

def test_webhook_sync_jira(fake):
    _save("jira")
    created = pm_base.create_from_action("jira", _action("ACT-WH"))
    link = created["link"]
    body = {"webhookEvent": "jira:issue_updated",
            "issue": {"key": link["external_id"],
                      "fields": {"status": {"name": "Done"}}}}
    result = pm_base.handle_pm_callback("jira", {}, body)
    assert result["handled"] is True
    assert result["link"]["station_status"] == "done"


def test_webhook_unknown_task_ignored(fake):
    _save("jira")
    result = pm_base.handle_pm_callback(
        "jira", {}, {"issue": {"key": "OPS-999", "fields": {"status": {"name": "Done"}}}})
    assert result["handled"] is False


def test_status_mapping_tables():
    assert get_pm_adapter("jira").map_status("In Progress") == "doing"
    assert get_pm_adapter("zentao").map_status("wait") == "todo"
    assert get_pm_adapter("monday").map_status("Working on it") == "doing"
    assert get_pm_adapter("ones").map_status("开发中") == "doing"
    assert get_pm_adapter("wecom_pm").map_status("ended") == "doing"  # 日程结束≠完成


# ---------------------------------------------------------------- 路由层

@pytest.fixture()
def pm_client(client, fake):
    from app.main import app
    from app.connectors.pm_router import router as pm_router
    if not any(getattr(r, "path", "").startswith("/api/pm") for r in app.routes):
        app.include_router(pm_router)
    return client


def test_router_platforms_and_configs(pm_client):
    r = pm_client.get("/api/pm/platforms")
    assert r.status_code == 200 and r.json()["total"] == 14
    r = pm_client.get("/api/pm/configs")
    assert r.status_code == 200 and r.json()["total"] == 14
    assert all(i["status"] == "needs_config" for i in r.json()["items"])


def test_router_create_sync_comment_flow(pm_client, fake):
    r = pm_client.put("/api/pm/configs/notion", json={
        "values": {"token": "ntn_testtoken1234"},
        "default_project_id": "db-1", "default_project_name": "运营任务"})
    assert r.status_code == 200, r.text
    assert "ntn_testtoken1234" not in r.text
    r = pm_client.post("/api/pm/configs/notion/test")
    assert r.json()["ok"] is True
    r = pm_client.get("/api/pm/notion/projects")
    assert r.json()["data"]["items"][0]["id"] == "db-1"
    r = pm_client.post("/api/pm/tasks/create-from-action", json={
        "platform": "notion",
        "action": {"id": "ACT-R1", "kind": "review_action",
                   "title": "复盘行动项：优化主图", "detail": "点击率低于类目均值"}})
    assert r.json()["ok"] is True, r.text
    link_id = r.json()["link"]["id"]
    ext_id = r.json()["link"]["external_id"]
    fake.mark_done("notion", ext_id)
    r = pm_client.post(f"/api/pm/links/{link_id}/sync")
    assert r.json()["link"]["station_status"] == "done"
    r = pm_client.post(f"/api/pm/links/{link_id}/comment",
                       json={"text": "Agent 摘要：主图优化完成"})
    assert r.json()["ok"] is True
    r = pm_client.get("/api/pm/sync-logs?platform=notion")
    assert r.json()["total"] >= 3
    r = pm_client.get("/api/pm/action-queue")
    assert r.status_code == 200 and "kinds" in r.json()


def test_router_asana_handshake_and_monday_challenge(pm_client):
    r = pm_client.post("/api/pm/webhook/asana", json={},
                       headers={"X-Hook-Secret": "hook-secret-1"})
    assert r.headers.get("x-hook-secret") == "hook-secret-1"
    r = pm_client.post("/api/pm/webhook/monday", json={"challenge": "abc123"})
    assert r.json() == {"challenge": "abc123"}
    r = pm_client.get("/api/pm/webhook/trello")
    assert r.json()["ok"] is True


def test_router_unknown_platform_404(pm_client):
    assert pm_client.get("/api/pm/nope/projects").status_code == 404
    assert pm_client.put("/api/pm/configs/nope", json={"values": {}}).status_code == 404
