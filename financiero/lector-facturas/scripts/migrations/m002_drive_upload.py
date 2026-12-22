"""Where each receipt photo goes in Google Drive."""
from . import columns


def up(db):
    existing = columns(db, "expenses")
    for name in ("drive_path", "pending_file"):
        if name not in existing:
            db.execute(f"ALTER TABLE expenses ADD COLUMN {name} TEXT")


def down(db):
    if db.execute("SELECT 1 FROM expenses WHERE pending_file IS NOT NULL").fetchone():
        raise ValueError("there are photos waiting to be uploaded; run sync first")
    db.execute("ALTER TABLE expenses DROP COLUMN drive_path")
    db.execute("ALTER TABLE expenses DROP COLUMN pending_file")
