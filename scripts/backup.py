"""Create a consistent snapshot while the service runs. Handles committed WAL pages."""

import argparse
import sqlite3
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("database", type=Path)
parser.add_argument("backup", type=Path)
args = parser.parse_args()
if not args.database.is_file() or args.database.resolve() == args.backup.resolve():
    parser.error("请选择已有数据库和不同的备份路径")
with args.backup.open("xb"):
    pass
args.backup.chmod(0o600)
try:
    with (
        sqlite3.connect(
            args.database.as_uri()
            if args.database.is_absolute()
            else str(args.database),
            uri=args.database.is_absolute(),
        ) as source,
        sqlite3.connect(args.backup) as dest,
    ):
        source.backup(dest)
        if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("备份完整性校验失败")
except BaseException:
    args.backup.unlink(missing_ok=True)
    raise
print("SQLite 备份完成并通过完整性校验。")
