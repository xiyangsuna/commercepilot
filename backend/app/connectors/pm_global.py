"""国际 PM 平台适配薄层（deep2-pm）：Notion/Trello/Asana/Jira/ClickUp/Monday。

借用决策（详见 docs/connectors/pm-*.md）：官方 REST/GraphQL 为准，
官方 MCP（托管、OAuth 交互式）不适合服务端无头同步，仅登记为可选
通道；Python 侧用 httpx 薄封装官方 API，不引入重型 SDK 依赖，
端点/字段/限流按官方文档核实（2026-12-14）。
"""
import base64
import hashlib
import hmac
from typing import Any, Optional

from .pm_base import (PmAdapter, PmCallback, PmConfigField, PmError,
                      PmResult, STATION_CANCELLED, STATION_DOING, STATION_DONE,
                      STATION_TODO)


def _pick(body: Any, *keys):
    if isinstance(body, dict):
        for k in keys:
            if body.get(k) not in (None, ""):
                return body[k]
    return None


# ---------------------------------------------------------------- Notion

class NotionAdapter(PmAdapter):
    id = "notion"
    label = "Notion"
    sync_mode = "both"
    default_base_url = "https://api.notion.com/v1"
    docs_url = "https://developers.notion.com/reference"
    borrow = "官方 REST（@notionhq/client 为 JS 官方 SDK；Python 用 httpx 薄封装同一 REST）；托管 MCP mcp.notion.com 为 OAuth 交互通道，登记可选"
    config_fields = [
        PmConfigField("token", "Integration Token", secret=True, required=True,
                      placeholder="ntn_… / secret_…", hint="Notion 开发者后台创建内部集成后把数据库共享给该集成"),
        PmConfigField("title_prop", "标题属性名", placeholder="Name", hint="任务数据库的标题属性，默认 Name"),
        PmConfigField("status_prop", "状态属性名", placeholder="Status", hint="status/select 类型属性，默认 Status"),
        PmConfigField("default_project_id", "默认数据库 ID", hint="在下方项目列表选择后自动填入"),
    ]

    def _headers(self, cfg):
        return {"Authorization": f"Bearer {cfg.get('token','')}",
                "Notion-Version": "2022-06-28", "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, "/users/me", headers=self._headers(cfg))
        data = {"user": _pick(r["body"], "name", "id")} if r["ok"] else None
        return self._result("connect_test", r, data,
                            "Notion 鉴权成功" if r["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._req("POST", cfg, "/search", headers=self._headers(cfg),
                      json_body={"filter": {"value": "database", "property": "object"},
                                 "page_size": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for db in r["body"].get("results") or []:
                title = ""
                for t in db.get("title") or []:
                    title += t.get("plain_text") or ""
                items.append({"id": db.get("id"), "name": title or db.get("id"),
                              "url": db.get("url") or ""})
        return self._result("list_projects", r, {"items": items})

    def _page_status(self, cfg, page):
        props = page.get("properties") or {}
        sp = props.get(cfg.get("status_prop") or "Status") or {}
        val = sp.get("status") or sp.get("select") or {}
        return str(val.get("name") or "")

    def _page_title(self, cfg, page):
        props = page.get("properties") or {}
        tp = props.get(cfg.get("title_prop") or "Name") or {}
        parts = tp.get("title") or []
        return "".join(p.get("plain_text") or "" for p in parts)

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Notion 数据库", "先在配置页选择默认数据库"))
        r = self._req("POST", cfg, f"/databases/{pid}/query",
                      headers=self._headers(cfg), json_body={"page_size": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for p in r["body"].get("results") or []:
                raw = self._page_status(cfg, p)
                items.append({"id": p.get("id"), "title": self._page_title(cfg, p),
                              "status": raw, "station_status": self.map_status(raw),
                              "url": p.get("url") or ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        title_prop = cfg.get("title_prop") or "Name"
        body = {"parent": {"database_id": project_id},
                "properties": {title_prop: {"title": [{"text": {"content": title[:200]}}]}}}
        if description:
            body["children"] = [{"object": "block", "type": "paragraph",
                                 "paragraph": {"rich_text": [{"text": {"content": description[:1900]}}]}}]
        r = self._req("POST", cfg, "/pages", headers=self._headers(cfg), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            data = {"id": r["body"].get("id"), "url": r["body"].get("url") or "",
                    "status": self._page_status(cfg, r["body"])}
        return self._result("create_task", r, data, "Notion 页面任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, f"/pages/{external_id}", headers=self._headers(cfg))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            raw = self._page_status(cfg, r["body"])
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, "/comments", headers=self._headers(cfg),
                      json_body={"parent": {"page_id": external_id},
                                 "rich_text": [{"text": {"content": text[:1900]}}]})
        data = {"comment_id": _pick(r["body"], "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Notion 页面" if r["ok"] else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "complete", "completed", "已完成", "完成"):
            return STATION_DONE
        if s in ("in progress", "doing", "进行中"):
            return STATION_DOING
        if s in ("cancelled", "canceled", "已取消"):
            return STATION_CANCELLED
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        entity = body.get("entity") or {}
        eid = entity.get("id") or body.get("page_id") or ""
        if not eid:
            return None
        data = body.get("data") or {}
        raw = str(data.get("status") or "")
        return PmCallback(platform=self.id, external_id=str(eid),
                          external_status=raw, station_status=self.map_status(raw),
                          event=str(body.get("type") or "notion_webhook"), raw=body)


# ---------------------------------------------------------------- Trello

class TrelloAdapter(PmAdapter):
    id = "trello"
    label = "Trello"
    sync_mode = "both"
    default_base_url = "https://api.trello.com/1"
    docs_url = "https://developer.atlassian.com/cloud/trello/rest/"
    borrow = "官方 REST（Atlassian 开发者站）；托管 MCP mcp.trello.com 为 OAuth 通道，登记可选；社区 py-trello 未引入（薄封装足够）"
    config_fields = [
        PmConfigField("api_key", "API Key", secret=True, required=True, hint="Trello Power-Up 管理页获取"),
        PmConfigField("token", "Token", secret=True, required=True, hint="通过 authorize 流程获取用户 token"),
        PmConfigField("default_project_id", "默认列表 ID", hint="卡片创建目标 List，在项目列表选择看板后填列表 ID"),
        PmConfigField("done_list_names", "完成列表名（逗号分隔）", placeholder="Done,已完成", hint="卡片所在列表名命中即视为完成"),
    ]

    def _params(self, cfg, extra=None):
        p = {"key": cfg.get("api_key", ""), "token": cfg.get("token", "")}
        p.update(extra or {})
        return p

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, "/members/me", params=self._params(cfg, {"fields": "username,fullName"}))
        data = {"user": _pick(r["body"], "username", "fullName")} if r["ok"] else None
        return self._result("connect_test", r, data, "Trello 鉴权成功" if r["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._req("GET", cfg, "/members/me/boards",
                      params=self._params(cfg, {"fields": "name,url"}))
        items = []
        if r["ok"] and isinstance(r["body"], list):
            for b in r["body"]:
                lr = self._req("GET", cfg, f"/boards/{b.get('id')}/lists",
                               params=self._params(cfg, {"fields": "name"}))
                lists = ([{"id": x.get("id"), "name": x.get("name")}
                          for x in lr["body"]] if lr["ok"] and isinstance(lr["body"], list) else [])
                for lst in lists:
                    items.append({"id": lst["id"], "name": f"{b.get('name')} / {lst['name']}",
                                  "board_id": b.get("id"), "url": b.get("url") or ""})
                if not lists:
                    items.append({"id": b.get("id"), "name": b.get("name"), "url": b.get("url") or ""})
        return self._result("list_projects", r, {"items": items})

    def _card_status(self, cfg, card):
        if card.get("dueComplete"):
            return "done"
        # 无列表名时用 incomplete 表示未完成，不把列表 ID 冒充状态名
        return str(card.get("listName") or "incomplete")

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Trello 列表", "先在配置页选择默认列表"))
        r = self._req("GET", cfg, f"/lists/{pid}/cards", params=self._params(cfg))
        items = []
        if r["ok"] and isinstance(r["body"], list):
            for c in r["body"]:
                raw = self._card_status(cfg, c)
                items.append({"id": c.get("id"), "title": c.get("name") or "",
                              "status": raw, "station_status": self.map_status(raw, cfg),
                              "url": c.get("url") or c.get("shortUrl") or ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        params = self._params(cfg, {"idList": project_id, "name": title[:200],
                                    "desc": description[:4000]})
        if due:
            params["due"] = due
        r = self._req("POST", cfg, "/cards", params=params)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            data = {"id": r["body"].get("id"), "url": r["body"].get("url") or r["body"].get("shortUrl") or "",
                    "status": self._card_status(cfg, r["body"])}
        return self._result("create_task", r, data, "Trello 卡片已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, f"/cards/{external_id}", params=self._params(cfg))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            card = r["body"]
            list_name = ""
            if card.get("idList"):
                lr = self._req("GET", cfg, f"/lists/{card['idList']}",
                               params=self._params(cfg, {"fields": "name"}))
                if lr["ok"] and isinstance(lr["body"], dict):
                    list_name = lr["body"].get("name") or ""
            card["listName"] = list_name
            raw = self._card_status(cfg, card)
            data = {"status": raw, "station_status": self.map_status(raw, cfg)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, f"/cards/{external_id}/actions/comments",
                      params=self._params(cfg, {"text": text[:4000]}))
        data = {"comment_id": _pick(r["body"], "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Trello 卡片" if r["ok"] else "")

    def map_status(self, raw, cfg=None):
        s = (raw or "").strip().lower()
        done_names = {"done", "completed", "已完成", "完成"}
        if cfg:
            done_names |= {x.strip().lower() for x in str(cfg.get("done_list_names") or "").split(",") if x.strip()}
        if s in done_names:
            return STATION_DONE
        if s in ("doing", "in progress", "进行中", "处理中"):
            return STATION_DOING
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        action = body.get("action") or {}
        data = action.get("data") or {}
        card = data.get("card") or {}
        eid = card.get("id") or ""
        if not eid:
            return None
        raw = "done" if (data.get("card") or {}).get("dueComplete") else str((data.get("listAfter") or {}).get("name") or "")
        return PmCallback(platform=self.id, external_id=str(eid), external_status=raw,
                          station_status=self.map_status(raw),
                          event=str(action.get("type") or "trello_webhook"), raw=body)


# ---------------------------------------------------------------- Asana

class AsanaAdapter(PmAdapter):
    id = "asana"
    label = "Asana"
    sync_mode = "both"
    default_base_url = "https://app.asana.com/api/1.0"
    docs_url = "https://developers.asana.com/docs"
    borrow = "官方 REST 1.0（官方 Python SDK asana 为 Apache-2.0，薄封装同一 REST 以避免重依赖）；托管 MCP mcp.asana.com/v2 登记可选"
    config_fields = [
        PmConfigField("token", "Personal Access Token", secret=True, required=True, hint="Asana 设置→应用→开发者应用创建 PAT"),
        PmConfigField("workspace_gid", "Workspace GID", hint="留空则自动取第一个 workspace"),
        PmConfigField("default_project_id", "默认项目 GID", hint="在项目列表选择后自动填入"),
        PmConfigField("webhook_secret", "Webhook Secret（可选）", secret=True, hint="注册 webhook 时 Asana 下发的 X-Hook-Secret，用于验签"),
    ]

    def _headers(self, cfg):
        return {"Authorization": f"Bearer {cfg.get('token','')}", "Accept": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, "/users/me", headers=self._headers(cfg))
        data = {"user": _pick((r["body"] or {}).get("data") if isinstance(r["body"], dict) else None, "name", "gid")} if r["ok"] else None
        return self._result("connect_test", r, data, "Asana 鉴权成功" if r["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        params = {"opt_fields": "name,permalink_url", "limit": 50}
        if cfg.get("workspace_gid"):
            params["workspace"] = cfg["workspace_gid"]
        r = self._req("GET", cfg, "/projects", headers=self._headers(cfg), params=params)
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for p in r["body"].get("data") or []:
                items.append({"id": p.get("gid"), "name": p.get("name") or "",
                              "url": p.get("permalink_url") or ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Asana 项目", "先在配置页选择默认项目"))
        r = self._req("GET", cfg, f"/projects/{pid}/tasks", headers=self._headers(cfg),
                      params={"opt_fields": "name,completed,permalink_url", "limit": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for t in r["body"].get("data") or []:
                raw = "completed" if t.get("completed") else "incomplete"
                items.append({"id": t.get("gid"), "title": t.get("name") or "",
                              "status": raw, "station_status": self.map_status(raw),
                              "url": t.get("permalink_url") or ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        data_body = {"name": title[:200], "notes": description[:4000],
                     "projects": [project_id]}
        if due:
            data_body["due_on"] = due[:10]
        if assignee:
            data_body["assignee"] = assignee
        r = self._req("POST", cfg, "/tasks", headers=self._headers(cfg),
                      json_body={"data": data_body})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            d = r["body"].get("data") or {}
            data = {"id": d.get("gid"), "url": d.get("permalink_url") or "",
                    "status": "completed" if d.get("completed") else "incomplete"}
        return self._result("create_task", r, data, "Asana 任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, f"/tasks/{external_id}", headers=self._headers(cfg),
                      params={"opt_fields": "completed,name"})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            d = r["body"].get("data") or {}
            raw = "completed" if d.get("completed") else "incomplete"
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, f"/tasks/{external_id}/stories",
                      headers=self._headers(cfg), json_body={"data": {"text": text[:4000]}})
        data = {"comment_id": _pick((r["body"] or {}).get("data") if isinstance(r["body"], dict) else None, "gid")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Asana 任务" if r["ok"] else "")

    def update_status(self, cfg, external_id, station_status):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("update_status", e)
        r = self._req("PUT", cfg, f"/tasks/{external_id}", headers=self._headers(cfg),
                      json_body={"data": {"completed": station_status == STATION_DONE}})
        return self._result("update_status", r, None, "Asana 状态已回写" if r["ok"] else "")

    def map_status(self, raw):
        return STATION_DONE if (raw or "").strip().lower() in ("completed", "done") else STATION_TODO

    def verify_webhook_signature(self, secret: str, signature: str, raw_body: bytes) -> bool:
        if not secret:
            return True
        expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, (signature or "").strip())

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        events = body.get("events") or []
        for ev in events:
            res = ev.get("resource") or {}
            if res.get("resource_type") == "task" and res.get("gid"):
                raw = ""
                if ev.get("action") == "changed":
                    raw = ""
                return PmCallback(platform=self.id, external_id=str(res["gid"]),
                                  external_status=raw, station_status="",
                                  event=f"asana_{ev.get('action','')}", raw=body)
        return None


# ---------------------------------------------------------------- Jira

def _adf(text: str) -> dict:
    return {"type": "doc", "version": 1,
            "content": [{"type": "paragraph",
                         "content": [{"type": "text", "text": text[:8000]}]}]}


class JiraAdapter(PmAdapter):
    id = "jira"
    label = "Jira"
    sync_mode = "both"
    default_base_url = ""
    docs_url = "https://developer.atlassian.com/cloud/jira/platform/rest/v3/"
    borrow = "官方 REST v3（社区 atlassian-python-api Apache-2.0 / jira BSD 均薄封装同一 REST，未引入）；官方 Rovo MCP 仅 Cloud+OAuth2.1，登记可选"
    config_fields = [
        PmConfigField("base_url", "站点地址", required=True, placeholder="https://your-site.atlassian.net", hint="Jira Cloud 站点或自托管地址"),
        PmConfigField("email", "账号邮箱", required=True, hint="Atlassian 账号邮箱（Basic 鉴权用户名）"),
        PmConfigField("token", "API Token", secret=True, required=True, hint="Atlassian 账号安全页创建 API token"),
        PmConfigField("default_project_id", "默认项目 Key", placeholder="OPS", hint="在项目列表选择后自动填入"),
        PmConfigField("issue_type", "Issue 类型", placeholder="Task", hint="默认 Task"),
    ]

    def _headers(self, cfg):
        raw = f"{cfg.get('email','')}:{cfg.get('token','')}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode(),
                "Accept": "application/json", "Content-Type": "application/json"}

    def _api(self, cfg, path):
        return self.base_url(cfg) + "/rest/api/3" + path

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, self._api(cfg, "/myself"), headers=self._headers(cfg))
        data = {"user": _pick(r["body"], "displayName", "emailAddress")} if r["ok"] else None
        return self._result("connect_test", r, data, "Jira 鉴权成功" if r["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._req("GET", cfg, self._api(cfg, "/project/search"),
                      headers=self._headers(cfg), params={"maxResults": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for p in r["body"].get("values") or []:
                items.append({"id": p.get("key"), "name": f"{p.get('key')} · {p.get('name')}",
                              "url": f"{self.base_url(cfg)}/browse/{p.get('key')}"})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Jira 项目", "先在配置页选择默认项目"))
        r = self._req("GET", cfg, self._api(cfg, "/search"), headers=self._headers(cfg),
                      params={"jql": f"project={pid} ORDER BY updated DESC",
                              "fields": "summary,status", "maxResults": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for it in r["body"].get("issues") or []:
                f = it.get("fields") or {}
                raw = ((f.get("status") or {}).get("name") or "")
                items.append({"id": it.get("key") or it.get("id"),
                              "title": f.get("summary") or "", "status": raw,
                              "station_status": self.map_status(raw),
                              "url": f"{self.base_url(cfg)}/browse/{it.get('key')}"})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        fields = {"project": {"key": project_id}, "summary": title[:240],
                  "issuetype": {"name": cfg.get("issue_type") or "Task"}}
        if description:
            fields["description"] = _adf(description)
        if due:
            fields["duedate"] = due[:10]
        r = self._req("POST", cfg, self._api(cfg, "/issue"), headers=self._headers(cfg),
                      json_body={"fields": fields})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            key = r["body"].get("key") or r["body"].get("id")
            data = {"id": key, "url": f"{self.base_url(cfg)}/browse/{key}", "status": "To Do"}
        return self._result("create_task", r, data, "Jira Issue 已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, self._api(cfg, f"/issue/{external_id}"),
                      headers=self._headers(cfg), params={"fields": "status"})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            raw = (((r["body"].get("fields") or {}).get("status") or {}).get("name") or "")
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, self._api(cfg, f"/issue/{external_id}/comment"),
                      headers=self._headers(cfg), json_body={"body": _adf(text)})
        data = {"comment_id": _pick(r["body"], "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Jira Issue" if r["ok"] else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "closed", "resolved", "已完成", "完成", "已关闭"):
            return STATION_DONE
        if s in ("in progress", "in review", "进行中", "处理中"):
            return STATION_DOING
        if s in ("cancelled", "canceled", "已取消"):
            return STATION_CANCELLED
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        issue = body.get("issue") or {}
        key = issue.get("key") or issue.get("id") or ""
        if not key:
            return None
        raw = (((issue.get("fields") or {}).get("status") or {}).get("name") or "")
        return PmCallback(platform=self.id, external_id=str(key), external_status=raw,
                          station_status=self.map_status(raw),
                          event=str(body.get("webhookEvent") or "jira_webhook"), raw=body)


# ---------------------------------------------------------------- ClickUp

class ClickUpAdapter(PmAdapter):
    id = "clickup"
    label = "ClickUp"
    sync_mode = "both"
    default_base_url = "https://api.clickup.com/api/v2"
    docs_url = "https://developer.clickup.com/docs"
    borrow = "官方 REST v2；官方 MCP mcp.clickup.com 仅 OAuth 交互通道，登记可选；无成熟官方 Python SDK，httpx 薄封装"
    config_fields = [
        PmConfigField("token", "Personal Token", secret=True, required=True, placeholder="pk_…", hint="ClickUp 设置→Apps→API Token"),
        PmConfigField("team_id", "Workspace(Team) ID", hint="留空则自动取第一个 workspace"),
        PmConfigField("default_project_id", "默认 List ID", hint="在项目列表选择后自动填入"),
    ]

    def _headers(self, cfg):
        return {"Authorization": cfg.get("token", ""), "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, "/user", headers=self._headers(cfg))
        data = {"user": _pick((r["body"] or {}).get("user") if isinstance(r["body"], dict) else None, "username", "id")} if r["ok"] else None
        return self._result("connect_test", r, data, "ClickUp 鉴权成功" if r["ok"] else "")

    def _team_id(self, cfg):
        if cfg.get("team_id"):
            return cfg["team_id"]
        r = self._req("GET", cfg, "/team", headers=self._headers(cfg))
        if r["ok"] and isinstance(r["body"], dict):
            teams = r["body"].get("teams") or []
            if teams:
                return teams[0].get("id") or ""
        return ""

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        team_id = self._team_id(cfg)
        if not team_id:
            return self._fail("list_projects", PmError("资源不存在", "未找到 ClickUp Workspace", "核对 token 权限或填写 Team ID"))
        r = self._req("GET", cfg, f"/team/{team_id}/space", headers=self._headers(cfg))
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for sp in r["body"].get("spaces") or []:
                lr = self._req("GET", cfg, f"/space/{sp.get('id')}/list", headers=self._headers(cfg))
                if lr["ok"] and isinstance(lr["body"], dict):
                    for lst in lr["body"].get("lists") or []:
                        items.append({"id": lst.get("id"),
                                      "name": f"{sp.get('name')} / {lst.get('name')}", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 ClickUp List", "先在配置页选择默认 List"))
        r = self._req("GET", cfg, f"/list/{pid}/task", headers=self._headers(cfg))
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for t in r["body"].get("tasks") or []:
                raw = ((t.get("status") or {}).get("status") or "")
                items.append({"id": t.get("id"), "title": t.get("name") or "",
                              "status": raw, "station_status": self.map_status(raw, t),
                              "url": t.get("url") or ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        body = {"name": title[:240], "description": description[:6000]}
        r = self._req("POST", cfg, f"/list/{project_id}/task", headers=self._headers(cfg), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            data = {"id": r["body"].get("id"), "url": r["body"].get("url") or "",
                    "status": ((r["body"].get("status") or {}).get("status") or "")}
        return self._result("create_task", r, data, "ClickUp 任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, f"/task/{external_id}", headers=self._headers(cfg))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            raw = ((r["body"].get("status") or {}).get("status") or "")
            data = {"status": raw, "station_status": self.map_status(raw, r["body"])}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, f"/task/{external_id}/comment",
                      headers=self._headers(cfg), json_body={"comment_text": text[:6000]})
        data = {"comment_id": _pick(r["body"], "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 ClickUp 任务" if r["ok"] else "")

    def map_status(self, raw, task=None):
        st = (task or {}).get("status") or {}
        if str(st.get("type") or "").lower() == "closed":
            return STATION_DONE
        s = (raw or "").strip().lower()
        if s in ("complete", "completed", "done", "closed"):
            return STATION_DONE
        if s in ("in progress", "doing"):
            return STATION_DOING
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        tid = body.get("task_id") or ""
        if not tid:
            return None
        raw = ""
        for h in body.get("history_items") or []:
            if h.get("field") == "status":
                raw = str(((h.get("after") or {}).get("status") or ""))
        return PmCallback(platform=self.id, external_id=str(tid), external_status=raw,
                          station_status=self.map_status(raw) if raw else "",
                          event=str(body.get("event") or "clickup_webhook"), raw=body)


# ---------------------------------------------------------------- Monday

class MondayAdapter(PmAdapter):
    id = "monday"
    label = "Monday"
    sync_mode = "both"
    default_base_url = "https://api.monday.com/v2"
    docs_url = "https://developer.monday.com/api-reference/docs"
    borrow = "官方 GraphQL API v2；官方 MCP mcp.monday.com（MIT 本地包 @mondaydotcomorg/monday-api-mcp）登记可选；httpx 薄封装 GraphQL"
    config_fields = [
        PmConfigField("token", "API Token", secret=True, required=True, hint="Monday 头像→Developers→My access tokens"),
        PmConfigField("default_project_id", "默认 Board ID", hint="在项目列表选择后自动填入"),
        PmConfigField("status_column_id", "状态列 ID（可选）", placeholder="status", hint="留空则取第一个 status 类型列"),
    ]

    def _gql(self, cfg, query, variables=None):
        return self._req("POST", cfg, "", headers={
            "Authorization": cfg.get("token", ""), "API-Version": "2024-10",
            "Content-Type": "application/json"},
            json_body={"query": query, "variables": variables or {}})

    def _gql_ok(self, r):
        if not r["ok"] or not isinstance(r["body"], dict):
            return False
        return not r["body"].get("errors")

    def _gql_result(self, action, r, data=None, detail=""):
        if r["ok"] and isinstance(r["body"], dict) and r["body"].get("errors"):
            errs = r["body"]["errors"]
            msg = str((errs[0] or {}).get("message") or "GraphQL 错误")[:200]
            err = PmError("请求被拒绝", f"Monday GraphQL 错误：{msg}", "核对 Board/列 ID 与 token 权限")
            return PmResult(ok=False, platform=self.id, action=action, status="error",
                            detail=err.message, error=err.to_dict(),
                            attempts=r.get("attempts", 1), latency_ms=r.get("latency_ms"))
        return self._result(action, r, data, detail)

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._gql(cfg, "query { me { id name } }")
        data = None
        if self._gql_ok(r):
            me = ((r["body"].get("data") or {}).get("me") or {})
            data = {"user": me.get("name") or me.get("id")}
        return self._gql_result("connect_test", r, data, "Monday 鉴权成功" if self._gql_ok(r) else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._gql(cfg, "query { boards(limit: 50) { id name } }")
        items = []
        if self._gql_ok(r):
            for b in ((r["body"].get("data") or {}).get("boards") or []):
                items.append({"id": str(b.get("id")), "name": b.get("name") or "", "url": ""})
        return self._gql_result("list_projects", r, {"items": items})

    def _item_status(self, cfg, item):
        cols = item.get("column_values") or []
        want = cfg.get("status_column_id") or ""
        for c in cols:
            if want and c.get("id") == want:
                return str(c.get("text") or "")
        for c in cols:
            if c.get("type") == "status":
                return str(c.get("text") or "")
        return ""

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Monday Board", "先在配置页选择默认 Board"))
        q = ("query ($boardId: [ID!]) { boards(ids: $boardId) { items_page(limit: 50) "
             "{ items { id name column_values { id text type } } } } }")
        r = self._gql(cfg, q, {"boardId": [str(pid)]})
        items = []
        if self._gql_ok(r):
            boards = ((r["body"].get("data") or {}).get("boards") or [])
            page = ((boards[0].get("items_page") or {}) if boards else {})
            for it in page.get("items") or []:
                raw = self._item_status(cfg, it)
                items.append({"id": str(it.get("id")), "title": it.get("name") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._gql_result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        q = ("mutation ($boardId: ID!, $name: String!) { create_item(board_id: $boardId, "
             "item_name: $name) { id name } }")
        r = self._gql(cfg, q, {"boardId": str(project_id), "name": title[:240]})
        data = None
        if self._gql_ok(r):
            item = ((r["body"].get("data") or {}).get("create_item") or {})
            data = {"id": str(item.get("id") or ""), "url": "", "status": ""}
            if description and data["id"]:
                self.add_comment(cfg, data["id"], description)
        return self._gql_result("create_task", r, data, "Monday Item 已创建" if self._gql_ok(r) else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        q = ("query ($itemId: [ID!]) { items(ids: $itemId) { id name "
             "column_values { id text type } } }")
        r = self._gql(cfg, q, {"itemId": [str(external_id)]})
        data = None
        if self._gql_ok(r):
            items = ((r["body"].get("data") or {}).get("items") or [])
            if items:
                raw = self._item_status(cfg, items[0])
                data = {"status": raw, "station_status": self.map_status(raw)}
        return self._gql_result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        q = "mutation ($itemId: ID!, $body: String!) { create_update(item_id: $itemId, body: $body) { id } }"
        r = self._gql(cfg, q, {"itemId": str(external_id), "body": text[:4000]})
        data = None
        if self._gql_ok(r):
            upd = ((r["body"].get("data") or {}).get("create_update") or {})
            data = {"comment_id": str(upd.get("id") or "")}
        return self._gql_result("comment", r, data, "更新已贴回 Monday Item" if self._gql_ok(r) else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "completed", "已完成", "完成"):
            return STATION_DONE
        if s in ("working on it", "in progress", "doing", "进行中"):
            return STATION_DOING
        if s in ("cancelled", "已取消"):
            return STATION_CANCELLED
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        if body.get("challenge"):
            return None
        event = body.get("event") or {}
        pulse_id = event.get("pulseId") or event.get("itemId") or ""
        if not pulse_id:
            return None
        raw = str(((event.get("value") or {}).get("label") or {}).get("text") or event.get("value") or "")
        return PmCallback(platform=self.id, external_id=str(pulse_id), external_status=raw,
                          station_status=self.map_status(raw) if raw else "",
                          event=str(event.get("type") or "monday_webhook"), raw=body)


GLOBAL_ADAPTERS = [NotionAdapter, TrelloAdapter, AsanaAdapter, JiraAdapter,
                   ClickUpAdapter, MondayAdapter]
