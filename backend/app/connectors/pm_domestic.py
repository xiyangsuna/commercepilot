"""国内 PM 平台适配薄层（deep2-pm）：Teambition/飞书项目/钉钉/企业微信/禅道/ONES/Worktile/Tower。

借用决策（详见 docs/connectors/pm-*.md）：官方 OpenAPI 为准；官方
Python SDK（lark-oapi 等）评估后采用 httpx 薄封装同一官方端点，
避免重依赖与版本漂移；无官方 SDK 者直连官方 REST。企业微信无通用
待办 CRUD（已核实），以日程+应用消息承载并明示限制。
"""
import time
from typing import Any, Optional

from .pm_base import (PmAdapter, PmCallback, PmConfigField, PmError,
                      STATION_CANCELLED, STATION_DOING, STATION_DONE,
                      STATION_TODO)


def _pick(body: Any, *keys):
    if isinstance(body, dict):
        for k in keys:
            if body.get(k) not in (None, ""):
                return body[k]
    return None


def _ok_code(body: Any) -> bool:
    if isinstance(body, dict):
        for k in ("code", "errcode", "ErrCode"):
            if k in body:
                return body[k] in (0, "0")
        if body.get("success") is False:
            return False
    return True


class TeambitionAdapter(PmAdapter):
    id = "teambition"
    label = "Teambition"
    sync_mode = "both"
    default_base_url = "https://open.teambition.com/api"
    docs_url = "https://open.teambition.com/docs"
    borrow = "官方 OpenAPI v3（官方 Go SDK 存在，Python 无官方 SDK，httpx 薄封装）；应用令牌+租户/操作者头按官方文档"
    config_fields = [
        PmConfigField("app_id", "App ID", required=True, hint="Teambition 开放平台创建企业内部应用获取"),
        PmConfigField("app_secret", "App Secret", secret=True, required=True),
        PmConfigField("tenant_id", "企业 ID（X-Tenant-Id）", required=True),
        PmConfigField("operator_id", "操作者用户 ID（X-Operator-Id）", required=True),
        PmConfigField("default_project_id", "默认项目 ID", hint="在项目列表选择后自动填入"),
    ]

    def _token(self, cfg):
        r = self._req("POST", cfg, "/app/token", json_body={
            "appId": cfg.get("app_id", ""), "appSecret": cfg.get("app_secret", "")})
        if r["ok"] and isinstance(r["body"], dict):
            tok = _pick(r["body"].get("data") or r["body"], "appAccessToken", "accessToken", "token")
            if tok:
                return tok, r
        return "", r

    def _headers(self, cfg, token):
        return {"Authorization": f"Bearer {token}",
                "X-Tenant-Id": cfg.get("tenant_id", ""),
                "X-Tenant-Type": "organization",
                "X-Operator-Id": cfg.get("operator_id", ""),
                "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        token, r = self._token(cfg)
        if not token:
            return self._result("connect_test", r, None, "Teambition 应用令牌获取失败")
        pr = self._req("GET", cfg, "/org/info", headers=self._headers(cfg, token))
        data = {"org": _pick((pr["body"] or {}).get("data") if isinstance(pr["body"], dict) else None, "name", "id")} if pr["ok"] else None
        return self._result("connect_test", pr, data, "Teambition 鉴权成功" if pr["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_projects", tr)
        r = self._req("POST", cfg, "/v3/project/search", headers=self._headers(cfg, token),
                      json_body={"pageSize": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            rows = ((r["body"].get("data") or {}).get("result") or r["body"].get("result") or [])
            for p in rows:
                items.append({"id": p.get("id") or p.get("_id"),
                              "name": p.get("name") or "", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Teambition 项目", "先在配置页选择默认项目"))
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_tasks", tr)
        r = self._req("POST", cfg, "/v3/task/search", headers=self._headers(cfg, token),
                      json_body={"projectId": pid, "pageSize": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            rows = ((r["body"].get("data") or {}).get("result") or r["body"].get("result") or [])
            for t in rows:
                raw = str(t.get("status") or ("done" if t.get("isDone") else ""))
                items.append({"id": t.get("id") or t.get("_id"),
                              "title": t.get("content") or t.get("title") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("create_task", tr)
        body = {"projectId": project_id, "content": title[:240],
                "note": description[:4000]}
        if assignee:
            body["executorId"] = assignee
        r = self._req("POST", cfg, "/v3/task/create", headers=self._headers(cfg, token), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            d = r["body"].get("data") or r["body"]
            data = {"id": d.get("id") or d.get("_id"), "url": "", "status": str(d.get("status") or "")}
        return self._result("create_task", r, data, "Teambition 任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("sync_status", tr)
        r = self._req("GET", cfg, f"/v3/task/{external_id}", headers=self._headers(cfg, token))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            d = r["body"].get("data") or r["body"]
            raw = str(d.get("status") or ("done" if d.get("isDone") else ""))
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("comment", tr)
        r = self._req("POST", cfg, f"/v3/task/{external_id}/comment",
                      headers=self._headers(cfg, token),
                      json_body={"content": text[:4000]})
        data = {"comment_id": _pick((r["body"] or {}).get("data") if isinstance(r["body"], dict) else None, "id", "_id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Teambition 任务" if r["ok"] else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "completed", "已完成", "完成"):
            return STATION_DONE
        if s in ("doing", "in progress", "进行中"):
            return STATION_DOING
        if s in ("cancelled", "已取消"):
            return STATION_CANCELLED
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        task = body.get("task") or body.get("data") or {}
        tid = task.get("id") or task.get("_id") or body.get("taskId") or ""
        if not tid:
            return None
        raw = str(task.get("status") or ("done" if task.get("isDone") else ""))
        return PmCallback(platform=self.id, external_id=str(tid), external_status=raw,
                          station_status=self.map_status(raw),
                          event=str(body.get("event") or "teambition_webhook"), raw=body)


class FeishuProjectAdapter(PmAdapter):
    id = "feishu_project"
    label = "飞书项目"
    sync_mode = "both"
    default_base_url = "https://open.feishu.cn/open-apis"
    docs_url = "https://open.feishu.cn/document/task-v2/task/create"
    borrow = "官方飞书开放平台 Task v2 API（官方 Python SDK lark-oapi MIT，薄封装同一端点）；飞书项目 Meego 工作项 API 需插件令牌，登记为扩展通道"
    config_fields = [
        PmConfigField("app_id", "App ID", required=True, hint="飞书开放平台自建应用 App ID，需开通任务权限"),
        PmConfigField("app_secret", "App Secret", secret=True, required=True),
        PmConfigField("default_project_id", "默认任务清单 ID", hint="在项目列表（任务清单）选择后自动填入"),
        PmConfigField("meego_project_key", "飞书项目 Meego 项目 Key（可选）", hint="使用 Meego 工作项时填写，当前以 Task v2 为主通道"),
    ]

    def _token(self, cfg):
        r = self._req("POST", cfg, "/auth/v3/tenant_access_token/internal",
                      json_body={"app_id": cfg.get("app_id", ""),
                                 "app_secret": cfg.get("app_secret", "")})
        if r["ok"] and isinstance(r["body"], dict) and _ok_code(r["body"]):
            return r["body"].get("tenant_access_token") or "", r
        return "", r

    def _headers(self, token):
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        token, r = self._token(cfg)
        if not token:
            return self._result("connect_test", r, None, "飞书 tenant_access_token 获取失败")
        return self._result("connect_test", r, {"token_acquired": True}, "飞书鉴权成功")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_projects", tr)
        r = self._req("GET", cfg, "/task/v2/tasklists", headers=self._headers(token),
                      params={"page_size": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for tl in ((r["body"].get("data") or {}).get("items") or []):
                items.append({"id": tl.get("guid"), "name": tl.get("name") or "", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_tasks", tr)
        pid = project_id or cfg.get("default_project_id") or ""
        if pid:
            r = self._req("GET", cfg, f"/task/v2/tasklists/{pid}/tasks",
                          headers=self._headers(token), params={"page_size": 50})
        else:
            r = self._req("GET", cfg, "/task/v2/tasks", headers=self._headers(token),
                          params={"page_size": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for t in ((r["body"].get("data") or {}).get("items") or []):
                raw = "completed" if t.get("completed_at") else "incomplete"
                items.append({"id": t.get("guid"), "title": t.get("summary") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": t.get("url") or ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("create_task", tr)
        body = {"summary": title[:240], "description": description[:3000]}
        if project_id:
            body["tasklists"] = [{"tasklist_id": project_id}]
        if assignee:
            body["members"] = [{"id": assignee, "type": "user", "role": "assignee"}]
        r = self._req("POST", cfg, "/task/v2/tasks", headers=self._headers(token), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            t = ((r["body"].get("data") or {}).get("task") or {})
            data = {"id": t.get("guid"), "url": t.get("url") or "",
                    "status": "completed" if t.get("completed_at") else "incomplete"}
        return self._result("create_task", r, data, "飞书任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("sync_status", tr)
        r = self._req("GET", cfg, f"/task/v2/tasks/{external_id}", headers=self._headers(token))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            t = ((r["body"].get("data") or {}).get("task") or {})
            raw = "completed" if t.get("completed_at") else "incomplete"
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("comment", tr)
        r = self._req("POST", cfg, f"/task/v2/tasks/{external_id}/comments",
                      headers=self._headers(token),
                      json_body={"content": text[:3000]})
        data = {"comment_id": _pick((r["body"] or {}).get("data") if isinstance(r["body"], dict) else None, "guid", "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回飞书任务" if r["ok"] else "")

    def map_status(self, raw):
        return STATION_DONE if (raw or "").strip().lower() in ("completed", "done") else STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        event = body.get("event") or {}
        task = event.get("task") or {}
        tid = task.get("guid") or event.get("task_id") or ""
        if not tid:
            return None
        raw = "completed" if task.get("completed_at") else ""
        header = body.get("header") or {}
        return PmCallback(platform=self.id, external_id=str(tid), external_status=raw,
                          station_status=self.map_status(raw) if raw else "",
                          event=str(header.get("event_type") or "feishu_task_event"), raw=body)


class DingTalkPmAdapter(PmAdapter):
    id = "dingtalk_pm"
    label = "钉钉任务"
    sync_mode = "polling"
    default_base_url = "https://api.dingtalk.com"
    docs_url = "https://open.dingtalk.com/document/orgapp/todo-overview"
    borrow = "官方钉钉开放平台待办 API v1.0（官方 SDK 以 Java/Go 为主，Python 薄封装）；钉钉项目（Teambition 引擎）走 Teambition 适配器"
    config_fields = [
        PmConfigField("app_key", "AppKey", required=True, hint="钉钉开放平台企业内部应用 AppKey"),
        PmConfigField("app_secret", "AppSecret", secret=True, required=True),
        PmConfigField("union_id", "操作者 unionId", required=True, hint="待办 API 路径与 operatorId 均用 unionId（非 userId）"),
        PmConfigField("default_project_id", "默认项目标识", placeholder="dingtalk-todo", hint="钉钉待办无项目层级，固定填 dingtalk-todo"),
    ]

    def _token(self, cfg):
        r = self._req("POST", cfg, "/v1.0/oauth2/accessToken", json_body={
            "appKey": cfg.get("app_key", ""), "appSecret": cfg.get("app_secret", "")})
        if r["ok"] and isinstance(r["body"], dict):
            return r["body"].get("accessToken") or "", r
        return "", r

    def _headers(self, token):
        return {"x-acs-dingtalk-access-token": token, "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        token, r = self._token(cfg)
        if not token:
            return self._result("connect_test", r, None, "钉钉 accessToken 获取失败")
        return self._result("connect_test", r, {"token_acquired": True}, "钉钉鉴权成功")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_projects", tr)
        return self._result("list_projects", tr,
                            {"items": [{"id": "dingtalk-todo", "name": "钉钉待办（应用创建）", "url": ""}]},
                            "钉钉待办为单层级，项目固定为 dingtalk-todo")

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_tasks", tr)
        uid = cfg.get("union_id", "")
        r = self._req("GET", cfg, f"/v1.0/todo/users/{uid}/tasks",
                      headers=self._headers(token), params={"operatorId": uid})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for t in (r["body"].get("todoCards") or r["body"].get("result") or []):
                raw = "done" if t.get("isDone") else "todo"
                items.append({"id": t.get("taskId") or t.get("id"),
                              "title": t.get("subject") or t.get("title") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("create_task", tr)
        uid = cfg.get("union_id", "")
        body = {"subject": title[:240], "description": description[:4000],
                "executorIds": [assignee or uid]}
        r = self._req("POST", cfg, f"/v1.0/todo/users/{uid}/tasks",
                      headers=self._headers(token), params={"operatorId": uid},
                      json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            data = {"id": r["body"].get("taskId") or r["body"].get("id"), "url": "",
                    "status": "done" if r["body"].get("isDone") else "todo"}
        return self._result("create_task", r, data, "钉钉待办已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("sync_status", tr)
        uid = cfg.get("union_id", "")
        r = self._req("GET", cfg, f"/v1.0/todo/users/{uid}/tasks/{external_id}",
                      headers=self._headers(token), params={"operatorId": uid})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            raw = "done" if r["body"].get("isDone") else "todo"
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("comment", tr)
        uid = cfg.get("union_id", "")
        cur = self._req("GET", cfg, f"/v1.0/todo/users/{uid}/tasks/{external_id}",
                        headers=self._headers(token), params={"operatorId": uid})
        desc = ""
        if cur["ok"] and isinstance(cur["body"], dict):
            desc = cur["body"].get("description") or ""
        new_desc = (desc + f"\n\n【CommercePilot Agent 摘要】{text[:2000]}")[:6000]
        r = self._req("PUT", cfg, f"/v1.0/todo/users/{uid}/tasks/{external_id}",
                      headers=self._headers(token), params={"operatorId": uid},
                      json_body={"description": new_desc})
        return self._result("comment", r, {"mode": "description_append"},
                            "钉钉待办无评论 API，摘要已追加到任务描述" if r["ok"] else "")

    def update_status(self, cfg, external_id, station_status):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("update_status", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("update_status", tr)
        uid = cfg.get("union_id", "")
        r = self._req("PUT", cfg, f"/v1.0/todo/users/{uid}/tasks/{external_id}",
                      headers=self._headers(token), params={"operatorId": uid},
                      json_body={"isDone": station_status == STATION_DONE})
        return self._result("update_status", r, None, "钉钉待办状态已回写" if r["ok"] else "")

    def map_status(self, raw):
        return STATION_DONE if (raw or "").strip().lower() in ("done", "completed") else STATION_TODO


class WeComPmAdapter(PmAdapter):
    id = "wecom_pm"
    label = "企业微信任务"
    sync_mode = "polling"
    default_base_url = "https://qyapi.weixin.qq.com/cgi-bin"
    docs_url = "https://developer.work.weixin.qq.com/document/path/90664"
    borrow = "官方企业微信服务端 API；已核实：自建应用无通用待办 CRUD，以日程（oa/schedule）+应用消息承载任务并明示限制"
    config_fields = [
        PmConfigField("corp_id", "CorpID", required=True, hint="企业微信管理后台企业信息"),
        PmConfigField("corp_secret", "应用 Secret", secret=True, required=True, hint="自建应用 Secret，需日程/消息权限"),
        PmConfigField("agent_id", "AgentId", required=True, hint="自建应用 AgentId"),
        PmConfigField("default_project_id", "默认日历 ID", placeholder="default", hint="日程所属日历，留空用 default"),
        PmConfigField("assignee_userid", "默认执行人 userid", hint="日程参与人 userid"),
    ]

    def _token(self, cfg):
        r = self._req("GET", cfg, "/gettoken", params={
            "corpid": cfg.get("corp_id", ""), "corpsecret": cfg.get("corp_secret", "")})
        if r["ok"] and isinstance(r["body"], dict) and _ok_code(r["body"]):
            return r["body"].get("access_token") or "", r
        return "", r

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        token, r = self._token(cfg)
        if not token:
            return self._result("connect_test", r, None, "企业微信 access_token 获取失败")
        return self._result("connect_test", r, {"token_acquired": True}, "企业微信鉴权成功")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_projects", tr)
        return self._result("list_projects", tr,
                            {"items": [{"id": cfg.get("default_project_id") or "default",
                                        "name": "企业微信日程（任务承载）", "url": ""}]},
                            "企业微信以日历为项目容器")

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_tasks", tr)
        now = int(time.time())
        r = self._req("POST", cfg, "/oa/schedule/get_by_calendar",
                      params={"access_token": token},
                      json_body={"calendar_id": project_id or cfg.get("default_project_id") or "default",
                                 "start_time": now - 7 * 86400, "end_time": now + 30 * 86400})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for s in (r["body"].get("schedule_list") or []):
                raw = "ended" if (s.get("end_time") or 0) < now else "scheduled"
                items.append({"id": s.get("schedule_id"), "title": s.get("summary") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("create_task", tr)
        now = int(time.time())
        end = now + 86400
        if due:
            try:
                from datetime import datetime
                end = int(datetime.fromisoformat(due.replace("Z", "+00:00")).timestamp())
            except Exception:
                pass
        attendees = [{"userid": assignee or cfg.get("assignee_userid") or ""}]
        schedule = {"summary": title[:240], "description": description[:2000],
                    "start_time": now, "end_time": max(end, now + 3600),
                    "attendees": [a for a in attendees if a["userid"]],
                    "calendar_id": project_id or cfg.get("default_project_id") or "default"}
        r = self._req("POST", cfg, "/oa/schedule/add", params={"access_token": token},
                      json_body={"schedule": schedule})
        data = None
        if r["ok"] and isinstance(r["body"], dict) and _ok_code(r["body"]):
            data = {"id": r["body"].get("schedule_id"), "url": "", "status": "scheduled"}
        return self._result("create_task", r, data, "企业微信日程任务已创建" if data else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("sync_status", tr)
        r = self._req("POST", cfg, "/oa/schedule/get", params={"access_token": token},
                      json_body={"schedule_id_list": [external_id]})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            lst = r["body"].get("schedule_list") or []
            if lst:
                s = lst[0]
                raw = "ended" if (s.get("end_time") or 0) < int(time.time()) else "scheduled"
                data = {"status": raw, "station_status": self.map_status(raw),
                        "note": "企业微信日程无完成态：以日程结束映射待确认，站内可人工标记完成"}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("comment", tr)
        r = self._req("POST", cfg, "/oa/schedule/update", params={"access_token": token},
                      json_body={"schedule": {"schedule_id": external_id,
                                              "description": f"【CommercePilot Agent 摘要】{text[:1500]}"}})
        msg_ok = False
        userid = cfg.get("assignee_userid") or ""
        if userid:
            mr = self._req("POST", cfg, "/message/send", params={"access_token": token},
                           json_body={"touser": userid, "msgtype": "text",
                                      "agentid": int(cfg.get("agent_id") or 0),
                                      "text": {"content": f"任务摘要更新：{text[:500]}"}})
            msg_ok = bool(mr["ok"] and isinstance(mr["body"], dict) and _ok_code(mr["body"]))
        ok = bool(r["ok"] and isinstance(r["body"], dict) and _ok_code(r["body"]))
        return self._result("comment", r,
                            {"mode": "schedule_update+app_message", "message_sent": msg_ok},
                            "摘要已写入日程描述" + ("并已应用消息通知" if msg_ok else "") if ok else "")

    def map_status(self, raw):
        return STATION_DOING if (raw or "").strip().lower() in ("ended", "scheduled") else STATION_TODO


class ZentaoAdapter(PmAdapter):
    id = "zentao"
    label = "禅道"
    sync_mode = "polling"
    default_base_url = ""
    docs_url = "https://www.zentao.net/book/api/2309.html"
    borrow = "禅道官方 REST API（开源版自托管）；官方 zentao-skills（easysoft）端点表借鉴，httpx 薄封装"
    config_fields = [
        PmConfigField("base_url", "禅道地址", required=True, placeholder="https://zentao.example.com", hint="自托管禅道根地址"),
        PmConfigField("account", "账号", required=True),
        PmConfigField("password", "密码", secret=True, required=True, hint="仅用于换取 token，服务端加密存储"),
        PmConfigField("token", "Token（可选）", secret=True, hint="直接填 token 时跳过登录"),
        PmConfigField("default_project_id", "默认执行 ID", hint="任务必须挂在执行（迭代）下，在项目列表选择"),
        PmConfigField("assigned_to", "默认指派账号", hint="创建任务必填 assignedTo"),
    ]

    def _api(self, cfg, path):
        return self.base_url(cfg) + "/api.php/v1" + path

    def _token(self, cfg):
        if cfg.get("token"):
            return cfg["token"], {"ok": True, "attempts": 1}
        r = self._req("POST", cfg, self._api(cfg, "/tokens"),
                      json_body={"account": cfg.get("account", ""),
                                 "password": cfg.get("password", "")})
        if r["ok"] and isinstance(r["body"], dict):
            return r["body"].get("token") or "", r
        return "", r

    def _headers(self, token):
        return {"Token": token, "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        token, r = self._token(cfg)
        if not token:
            return self._result("connect_test", r, None, "禅道登录换 token 失败")
        return self._result("connect_test", r, {"token_acquired": True}, "禅道鉴权成功")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_projects", tr)
        r = self._req("GET", cfg, self._api(cfg, "/projects"), headers=self._headers(token))
        items = []
        if r["ok"]:
            rows = r["body"] if isinstance(r["body"], list) else ((r["body"] or {}).get("projects") or [])
            for p in rows:
                er = self._req("GET", cfg, self._api(cfg, "/executions"),
                               headers=self._headers(token), params={"project": p.get("id")})
                execs = er["body"] if er["ok"] and isinstance(er["body"], list) else []
                for ex in execs:
                    items.append({"id": str(ex.get("id")),
                                  "name": f"{p.get('name')} / {ex.get('name')}", "url": ""})
                if not execs:
                    items.append({"id": str(p.get("id")), "name": p.get("name") or "", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择禅道执行", "先在配置页选择默认执行"))
        token, tr = self._token(cfg)
        if not token:
            return self._result("list_tasks", tr)
        r = self._req("GET", cfg, self._api(cfg, f"/executions/{pid}/tasks"),
                      headers=self._headers(token))
        items = []
        if r["ok"]:
            rows = r["body"] if isinstance(r["body"], list) else ((r["body"] or {}).get("tasks") or [])
            for t in rows:
                raw = str(t.get("status") or "")
                items.append({"id": str(t.get("id")), "title": t.get("name") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("create_task", tr)
        today = time.strftime("%Y-%m-%d")
        body = {"name": title[:240], "assignedTo": assignee or cfg.get("assigned_to") or cfg.get("account", ""),
                "type": "misc", "estStarted": today, "deadline": (due or today)[:10],
                "desc": description[:4000]}
        r = self._req("POST", cfg, self._api(cfg, f"/executions/{project_id}/tasks"),
                      headers=self._headers(token), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            data = {"id": str(r["body"].get("id") or ""), "url": "",
                    "status": str(r["body"].get("status") or "wait")}
        return self._result("create_task", r, data, "禅道任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("sync_status", tr)
        r = self._req("GET", cfg, self._api(cfg, f"/tasks/{external_id}"),
                      headers=self._headers(token))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            raw = str(r["body"].get("status") or "")
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        token, tr = self._token(cfg)
        if not token:
            return self._result("comment", tr)
        r = self._req("PUT", cfg, self._api(cfg, f"/tasks/{external_id}"),
                      headers=self._headers(token),
                      json_body={"comment": text[:4000]})
        return self._result("comment", r, {"mode": "task_comment"},
                            "备注已贴回禅道任务" if r["ok"] else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "closed"):
            return STATION_DONE
        if s in ("doing", "pause"):
            return STATION_DOING
        if s in ("cancel", "cancelled"):
            return STATION_CANCELLED
        return STATION_TODO


class OnesAdapter(PmAdapter):
    id = "ones"
    label = "ONES"
    sync_mode = "both"
    default_base_url = "https://ones.cn"
    docs_url = "https://docs.ones.pro"
    borrow = "ONES 官方 OpenAPI（团队令牌鉴权）；无官方 Python SDK，httpx 薄封装；工作项类型/状态需按团队配置"
    config_fields = [
        PmConfigField("base_url", "ONES 地址", placeholder="https://your-team.ones.cn", hint="私有化填自托管地址"),
        PmConfigField("team_uuid", "Team UUID", required=True),
        PmConfigField("token", "团队 Token", secret=True, required=True, hint="ONES 开放平台/团队设置获取"),
        PmConfigField("user_id", "User ID（可选）", hint="部分接口需 Ones-User-Id 头"),
        PmConfigField("default_project_id", "默认项目 UUID", hint="在项目列表选择后自动填入"),
        PmConfigField("issue_type_uuid", "工作项类型 UUID", hint="创建工作项必填，可在 ONES 项目设置查看"),
    ]

    def _api(self, cfg, path):
        return f"{self.base_url(cfg)}/project/api/project/team/{cfg.get('team_uuid','')}" + path

    def _headers(self, cfg):
        h = {"Ones-Auth-Token": cfg.get("token", ""), "Content-Type": "application/json"}
        if cfg.get("user_id"):
            h["Ones-User-Id"] = cfg["user_id"]
        return h

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, self._api(cfg, "/projects/list"), headers=self._headers(cfg))
        ok = r["ok"] and _ok_code(r["body"])
        return self._result("connect_test", r, {"projects_reachable": ok} if ok else None,
                            "ONES 鉴权成功" if ok else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._req("GET", cfg, self._api(cfg, "/projects/list"), headers=self._headers(cfg))
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for p in (r["body"].get("projects") or []):
                items.append({"id": p.get("uuid"), "name": p.get("name") or "", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 ONES 项目", "先在配置页选择默认项目"))
        r = self._req("POST", cfg, self._api(cfg, "/issues/search"), headers=self._headers(cfg),
                      json_body={"project_uuid": pid, "limit": 50})
        items = []
        if r["ok"] and isinstance(r["body"], dict):
            for it in (r["body"].get("issues") or []):
                raw = str(((it.get("status") or {}).get("name")) or it.get("status_name") or "")
                items.append({"id": it.get("uuid"), "title": it.get("name") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        issue = {"name": title[:240], "project_uuid": project_id,
                 "issue_type_uuid": cfg.get("issue_type_uuid") or "",
                 "desc": description[:4000]}
        r = self._req("POST", cfg, self._api(cfg, "/issues/add"),
                      headers=self._headers(cfg), json_body={"issue": issue})
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            it = r["body"].get("issue") or r["body"]
            data = {"id": it.get("uuid"), "url": "", "status": str(((it.get("status") or {}).get("name")) or "")}
        return self._result("create_task", r, data, "ONES 工作项已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, self._api(cfg, f"/issue/{external_id}"), headers=self._headers(cfg))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            it = r["body"].get("issue") or r["body"]
            raw = str(((it.get("status") or {}).get("name")) or it.get("status_name") or "")
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, self._api(cfg, f"/issue/{external_id}/comments/add"),
                      headers=self._headers(cfg), json_body={"content": text[:4000]})
        data = {"comment_id": _pick(r["body"], "uuid", "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 ONES 工作项" if r["ok"] else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "completed", "已完成", "完成", "已关闭", "关闭"):
            return STATION_DONE
        if s in ("in progress", "doing", "进行中", "处理中", "开发中"):
            return STATION_DOING
        if s in ("cancelled", "已取消"):
            return STATION_CANCELLED
        return STATION_TODO

    def handle_callback(self, headers, body):
        if not isinstance(body, dict):
            return None
        issue = body.get("issue") or body.get("data") or {}
        iid = issue.get("uuid") or body.get("issue_uuid") or ""
        if not iid:
            return None
        raw = str(((issue.get("status") or {}).get("name")) or "")
        return PmCallback(platform=self.id, external_id=str(iid), external_status=raw,
                          station_status=self.map_status(raw),
                          event=str(body.get("event") or "ones_webhook"), raw=body)


class WorktileAdapter(PmAdapter):
    id = "worktile"
    label = "Worktile"
    sync_mode = "polling"
    default_base_url = "https://api.worktile.com"
    docs_url = "https://open.worktile.com"
    borrow = "Worktile 官方开放 API（OAuth2 access_token）；无官方 Python SDK，httpx 薄封装"
    config_fields = [
        PmConfigField("token", "Access Token", secret=True, required=True, hint="Worktile 开放平台 OAuth2 授权获取"),
        PmConfigField("default_project_id", "默认项目 ID", hint="在项目列表选择后自动填入"),
    ]

    def _headers(self, cfg):
        return {"Authorization": f"Bearer {cfg.get('token','')}", "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, "/v1/users/me", headers=self._headers(cfg))
        data = {"user": _pick(r["body"], "name", "id")} if r["ok"] else None
        return self._result("connect_test", r, data, "Worktile 鉴权成功" if r["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._req("GET", cfg, "/v1/projects", headers=self._headers(cfg))
        items = []
        if r["ok"]:
            rows = r["body"] if isinstance(r["body"], list) else ((r["body"] or {}).get("data") or [])
            for p in rows:
                items.append({"id": p.get("id"), "name": p.get("name") or "", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid = project_id or cfg.get("default_project_id") or ""
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Worktile 项目", "先在配置页选择默认项目"))
        r = self._req("GET", cfg, f"/v1/projects/{pid}/tasks", headers=self._headers(cfg))
        items = []
        if r["ok"]:
            rows = r["body"] if isinstance(r["body"], list) else ((r["body"] or {}).get("data") or [])
            for t in rows:
                raw = str(t.get("status") or ("done" if t.get("completed") else ""))
                items.append({"id": t.get("id"), "title": t.get("name") or t.get("title") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        body = {"name": title[:240], "project_id": project_id, "desc": description[:4000]}
        if due:
            body["due_date"] = due[:10]
        r = self._req("POST", cfg, "/v1/tasks", headers=self._headers(cfg), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            d = r["body"].get("data") or r["body"]
            data = {"id": d.get("id"), "url": "", "status": str(d.get("status") or "")}
        return self._result("create_task", r, data, "Worktile 任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, f"/v1/tasks/{external_id}", headers=self._headers(cfg))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            d = r["body"].get("data") or r["body"]
            raw = str(d.get("status") or ("done" if d.get("completed") else ""))
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, f"/v1/tasks/{external_id}/comments",
                      headers=self._headers(cfg), json_body={"content": text[:4000]})
        data = {"comment_id": _pick((r["body"] or {}).get("data") if isinstance(r["body"], dict) else None, "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Worktile 任务" if r["ok"] else "")

    def map_status(self, raw):
        s = (raw or "").strip().lower()
        if s in ("done", "completed", "已完成", "完成"):
            return STATION_DONE
        if s in ("doing", "in progress", "进行中"):
            return STATION_DOING
        return STATION_TODO


class TowerAdapter(PmAdapter):
    id = "tower"
    label = "Tower"
    sync_mode = "polling"
    default_base_url = "https://tower.im/api/v2"
    docs_url = "https://tower.im/api"
    borrow = "Tower 官方 API v2（团队 token 鉴权）；无官方 Python SDK，httpx 薄封装"
    config_fields = [
        PmConfigField("token", "API Token", secret=True, required=True, hint="Tower 团队设置→开放 API 获取"),
        PmConfigField("default_project_id", "默认项目 ID", hint="在项目列表选择后自动填入（格式 项目ID:清单ID）"),
    ]

    def _headers(self, cfg):
        return {"Authorization": f"Bearer {cfg.get('token','')}", "Content-Type": "application/json"}

    def connect_test(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("connect_test", e)
        r = self._req("GET", cfg, "/teams", headers=self._headers(cfg))
        data = {"teams": len(r["body"]) if isinstance(r["body"], list) else None} if r["ok"] else None
        return self._result("connect_test", r, data, "Tower 鉴权成功" if r["ok"] else "")

    def list_projects(self, cfg):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_projects", e)
        r = self._req("GET", cfg, "/projects", headers=self._headers(cfg))
        items = []
        if r["ok"]:
            rows = r["body"] if isinstance(r["body"], list) else ((r["body"] or {}).get("projects") or [])
            for p in rows:
                lr = self._req("GET", cfg, f"/projects/{p.get('id')}/todolists",
                               headers=self._headers(cfg))
                lists = lr["body"] if lr["ok"] and isinstance(lr["body"], list) else []
                for lst in lists:
                    items.append({"id": f"{p.get('id')}:{lst.get('id')}",
                                  "name": f"{p.get('name')} / {lst.get('name')}", "url": ""})
                if not lists:
                    items.append({"id": str(p.get("id")), "name": p.get("name") or "", "url": ""})
        return self._result("list_projects", r, {"items": items})

    def _split(self, project_id):
        parts = str(project_id or "").split(":", 1)
        return parts[0], (parts[1] if len(parts) > 1 else "")

    def list_tasks(self, cfg, project_id=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("list_tasks", e)
        pid, lid = self._split(project_id or cfg.get("default_project_id") or "")
        if not pid:
            return self._fail("list_tasks", PmError("needs_config", "未选择 Tower 项目", "先在配置页选择默认项目"))
        path = f"/projects/{pid}/todolists/{lid}/todos" if lid else f"/projects/{pid}/todos"
        r = self._req("GET", cfg, path, headers=self._headers(cfg))
        items = []
        if r["ok"]:
            rows = r["body"] if isinstance(r["body"], list) else ((r["body"] or {}).get("todos") or [])
            for t in rows:
                raw = "completed" if t.get("completed_at") else "incomplete"
                items.append({"id": str(t.get("id")), "title": t.get("content") or t.get("title") or "",
                              "status": raw, "station_status": self.map_status(raw), "url": ""})
        return self._result("list_tasks", r, {"items": items})

    def create_task(self, cfg, project_id, title, description="", due="", assignee=""):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("create_task", e)
        pid, lid = self._split(project_id)
        path = f"/projects/{pid}/todolists/{lid}/todos" if lid else f"/projects/{pid}/todos"
        body = {"content": title[:240], "desc": description[:4000]}
        if due:
            body["due_at"] = due[:10]
        r = self._req("POST", cfg, path, headers=self._headers(cfg), json_body=body)
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            data = {"id": str(r["body"].get("id") or ""), "url": "",
                    "status": "completed" if r["body"].get("completed_at") else "incomplete"}
        return self._result("create_task", r, data, "Tower 任务已创建" if r["ok"] else "")

    def sync_status(self, cfg, external_id):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("sync_status", e)
        r = self._req("GET", cfg, f"/todos/{external_id}", headers=self._headers(cfg))
        data = None
        if r["ok"] and isinstance(r["body"], dict):
            raw = "completed" if r["body"].get("completed_at") else "incomplete"
            data = {"status": raw, "station_status": self.map_status(raw)}
        return self._result("sync_status", r, data)

    def add_comment(self, cfg, external_id, text):
        try:
            self.require_config(cfg)
        except PmError as e:
            return self._fail("comment", e)
        r = self._req("POST", cfg, f"/todos/{external_id}/comments",
                      headers=self._headers(cfg), json_body={"content": text[:4000]})
        data = {"comment_id": _pick(r["body"], "id")} if r["ok"] else None
        return self._result("comment", r, data, "评论已贴回 Tower 任务" if r["ok"] else "")

    def map_status(self, raw):
        return STATION_DONE if (raw or "").strip().lower() in ("completed", "done") else STATION_TODO


DOMESTIC_ADAPTERS = [TeambitionAdapter, FeishuProjectAdapter, DingTalkPmAdapter,
                     WeComPmAdapter, ZentaoAdapter, OnesAdapter,
                     WorktileAdapter, TowerAdapter]
