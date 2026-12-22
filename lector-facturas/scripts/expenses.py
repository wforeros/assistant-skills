#!/usr/bin/env python3
"""Store and query expenses. Standard library only; every command prints JSON."""
import argparse
import csv
import hashlib
import json
import math
import os
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

CATEGORIES = ["groceries", "restaurant", "transport", "health", "home", "leisure", "other"]
FIELDS = ["description", "merchant", "tax_id", "address", "city", "purchase_date",
          "total", "tax", "currency", "payment_method", "category"]
DEFAULT_CURRENCY = "COP"
# Kept outside the skill folder so reinstalling the skill does not erase the data
DEFAULT_DB = "~/.local/share/lector-facturas/expenses.db"


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def amount(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("amounts must be zero or positive numbers")
    return value


def iso_date(text: str) -> str:
    return date.fromisoformat(text).isoformat()


def month(text: str) -> str:
    return datetime.strptime(text, "%Y-%m").strftime("%Y-%m")


def item(text: str) -> dict:
    name, separator, value = text.rpartition("=")
    if not separator or not name:
        raise argparse.ArgumentTypeError('items use the "name=amount" format')
    return {"description": name, "amount": amount(value)}


def build_parser() -> argparse.ArgumentParser:
    fields = JsonParser(add_help=False)
    for name in ("description", "merchant", "tax-id", "address", "city", "payment-method"):
        fields.add_argument(f"--{name}")
    fields.add_argument("--date", dest="purchase_date", type=iso_date)
    fields.add_argument("--total", type=amount)
    fields.add_argument("--tax", type=amount)
    fields.add_argument("--currency", type=str.upper)
    fields.add_argument("--category", choices=CATEGORIES)

    parser = JsonParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", parents=[fields])
    add.add_argument("--source", choices=["photo", "text"], required=True)
    add.add_argument("--image", type=Path)
    add.add_argument("--item", dest="items", type=item, action="append", default=[])
    update = commands.add_parser("update", parents=[fields])
    update.add_argument("id", type=int)
    update.add_argument("--status", choices=["ready", "review"])
    commands.add_parser("delete").add_argument("id", type=int)
    listing = commands.add_parser("list")
    listing.add_argument("--month", type=month)
    listing.add_argument("--limit", type=int, default=20)
    commands.add_parser("summary").add_argument("--month", type=month)
    commands.add_parser("export").add_argument("--output", type=Path, required=True)
    return parser


def connect() -> sqlite3.Connection:
    path = Path(os.environ.get("EXPENSES_DB") or DEFAULT_DB).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
        source TEXT NOT NULL, image_hash TEXT UNIQUE, items TEXT,
        description TEXT, merchant TEXT, tax_id TEXT, address TEXT, city TEXT,
        purchase_date TEXT, total REAL, tax REAL, currency TEXT,
        payment_method TEXT, category TEXT)""")
    return db


def find_warnings(db, args) -> list[str]:
    warnings = []
    if args.purchase_date is None:
        warnings.append("purchase date not found")
    elif args.purchase_date > date.today().isoformat():
        warnings.append("purchase date is in the future")
    if args.source == "photo" and not args.merchant:
        warnings.append("merchant not found")
    if args.items:
        subtotal = sum(i["amount"] for i in args.items)
        margin = max(args.total * 0.01, 0.01)
        # Item prices may or may not include tax
        if all(abs(v - args.total) > margin for v in (subtotal, subtotal + (args.tax or 0))):
            warnings.append(f"items add up to {subtotal:.2f}, which does not match the total")
    similar = db.execute(
        "SELECT id FROM expenses WHERE total = ? AND purchase_date IS ? AND"
        " lower(coalesce(merchant, description, '')) = lower(?)",
        (args.total, args.purchase_date, args.merchant or args.description or "")).fetchone()
    if similar:
        warnings.append(f"looks similar to expense #{similar['id']}")
    return warnings


def add_expense(db, args) -> dict:
    if not args.total:
        raise ValueError("a total greater than zero is required")
    image_hash = None
    if args.image:
        image_hash = hashlib.sha256(args.image.read_bytes()).hexdigest()
        row = db.execute("SELECT id FROM expenses WHERE image_hash = ?", (image_hash,)).fetchone()
        if row:
            raise ValueError(f"this photo is already saved as expense #{row['id']}")
    args.currency = args.currency or DEFAULT_CURRENCY
    args.category = args.category or "other"
    if args.source == "text":
        args.purchase_date = args.purchase_date or date.today().isoformat()
    warnings = find_warnings(db, args)
    values = {field: getattr(args, field) for field in FIELDS}
    values.update(created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                  status="review" if warnings else "ready", source=args.source,
                  image_hash=image_hash, items=json.dumps(args.items, ensure_ascii=False))
    # Column names come from the code, never from the user
    cursor = db.execute(
        f"INSERT INTO expenses ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
        tuple(values.values()))
    return {"id": cursor.lastrowid, **{f: values[f] for f in FIELDS},
            "status": values["status"], "warnings": warnings}


def public_row(row) -> dict:
    return {k: row[k] for k in ("id", "status", *FIELDS)}


def require_found(cursor, expense_id: int) -> None:
    if cursor.rowcount == 0:
        raise ValueError(f"expense #{expense_id} does not exist")


def export_csv(db, output: Path) -> dict:
    columns = ["id", "created_at", "status", *FIELDS]
    rows = db.execute(f"SELECT {', '.join(columns)} FROM expenses ORDER BY id").fetchall()
    with output.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        for row in rows:
            # Stop spreadsheets from running receipt text as a formula
            writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                             else v for v in row])
    return {"path": str(output.resolve()), "count": len(rows)}


def run(db, args) -> dict:
    # Undated expenses count towards the month they were recorded
    in_month = "substr(coalesce(purchase_date, created_at), 1, 7) = ?"
    if args.command == "add":
        return add_expense(db, args)
    if args.command == "update":
        changes = {f: getattr(args, f) for f in (*FIELDS, "status") if getattr(args, f) is not None}
        if not changes:
            raise ValueError("nothing to update")
        if changes.get("total") == 0:
            raise ValueError("a total greater than zero is required")
        columns = ", ".join(f"{name} = ?" for name in changes)
        require_found(db.execute(f"UPDATE expenses SET {columns} WHERE id = ?",
                                 (*changes.values(), args.id)), args.id)
        return public_row(db.execute("SELECT * FROM expenses WHERE id = ?", (args.id,)).fetchone())
    if args.command == "delete":
        require_found(db.execute("DELETE FROM expenses WHERE id = ?", (args.id,)), args.id)
        return {"deleted": args.id}
    if args.command == "list":
        where, params = (f"WHERE {in_month}", (args.month,)) if args.month else ("", ())
        rows = db.execute(f"SELECT * FROM expenses {where} ORDER BY id DESC LIMIT ?",
                          (*params, args.limit))
        return {"expenses": [public_row(r) for r in rows]}
    if args.command == "summary":
        selected = args.month or date.today().strftime("%Y-%m")
        rows = db.execute(
            "SELECT currency, category, sum(total) AS total, count(*) AS count FROM expenses"
            f" WHERE {in_month} GROUP BY 1, 2 ORDER BY 1, 3 DESC", (selected,))
        return {"month": selected, "totals": [dict(r) for r in rows]}
    return export_csv(db, args.output)


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        db = connect()
        try:
            with db:
                result = run(db, args)
        finally:
            db.close()
    except (ValueError, OSError, sqlite3.Error) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
