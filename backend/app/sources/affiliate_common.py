"""官方联盟 API 薄客户端公共件（淘宝联盟/京东联盟/多多进宝）。

设计借鉴 cn-shop-mcp 的「只调官方 API + 降级明示」：自研签名逻辑，
不依赖第三方包；未配置密钥时明确 needs_key；联盟库无结果作为信号
（长尾货未参加推广）而非报错。统一商品结构见 domestic_price。
"""
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from .. import db
from .domestic_price import ProviderUnavailable
from .public_sources import make_client

CACHE_TTL_SECONDS = 6 * 3600
MAX_RETRIES = 2
BACKOFF = [1.0, 2.0]
EMPTY_NOTE = "联盟库无结果（该品类长尾货未参加联盟推广，非接口故障）"

_lock = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def md5_sign(params, secret):
    """通用 MD5 签名：secret + 按 key 排序的 key+value 拼接 + secret，大写十六进制。

    淘宝 TOP / 京东联盟 / 多多进宝三家均采用此形态（参数集与公共参数不同）。
    """
    parts = [secret]
    for k in sorted(params):
        if k == "sign":
            continue
        v = params[k]
        if v is None or v == "":
            continue
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        parts.append(f"{k}{v}")
    parts.append(secret)
    return hashlib.md5("".join(parts).encode("utf-8")).hexdigest().upper()


def parse_price(v):
    if v is None:
        return None
    try:
        return round(float(str(v).replace(",", "").replace("¥", "").strip()), 2)
    except (ValueError, TypeError):
        return None


def parse_sales(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    m = re.match(r"([\d.]+)\s*万", s)
    if m:
        try:
            return int(float(m.group(1)) * 10000)
        except ValueError:
            return None
    digits = re.sub(r"[^\d]", "", s)
    return int(digits) if digits else None


def cache_get(cache_key):
    try:
        hit = db.cache_get(cache_key)
    except Exception:
        return None
    if not hit:
        return None
    try:
        exp = datetime.fromisoformat(hit["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            return None
    except Exception:
        return None
    return hit["payload"]


def cache_set(cache_key, keyword, platform, payload):
    try:
        now = datetime.now(timezone.utc)
        db.cache_set(cache_key, keyword, platform, payload, now.isoformat(),
                     (now + timedelta(seconds=CACHE_TTL_SECONDS)).isoformat())
    except Exception:
        pass


class AffiliateTransport:
    """表单 POST 传输层：transport(url, params) -> (status, payload_dict)；测试注入。"""

    def __init__(self, transport=None, sleeper=None):
        self._transport = transport
        self._sleeper = sleeper or time.sleep

    def post_form(self, url, params, source_name):
        if os.environ.get("SHOPME_OFFLINE") == "1":
            raise ProviderUnavailable("offline", "SHOPME_OFFLINE=1，真实源已禁用（离线模式）")
        last_err = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                if self._transport is not None:
                    status, payload = self._transport(url, params)
                else:
                    with _lock:
                        with make_client(15) as c:
                            r = c.post(url, data=params)
                            try:
                                payload = r.json()
                            except Exception:
                                payload = {}
                            status = r.status_code
            except Exception as e:
                last_err = ProviderUnavailable("unreachable", f"{source_name} 网络错误: {type(e).__name__}: {e}")
                if attempt < MAX_RETRIES:
                    self._sleeper(BACKOFF[attempt])
                    continue
                raise last_err
            if status == 429 or status >= 500:
                last_err = ProviderUnavailable("unreachable", f"{source_name} HTTP {status}，退避重试后仍失败")
                if attempt < MAX_RETRIES:
                    self._sleeper(BACKOFF[attempt])
                    continue
                raise last_err
            if status != 200:
                raise ProviderUnavailable("unreachable", f"{source_name} HTTP {status}: {str(payload)[:200]}")
            return payload
