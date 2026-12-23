#!/usr/bin/env python3
"""owner 键统一迁移 CLI（M3，设计文档 §4.3/§4.8）。

用法（在 backend 目录、目标库环境变量已配置时）：
  python ../scripts/migrate_owner_keys_m3.py --dry-run   # 预览计划
  python ../scripts/migrate_owner_keys_m3.py             # 执行迁移
  python ../scripts/migrate_owner_keys_m3.py --rollback <batch_id>

canonical 口径 users.id 文本；username 映射、"operator"/空归默认
商家、未知文本保留原值防串户并列未映射；merchant_cost_configs/
playbooks/cases 补 owner_id 列且存量归默认商家。执行逐行快照
owner_key_migration_backup 并做双读计数校验；回滚按 batch 恢复
原值（新增列保留无害，双读仍可达迁移后新写入行）。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))


def main() -> int:
    ap = argparse.ArgumentParser(description="owner 键统一迁移（M3）")
    ap.add_argument("--dry-run", action="store_true", help="只预览不落库")
    ap.add_argument("--rollback", metavar="BATCH_ID",
                    help="按 batch 回滚恢复 owner 原值")
    ap.add_argument("--actor", default="cli:migrate_owner_keys_m3")
    args = ap.parse_args()
    from app import owner_keys
    if args.rollback:
        report = owner_keys.rollback_owner_migration(
            args.rollback, actor=args.actor)
    else:
        report = owner_keys.migrate_owner_keys(
            actor=args.actor, dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
