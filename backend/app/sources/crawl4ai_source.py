"""Crawl4AI 公开网页抽取源（数据拉取集成与真实性硬门线）。

借用决策（铁律核查，明细见 docs/borrow-list.md）：
- unclecode/crawl4ai（Apache-2.0，约 89k 星，活跃维护）：LLM 友好
  网页抓取/结构化抽取。本模块以 pip 依赖方式集成其
  AsyncWebCrawler + JsonCssExtractionStrategy 作数据抽取层，自研只
  写薄适配（URL 安全门/robots/限流/证据标注/落库缓存）。惰性导入：
  未装包或未配置（白名单/搜索模板）诚实 needs_config，不假成功。

数据红线（与既有 sources 口径一致）：
- 只抓公开免登录页面：域名须在 CRAWL4AI_ALLOWLIST_DOMAINS 白名单；
  私网/回环/保留地址一律拒绝（防 SSRF）；登录墙/验证码页面检出即
  拒绝（不绕过、不伪造登录态、不破验证码）。
- 尊重 robots.txt：抓取前查 can_fetch 与 Crawl-delay；robots 不可达
  （5xx/网络错误）按保守口径暂不抓取；404 视为无限制。
- 限流：同域名请求间隔 ≥ CRAWL4AI_MIN_INTERVAL_S（默认 2s）与
  robots Crawl-delay 取大；UA 明示 CommercePilot 身份，不伪装指纹。

真实性标注：每条抽取证据带 source_url、fetched_at、content_hash
（页面内容 sha256）、item_hash、抽取置信度与抽取方式标记
「网页抽取·待核验」，truth_tier=web_extracted。证据等级与硬门见
sources/evidence_truth.py：抽取证据单独不足以支撑 go 结论。
证据 payload 脱敏：source_url 去除敏感查询参数，页面摘录掩码
手机号/邮箱等个人信息，不落全页原文。

落库缓存：复用 cache_layer（product_cache 落库 + data_time 单飞 +
负缓存），与既有源同一模式。
"""
import asyncio
import hashlib
import os
import ipaddress
import json
import re
import socket
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

from .. import config
from .cache_layer import (cache_lookup, cache_store, key_lock, negcache_check,
                          negcache_record, stamp_from_cache)
from .domestic_price import DomesticPriceProvider, ProviderUnavailable
from .evidence_truth import TIER_WEB_EXTRACTED

SOURCE_ID = "crawl4ai-web"
EXTRACTION_METHOD = "网页抽取·待核验"
MAX_TEMPLATES = 3
ROBOTS_TTL_S = 3600

# 通用商品卡片结构化抽取 schema（crawl4ai JsonCssExtractionStrategy）。
# 选择器覆盖常见公开榜单/搜索/竞品列表页结构；命中率由抽取置信度
# 如实呈现，未命中时回退 markdown 文本抽取（置信度更低并明示）。
PRODUCT_SCHEMA = {
    "name": "commercepilot_public_products",
    "baseSelector": (".product, .goods, .item, .product-card, .goods-item, "
                     "li[class*='item'], div[class*='product'], div[class*='goods'], "
                     "article[class*='product'], .product_pod, [class*='product_pod'], "
                     "li[class*='product'], [class*='goods-card']"),
    "fields": [
        {"name": "title", "selector": "h3, h2, .title, .name, a[class*='title']",
         "type": "text"},
        {"name": "price_text", "selector": "[class*='price'], .price", "type": "text"},
        {"name": "url", "selector": "a", "type": "attribute", "attribute": "href"},
        {"name": "shop", "selector": "[class*='shop'], [class*='store'], .shop",
         "type": "text"},
    ],
}

_PRICE_RE = re.compile(r"(?:¥|￥|CNY|RMB)\s*([0-9][0-9,]*\.?[0-9]*)")
_PRICE_YUAN_RE = re.compile(r"([0-9][0-9,]*\.?[0-9]*)\s*元")
_MD_LINK_RE = re.compile(r"\[([^\]]{2,120})\]\((https?://[^)\s]+)\)")
_SENSITIVE_QUERY_KEYS = ("token", "key", "secret", "password", "passwd", "session",
                         "auth", "sign", "signature", "cookie", "access_token")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_LOGIN_PATH_SEGMENTS = {"login", "signin", "sign-in", "passport", "auth", "sso"}
_LOGIN_STRONG_MARKERS = ("登录后查看", "请登录后", "登录后可见", "login required",
                         "sign in to continue", "please log in")
_CAPTCHA_MARKERS = ("滑动验证", "人机验证", "请完成验证", "captcha",
                    "verify you are human", "are you a robot")


class Crawl4AIError(Exception):
    """抽取层拒绝/失败。reason_code: needs_config / blocked_url /
    robots_disallowed / login_wall / captcha_wall / unreachable / offline。"""

    def __init__(self, reason_code: str, message: str):
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def sanitize_url(url: str) -> str:
    """证据落库前脱敏：去除敏感查询参数（token/签名/会话类）与片段。"""
    try:
        p = urlparse(url or "")
    except ValueError:
        return ""
    keep = [(k, v) for k, v in parse_qsl(p.query)
            if not any(s in k.lower() for s in _SENSITIVE_QUERY_KEYS)]
    return urlunparse((p.scheme, p.netloc, p.path, "", urlencode(keep), ""))


def redact_text(text: str, limit: int = 300) -> str:
    """页面摘录脱敏：掩码手机号/邮箱，截断长度（不落全页原文）。"""
    out = _PHONE_RE.sub("1**********", str(text or ""))
    out = _EMAIL_RE.sub("***@***", out)
    return out[:limit]


def parse_price(text):
    """从价格文案解析 CNY 金额；解析不到返回 None（不编造）。"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if text > 0 else None
    s = str(text).replace(",", "")
    m = _PRICE_RE.search(s) or _PRICE_YUAN_RE.search(s)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return v if v > 0 else None


# ---------------------------------------------------------------- URL 安全门

def _host_is_private_literal(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not ip.is_global


def validate_public_url(url: str) -> str:
    """公开页面 URL 安全门：http/https + 白名单域名 + 非私网字面地址。"""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise Crawl4AIError("blocked_url", f"仅允许 http/https URL，got: {url!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise Crawl4AIError("blocked_url", f"URL 缺少域名：{url!r}")
    if host in ("localhost",) or host.endswith(".local") or _host_is_private_literal(host):
        raise Crawl4AIError("blocked_url",
                            f"域名 {host} 为回环/私网/保留地址，拒绝抓取（防 SSRF）")
    allow = config.crawl4ai_allowlist()
    if not allow:
        raise Crawl4AIError("needs_config",
                            "CRAWL4AI_ALLOWLIST_DOMAINS 未配置：抽取层未就绪")
    if not any(host == d or host.endswith("." + d) for d in allow):
        raise Crawl4AIError("blocked_url",
                            f"域名 {host} 不在可抓取白名单内（白名单：{', '.join(allow)}），拒绝抓取")
    return url


def _check_dns_public(host: str, resolver=None) -> None:
    """真实抓取前 DNS 复核：解析结果须全部为全球可路由地址（防 DNS 重绑定）。"""
    resolve = resolver or (lambda h: socket.getaddrinfo(h, None))
    try:
        infos = resolve(host)
    except Exception as e:
        raise Crawl4AIError("unreachable", f"域名 {host} 解析失败：{type(e).__name__}: {e}")
    # 2026-12-17 实测：fake-IP 代理 DNS 环境（198.18.0.0/15）下本地
    # 解析全为代理假 IP，真实解析在代理侧完成，本地复核无意义且误杀
    # 全部公开域名。仅当配置了 HTTPS_PROXY 且解析结果全部落在
    # 198.18.0.0/15 时跳过本复核（白名单+字面地址门仍生效，抓取经
    # 代理出网）；无代理环境保持原复核强度。
    ips = []
    for info in infos or []:
        sockaddr = info[4] if len(info) > 4 else None
        ip = sockaddr[0] if sockaddr else None
        if ip:
            ips.append(str(ip))
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    fake_ip_net = ipaddress.ip_network("198.18.0.0/15")
    if proxy and ips and all(
            ipaddress.ip_address(i) in fake_ip_net for i in ips
            if ":" not in i):
        return
    for ip in ips:
        if _host_is_private_literal(ip):
            raise Crawl4AIError("blocked_url",
                                f"域名 {host} 解析到私网/保留地址 {ip}，拒绝抓取（防 SSRF）")


def _detect_wall(final_url: str, text: str, items_found: bool):
    """登录墙/验证码检出即拒绝（只检出并拒绝，绝不绕过）。

    页面含「登录」入口链接属正常公开页形态：仅当抽取无结果且命中
    强标记（登录后查看类文案 / 跳转登录路径 / 验证码文案）才拒绝。
    """
    if items_found:
        return
    parsed = urlparse(final_url or "")
    segments = {s.lower() for s in parsed.path.split("/") if s}
    hay = (text or "").lower()
    if segments & _LOGIN_PATH_SEGMENTS or any(m in hay for m in _LOGIN_STRONG_MARKERS):
        raise Crawl4AIError("login_wall",
                            "页面疑似登录墙（公开免登录路线不可用），不绕过、不伪造登录态")
    if any(m in hay for m in _CAPTCHA_MARKERS):
        raise Crawl4AIError("captcha_wall",
                            "页面疑似验证码/人机验证墙，公开路线不可用，不破解验证码")


# ---------------------------------------------------------------- 抽取（纯函数）

def _confidence(title, price, url, structured: bool) -> float:
    """抽取置信度（确定性规则）：结构化命中 > 文本回退；字段越全越高。"""
    if structured:
        if title and price is not None and url:
            return 0.8
        if title and price is not None:
            return 0.65
        if title:
            return 0.4
        return 0.2
    if title and price is not None:
        return 0.45
    return 0.3


def _item_from_fields(title, price, item_url, shop, source_url, fetched_at,
                      page_hash, structured, excerpt=""):
    title = redact_text(str(title or "").strip(), 160)
    if not title:
        return None
    item_url = sanitize_url(item_url or "") or sanitize_url(source_url)
    conf = _confidence(title, price, item_url if item_url != sanitize_url(source_url) else "",
                       structured)
    item_hash = content_hash(f"{page_hash}|{title}|{price}|{item_url}")[:16]
    extraction = {
        "source_url": sanitize_url(source_url),
        "fetched_at": fetched_at,
        "content_hash": page_hash,
        "item_hash": item_hash,
        "extraction_confidence": conf,
        "extraction_method": EXTRACTION_METHOD,
        "extractor": ("crawl4ai:JsonCssExtractionStrategy" if structured
                      else "crawl4ai:markdown_fallback"),
        "truth_tier": TIER_WEB_EXTRACTED,
        "evidence_excerpt": redact_text(excerpt or title),
    }
    return {
        "product_id": f"c4-{item_hash}",
        "title": title,
        "price_cny": price,
        "currency": "CNY" if price is not None else None,
        "platform": (urlparse(source_url).hostname or "web"),
        "url": item_url,
        "sales": None, "shop": (str(shop).strip()[:40] or None) if shop else None,
        "fetched_at": fetched_at, "is_demo": False,
        "price_note": (f"{EXTRACTION_METHOD}（crawl4ai 结构化抽取，置信度 {conf}，"
                       "未经 API 直连交叉核验）" if structured else
                       f"{EXTRACTION_METHOD}（crawl4ai 文本回退抽取，置信度 {conf}，"
                       "未经 API 直连交叉核验）"),
        "source": SOURCE_ID,
        "truth_tier": TIER_WEB_EXTRACTED,
        "truth_tier_label": "网页抽取·待核验",
        "extraction": extraction,
        "content_hash": page_hash,
    }


def extract_items_from_payload(payload: dict, source_url: str, fetched_at: str = None) -> list:
    """抓取 payload → 标准化商品条目（结构化优先，markdown 回退）。

    payload: {html, markdown, extracted(list|None), final_url, status_code}
    纯函数：不发网络请求，测试以 fake fetcher 注入 payload 覆盖。
    """
    fetched_at = fetched_at or _now_iso()
    markdown = payload.get("markdown") or ""
    html = payload.get("html") or ""
    page_hash = content_hash(markdown or html)
    items = []
    extracted = payload.get("extracted")
    if isinstance(extracted, str) and extracted.strip():
        try:
            extracted = json.loads(extracted)
        except ValueError:
            extracted = None
    if isinstance(extracted, list):
        for row in extracted:
            if not isinstance(row, dict):
                continue
            price = parse_price(row.get("price_text") or row.get("price"))
            item = _item_from_fields(row.get("title"), price, row.get("url"),
                                     row.get("shop"), source_url, fetched_at,
                                     page_hash, structured=True,
                                     excerpt=row.get("title") or "")
            if item:
                items.append(item)
    if not items and markdown:
        items = _extract_from_markdown(markdown, source_url, fetched_at, page_hash)
    # 去重：同标题+同价视为同一商品
    seen, out = set(), []
    for it in items:
        key = (it["title"], it["price_cny"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def _extract_from_markdown(markdown: str, source_url: str, fetched_at: str,
                           page_hash: str) -> list:
    items = []
    links = {m.group(1).strip(): m.group(2) for m in _MD_LINK_RE.finditer(markdown)}
    prev_title = ""
    for raw_line in markdown.splitlines():
        line = raw_line.strip().lstrip("#-*• ").strip()
        if not line:
            continue
        price = parse_price(line)
        title = _PRICE_RE.sub("", _PRICE_YUAN_RE.sub("", line)).strip(" ：:，,|")
        title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", title).strip()
        if price is not None and len(title) >= 4:
            url = links.get(title, "")
            item = _item_from_fields(title, price, url, None, source_url,
                                     fetched_at, page_hash, structured=False,
                                     excerpt=line)
            if item:
                items.append(item)
            prev_title = ""
        elif price is not None and prev_title:
            item = _item_from_fields(prev_title, price, links.get(prev_title, ""),
                                     None, source_url, fetched_at, page_hash,
                                     structured=False, excerpt=line)
            if item:
                items.append(item)
            prev_title = ""
        elif len(line) >= 4 and not line.startswith(("http", "!", "[")):
            prev_title = title[:80] if len(title) >= 4 else prev_title
    return items


# ---------------------------------------------------------------- crawl4ai 真实抓取（惰性导入）

def package_available() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("crawl4ai") is not None
    except (ImportError, ValueError):
        # sys.modules 注入 None 等 import 失败形态：find_spec 抛错即视为未安装
        return False


def _run_async(coro_factory):
    """同步上下文运行协程：已有事件循环时转线程执行，避免嵌套 loop 错误。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_factory())).result()


def _crawl4ai_fetch(url: str) -> dict:
    """crawl4ai 真实抓取（惰性导入；缺包抛 needs_config，不假成功）。"""
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
        from crawl4ai.extraction_strategy import JsonCssExtractionStrategy
    except Exception as e:
        raise Crawl4AIError(
            "needs_config",
            f"crawl4ai 未安装：{e}（pip install crawl4ai 后执行 crawl4ai-setup）")

    async def _run():
        # 2026-12-17 实测：本机出口需经 HTTPS_PROXY，Chromium 直连
        # ERR_TUNNEL_CONNECTION_FAILED；显式传 proxy_config（凭据从
        # env 解析，不落日志）。无代理 env 时直连（用户 Mac 场景）。
        proxy_config = None
        # CRAWL4AI_PROXY_URL 可覆盖：Chromium 对带鉴权代理的隧道在
        # 部分出口环境失败时，指向本地链式代理（无鉴权→上游鉴权）。
        proxy_url = (os.environ.get("CRAWL4AI_PROXY_URL")
                     or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"))
        if proxy_url:
            from urllib.parse import urlparse, unquote
            from crawl4ai import ProxyConfig
            u = urlparse(proxy_url)
            # 2026-12-17 实测：代理主机名仅解析到 IPv6 时 Chromium
            # 隧道失败（ERR_TUNNEL_CONNECTION_FAILED）；优先 IPv4，
            # 仅 IPv6 时用括号字面地址。
            server_host = u.hostname
            try:
                infos = socket.getaddrinfo(u.hostname, u.port, proto=socket.IPPROTO_TCP)
                v4 = [i[4][0] for i in infos if i[0] == socket.AF_INET]
                v6 = [i[4][0] for i in infos if i[0] == socket.AF_INET6]
                if v4:
                    server_host = v4[0]
                elif v6:
                    server_host = f"[{v6[0]}]"
            except Exception:
                pass
            proxy_config = ProxyConfig(
                server=f"{u.scheme}://{server_host}:{u.port}",
                username=unquote(u.username) if u.username else None,
                password=unquote(u.password) if u.password else None)
        browser_config = BrowserConfig(
            headless=True, user_agent=config.crawl4ai_user_agent(), verbose=False,
            proxy_config=proxy_config)
        run_config = CrawlerRunConfig(
            extraction_strategy=JsonCssExtractionStrategy(PRODUCT_SCHEMA),
            cache_mode=CacheMode.BYPASS,  # 缓存由本项目 cache_layer 统一管理
            page_timeout=int(config.crawl4ai_timeout_s() * 1000))
        async with AsyncWebCrawler(config=browser_config) as crawler:
            return await crawler.arun(url=url, config=run_config)

    result = _run_async(_run)
    if not getattr(result, "success", False):
        raise Crawl4AIError("unreachable",
                            f"crawl4ai 抓取失败：{getattr(result, 'error_message', '') or '未知错误'}")
    md = getattr(result, "markdown", "") or ""
    markdown = getattr(md, "raw_markdown", None) or str(md)
    extracted = getattr(result, "extracted_content", None)
    if isinstance(extracted, str) and extracted.strip():
        try:
            extracted = json.loads(extracted)
        except ValueError:
            extracted = None
    return {"html": getattr(result, "html", "") or "", "markdown": markdown,
            "extracted": extracted,
            "final_url": getattr(result, "url", "") or url,
            "status_code": getattr(result, "status_code", None)}


def static_status() -> dict:
    """注册表静态状态（不发网络请求）。"""
    st = config.crawl4ai_status()
    if st["configured"]:
        detail = ("crawl4ai 已就绪（白名单：" + ", ".join(st["allowlist"]) + "）；"
                  + ("搜索模板已配置" if st["search_configured"]
                     else "搜索模板未配置（CRAWL4AI_SEARCH_URL_TEMPLATES），"
                          "关键词搜索 needs_config，单页抽取可用")
                  + "；证据为网页抽取·待核验，单独不支撑 go")
        return {"status": "available", "detail": detail}
    return {"status": "needs_config",
            "detail": "crawl4ai 抽取层未就绪：" + "；".join(st["missing"])
                      + "。配置后可抓白名单内公开免登录页面（尊重 robots/限流）"}


# ---------------------------------------------------------------- Provider

class Crawl4AIProvider(DomesticPriceProvider):
    """公开页面抽取 provider：search 走搜索页模板，detail/extract_page 走单页。

    fetcher/robots_fetcher/sleeper/clock/resolver 均可注入（测试 fake；
    生产默认 crawl4ai 真实抓取 + httpx robots + 真实 DNS 复核）。
    """

    name = SOURCE_ID
    supported_platforms = ["web"]

    def __init__(self, fetcher=None, robots_fetcher=None, sleeper=None,
                 clock=None, resolver=None):
        self._fetcher = fetcher
        self._robots_fetcher = robots_fetcher
        self._sleeper = sleeper or time.sleep
        self._clock = clock or time.monotonic
        self._resolver = resolver
        self._lock = threading.Lock()
        self._last_fetch_at = {}   # host -> monotonic ts
        self._robots_cache = {}    # host -> (parser|None, fetched_monotonic, delay)

    # ---------- 就绪门 ----------
    def _ensure_ready(self):
        if not config.crawl4ai_enabled():
            raise Crawl4AIError("needs_config", "CRAWL4AI_ENABLED=0：抽取层已禁用")
        if self._fetcher is None and not package_available():
            raise Crawl4AIError(
                "needs_config",
                "crawl4ai 未安装（pip install crawl4ai 后执行 crawl4ai-setup），抽取源未就绪")
        if not config.crawl4ai_allowlist():
            raise Crawl4AIError("needs_config",
                                "CRAWL4AI_ALLOWLIST_DOMAINS 未配置：抽取层未就绪")

    # ---------- robots ----------
    def _fetch_robots_text(self, scheme, host):
        url = f"{scheme}://{host}/robots.txt"
        if self._robots_fetcher is not None:
            return self._robots_fetcher(url)
        from .public_sources import make_client
        with make_client(10) as c:
            r = c.get(url, headers={"User-Agent": config.crawl4ai_user_agent()})
            if r.status_code in (404, 410):
                return ""  # 无 robots 文件：RFC9309 口径无限制
            if r.status_code >= 500:
                raise Crawl4AIError("robots_disallowed",
                                    f"robots.txt 返回 {r.status_code}，按保守口径暂不抓取 {host}")
            if r.status_code != 200:
                return ""
            return r.text

    def _robots_gate(self, url) -> float:
        """robots 校验，返回该域名要求的最小间隔（秒）。"""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        now = self._clock()
        with self._lock:
            cached = self._robots_cache.get(host)
        if cached and now - cached[1] < ROBOTS_TTL_S:
            parser, delay = cached[0], cached[2]
        else:
            try:
                text = self._fetch_robots_text(parsed.scheme or "https", host)
            except Crawl4AIError:
                raise
            except Exception as e:
                raise Crawl4AIError("robots_disallowed",
                                    f"robots.txt 不可达（{type(e).__name__}），按保守口径暂不抓取 {host}")
            parser = RobotFileParser()
            parser.parse((text or "").splitlines())
            try:
                delay = parser.crawl_delay(config.crawl4ai_user_agent()) or 0
            except Exception:
                delay = 0
            with self._lock:
                self._robots_cache[host] = (parser, now, float(delay))
        if not parser.can_fetch(config.crawl4ai_user_agent(), url):
            raise Crawl4AIError("robots_disallowed",
                                f"robots.txt 禁止抓取 {url}，尊重站点规则不抓取")
        return max(config.crawl4ai_min_interval_s(), float(delay))

    def _rate_limit(self, host, min_interval):
        with self._lock:
            last = self._last_fetch_at.get(host, 0.0)
            wait = min_interval - (self._clock() - last)
            if wait > 0:
                self._sleeper(wait)
            self._last_fetch_at[host] = self._clock()

    # ---------- 单页抽取 ----------
    def extract_page(self, url: str, force_refresh: bool = False) -> dict:
        """抽取单个公开页面 → {items, source_url, fetched_at, data_time,
        content_hash, from_cache}。拒绝/失败抛 Crawl4AIError。"""
        self._ensure_ready()
        validate_public_url(url)
        cache_key = f"crawl4ai-page|{content_hash(url)[:24]}"
        if not force_refresh:
            hit = cache_lookup(cache_key)
            if hit is not None:
                payload, data_time = hit
                return {"items": stamp_from_cache(payload.get("items") or [], data_time),
                        "source_url": sanitize_url(url), "fetched_at": data_time,
                        "data_time": data_time,
                        "content_hash": payload.get("content_hash", ""),
                        "from_cache": True}
        with key_lock(cache_key):  # 单飞：同页并发只抓一次
            if not force_refresh:
                hit = cache_lookup(cache_key)
                if hit is not None:
                    payload, data_time = hit
                    return {"items": stamp_from_cache(payload.get("items") or [], data_time),
                            "source_url": sanitize_url(url), "fetched_at": data_time,
                            "data_time": data_time,
                            "content_hash": payload.get("content_hash", ""),
                            "from_cache": True}
                negcache_check(self.name, cache_key, "web")
            try:
                return self._extract_live(url, cache_key)
            except Crawl4AIError as e:
                if e.reason_code == "unreachable":
                    negcache_record(self.name, cache_key, "web", e.message)
                raise

    def _extract_live(self, url, cache_key):
        host = (urlparse(url).hostname or "").lower()
        if self._fetcher is None:
            _check_dns_public(host, resolver=self._resolver)
        interval = self._robots_gate(url)
        self._rate_limit(host, interval)
        fetcher = self._fetcher or _crawl4ai_fetch
        try:
            payload = fetcher(url)
        except Crawl4AIError:
            raise
        except Exception as e:
            raise Crawl4AIError("unreachable", f"页面抓取失败：{type(e).__name__}: {e}")
        if not isinstance(payload, dict):
            raise Crawl4AIError("unreachable", "抓取返回非结构化结果")
        fetched_at = _now_iso()
        final_url = payload.get("final_url") or url
        # 重定向落点仍须在白名单内（防开放重定向跳出公开域）
        if final_url != url:
            validate_public_url(final_url)
        items = extract_items_from_payload(payload, final_url, fetched_at)
        _detect_wall(final_url, (payload.get("markdown") or "") + (payload.get("html") or ""),
                     bool(items))
        page_hash = content_hash(payload.get("markdown") or payload.get("html") or "")
        data_time = cache_store(
            cache_key, cache_key, "web",
            {"items": items, "content_hash": page_hash,
             "source_url": sanitize_url(final_url)},
            config.crawl4ai_cache_ttl_s(), fetched_at=fetched_at)
        return {"items": items, "source_url": sanitize_url(final_url),
                "fetched_at": fetched_at, "data_time": data_time,
                "content_hash": page_hash, "from_cache": False}

    def extract_pages(self, urls, force_refresh: bool = False) -> dict:
        """批量抽取（竞品/榜单页集合）：逐页独立成败，不因一页失败丢弃全部。"""
        items, errors, pages = [], [], []
        for url in urls or []:
            try:
                out = self.extract_page(url, force_refresh=force_refresh)
                items.extend(out["items"])
                pages.append({"source_url": out["source_url"],
                              "content_hash": out["content_hash"],
                              "data_time": out["data_time"],
                              "items": len(out["items"]),
                              "from_cache": out["from_cache"]})
            except Crawl4AIError as e:
                errors.append({"url": sanitize_url(url), "reason_code": e.reason_code,
                               "message": e.message})
        return {"items": items, "pages": pages, "errors": errors}

    # ---------- DomesticPriceProvider 接口 ----------
    def search(self, keyword: str, platform: str = None, limit: int = 20,
               force_refresh: bool = False) -> list:
        if platform not in (None, "web"):
            raise ProviderUnavailable(
                "unsupported_platform",
                f"Crawl4AI 抽取为公开网页源，不按平台 {platform} 定向（platform=web/None 可用）")
        templates = [t for t in config.crawl4ai_search_templates()
                     if "{keyword}" in t][:MAX_TEMPLATES]
        try:
            self._ensure_ready()
            if not templates:
                raise Crawl4AIError(
                    "needs_config",
                    "CRAWL4AI_SEARCH_URL_TEMPLATES 未配置：关键词搜索未就绪"
                    "（单页抽取 extract_page 可用）")
            cache_key = f"crawl4ai-web|{keyword}|web"
            if not force_refresh:
                hit = cache_lookup(cache_key)
                if hit is not None:
                    payload, data_time = hit
                    return stamp_from_cache(payload, data_time)[:limit]
            with key_lock(cache_key):
                if not force_refresh:
                    hit = cache_lookup(cache_key)
                    if hit is not None:
                        payload, data_time = hit
                        return stamp_from_cache(payload, data_time)[:limit]
                    negcache_check(self.name, keyword, platform)
                urls = [t.replace("{keyword}", quote(keyword)) for t in templates]
                out = self.extract_pages(urls, force_refresh=force_refresh)
                items = out["items"]
                if not items:
                    first = out["errors"][0] if out["errors"] else None
                    if first:
                        raise Crawl4AIError(first["reason_code"], first["message"])
                    raise Crawl4AIError("unreachable",
                                        "搜索页抽取 0 条（页面结构未命中或无结果），不编造样本")
                cache_store(cache_key, keyword, "web", items,
                            config.crawl4ai_cache_ttl_s())
                return items[:limit]
        except Crawl4AIError as e:
            raise ProviderUnavailable(e.reason_code, e.message)

    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        if not url:
            raise ProviderUnavailable("unsupported_platform",
                                      "Crawl4AI 详情需提供公开商品页 URL")
        try:
            out = self.extract_page(url)
        except Crawl4AIError as e:
            raise ProviderUnavailable(e.reason_code, e.message)
        if not out["items"]:
            raise ProviderUnavailable("unreachable", "详情页抽取 0 条，不编造详情")
        item = dict(out["items"][0])
        item.update({"description": item["extraction"].get("evidence_excerpt", ""),
                     "skus": [], "reviews": [], "reviews_available": False})
        return item

    def health(self) -> dict:
        st = static_status()
        status = "ok" if st["status"] == "available" else "needs_config"
        return {"status": status, "detail": st["detail"],
                "truth_tier": TIER_WEB_EXTRACTED}
