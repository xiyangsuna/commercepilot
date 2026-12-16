"""集成执行器：审批后集成 → 回归 → 失败自动回滚。

集成动作（按提案模式）：
- package(PyPI)：requirements.txt 登记锁定版本（带 self-update 标记行）+
  当前解释器 pip install 官方包 + 借用清单写入标记块。
- package(npm)：package.json 由前端构建流程处理，本执行器只登记借用
  清单与集成记录（真实 npm 安装由前端线执行，诚实标注）。
- pattern：只登记借用清单模式条目（代码适配由开发线落地）。
回归：子进程跑 pytest 相关子集（test_self_update + test_health_ready），
超时/失败 → 自动回滚（移除依赖行+借用块，状态 rolled_back）。
审批门：integrate() 只接受 status=approved 的提案。
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import proposals as prop_mod
from . import store

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
REPO_DIR = BACKEND_DIR.parent
REQUIREMENTS = BACKEND_DIR / "requirements.txt"
BORROW_LIST = REPO_DIR / "docs" / "borrow-list.md"
REGRESSION_TESTS = ["tests/test_self_update.py", "tests/test_health_ready.py"]
REGRESSION_TIMEOUT_S = 600


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _marker(pid: str) -> str:
    return f"self-update:{pid}"


def _add_requirement(package: str, version: str, pid: str) -> str:
    line = f"{package}=={version}  # {_marker(pid)}" if version else \
        f"{package}  # {_marker(pid)}"
    text = REQUIREMENTS.read_text(encoding="utf-8") if REQUIREMENTS.exists() else ""
    if _marker(pid) in text:
        return line
    if not text.endswith("\n"):
        text += "\n"
    text += (f"# 自我更新集成（线 B 流水线，提案 {pid}）：官方 PyPI 包，"
             f"回滚即删除本行\n{line}\n")
    REQUIREMENTS.write_text(text, encoding="utf-8")
    return line


def _remove_requirement(pid: str) -> None:
    if not REQUIREMENTS.exists():
        return
    lines = REQUIREMENTS.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [ln for ln in lines if _marker(pid) not in ln
            and f"提案 {pid}" not in ln]
    REQUIREMENTS.write_text("".join(kept), encoding="utf-8")


def _borrow_block(proposal: dict, version: str) -> str:
    card = proposal.get("card") or {}
    pid = proposal["id"]
    return (f"\n<!-- {_marker(pid)} -->\n"
            f"| 自我更新·{card.get('category_label', '')} | "
            f"{proposal['repo_full_name']} | "
            f"{(card.get('cost_risk') or {}).get('license', '')} | "
            f"{'包依赖 ' + (card.get('integration') or {}).get('package', '') + ' ' + version if (card.get('integration') or {}).get('mode') == 'package' else '模式借鉴（薄适配）'} | "
            f"自我更新流水线提案 {pid}，沙箱证据见管理端「自我更新」 |\n"
            f"<!-- /{_marker(pid)} -->\n")


def _add_borrow_entry(proposal: dict, version: str) -> str:
    pid = proposal["id"]
    if not BORROW_LIST.exists():
        return ""
    text = BORROW_LIST.read_text(encoding="utf-8")
    if _marker(pid) in text:
        return f"docs/borrow-list.md#{_marker(pid)}"
    header = "\n## 自我更新流水线集成（线 B）\n"
    if "## 自我更新流水线集成" not in text:
        text += header + "\n| 层 | 采用项目 | 许可证 | 集成方式 | 明细 |\n|---|---|---|---|---|\n"
    text += _borrow_block(proposal, version)
    BORROW_LIST.write_text(text, encoding="utf-8")
    return f"docs/borrow-list.md#{_marker(pid)}"


def _remove_borrow_entry(pid: str) -> None:
    if not BORROW_LIST.exists():
        return
    text = BORROW_LIST.read_text(encoding="utf-8")
    text = re.sub(rf"\n<!-- {_marker(pid)} -->.*?<!-- /{_marker(pid)} -->\n",
                  "\n", text, flags=re.S)
    BORROW_LIST.write_text(text, encoding="utf-8")


def run_regression(tests: list | None = None,
                   timeout_s: int = REGRESSION_TIMEOUT_S) -> dict:
    started = time.time()
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
           *(tests or REGRESSION_TESTS)]
    try:
        proc = subprocess.run(cmd, cwd=str(BACKEND_DIR), capture_output=True,
                              text=True, timeout=timeout_s)
        tail = (proc.stdout + proc.stderr)[-3000:]
        passed = proc.returncode == 0
        return {"passed": passed, "exit_code": proc.returncode,
                "tests": tests or REGRESSION_TESTS,
                "duration_s": round(time.time() - started, 2),
                "output_tail": tail}
    except subprocess.TimeoutExpired:
        return {"passed": False, "exit_code": -9, "tests": tests or REGRESSION_TESTS,
                "duration_s": round(time.time() - started, 2),
                "output_tail": "回归超时"}
    except Exception as exc:
        return {"passed": False, "exit_code": -1,
                "tests": tests or REGRESSION_TESTS,
                "duration_s": round(time.time() - started, 2),
                "output_tail": f"回归执行异常：{exc}"}


def integrate(proposal_id: str, actor: str, *,
              regression_runner=run_regression,
              pip_install: bool = True) -> dict:
    """审批后集成。未审批（非 approved）直接拒绝——审批门硬约束。"""
    proposal = store.get_proposal(proposal_id)
    if not proposal:
        raise ValueError("提案不存在")
    if proposal["status"] != "approved":
        raise ValueError(f"审批门：提案状态为 {proposal['status']}，"
                         "未审批不得集成")
    sandbox = proposal.get("sandbox") or {}
    if not sandbox.get("passed"):
        raise ValueError("沙箱测试未通过，不得集成")
    card = proposal.get("card") or {}
    integ = card.get("integration") or {}
    mode = integ.get("mode", "pattern")
    package = integ.get("package", "")
    version = sandbox.get("version") or ""
    prop_mod.transition(proposal, "integrating")
    detail = {"actor": actor, "steps": []}
    iid = store.create_integration(proposal_id, proposal["repo_full_name"],
                                   mode, version, "", detail)
    try:
        if mode == "package" and package and not package.startswith("@") \
                and "/" not in package:
            line = _add_requirement(package, version, proposal_id)
            detail["steps"].append(f"requirements 登记：{line}")
            if pip_install:
                spec = f"{package}=={version}" if version else package
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--no-cache-dir",
                     "--only-binary=:all:", spec],
                    capture_output=True, text=True, timeout=300)
                detail["steps"].append(
                    f"pip install {spec} exit={proc.returncode}")
                if proc.returncode != 0:
                    raise RuntimeError(f"pip install 失败：{proc.stderr[-500:]}")
        elif mode == "package":
            detail["steps"].append(
                f"npm 包 {package}：依赖登记由前端构建流程执行，"
                "本记录为集成登记（诚实标注）")
        else:
            detail["steps"].append("模式借鉴：登记借用清单，适配代码由开发线落地")
        borrow_ref = _add_borrow_entry(proposal, version)
        detail["steps"].append(f"借用清单写入：{borrow_ref}")
        store.update_integration(iid, detail=detail)
        regression = regression_runner()
        store.update_integration(iid, regression=regression)
        if not regression.get("passed"):
            _rollback_files(proposal_id)
            store.update_integration(iid, status="rolled_back",
                                     rolled_back_at=_now(),
                                     detail={**detail,
                                             "rollback_reason": "回归失败自动回滚"})
            prop_mod.transition(proposal, "rolled_back")
            return {"integration_id": iid, "status": "rolled_back",
                    "regression": regression,
                    "summary": "回归失败，已自动回滚（移除依赖登记与借用条目）"}
        store.update_integration(iid, status="integrated")
        prop_mod.transition(proposal, "integrated")
        return {"integration_id": iid, "status": "integrated",
                "regression": regression,
                "summary": f"{proposal['repo_full_name']} 集成完成，回归通过"}
    except Exception as exc:
        _rollback_files(proposal_id)
        store.update_integration(iid, status="rolled_back",
                                 rolled_back_at=_now(),
                                 detail={**detail, "error": str(exc)})
        prop_mod.transition(proposal, "rolled_back")
        return {"integration_id": iid, "status": "rolled_back",
                "summary": f"集成失败已回滚：{exc}"}


def _rollback_files(proposal_id: str) -> None:
    _remove_requirement(proposal_id)
    _remove_borrow_entry(proposal_id)


def rollback(proposal_id: str, actor: str) -> dict:
    proposal = store.get_proposal(proposal_id)
    if not proposal:
        raise ValueError("提案不存在")
    if proposal["status"] not in ("integrated", "integrating"):
        raise ValueError(f"状态 {proposal['status']} 不可回滚")
    _rollback_files(proposal_id)
    for rec in store.list_integrations():
        if rec["proposal_id"] == proposal_id and rec["status"] == "integrated":
            store.update_integration(
                rec["id"], status="rolled_back", rolled_back_at=_now(),
                detail={**(rec.get("detail") or {}),
                        "rollback_by": actor, "rollback_reason": "人工回滚"})
    prop_mod.transition(proposal, "rolled_back")
    return {"status": "rolled_back", "summary": "已回滚：依赖登记与借用条目已移除"}
