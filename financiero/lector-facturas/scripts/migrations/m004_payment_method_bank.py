"""Bank that issues each payment method."""
from . import columns


def up(db):
    if "bank" not in columns(db, "payment_methods"):
        db.execute("ALTER TABLE payment_methods ADD COLUMN bank TEXT")


def down(db):
    db.execute("ALTER TABLE payment_methods DROP COLUMN bank")
