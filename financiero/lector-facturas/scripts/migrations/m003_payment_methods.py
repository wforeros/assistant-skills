"""Registered payment methods."""
from . import columns


def up(db):
    if "payment_method_id" not in columns(db, "expenses"):
        db.execute("ALTER TABLE expenses ADD COLUMN payment_method_id INTEGER")
    db.execute("""CREATE TABLE IF NOT EXISTS payment_methods (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, type TEXT NOT NULL,
        last4 TEXT, aliases TEXT NOT NULL DEFAULT '[]')""")


def down(db):
    db.execute("ALTER TABLE expenses DROP COLUMN payment_method_id")
    db.execute("DROP TABLE payment_methods")
