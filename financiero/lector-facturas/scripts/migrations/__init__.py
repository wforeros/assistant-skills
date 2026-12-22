"""Schema migrations. Each mNNN_name.py module defines up(db) and down(db).

The version lives in PRAGMA user_version and every step is logged in schema_history.
"""
import importlib
import pkgutil
import re
import sqlite3
from datetime import datetime
from pathlib import Path


def load() -> list:
    """Return [(version, name, module)], checking that versions are consecutive."""
    found = []
    for info in pkgutil.iter_modules(__path__):
        match = re.fullmatch(r"m(\d{3})_(\w+)", info.name)
        if match:
            module = importlib.import_module(f"{__name__}.{info.name}")
            found.append((int(match[1]), match[2], module))
    found.sort()
    if [version for version, _, _ in found] != list(range(1, len(found) + 1)):
        raise ValueError("migration versions must be consecutive, starting at 001")
    return found


def columns(db, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def current_version(db) -> int:
    return db.execute("PRAGMA user_version").fetchone()[0]


def history(db) -> list[dict]:
    if not columns(db, "schema_history"):
        return []
    rows = db.execute("SELECT version, name, action, applied_at FROM schema_history ORDER BY id")
    return [dict(zip(("version", "name", "action", "applied_at"), row)) for row in rows]


def rolled_back(db) -> bool:
    """True after a rollback, until the database is migrated again on purpose."""
    steps = history(db)
    return bool(steps) and steps[-1]["action"] == "down"


def backup(db, path: Path) -> str | None:
    """Copy the database before changing it. A brand new database needs no copy."""
    if not columns(db, "expenses"):
        return None
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"{path.stem}-v{current_version(db)}-{stamp}.db"
    copy = sqlite3.connect(target)
    try:
        db.backup(copy)
    finally:
        copy.close()
    target.chmod(0o600)
    return str(target.resolve())


def move(db, path: Path, target: int | None = None, migrations: list | None = None) -> dict:
    """Migrate up or down to a version (latest by default), all or nothing."""
    migrations = load() if migrations is None else migrations
    latest = len(migrations)
    target = latest if target is None else target
    start = current_version(db)
    if start > latest:
        raise ValueError(f"the database is at version {start} but this code only knows {latest};"
                         " update the skill")
    if not 1 <= target <= latest:
        raise ValueError(f"the version must be between 1 and {latest}")
    if start == target:
        return {"from": start, "to": target, "backup": None}
    copy = backup(db, path)
    previous = db.isolation_level
    db.isolation_level = None  # explicit transaction, so schema changes can be undone too
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS schema_history (
                id INTEGER PRIMARY KEY, version INTEGER NOT NULL, name TEXT NOT NULL,
                action TEXT NOT NULL, applied_at TEXT NOT NULL)""")
            version = current_version(db)  # read again now that we hold the lock
            while version != target:
                up = version < target
                step = version + 1 if up else version
                _, name, module = migrations[step - 1]
                (module.up if up else module.down)(db)
                version = step if up else step - 1
                db.execute("INSERT INTO schema_history (version, name, action, applied_at)"
                           " VALUES (?, ?, ?, ?)", (step, name, "up" if up else "down",
                           datetime.now().astimezone().isoformat(timespec="seconds")))
            db.execute(f"PRAGMA user_version = {int(target)}")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    finally:
        db.isolation_level = previous
    return {"from": start, "to": target, "backup": copy}
