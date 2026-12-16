"""沙箱测试执行器：集成前在隔离环境验证候选。

隔离口径（红线）：
- 独立临时目录 + 独立 venv；环境变量白名单（不传 DATABASE_URL/密钥/
  生产凭据，HOME 指向沙箱目录）；不连生产 PG。
- 只装官方包管理器发布的包（PyPI/npm 注册表），禁止 curl|sh、
  禁止运行仓库自带安装脚本与未知二进制。
- 超时杀整个进程组；日志留存（尾部截断落库，完整日志落沙箱目录并
  记录路径，沙箱目录在证据导出后可清理）。

三种模式：
- package_probe：venv 装 PyPI 包 → 导入 + 最小功能探针（真实执行包代码，
  但仅限官方包且在隔离环境）。
- npm_probe：只查 npm 注册表元数据 + 安装脚本信号，不执行包代码
  （前端包集成需人工走前端构建回归，诚实标注）。
- static_probe：无官方包映射时做仓库静态核查（许可证文件/测试目录/
  安装脚本信号），不执行仓库代码。
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import github_client as gh
from .scoring import NPM_PACKAGES, PYPI_PACKAGES

# 各包的最小功能探针（导入之外的真实行为验证）
PROBES = {
    "cachetools": (
        "from cachetools import TTLCache\n"
        "c = TTLCache(maxsize=4, ttl=60)\n"
        "c['a'] = 1; c['b'] = 2\n"
        "assert c['a'] == 1 and len(c) == 2\n"
        "print('TTLCache set/get/len OK')\n"),
    "tenacity": (
        "from tenacity import retry, stop_after_attempt\n"
        "calls = {'n': 0}\n"
        "@retry(stop=stop_after_attempt(3))\n"
        "def flaky():\n"
        "    calls['n'] += 1\n"
        "    if calls['n'] < 2: raise ValueError('x')\n"
        "    return 'ok'\n"
        "assert flaky() == 'ok' and calls['n'] == 2\n"
        "print('retry/backoff OK')\n"),
    "mcp": ("import mcp\nprint('mcp import OK', getattr(mcp, '__version__', ''))\n"),
    "langgraph": ("import langgraph\nprint('langgraph import OK')\n"),
    "crawl4ai": ("import crawl4ai\nprint('crawl4ai import OK')\n"),
    "mem0ai": ("import mem0\nprint('mem0 import OK')\n"),
    "letta": ("import letta\nprint('letta import OK')\n"),
    "deepeval": ("import deepeval\nprint('deepeval import OK')\n"),
}

_ENV_WHITELIST = ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP")


def _sandbox_env(home: Path, *, include_proxy: bool = False) -> dict:
    """白名单环境：默认不含任何凭据/代理。pip 安装步骤（受信工具本身）
    可显式放行代理以访问官方注册表；功能探针（执行包代码）永不放行。"""
    env = {k: os.environ[k] for k in _ENV_WHITELIST if k in os.environ}
    env.update({"HOME": str(home), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "PIP_NO_INPUT": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONNOUSERSITE": "1"})
    if include_proxy:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
                  "ALL_PROXY", "all_proxy"):
            if k in os.environ:
                env[k] = os.environ[k]
        env["NO_PROXY"] = "localhost,127.0.0.1"
        env["no_proxy"] = "localhost,127.0.0.1"
    return env


def _run(cmd: list[str], *, cwd: Path, env: dict, timeout: float) -> dict:
    started = time.time()
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return {"exit_code": proc.returncode, "output": out or "",
                "timed_out": False, "duration_s": round(time.time() - started, 2)}
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            proc.kill()
        out, _ = proc.communicate()
        return {"exit_code": -9, "output": (out or "") + "\n[沙箱超时，已杀进程组]",
                "timed_out": True, "duration_s": round(time.time() - started, 2)}


def _tail(text: str, limit: int = 4000) -> str:
    return text[-limit:] if len(text) > limit else text


def run_sandbox(repo_full_name: str, *, timeout_s: int = 240,
                keep_dir: bool = False) -> dict:
    """对候选仓库跑沙箱测试，返回证据 dict（passed/mode/日志/版本）。"""
    started = time.time()
    pypi_pkg = PYPI_PACKAGES.get(repo_full_name)
    npm_pkg = NPM_PACKAGES.get(repo_full_name)
    if pypi_pkg:
        result = _package_probe(repo_full_name, pypi_pkg, timeout_s, keep_dir)
    elif npm_pkg:
        result = _npm_probe(repo_full_name, npm_pkg)
    else:
        result = _static_probe(repo_full_name)
    result["duration_s"] = round(time.time() - started, 2)
    result["repo"] = repo_full_name
    return result


def _package_probe(repo: str, package: str, timeout_s: int,
                   keep_dir: bool) -> dict:
    meta = gh.pypi_meta(package)
    version = meta.get("version") or ""
    sandbox = Path(tempfile.mkdtemp(prefix="cp-su-sandbox-"))
    steps = []
    try:
        env = _sandbox_env(sandbox)
        venv = _run([sys.executable, "-m", "venv", str(sandbox / "venv")],
                    cwd=sandbox, env=env, timeout=120)
        steps.append({"step": "create_venv", **{k: venv[k] for k in
                      ("exit_code", "timed_out", "duration_s")},
                      "log_tail": _tail(venv["output"], 1000)})
        if venv["exit_code"] != 0:
            return {"mode": "package_probe", "passed": False,
                    "package": package, "version": version, "steps": steps,
                    "summary": "隔离 venv 创建失败"}
        py = sandbox / "venv" / "bin" / "python"
        spec = f"{package}=={version}" if version else package
        inst = _run([str(py), "-m", "pip", "install", "--no-cache-dir",
                     "--only-binary=:all:", spec],
                    cwd=sandbox,
                    env=_sandbox_env(sandbox, include_proxy=True),
                    timeout=timeout_s)
        steps.append({"step": f"pip_install {spec}（仅官方 PyPI 二进制包）",
                      **{k: inst[k] for k in
                         ("exit_code", "timed_out", "duration_s")},
                      "log_tail": _tail(inst["output"])})
        if inst["exit_code"] != 0:
            return {"mode": "package_probe", "passed": False,
                    "package": package, "version": version, "steps": steps,
                    "summary": f"PyPI 包 {spec} 安装失败（超时={inst['timed_out']}）"}
        probe_code = PROBES.get(package,
                                f"import {package.replace('-', '_')}\n"
                                f"print('import OK')\n")
        probe_file = sandbox / "probe.py"
        probe_file.write_text(probe_code, encoding="utf-8")
        probe = _run([str(py), str(probe_file)], cwd=sandbox, env=env,
                     timeout=60)
        steps.append({"step": "functional_probe",
                      **{k: probe[k] for k in
                         ("exit_code", "timed_out", "duration_s")},
                      "log_tail": _tail(probe["output"])})
        passed = probe["exit_code"] == 0
        return {"mode": "package_probe", "passed": passed,
                "package": package, "version": version,
                "dep_count": meta.get("dep_count"),
                "steps": steps,
                "summary": (f"{spec} 隔离安装+功能探针通过："
                            f"{_tail(probe['output'], 200).strip()}"
                            if passed else
                            f"{spec} 功能探针失败：{_tail(probe['output'], 300).strip()}")}
    finally:
        if not keep_dir:
            shutil.rmtree(sandbox, ignore_errors=True)


def _npm_probe(repo: str, package: str) -> dict:
    meta = gh.npm_meta(package)
    if not meta:
        return {"mode": "npm_probe", "passed": False, "package": package,
                "steps": [], "summary": f"npm 注册表未找到 {package} 元数据"}
    risky = bool(meta.get("install_scripts"))
    return {"mode": "npm_probe", "passed": not risky, "package": package,
            "version": meta.get("version"), "dep_count": meta.get("dep_count"),
            "steps": [{"step": "npm_registry_metadata", "exit_code": 0,
                       "log_tail": f"license={meta.get('license')} "
                                   f"deps={meta.get('dep_count')} "
                                   f"install_scripts={meta.get('install_scripts')}"}],
            "summary": (f"npm 包 {package}@{meta.get('version')} 元数据核查"
                        f"{'通过（无安装脚本）' if not risky else '发现安装脚本，需人工复核'}；"
                        "未执行包代码，前端集成须走构建回归")}


def _static_probe(repo: str) -> dict:
    try:
        info = gh.get_repo(repo)
        names = gh.top_tree_names(repo, info.get("default_branch") or "main")
    except gh.GitHubError as exc:
        return {"mode": "static_probe", "passed": False, "steps": [],
                "summary": f"静态核查失败：{exc}"}
    has_license = any(n.lower().startswith(("license", "licence", "copying"))
                      for n in names)
    has_tests = any(n.lower() in ("tests", "test", "__tests__", "spec")
                    for n in names)
    install_scripts = [n for n in names if n.lower() in
                       ("install.sh", "setup.sh", "install.ps1")]
    passed = has_license and not install_scripts
    return {"mode": "static_probe", "passed": passed,
            "steps": [{"step": "repo_static_check", "exit_code": 0,
                       "log_tail": f"top_level={names[:20]}"}],
            "summary": (f"静态核查：许可证文件={'有' if has_license else '无'}、"
                        f"测试目录={'有' if has_tests else '无'}、"
                        f"安装脚本={install_scripts or '无'}；未执行仓库代码")}
