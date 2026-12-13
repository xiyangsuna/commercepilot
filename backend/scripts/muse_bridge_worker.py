"""Muse 桥接工作者辅助 CLI（定时工作者调用）。

用法：
  python scripts/muse_bridge_worker.py pending
      输出待处理请求 JSON 数组（每项含 id/actor/messages/tools）。
  python scripts/muse_bridge_worker.py respond <request_id> <response_json_file>
      把响应文件内容写回队列并归档请求。响应格式：
      {"content": "...", "tool_calls": [{"name": "...", "arguments": {}}],
       "finish_reason": "stop"}
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents import muse_bridge  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: muse_bridge_worker.py pending|respond <id> <file>")
        return 2
    cmd = sys.argv[1]
    if cmd == "pending":
        print(json.dumps(muse_bridge.pending_requests(), ensure_ascii=False))
        return 0
    if cmd == "respond":
        rid, path = sys.argv[2], sys.argv[3]
        resp = json.loads(Path(path).read_text(encoding="utf-8"))
        muse_bridge.respond(
            rid,
            content=resp.get("content") or "",
            tool_calls=resp.get("tool_calls") or [],
            finish_reason=resp.get("finish_reason"),
            usage=resp.get("usage") or {})
        print(f"responded {rid}")
        return 0
    print(f"unknown command: {cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
