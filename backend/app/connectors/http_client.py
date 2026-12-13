"""连接器共享 HTTP 层：注入式 httpx client + 退避重试。

与 integrations/erp_webhook.push_conclusion 同一契约：5xx 与传输错误
指数退避重试，4xx 视为契约错误不重试。client 可注入（MockTransport /
ASGITransport）以便契约测试与 mock 全链路演示离线运行。
"""
import os
import time
from typing import Optional

import httpx


def make_client(timeout: float = 8.0) -> httpx.Client:
    """默认 client：优先环境代理；NO_PROXY 含括号 IPv6 等 httpx 无法解析
    的条目时，回退为显式 proxy（trust_env=False），避免 InvalidURL。"""
    try:
        return httpx.Client(timeout=timeout)
    except httpx.InvalidURL:
        # 显式代理 + 系统 CA（企业代理 MITM 证书通常在系统信任库而非 certifi）
        import ssl
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") \
            or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
        return httpx.Client(timeout=timeout, trust_env=False, proxy=proxy,
                            verify=ssl.create_default_context())


def post_json(url: str, payload: dict, *, headers: Optional[dict] = None,
              max_retries: int = 3, timeout: float = 8.0,
              client: Optional[httpx.Client] = None, sleep=time.sleep) -> dict:
    """POST JSON，返回 {ok, status_code, attempts, body, error}。"""
    own_client = client is None
    client = client or make_client(timeout)
    last_status: Optional[int] = None
    last_error: Optional[str] = None
    last_body = None
    try:
        for attempt in range(1, max_retries + 1):
            try:
                resp = client.post(url, json=payload, headers=headers or {})
                last_status = resp.status_code
                try:
                    last_body = resp.json()
                except Exception:
                    last_body = resp.text[:500]
                if resp.status_code < 300:
                    return {"ok": True, "status_code": last_status,
                            "attempts": attempt, "body": last_body, "error": None}
                if resp.status_code < 500:
                    return {"ok": False, "status_code": last_status,
                            "attempts": attempt, "body": last_body,
                            "error": f"对方返回 {resp.status_code}（契约错误，不重试）"}
                last_error = f"对方返回 {resp.status_code}"
            except httpx.TransportError as e:
                last_error = f"传输错误: {e.__class__.__name__}"
            if attempt < max_retries:
                sleep(min(0.5 * (2 ** (attempt - 1)), 4.0))
        return {"ok": False, "status_code": last_status, "attempts": max_retries,
                "body": last_body, "error": last_error}
    finally:
        if own_client:
            client.close()
