#!/usr/bin/env python3
"""Online WAL-safe SQLite backup, integrity verification, retention pruning, and restore utility."""

import argparse
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "data" / "marketpulse.db"
DEFAULT_BACKUP_DIR = BASE_DIR / "backups"


def verify_sqlite_file(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        integrity = conn.execute("PRAGMA integrity_check;").fetchall()
        fk_issues = conn.execute("PRAGMA foreign_key_check;").fetchall()
    finally:
        conn.close()
    if integrity != [("ok",)]:
        raise RuntimeError(f"Integrity check failed for {path}: {integrity}")
    if fk_issues:
        raise RuntimeError(f"Foreign key violations in {path}: {fk_issues[:5]}")


def run_backup(db_path: Path, backup_dir: Path, keep_days: int = 14) -> Path:
    if not db_path.exists():
        raise FileNotFoundError(f"Source database not found: {db_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    out_file = backup_dir / f"marketpulse_{ts}.db"

    t0 = time.time()
    src = sqlite3.connect(str(db_path), timeout=30.0)
    dst = sqlite3.connect(str(out_file))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    try:
        os.chmod(out_file, 0o600)
    except OSError:
        pass

    verify_sqlite_file(out_file)
    elapsed_ms = int((time.time() - t0) * 1000)

    # Retention pruning
    cutoff = time.time() - keep_days * 86400
    pruned = 0
    for old in backup_dir.glob("marketpulse_*.db"):
        if old != out_file and old.stat().st_mtime < cutoff:
            old.unlink()
            pruned += 1

    print(
        f"[OK] Backup created: {out_file} ({out_file.stat().st_size:,} bytes, {elapsed_ms}ms, "
        f"integrity=ok, fk=ok, pruned={pruned})"
    )
    return out_file


def run_restore(backup_file: Path, target_db: Path) -> None:
    if not backup_file.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")
    verify_sqlite_file(backup_file)
    target_db.parent.mkdir(parents=True, exist_ok=True)

    src = sqlite3.connect(str(backup_file))
    dst = sqlite3.connect(str(target_db))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    try:
        os.chmod(target_db, 0o600)
    except OSError:
        pass
    verify_sqlite_file(target_db)
    print(f"[OK] Restored {backup_file} -> {target_db} (integrity=ok, fk=ok)")


def main() -> int:
    parser = argparse.ArgumentParser(description="MarketPulse AI SQLite Backup & Restore Utility")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to SQLite DB")
    parser.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_DIR, help="Backup output directory")
    parser.add_argument("--keep-days", type=int, default=14, help="Retention days")
    parser.add_argument("--restore", type=Path, default=None, help="Restore from a specific backup file")
    args = parser.parse_args()

    try:
        if args.restore:
            run_restore(args.restore, args.db)
        else:
            run_backup(args.db, args.backup_dir, keep_days=args.keep_days)
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
