#!/usr/bin/env python3
"""恢复脚本：将指定备份恢复为当前数据库（恢复前自动留存当前库副本）。

用法（在 backend/ 目录下）：
  python scripts/restore_backup.py --list
  python scripts/restore_backup.py --restore commercepilot-20261213-120000-manual.db

建议先停服务再恢复；服务运行中恢复也可（连接按次创建），但进行中的
请求可能短暂失败。恢复后 schema 迁移自动重跑。
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="CommercePilot 数据库备份恢复")
    ap.add_argument("--list", action="store_true", help="列出备份")
    ap.add_argument("--restore", metavar="FILENAME", help="恢复指定备份文件")
    args = ap.parse_args()
    if args.list:
        for b in db.list_backups():
            print(f"{b['filename']}  {b['kind']}  {b['size_bytes']}B  "
                  f"{b['created_at']}  exists={b['exists']}")
        return 0
    if args.restore:
        result = db.restore_backup(args.restore)
        print(f"已恢复 {result['restored']}（恢复前副本 {result['pre_restore_backup']}）")
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
