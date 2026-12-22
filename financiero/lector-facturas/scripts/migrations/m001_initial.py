"""The expenses table."""


def up(db):
    # IF NOT EXISTS: databases created before migrations already have it
    db.execute("""CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
        source TEXT NOT NULL, image_hash TEXT UNIQUE, items TEXT,
        description TEXT, merchant TEXT, tax_id TEXT, address TEXT, city TEXT,
        purchase_date TEXT, total REAL, tax REAL, currency TEXT,
        payment_method TEXT, category TEXT)""")


def down(db):
    raise ValueError("version 1 is the base schema and cannot be rolled back")
