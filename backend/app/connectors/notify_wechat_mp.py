"""微信服务号适配器：模板消息（wechatpy 借用 token 管理与发送）。

借用：wechatpy 1.8.18（MIT，wechatpy/wechatpy，4313★）——
WeChatClient.message.send_template 发送、access_token 缓存/自动重试。
本模块只做字段映射与错误归一。

路径评估（微信个人号无官方机器人 API，结论）：
- 服务号模板消息：认证服务号 + 模板库选用模板 + 关注者 openid 才能发；
  仅服务通知类用途，模板字段固定（keywordN），无按钮回调——审批降级为
  模板 url 跳站内审批中心并明示。
- 企业微信应用消息：见 notify_wecom_app（有任务卡片回调，优先推荐）。
- 个人微信机器人（hook/协议类）：非官方、封号风险，不接入。

官方要点：POST /cgi-bin/message/template/send?access_token=...；
access_token 2 小时有效（wechatpy 缓存）；errcode 48001=接口未授权
（未认证/无权限），40003=openid 无效，45009=调用超限。
"""
import json
from datetime import datetime

from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_RATE_LIMIT,
                             CAT_TEMPLATE, ConfigField, InboundEvent,
                             OutboundMessage, PlatformConnector, TaskRequest,
                             result_fail, result_ok)

try:
    from wechatpy import WeChatClient
    from wechatpy.exceptions import WeChatClientException
    _LIB_OK = True
except ImportError:  # pragma: no cover
    _LIB_OK = False


if _LIB_OK:
    class _MpClient(WeChatClient):
        """wechatpy 写死 token 地址为官方域名；重写为按 API_BASE_URL 取
        token（支持私有部署/本地 mock），token 缓存仍用 wechatpy 逻辑。"""

        def fetch_access_token(self):
            return self._fetch_access_token(
                url=f"{self.API_BASE_URL}token",
                params={"grant_type": "client_credential",
                        "appid": self.appid, "secret": self.secret})


def build_template_data(msg: OutboundMessage, fields_map: dict) -> dict:
    sources = {
        "title": msg.title,
        "body": (msg.body or "")[:200],
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "link": msg.link_url or "",
    }
    for i, (k, v) in enumerate(msg.fields, 1):
        sources[f"field{i}"] = f"{k}：{v}"
        sources[f"field{i}_value"] = str(v)
    data = {}
    for field_name, source in (fields_map or {}).items():
        data[field_name] = {"value": str(sources.get(source, source))[:200]}
    return data


class WeChatMpConnector(PlatformConnector):
    platform_id = "wechat_mp"
    label = "微信服务号"
    group = "国内"
    borrow = {
        "adopted": "wechatpy 1.8.18（WeChatClient 模板发送 + token 缓存）",
        "repo": "https://github.com/wechatpy/wechatpy",
        "license": "MIT",
        "integration": "发送与 token 管理走 wechatpy；字段映射/错误归一薄适配",
    }

    def __init__(self, http_client=None, client_factory=None):
        super().__init__(http_client=http_client)
        self._clients: dict = {}
        self._client_factory = client_factory   # 测试注入

    def config_fields(self) -> list:
        return [
            ConfigField("WECHAT_MP_APPID", "服务号 AppID", required=True,
                        help="微信公众平台 → 设置与开发 → 基本配置（须认证服务号）"),
            ConfigField("WECHAT_MP_SECRET", "服务号 AppSecret", required=True,
                        secret=True),
            ConfigField("WECHAT_MP_TEMPLATE_ID", "模板 ID", required=True,
                        help="公众平台 → 模板消息 → 从模板库选用后生成的 template_id"),
            ConfigField("WECHAT_MP_OPENIDS", "接收人 OpenID（逗号分隔）",
                        required=True, help="关注者 openid；日报/告警推送目标"),
            ConfigField("WECHAT_MP_TEMPLATE_FIELDS", "模板字段映射（JSON，可选）",
                        input_type="textarea",
                        placeholder='{"keyword1":"title","keyword2":"body","keyword3":"time"}',
                        help="字段名→来源（title/body/time/link/fieldN）；默认 keyword1=标题 keyword2=正文"),
            ConfigField("WECHAT_API_BASE", "API 基址（可选）",
                        help="默认 https://api.weixin.qq.com/cgi-bin/"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "link", "approval_callback": False,
                "create_task": True,
                "rate_limit_note": "模板消息有日调用配额；仅服务通知用途"}

    def _client(self, cfg: dict):
        appid = cfg["WECHAT_MP_APPID"]
        if self._client_factory is not None:
            return self._client_factory(cfg)
        if appid not in self._clients:
            client = _MpClient(appid, cfg["WECHAT_MP_SECRET"])
            base = str(cfg.get("WECHAT_API_BASE") or "").strip()
            if base:
                client.API_BASE_URL = base.rstrip("/") + "/"
            self._clients[appid] = client
        return self._clients[appid]

    def _fields_map(self, cfg: dict) -> dict:
        raw = str(cfg.get("WECHAT_MP_TEMPLATE_FIELDS") or "").strip()
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and parsed:
                    return {str(k): str(v) for k, v in parsed.items()}
            except ValueError:
                pass
        return {"keyword1": "title", "keyword2": "body"}

    def _map_error(self, e: Exception) -> dict:
        code = getattr(e, "errcode", None)
        errmsg = str(getattr(e, "errmsg", "") or e)
        if code in (40001, 40013, 40125, 42001, 40014):
            return result_fail(self.platform_id,
                               f"微信服务号鉴权失败（errcode={code}）：检查 AppID/AppSecret",
                               category=CAT_AUTH, retryable=False,
                               platform_code=code)
        if code == 45009:
            return result_fail(self.platform_id,
                               "微信接口调用超限（45009），稍后自动重试",
                               category=CAT_RATE_LIMIT, retryable=True,
                               platform_code=code)
        if code in (48001, 40003, 41028, 40037, 43101):
            return result_fail(
                self.platform_id,
                f"微信模板/权限未就绪（errcode={code} {errmsg}）：确认已认证服务号、模板已选用、OpenID 为本号关注者",
                category=CAT_TEMPLATE, retryable=False, platform_code=code)
        return result_fail(self.platform_id,
                           f"微信发送失败（errcode={code} {errmsg}）",
                           category=CAT_BAD_REQUEST, retryable=False,
                           platform_code=code)

    def _send_template(self, cfg: dict, msg: OutboundMessage,
                       url: str = "") -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        if not _LIB_OK:
            return self._record(result_fail(
                self.platform_id, "wechatpy 不可用，请检查后端依赖",
                category=CAT_BAD_REQUEST))
        data = build_template_data(msg, self._fields_map(cfg))
        openids = [o.strip() for o in str(cfg["WECHAT_MP_OPENIDS"]).split(",")
                   if o.strip()]
        client = self._client(cfg)
        sent, errors = [], []
        for openid in openids:
            try:
                client.message.send_template(
                    openid, cfg["WECHAT_MP_TEMPLATE_ID"], data,
                    url=url or (msg.link_url or None))
                sent.append(openid)
            except Exception as e:
                errors.append(self._map_error(e))
        if sent and not errors:
            return self._record(result_ok(
                self.platform_id, detail=f"模板消息已发送（{len(sent)} 位接收人）"))
        if sent:
            return self._record(result_ok(
                self.platform_id,
                detail=f"部分发送成功（{len(sent)}/{len(openids)}），失败：{errors[0]['detail_zh']}"))
        return self._record(errors[0] if errors else result_fail(
            self.platform_id, "无可用接收人 OpenID", category=CAT_BAD_REQUEST))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        return self._send_template(cfg, msg)

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        landing = ""
        if task.approve_url:
            landing = task.approve_url.split("/api/")[0] \
                + f"/admin.html#approvals/{task.task_id}"
        msg = OutboundMessage(
            title=f"待审批：{task.title}",
            body=(task.summary + "（模板消息无按钮回调，请点击进入站内审批中心处理）"),
            fields=[("审批单号", task.task_id)], severity="warning")
        r = self._send_template(cfg, msg, url=landing)
        r["approval_mode"] = "link"
        return r

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        return InboundEvent(event_type="ignored", platform=self.platform_id,
                            detail="服务号模板消息无审批回调，审批经站内审批中心")
