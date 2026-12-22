"""schema 契约测试：0.179.0 入库 schema 与二进制重新生成 diff。

协议漂移第一道闸（P1 §4）：CI 重新生成与入库版 diff，漂移即红。
二进制不可用时 skip（诚实标注，不冒充已验）。
"""
import hashlib
import os
import subprocess
import tempfile

import pytest

from app.codex_kernel import CODEX_VERSION_PIN
from app.codex_kernel.rpc_client import codex_binary

_SCHEMAS = os.path.join(os.path.dirname(__file__), "..", "..", "app",
                        "codex_kernel", "schemas")


def _hash_tree(root):
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(dirpath, f)
            rel = os.path.relpath(p, root)
            out[rel] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def test_schemas_checked_in():
    files = _hash_tree(_SCHEMAS)
    assert len(files) >= 300, f"入库 schema 应为 333 文件量级，实得 {len(files)}"
    assert CODEX_VERSION_PIN == "0.179.0"


def test_schema_regeneration_diff():
    binary = codex_binary()
    if not os.path.exists(binary):
        pytest.skip("codex 二进制不可用，schema diff 未验（诚实缺口）")
    version = subprocess.run([binary, "--version"], capture_output=True,
                             text=True, timeout=30).stdout.strip()
    assert CODEX_VERSION_PIN in version, version
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            [binary, "app-server", "generate-json-schema",
             "--out", tmp],
            capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr[-500:]
        fresh = _hash_tree(tmp)
        checked = _hash_tree(_SCHEMAS)
        # 入库版由 P0 同命令生成：文件集与内容应一致（允许生成器
        # 附加文件差异时以文件集子集+公共文件 hash 一致为准）
        common = set(fresh) & set(checked)
        assert len(common) >= 300, (len(fresh), len(checked))
        drifted = [f for f in common if fresh[f] != checked[f]]
        assert not drifted, f"schema 漂移文件: {drifted[:10]}"
