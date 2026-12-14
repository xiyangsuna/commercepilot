"""企业微信应用消息适配器：官方应用 API + 任务卡片回调（wechatpy 借用）。

与群机器人（wecom）的区别：应用消息可发给指定成员/部门，任务卡片
（taskcard）按钮点击经应用回调 URL 回传（msg_signature + AES 加密
XML），支持真正的按钮回调审批。

借用：wechatpy 1.8.18（MIT）——enterprise.WeChatClient 的 token 管理与
message.send 通用发送、enterprise.crypto.WeChatCrypto 做回调验签解密
（WXBizMsgCrypt）。任务卡片载荷按官方文档薄构建（wechatpy 未封装
taskcard 专用方法，走其通用 send）。

官方要点：
- gettoken：GET /cgi-bin/gettoken?corpid&corpsecret（wechatpy 缓存）
- 发送：POST /cgi-bin/message/send，msgtype=markdown/textcard/taskcard
- 任务卡片：taskcard{title,description,url,task_id,btn[{key,name,
  replace_name,color,is_bold}]}；点击回调 Event=taskcard_click，
  EventKey=按钮 key，TaskId=task_id
- 回调配置：应用接收消息服务器 URL，Token/EncodingAESKey 验签解密；
  GET echostr 校验需解密回明文
"""
import xml.etree.ElementTree as ET

from .base import ConnectorError
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_RATE_LIMIT,
                             ConfigField, InboundEvent, OutboundMessage,
                             PlatformConnector, TaskRequest, result_fail,
                             result_ok)

try:
    from wechatpy.enterprise import WeChatClient as EntWeChatClient
    from wechatpy.enterprise.crypto import WeChatCrypto
    from wechatpy.exceptions import WeChatClientException
    _LIB_OK = True
except ImportError:  # pragma: no cover
    _LIB_OK = False


if _LIB_OK:
    class _EntClient(EntWeChatClient):
        """wechatpy 写死 token 地址为官方域名；重写为按 API_BASE_URL 取
        token（支持私有部署/本地 mock），token 缓存仍用 wechatpy 逻辑。"""

        def fetch_access_token(self):
            return self._fetch_access_token(
                url=f"{self.API_BASE_URL}gettoken",
                params={"corpid": self.corp_id, "corpsecret": self.secret})


def build_markdown(msg: OutboundMessage) -> str:
    lines = [f"**{msg.title}**", ""]
    if msg.body:
        lines.append(msg.body)
    for k, v in msg.fields:
        lines.append(f"> {k}：<font color=\"comment\">{v}</font>")
    if msg.link_url:
        lines += ["", f"[查看详情]({msg.link_url})"]
    return "\n".join(lines)


def build_taskcard(task: TaskRequest) -> dict:
    desc = task.summary or ""
    if task.detail:
        desc += f"\n{task.detail}"
    return {
        "msgtype": "taskcard",
        "taskcard": {
            "title": f"待审批：{task.title}",
            "description": desc[:512],
            "url": task.approve_url or "",
            "task_id": task.task_id,
            "btn": [
                {"key": "approve", "name": "批准", "replace_name": "已批准",
                 "color": "blue", "is_bold": True},
                {"key": "reject", "name": "驳回", "replace_name": "已驳回",
                 "color": "red", "is_bold": False},
            ],
        },
    }


def parse_taskcard_event(xml_text: str) -> InboundEvent:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return InboundEvent(event_type="ignored", platform="wecom_app",
                            detail="回调 XML 解析失败，已忽略")
    def _get(tag):
        el = root.find(tag)
        return (el.text or "").strip() if el is not None else ""
    if _get("Event") != "taskcard_click":
        return InboundEvent(event_type="ignored", platform="wecom_app",
                            detail="非任务卡片点击事件，已忽略")
    key = _get("EventKey")
    if key not in ("approve", "reject"):
        return InboundEvent(event_type="ignored", platform="wecom_app",
                            detail="按钮 key 非法，已忽略")
    return InboundEvent(event_type="approval_decision", platform="wecom_app",
                        task_id=_get("TaskId"), decision=key,
                        actor=_get("FromUserName") or "wecom-user",
                        raw_summary=f"wecom taskcard {key}")


class WeComAppConnector(PlatformConnector):
    platform_id = "wecom_app"
    label = "企业微信应用消息"
    group = "国内"
    borrow = {
        "adopted": "wechatpy 1.8.18（enterprise 客户端 token/发送 + WeChatCrypto 回调验签解密）",
        "repo": "https://github.com/wechatpy/wechatpy",
        "license": "MIT",
        "integration": "发送走 enterprise message.send（任务卡片载荷按官方文档薄构建）；回调 AES 解密与签名校验借 WeChatCrypto",
    }

    def __init__(self, http_client=None, client_factory=None):
        super().__init__(http_client=http_client)
        self._clients: dict = {}
        self._client_factory = client_factory

    def config_fields(self) -> list:
        return [
            ConfigField("WECOM_APP_CORPID", "企业 ID（CorpID）", required=True,
                        help="企业微信管理后台 → 我的企业 → 企业信息"),
            ConfigField("WECOM_APP_SECRET", "应用 Secret", required=True,
                        secret=True, help="管理后台 → 应用管理 → 自建应用"),
            ConfigField("WECOM_APP_AGENTID", "应用 AgentId", required=True),
            ConfigField("WECOM_APP_TOUSER", "接收成员 UserID（| 分隔）",
                        help="与接收部门至少填一个；@all 表示全部成员（慎用）"),
            ConfigField("WECOM_APP_TOPARTY", "接收部门 ID（| 分隔）"),
            ConfigField("WECOM_APP_CALLBACK_TOKEN", "回调 Token（审批回调验签）",
                        secret=True, help="应用接收消息服务器配置的 Token"),
            ConfigField("WECOM_APP_ENCODING_AES_KEY", "回调 EncodingAESKey",
                        secret=True, help="应用接收消息服务器配置的 EncodingAESKey"),
            ConfigField("WECOM_API_BASE", "API 基址（可选）",
                        help="默认 https://qyapi.weixin.qq.com/cgi-bin/"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback_or_link",
                "approval_callback": True, "create_task": True,
                "rate_limit_note": "应用消息有每分钟/每日频次限制（按应用）"}

    def _client(self, cfg: dict):
        corpid = cfg["WECOM_APP_CORPID"]
        if self._client_factory is not None:
            return self._client_factory(cfg)
        if corpid not in self._clients:
            client = _EntClient(corpid, cfg["WECOM_APP_SECRET"])
            base = str(cfg.get("WECOM_API_BASE") or "").strip()
            if base:
                client.API_BASE_URL = base.rstrip("/") + "/"
            self._clients[corpid] = client
        return self._clients[corpid]

    def _targets(self, cfg: dict) -> tuple:
        touser = str(cfg.get("WECOM_APP_TOUSER") or "").strip()
        toparty = str(cfg.get("WECOM_APP_TOPARTY") or "").strip()
        return touser, toparty

    def _map_error(self, e: Exception) -> dict:
        code = getattr(e, "errcode", None)
        errmsg = str(getattr(e, "errmsg", "") or e)
        if code in (40001, 40013, 40125, 42001, 40014, 41001, 41002):
            return result_fail(self.platform_id,
                               f"企业微信鉴权失败（errcode={code}）：检查 CorpID/Secret",
                               category=CAT_AUTH, retryable=False,
                               platform_code=code)
        if code in (45009, 45011):
            return result_fail(self.platform_id,
                               "企业微信接口调用超限，稍后自动重试",
                               category=CAT_RATE_LIMIT, retryable=True,
                               platform_code=code)
        if code in (81013, 60011, 60111):
            return result_fail(self.platform_id,
                               f"接收人或应用可见范围有误（errcode={code} {errmsg}）：检查成员/部门与应用可见范围",
                               category=CAT_BAD_REQUEST, retryable=False,
                               platform_code=code)
        return result_fail(self.platform_id,
                           f"企业微信发送失败（errcode={code} {errmsg}）",
                           category=CAT_BAD_REQUEST, retryable=False,
                           platform_code=code)

    def _send(self, cfg: dict, msg_payload: dict) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        if not _LIB_OK:
            return self._record(result_fail(
                self.platform_id, "wechatpy 不可用，请检查后端依赖",
                category=CAT_BAD_REQUEST))
        touser, toparty = self._targets(cfg)
        if not touser and not toparty:
            return self._record(result_fail(
                self.platform_id, "未配置接收人：请填写接收成员 UserID 或接收部门",
                category=CAT_BAD_REQUEST, status="needs_config"))
        client = self._client(cfg)
        try:
            client.message.send(int(cfg["WECOM_APP_AGENTID"]), touser,
                                party_ids=toparty, msg=msg_payload)
        except Exception as e:
            return self._record(self._map_error(e))
        return self._record(result_ok(self.platform_id))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        return self._send(cfg, {"msgtype": "markdown",
                                "markdown": {"content": build_markdown(msg)}})

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        callback_mode = bool(str(cfg.get("WECOM_APP_CALLBACK_TOKEN") or "").strip()
                             and str(cfg.get("WECOM_APP_ENCODING_AES_KEY") or "").strip())
        if callback_mode:
            r = self._send(cfg, build_taskcard(task))
            r["approval_mode"] = "callback"
            return r
        if not (task.approve_url and task.reject_url):
            return self._record(result_fail(
                self.platform_id,
                "企业微信应用审批需要回调 Token/AESKey（任务卡片回调）或签名审批 URL（链接模式）",
                category=CAT_BAD_REQUEST))
        md = (f"**待审批：{task.title}**\n\n{task.summary}"
              + (f"\n\n{task.detail}" if task.detail else "")
              + f"\n\n审批单号：{task.task_id}"
              + f"\n\n[批准]({task.approve_url})　　[驳回]({task.reject_url})")
        r = self._send(cfg, {"msgtype": "markdown",
                             "markdown": {"content": md}})
        r["approval_mode"] = "link"
        return r

    def _crypto(self, cfg: dict):
        return WeChatCrypto(cfg["WECOM_APP_CALLBACK_TOKEN"],
                            cfg["WECOM_APP_ENCODING_AES_KEY"],
                            cfg["WECOM_APP_CORPID"])

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        if not _LIB_OK:
            raise ConnectorError("wechatpy 不可用，无法处理企业微信回调")
        query = {k[6:]: v for k, v in (headers or {}).items()
                 if k.startswith("query_")}
        signature = query.get("msg_signature") or ""
        timestamp = query.get("timestamp") or ""
        nonce = query.get("nonce") or ""
        crypto = self._crypto(cfg)
        echostr = query.get("echostr")
        if echostr:
            try:
                plain = crypto.decrypt_message(echostr, signature, timestamp, nonce)
            except Exception as e:
                raise ConnectorError(f"企业微信回调地址校验失败：{e.__class__.__name__}")
            return InboundEvent(event_type="challenge", platform=self.platform_id,
                                response=plain, detail="企业微信回调地址校验")
        xml_text = (raw_body or b"").decode("utf-8", "replace")
        try:
            decrypted = crypto.decrypt_message(xml_text, signature, timestamp, nonce)
        except Exception as e:
            raise ConnectorError(f"企业微信回调验签/解密失败：{e.__class__.__name__}")
        return parse_taskcard_event(decrypted)
