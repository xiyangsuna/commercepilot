"""项目管理连接器核心（deep2-pm / O 线）。

统一接口（与 M 线连接器平面共用，协调者集成时统一）：
    connect_test(cfg) -> PmResult
    send_message(cfg, target, text) -> PmResult      # PM 语义：任务评论/应用消息回写
    create_task(cfg, project_id, title, description, due="", assignee="") -> PmResult
    sync_status(cfg, external_id) -> PmResult        # 拉取外部状态并映射站内状态
    handle_callback(headers, body) -> PmCallback|None
扩展接口：list_projects / list_tasks / add_comment / update_status。

底座职责：配置存储（服务端加密、脱敏展示）、HTTP 退避重试、中文错误
分类、状态映射、同步链接与日志、冲突策略（默认外部为准并留痕）、
失败重试队列语义（同步日志 attempts + 可手动重试）。密钥绝不进日志、
响应与文档；日志只记平台/动作/状态码分类。
"""
import base64
import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

STATUS_NEEDS_CONFIG = "needs_config"
STATUS_CONFIGURED = "configured"
STATUS_CONNECTED = "connected"
STATUS_ERROR = "error"

STATION_TODO = "todo"
STATION_DOING = "doing"
STATION_DONE = "done"
STATION_CANCELLED = "cancelled"
STATION_LABELS = {"todo": "待处理", "doing": "进行中", "done": "已完成",
                  "cancelled": "已取消"}

CONFLICT_EXTERNAL_WINS = "external_wins"
CONFLICT_STATION_WINS = "station_wins"

ACTION_KINDS = {
    "selection_todo": "选品待办",
    "support_followup": "客服跟进",
    "review_action": "复盘行动项",
    "today_todo": "今日待办",
    "proposal": "提案",
    "approval": "待批准",
    "custom": "自定义行动项",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PmError(Exception):
    """PM 连接器失败（中文原因 + 分类 + 恢复动作）。"""

    def __init__(self, category: str, message: str, recovery: str = "",
                 status_code: Optional[int] = None):
        super().__init__(message)
        self.category = category
        self.message = message
        self.recovery = recovery
        self.status_code = status_code

    def to_dict(self) -> dict:
        return {"category": self.category, "message": self.message,
                "recovery": self.recovery, "status_code": self.status_code}


class PmNotConfigured(PmError):
    def __init__(self, platform: str, missing: list):
        super().__init__(
            "needs_config",
            f"平台 {platform} 未配置，缺失：{', '.join(missing)}",
            "在管理后台「项目平台」页填写该平台凭证后重试")
        self.platform = platform
        self.missing = missing


@dataclass
class PmResult:
    ok: bool
    platform: str
    action: str
    status: str = STATUS_CONNECTED
    data: Any = None
    detail: str = ""
    error: Optional[dict] = None
    attempts: int = 1
    latency_ms: Optional[int] = None
    target: str = "tenant"  # mock | tenant

    def to_dict(self) -> dict:
        return {"ok": self.ok, "platform": self.platform, "action": self.action,
                "status": self.status, "data": self.data, "detail": self.detail,
                "error": self.error, "attempts": self.attempts,
                "latency_ms": self.latency_ms, "target": self.target}


@dataclass
class PmCallback:
    platform: str
    external_id: str
    external_status: str = ""
    station_status: str = ""
    event: str = ""
    raw: Any = None


@dataclass
class PmConfigField:
    key: str
    label: str
    secret: bool = False
    required: bool = False
    placeholder: str = ""
    hint: str = ""

    def to_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "secret": self.secret,
                "required": self.required, "placeholder": self.placeholder,
                "hint": self.hint}


# ---------------------------------------------------------------- 错误分类

def classify_http_error(status_code: Optional[int], body: Any = None) -> PmError:
    msg = ""
    if isinstance(body, dict):
        msg = str(body.get("message") or body.get("msg") or body.get("error") or "")
    if status_code in (401, 403):
        return PmError("密钥无效或权限不足",
                       f"平台拒绝鉴权（HTTP {status_code}）{('：' + msg[:120]) if msg else ''}",
                       "核对 token/密钥是否有效、应用权限是否开通所需 scope", status_code)
    if status_code == 404:
        return PmError("资源不存在", "目标项目/任务不存在（HTTP 404）",
                       "核对默认项目/看板 ID 是否正确，或重新拉取项目列表", status_code)
    if status_code == 429:
        return PmError("限流", "平台限流（HTTP 429）",
                       "稍后重试；降低轮询频率或错峰同步", status_code)
    if status_code and status_code >= 500:
        return PmError("平台服务端错误", f"平台服务端错误（HTTP {status_code}）",
                       "平台侧故障，系统已自动重试；持续失败请查平台状态页", status_code)
    if status_code and status_code >= 400:
        return PmError("请求被拒绝",
                       f"平台拒绝请求（HTTP {status_code}）{('：' + msg[:120]) if msg else ''}",
                       "核对必填字段与项目配置", status_code)
    return PmError("网络不通", "无法连接平台（传输错误）",
                   "核对网络/代理与平台基址是否可达", status_code)


# ---------------------------------------------------------------- HTTP 层

_http_client_override = None


def set_pm_http_client(client) -> None:
    """测试注入 httpx client（MockTransport）。"""
    global _http_client_override
    _http_client_override = client


def _make_client(timeout: float = 10.0) -> httpx.Client:
    if _http_client_override is not None:
        return _http_client_override
    from .http_client import make_client
    return make_client(timeout)


def target_kind(url: str) -> str:
    # 注入 MockTransport（本地验证）时诚实标注 mock，不冒充真实平台
    if _http_client_override is not None and isinstance(
            getattr(_http_client_override, "_transport", None), httpx.MockTransport):
        return "mock"
    u = (url or "").lower()
    if any(h in u for h in ("localhost", "127.0.0.1", "mock", "testserver")):
        return "mock"
    return "tenant"


def pm_request(method: str, url: str, *, headers: Optional[dict] = None,
               json_body: Any = None, params: Optional[dict] = None,
               max_retries: int = 3, sleep=time.sleep,
               client: Optional[httpx.Client] = None) -> dict:
    """统一请求：5xx/429/传输错误退避重试，4xx 不重试。

    返回 {ok, status_code, attempts, body, error(PmError|None), latency_ms}。
    """
    own = client is None and _http_client_override is None
    client = client or _make_client()
    started = time.monotonic()
    last_status, last_body, last_err = None, None, None
    try:
        for attempt in range(1, max_retries + 1):
            try:
                resp = client.request(method, url, headers=headers or {},
                                      json=json_body, params=params)
                last_status = resp.status_code
                try:
                    last_body = resp.json()
                except Exception:
                    last_body = resp.text[:800]
                if resp.status_code < 300:
                    return {"ok": True, "status_code": last_status,
                            "attempts": attempt, "body": last_body,
                            "error": None,
                            "latency_ms": int((time.monotonic() - started) * 1000)}
                last_err = classify_http_error(resp.status_code, last_body)
                if resp.status_code < 500 and resp.status_code != 429:
                    return {"ok": False, "status_code": last_status,
                            "attempts": attempt, "body": last_body,
                            "error": last_err,
                            "latency_ms": int((time.monotonic() - started) * 1000)}
            except httpx.TransportError:
                last_err = classify_http_error(None)
            if attempt < max_retries:
                sleep(min(0.2 * (2 ** (attempt - 1)), 2.0))
        return {"ok": False, "status_code": last_status, "attempts": max_retries,
                "body": last_body, "error": last_err or classify_http_error(last_status),
                "latency_ms": int((time.monotonic() - started) * 1000)}
    finally:
        if own:
            client.close()


# ---------------------------------------------------------------- 配置存储

def _fernet():
    try:
        from cryptography.fernet import Fernet
    except Exception:
        return None
    key_env = os.environ.get("PM_TOKEN_ENCRYPTION_KEY", "").strip()
    if key_env:
        digest = hashlib.sha256(key_env.encode()).digest()
        return Fernet(base64.urlsafe_b64encode(digest))
    from ..config import db_path
    key_file = Path(db_path()).parent / ".pm_config_key"
    try:
        if key_file.exists():
            raw = key_file.read_bytes().strip()
        else:
            raw = Fernet.generate_key()
            key_file.parent.mkdir(parents=True, exist_ok=True)
            key_file.write_bytes(raw)
            os.chmod(key_file, 0o600)
        return Fernet(raw)
    except Exception:
        return None


def _encrypt(value: str) -> str:
    f = _fernet()
    if f is None:
        return "plain:" + value
    return "enc:" + f.encrypt(value.encode()).decode()


def _decrypt(value: str) -> str:
    if not value:
        return ""
    if value.startswith("enc:"):
        f = _fernet()
        if f is None:
            return ""
        try:
            return f.decrypt(value[4:].encode()).decode()
        except Exception:
            return ""
    if value.startswith("plain:"):
        return value[6:]
    return value


def mask_secret(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 4:
        return "••••"
    return "••••" + v[-4:]


def _conn():
    from .. import db
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS pm_configs(
      platform TEXT PRIMARY KEY, config_json TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS pm_links(
      id TEXT PRIMARY KEY, platform TEXT, action_id TEXT, action_kind TEXT,
      title TEXT, external_id TEXT, external_url TEXT, project_id TEXT,
      station_status TEXT, external_status TEXT,
      last_synced_station TEXT, last_synced_external TEXT,
      created_at TEXT, updated_at TEXT, last_synced_at TEXT,
      UNIQUE(platform, action_id));
    CREATE TABLE IF NOT EXISTS pm_sync_logs(
      id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, action TEXT,
      link_id TEXT, ok INTEGER, detail TEXT, error_json TEXT,
      attempts INTEGER, target TEXT, created_at TEXT);
    """)
    return c


def get_config(platform: str) -> dict:
    """返回解密后的配置（仅服务端内部使用，禁止直接回显）。"""
    c = _conn()
    try:
        row = c.execute("SELECT config_json FROM pm_configs WHERE platform=?",
                        (platform,)).fetchone()
    finally:
        c.close()
    if not row:
        return {}
    raw = json.loads(row["config_json"] or "{}")
    out = {}
    for k, v in raw.items():
        out[k] = _decrypt(v) if isinstance(v, str) and (v.startswith("enc:") or v.startswith("plain:")) else v
    return out


def save_config(platform: str, values: dict, secret_keys: set) -> dict:
    """保存配置：secret 字段加密落库；空字符串 secret 表示不修改已有值。"""
    existing = get_config(platform)
    merged = dict(existing)
    for k, v in (values or {}).items():
        if k in secret_keys and (v is None or str(v).strip() == ""):
            continue
        merged[k] = v
    stored = {}
    for k, v in merged.items():
        stored[k] = _encrypt(str(v)) if k in secret_keys and v else v
    c = _conn()
    try:
        c.execute("INSERT OR REPLACE INTO pm_configs(platform, config_json, updated_at) VALUES(?,?,?)",
                  (platform, json.dumps(stored, ensure_ascii=False), now_iso()))
        c.commit()
    finally:
        c.close()
    return merged


def public_config(platform: str, adapter) -> dict:
    cfg = get_config(platform)
    fields = []
    for f in adapter.config_fields:
        val = str(cfg.get(f.key) or "")
        fields.append({**f.to_dict(),
                       "value": "" if f.secret else val,
                       "masked": mask_secret(val) if f.secret else "",
                       "configured": bool(val)})
    missing = adapter.missing_config(cfg)
    return {
        "platform": platform, "label": adapter.label,
        "status": STATUS_NEEDS_CONFIG if missing else STATUS_CONFIGURED,
        "missing": missing, "fields": fields,
        "default_project_id": cfg.get("default_project_id") or "",
        "default_project_name": cfg.get("default_project_name") or "",
        "sync_enabled": cfg.get("sync_enabled", True) is not False,
        "webhook_enabled": cfg.get("webhook_enabled", True) is not False,
        "poll_enabled": cfg.get("poll_enabled", True) is not False,
        "conflict_policy": cfg.get("conflict_policy") or CONFLICT_EXTERNAL_WINS,
        "sync_mode": adapter.sync_mode,
    }


# ---------------------------------------------------------------- 同步日志/链接

def log_sync(platform: str, action: str, ok: bool, detail: str = "",
             error: Optional[dict] = None, attempts: int = 1,
             target: str = "tenant", link_id: str = "") -> dict:
    entry = {"platform": platform, "action": action, "link_id": link_id,
             "ok": ok, "detail": detail, "error": error,
             "attempts": attempts, "target": target, "created_at": now_iso()}
    c = _conn()
    try:
        cur = c.execute(
            "INSERT INTO pm_sync_logs(platform, action, link_id, ok, detail, error_json, attempts, target, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (platform, action, link_id, 1 if ok else 0, detail,
             json.dumps(error, ensure_ascii=False) if error else "",
             attempts, target, entry["created_at"]))
        c.commit()
        entry["id"] = cur.lastrowid
    finally:
        c.close()
    return entry


def list_sync_logs(platform: str = "", limit: int = 100) -> list:
    c = _conn()
    try:
        rows = c.execute(
            "SELECT * FROM pm_sync_logs WHERE (?='' OR platform=?) ORDER BY id DESC LIMIT ?",
            (platform, platform, int(limit))).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        d = dict(r)
        d["ok"] = bool(d["ok"])
        d["error"] = json.loads(d.pop("error_json") or "null")
        out.append(d)
    return out


def _link_row_to_dict(r) -> dict:
    d = dict(r)
    d["station_status_label"] = STATION_LABELS.get(d.get("station_status") or "", "")
    d["action_kind_label"] = ACTION_KINDS.get(d.get("action_kind") or "", d.get("action_kind") or "")
    return d


def get_link(link_id: str) -> Optional[dict]:
    c = _conn()
    try:
        r = c.execute("SELECT * FROM pm_links WHERE id=?", (link_id,)).fetchone()
    finally:
        c.close()
    return _link_row_to_dict(r) if r else None


def find_link(platform: str, action_id: str = "", external_id: str = "") -> Optional[dict]:
    c = _conn()
    try:
        if action_id:
            r = c.execute("SELECT * FROM pm_links WHERE platform=? AND action_id=?",
                          (platform, action_id)).fetchone()
        else:
            r = c.execute("SELECT * FROM pm_links WHERE platform=? AND external_id=?",
                          (platform, external_id)).fetchone()
    finally:
        c.close()
    return _link_row_to_dict(r) if r else None


def list_links(platform: str = "", limit: int = 200) -> list:
    c = _conn()
    try:
        rows = c.execute(
            "SELECT * FROM pm_links WHERE (?='' OR platform=?) ORDER BY created_at DESC LIMIT ?",
            (platform, platform, int(limit))).fetchall()
    finally:
        c.close()
    return [_link_row_to_dict(r) for r in rows]


def _save_link(link: dict) -> dict:
    c = _conn()
    try:
        c.execute(
            """INSERT OR REPLACE INTO pm_links(id, platform, action_id, action_kind, title,
               external_id, external_url, project_id, station_status, external_status,
               last_synced_station, last_synced_external, created_at, updated_at, last_synced_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (link["id"], link["platform"], link["action_id"], link["action_kind"],
             link["title"], link["external_id"], link.get("external_url") or "",
             link.get("project_id") or "", link["station_status"],
             link.get("external_status") or "", link.get("last_synced_station") or "",
             link.get("last_synced_external") or "", link["created_at"],
             now_iso(), link.get("last_synced_at") or ""))
        c.commit()
    finally:
        c.close()
    return get_link(link["id"])


def set_station_status(link_id: str, station_status: str) -> Optional[dict]:
    link = get_link(link_id)
    if not link:
        return None
    link["station_status"] = station_status
    return _save_link(link)


# ---------------------------------------------------------------- 适配器基类

class PmAdapter:
    """统一 PM 适配器接口（与 M 线连接器平面共用签名）。

    子类实现平台细节：_headers/_base 与各操作端点；状态映射 map_status。
    """
    id: str = ""
    label: str = ""
    sync_mode: str = "polling"  # webhook | polling | both
    default_base_url: str = ""
    docs_url: str = ""
    borrow: str = ""
    config_fields: list = []

    def __init__(self, http_client=None):
        self._http_client = http_client

    # -- 配置 --
    def secret_keys(self) -> set:
        return {f.key for f in self.config_fields if f.secret}

    def missing_config(self, cfg: dict) -> list:
        return [f.label for f in self.config_fields
                if f.required and not str(cfg.get(f.key) or "").strip()]

    def require_config(self, cfg: dict) -> None:
        missing = self.missing_config(cfg)
        if missing:
            raise PmNotConfigured(self.id, missing)

    def base_url(self, cfg: dict) -> str:
        return (str(cfg.get("base_url") or "").strip() or self.default_base_url).rstrip("/")

    def _req(self, method: str, cfg: dict, path: str, **kw) -> dict:
        url = path if path.startswith("http") else self.base_url(cfg) + path
        return pm_request(method, url, client=self._http_client, **kw)

    def _result(self, action: str, r: dict, data: Any = None,
                detail: str = "") -> PmResult:
        ok = bool(r.get("ok"))
        return PmResult(
            ok=ok, platform=self.id, action=action,
            status=STATUS_CONNECTED if ok else STATUS_ERROR,
            data=data, detail=detail or ("成功" if ok else (r["error"].message if r.get("error") else "失败")),
            error=(r["error"].to_dict() if r.get("error") else None),
            attempts=r.get("attempts", 1), latency_ms=r.get("latency_ms"),
            target=target_kind(self.default_base_url))

    def _fail(self, action: str, err: PmError, attempts: int = 1) -> PmResult:
        return PmResult(ok=False, platform=self.id, action=action,
                        status=STATUS_NEEDS_CONFIG if isinstance(err, PmNotConfigured) else STATUS_ERROR,
                        detail=err.message, error=err.to_dict(), attempts=attempts)

    # -- 子类实现 --
    def map_status(self, raw: str) -> str:
        s = (raw or "").strip().lower()
        if s in ("done", "completed", "complete", "closed", "finished", "已完成", "完成", "关闭"):
            return STATION_DONE
        if s in ("cancelled", "canceled", "cancel", "已取消", "取消"):
            return STATION_CANCELLED
        if s in ("doing", "in progress", "in_progress", "started", "进行中", "处理中"):
            return STATION_DOING
        return STATION_TODO

    def connect_test(self, cfg: dict) -> PmResult:
        raise NotImplementedError

    def list_projects(self, cfg: dict) -> PmResult:
        raise NotImplementedError

    def list_tasks(self, cfg: dict, project_id: str = "") -> PmResult:
        raise NotImplementedError

    def create_task(self, cfg: dict, project_id: str, title: str,
                    description: str = "", due: str = "",
                    assignee: str = "") -> PmResult:
        raise NotImplementedError

    def sync_status(self, cfg: dict, external_id: str) -> PmResult:
        raise NotImplementedError

    def add_comment(self, cfg: dict, external_id: str, text: str) -> PmResult:
        raise NotImplementedError

    def send_message(self, cfg: dict, target: str, text: str) -> PmResult:
        """统一接口：PM 语义下 send_message = 向任务回写评论/消息。"""
        return self.add_comment(cfg, target, text)

    def update_status(self, cfg: dict, external_id: str,
                      station_status: str) -> PmResult:
        return self._fail("update_status", PmError(
            "不支持", f"{self.label} 适配器未实现状态回写（站内为准策略下需人工处理）",
            "改用外部为准策略，或在平台侧手动更新状态"))

    def handle_callback(self, headers: dict, body: Any) -> Optional[PmCallback]:
        return None


# ---------------------------------------------------------------- 同步引擎

def _adapter(platform: str) -> PmAdapter:
    from .pm_registry import get_pm_adapter
    return get_pm_adapter(platform)


def create_from_action(platform: str, action: dict,
                       project_id: str = "") -> dict:
    """站内行动项 → 外部任务（幂等：同 platform+action_id 只建一次）。"""
    adapter = _adapter(platform)
    cfg = get_config(platform)
    action_id = str(action.get("id") or uuid.uuid4().hex[:12])
    existing = find_link(platform, action_id=action_id)
    if existing:
        return {"ok": True, "created": False, "link": existing,
                "detail": "已存在同步链接，未重复创建"}
    kind = str(action.get("kind") or "custom")
    title = str(action.get("title") or "未命名行动项")[:200]
    detail_text = str(action.get("detail") or "")
    desc = detail_text
    if action.get("agent"):
        desc += f"\n\n来源：CommercePilot {ACTION_KINDS.get(kind, kind)} · {action['agent']}"
    pid = project_id or str(cfg.get("default_project_id") or "")
    try:
        adapter.require_config(cfg)
    except PmNotConfigured as e:
        log_sync(platform, "create_task", False, e.message, e.to_dict(),
                 target="tenant")
        return {"ok": False, "created": False, "error": e.to_dict(),
                "detail": e.message}
    if not pid:
        err = PmError("needs_config", "未配置默认项目/看板，无法创建任务",
                      "在管理后台选择默认项目/看板后重试")
        log_sync(platform, "create_task", False, err.message, err.to_dict())
        return {"ok": False, "created": False, "error": err.to_dict(),
                "detail": err.message}
    result = adapter.create_task(cfg, pid, title, desc,
                                 due=str(action.get("due") or ""),
                                 assignee=str(action.get("assignee") or ""))
    if not result.ok:
        log_sync(platform, "create_task", False, result.detail, result.error,
                 attempts=result.attempts, target=result.target)
        return {"ok": False, "created": False, "error": result.error,
                "detail": result.detail, "attempts": result.attempts}
    data = result.data or {}
    link = _save_link({
        "id": "PML-" + uuid.uuid4().hex[:10], "platform": platform,
        "action_id": action_id, "action_kind": kind, "title": title,
        "external_id": str(data.get("id") or ""), "external_url": str(data.get("url") or ""),
        "project_id": pid, "station_status": STATION_TODO,
        "external_status": str(data.get("status") or ""),
        "last_synced_station": STATION_TODO,
        "last_synced_external": str(data.get("status") or ""),
        "created_at": now_iso(), "last_synced_at": now_iso(),
    })
    log_sync(platform, "create_task", True,
             f"外部任务已创建：{link['external_id']}", None,
             attempts=result.attempts, target=result.target, link_id=link["id"])
    return {"ok": True, "created": True, "link": link, "detail": "外部任务已创建"}


def sync_link(link_id: str, via: str = "poll",
              external_status_hint: str = "") -> dict:
    """状态回同步：拉取/接收外部状态 → 映射 → 冲突判定 → 落站内状态并留痕。"""
    link = get_link(link_id)
    if not link:
        return {"ok": False, "detail": "同步链接不存在"}
    platform = link["platform"]
    adapter = _adapter(platform)
    cfg = get_config(platform)
    policy = cfg.get("conflict_policy") or CONFLICT_EXTERNAL_WINS
    if external_status_hint:
        mapped = adapter.map_status(external_status_hint)
        raw_status, attempts, target = external_status_hint, 1, "tenant"
    else:
        try:
            adapter.require_config(cfg)
        except PmNotConfigured as e:
            log_sync(platform, "sync_status", False, e.message, e.to_dict(),
                     link_id=link_id)
            return {"ok": False, "error": e.to_dict(), "detail": e.message}
        result = adapter.sync_status(cfg, link["external_id"])
        if not result.ok:
            log_sync(platform, "sync_status", False, result.detail, result.error,
                     attempts=result.attempts, target=result.target,
                     link_id=link_id)
            return {"ok": False, "error": result.error, "detail": result.detail,
                    "attempts": result.attempts}
        raw_status = str((result.data or {}).get("status") or "")
        mapped = str((result.data or {}).get("station_status") or adapter.map_status(raw_status))
        attempts, target = result.attempts, result.target
    station_now = link["station_status"]
    last_station = link.get("last_synced_station") or station_now
    last_external = link.get("last_synced_external") or ""
    external_changed = raw_status != last_external
    station_changed = station_now != last_station
    conflict = bool(external_changed and station_changed and mapped != station_now)
    decision = "无冲突"
    final_station = station_now
    if conflict and policy == CONFLICT_STATION_WINS:
        push = adapter.update_status(cfg, link["external_id"], station_now)
        decision = (f"冲突（站内 {station_now} vs 外部 {mapped}）：按站内为准"
                    + ("已回写外部状态" if push.ok else f"回写外部失败：{push.detail}"))
        final_station = station_now
        raw_status = raw_status if push.ok else last_external
    elif mapped != station_now:
        final_station = mapped
        decision = (f"冲突（站内 {station_now} vs 外部 {mapped}）：按外部为准并留痕"
                    if conflict else f"外部状态 {raw_status} → 站内 {mapped}")
    link["station_status"] = final_station
    link["external_status"] = raw_status
    link["last_synced_station"] = final_station
    link["last_synced_external"] = raw_status
    link["last_synced_at"] = now_iso()
    saved = _save_link(link)
    log_sync(platform, "sync_status", True,
             f"[{via}] {decision}", None, attempts=attempts, target=target,
             link_id=link_id)
    return {"ok": True, "link": saved, "conflict": conflict,
            "policy": policy, "detail": decision}


def poll_platform(platform: str) -> dict:
    cfg = get_config(platform)
    if cfg.get("sync_enabled") is False or cfg.get("poll_enabled") is False:
        return {"ok": False, "detail": "该平台同步/轮询开关已关闭", "synced": 0}
    links = list_links(platform)
    results = []
    for link in links:
        results.append(sync_link(link["id"], via="poll"))
    ok_count = sum(1 for r in results if r.get("ok"))
    return {"ok": ok_count == len(results), "synced": ok_count,
            "total": len(results), "results": results}


def handle_pm_callback(platform: str, headers: dict, body: Any) -> dict:
    adapter = _adapter(platform)
    cfg = get_config(platform)
    if cfg.get("webhook_enabled") is False:
        return {"handled": False, "detail": "该平台 Webhook 开关已关闭"}
    cb = adapter.handle_callback(headers or {}, body)
    if cb is None:
        return {"handled": False, "detail": "非任务状态回调（已忽略）"}
    link = find_link(platform, external_id=cb.external_id)
    if not link:
        log_sync(platform, "webhook", False,
                 f"回调任务 {cb.external_id} 无站内同步链接", None)
        return {"handled": False, "detail": "回调任务无站内同步链接"}
    result = sync_link(link["id"], via="webhook",
                       external_status_hint=cb.external_status)
    return {"handled": True, "event": cb.event, **result}


def post_comment(link_id: str, text: str) -> dict:
    link = get_link(link_id)
    if not link:
        return {"ok": False, "detail": "同步链接不存在"}
    platform = link["platform"]
    adapter = _adapter(platform)
    cfg = get_config(platform)
    try:
        adapter.require_config(cfg)
    except PmNotConfigured as e:
        log_sync(platform, "comment", False, e.message, e.to_dict(), link_id=link_id)
        return {"ok": False, "error": e.to_dict(), "detail": e.message}
    result = adapter.send_message(cfg, link["external_id"], text)
    log_sync(platform, "comment", result.ok, result.detail, result.error,
             attempts=result.attempts, target=result.target, link_id=link_id)
    return {"ok": result.ok, "detail": result.detail, "error": result.error,
            "data": result.data, "attempts": result.attempts}
