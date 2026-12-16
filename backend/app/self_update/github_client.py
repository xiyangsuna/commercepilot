"""GitHub 只读侦察客户端（公开 API，限流内）。

只读：search/repositories、repos 元数据、git tree 顶层清单、PyPI/npm
包元数据。绝不执行仓库代码。结果短 TTL 缓存（cachetools 集成后走
TTLCache，未集成时回退进程内字典——集成提案的真实落点即此处）。
"""
from __future__ import annotations

import os
import time

import httpx

API = "https://api.github.com"
_TIMEOUT = 20.0

try:  # self-update 集成落点：cachetools TTLCache（tkem/cachetools, MIT）
    from cachetools import TTLCache

    _cache = TTLCache(maxsize=256, ttl=600)
    CACHE_BACKEND = "cachetools.TTLCache"
except Exception:  # 未集成时诚实回退
    _cache = {}
    CACHE_BACKEND = "dict-fallback"


class GitHubError(RuntimeError):
    pass


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json",
         "User-Agent": "CommercePilot-SelfUpdate-Scout"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _client() -> httpx.Client:
    """显式代理客户端（与 sources.public_sources.make_client 同口径）：
    NO_PROXY 含 [::1] 条目会让 httpx 环境代理解析报错，故
    trust_env=False + 手工取代理；系统 CA 含 egress 代理 MITM 证书。"""
    import ssl
    from pathlib import Path
    proxy = (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
             or os.environ.get("ALL_PROXY") or os.environ.get("all_proxy"))
    ca = os.environ.get("SSL_CERT_FILE") or "/etc/ssl/certs/ca-certificates.crt"
    verify = ssl.create_default_context(cafile=ca) if Path(ca).exists() else True
    return httpx.Client(proxy=proxy, trust_env=False, timeout=_TIMEOUT,
                        follow_redirects=True, verify=verify)


def _get(path: str, params: dict | None = None) -> dict:
    key = f"{path}?{sorted((params or {}).items())}"
    hit = _cache.get(key) if isinstance(_cache, dict) else _cache.get(key)
    if hit is not None:
        return hit
    try:
        with _client() as client:
            resp = client.get(f"{API}{path}", params=params,
                              headers=_headers())
    except Exception as exc:
        raise GitHubError(f"GitHub 请求失败：{exc}") from exc
    if resp.status_code == 403 and "rate limit" in resp.text.lower():
        raise GitHubError("GitHub API 限流（未认证 60 次/小时），稍后重试或配置 GITHUB_TOKEN")
    if resp.status_code >= 400:
        raise GitHubError(f"GitHub API {resp.status_code}：{path}")
    data = resp.json()
    try:
        _cache[key] = data
    except Exception:
        pass
    return data


def normalize_repo(raw: dict) -> dict:
    lic = raw.get("license") or {}
    return {
        "full_name": raw.get("full_name") or "",
        "description": raw.get("description") or "",
        "html_url": raw.get("html_url") or "",
        "stars": raw.get("stargazers_count") or 0,
        "forks": raw.get("forks_count") or 0,
        "open_issues": raw.get("open_issues_count") or 0,
        "license_spdx": lic.get("spdx_id") or "",
        "pushed_at": raw.get("pushed_at") or "",
        "created_at": raw.get("created_at") or "",
        "language": raw.get("language") or "",
        "topics": raw.get("topics") or [],
        "archived": bool(raw.get("archived")),
        "fork": bool(raw.get("fork")),
        "owner_type": (raw.get("owner") or {}).get("type") or "",
        "default_branch": raw.get("default_branch") or "main",
    }


def search_repos(query: str, per_page: int = 5) -> list[dict]:
    data = _get("/search/repositories",
                {"q": query, "sort": "stars", "order": "desc",
                 "per_page": per_page})
    return [normalize_repo(r) for r in data.get("items", [])]


def get_repo(full_name: str) -> dict:
    return normalize_repo(_get(f"/repos/{full_name}"))


def top_tree_names(full_name: str, branch: str = "main") -> list[str]:
    """仓库顶层文件清单（只读，用于安装脚本/许可证文件信号）。"""
    try:
        data = _get(f"/repos/{full_name}/git/trees/{branch}",
                    {"recursive": "0"})
    except GitHubError:
        return []
    return [t.get("path", "") for t in data.get("tree", [])]


def pypi_meta(package: str) -> dict:
    try:
        with _client() as client:
            resp = client.get(f"https://pypi.org/pypi/{package}/json")
        if resp.status_code >= 400:
            return {}
        info = resp.json().get("info", {})
        return {"name": info.get("name"), "version": info.get("version"),
                "license": info.get("license"),
                "requires_dist": info.get("requires_dist") or [],
                "dep_count": len(info.get("requires_dist") or []),
                "summary": info.get("summary")}
    except Exception:
        return {}


def npm_meta(package: str) -> dict:
    try:
        with _client() as client:
            resp = client.get(f"https://registry.npmjs.org/{package}/latest")
        if resp.status_code >= 400:
            return {}
        d = resp.json()
        scripts = d.get("scripts") or {}
        return {"name": d.get("name"), "version": d.get("version"),
                "license": d.get("license"),
                "dep_count": len(d.get("dependencies") or {}),
                "install_scripts": [k for k in scripts
                                    if k in ("preinstall", "install",
                                             "postinstall")]}
    except Exception:
        return {}


def rate_limit() -> dict:
    try:
        return _get("/rate_limit").get("rate", {})
    except Exception:
        return {}
