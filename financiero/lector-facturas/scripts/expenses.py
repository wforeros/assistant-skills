#!/usr/bin/env python3
"""Store and query expenses. Standard library only; every command prints JSON."""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path

import migrations
from report import safe_cell, totals_by_currency, write_csv, write_pdf

CATEGORIES = ["groceries", "restaurant", "transport", "health", "home", "leisure", "other"]
TEXT_FIELDS = ["description", "merchant", "tax_id", "address", "city", "payment_method"]
FIELDS = [*TEXT_FIELDS, "purchase_date", "total", "tax", "currency", "category"]
DEFAULT_CURRENCY = "COP"
# Kept outside the skill folder so reinstalling the skill does not erase the data
DEFAULT_DB = "~/.local/share/lector-facturas/expenses.db"
MAX_AMOUNT = 1e12
MAX_ID = 2**63 - 1  # largest integer SQLite can store
MAX_LIMIT = 1000
MAX_IMAGE_BYTES = 32 * 1024 * 1024  # Discord's default attachment limit in Hermes
UPLOAD_TIMEOUT = 90  # seconds
REPORT_TTL = 3600  # seconds a generated report is kept, long enough to be sent
METHOD_TYPES = ["credit", "debit", "cash", "wallet", "transfer"]
# 12 to 19 digits, possibly separated by spaces or dashes: a full card number
CARD_NUMBER = re.compile(r"(?<!\d)(?:\d[ -]?){8,15}(\d{4})(?!\d)")
# Expense rows together with the registered payment method, if any
SELECT_EXPENSES = ("SELECT e.*, m.name AS method_name, m.last4 AS method_last4 FROM expenses e"
                   " LEFT JOIN payment_methods m ON m.id = e.payment_method_id")


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def clean_text(text: str) -> str | None:
    """Trim and collapse tabs, newlines and repeated spaces; blank becomes None."""
    return " ".join(text.split()) or None


def payment_text(text: str) -> str | None:
    """Like clean_text, but a full card number is never kept: only its last 4 digits."""
    value = clean_text(text)
    return CARD_NUMBER.sub(r"****\1", value) if value else None


def last_four(text: str) -> str:
    if not re.fullmatch(r"\d{4}", text.strip()):
        # The message must not echo the input, which could be a card number
        raise argparse.ArgumentTypeError("give exactly the last 4 digits, never the full number")
    return text.strip()


def currency_code(text: str) -> str | None:
    value = clean_text(text)
    return value.upper() if value else None


def amount(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or not 0 <= value <= MAX_AMOUNT:
        raise argparse.ArgumentTypeError(f"amounts must be between 0 and {MAX_AMOUNT:.0f}")
    return value


def bounded_int(maximum: int):
    def parse(text: str) -> int:
        value = int(text)
        if not 1 <= value <= maximum:
            raise argparse.ArgumentTypeError(f"must be between 1 and {maximum}")
        return value
    return parse


def read_image(path: Path) -> tuple[bytes, str]:
    """Return the content and extension of a receipt file, refusing anything that is not a reasonably sized image or PDF."""
    if not path.is_file():
        raise ValueError("--image must be a regular file")
    with path.open("rb") as file:
        data = file.read(MAX_IMAGE_BYTES + 1)  # bounded, to protect the Pi's RAM
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("--image is too large")
    if data.startswith(b"\xff\xd8\xff"):
        return data, "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, "png"
    if data.startswith(b"GIF8"):
        return data, "gif"
    if data.startswith(b"%PDF-"):
        return data, "pdf"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, "webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"mif1", b"avif"):
        return data, "avif" if data[8:12] == b"avif" else "heic"
    raise ValueError("--image is not an image or PDF")


def iso_date(text: str) -> str:
    return date.fromisoformat(text).isoformat()


def month(text: str) -> str:
    return datetime.strptime(text, "%Y-%m").strftime("%Y-%m")


def item(text: str) -> dict:
    name, separator, value = text.rpartition("=")
    name = clean_text(name)
    if not separator or not name:
        raise argparse.ArgumentTypeError('items use the "name=amount" format')
    return {"description": name, "amount": amount(value)}


def build_parser() -> argparse.ArgumentParser:
    fields = JsonParser(add_help=False)
    for name in TEXT_FIELDS:
        parse = payment_text if name == "payment_method" else clean_text
        fields.add_argument(f"--{name.replace('_', '-')}", type=parse)
    fields.add_argument("--payment-method-id", type=bounded_int(MAX_ID))
    fields.add_argument("--date", dest="purchase_date", type=iso_date)
    fields.add_argument("--total", type=amount)
    fields.add_argument("--tax", type=amount)
    fields.add_argument("--currency", type=currency_code)
    fields.add_argument("--category", choices=CATEGORIES)

    parser = JsonParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", parents=[fields])
    add.add_argument("--source", choices=["photo", "text"], required=True)
    add.add_argument("--image", type=Path)
    add.add_argument("--item", dest="items", type=item, action="append", default=[])
    update = commands.add_parser("update", parents=[fields])
    update.add_argument("id", type=bounded_int(MAX_ID))
    update.add_argument("--status", choices=["ready", "review"])
    commands.add_parser("delete").add_argument("id", type=bounded_int(MAX_ID))
    listing = commands.add_parser("list")
    listing.add_argument("--month", type=month)
    listing.add_argument("--limit", type=bounded_int(MAX_LIMIT), default=20)
    commands.add_parser("summary").add_argument("--month", type=month)
    method = JsonParser(add_help=False)
    method.add_argument("--name", type=payment_text)
    method.add_argument("--type", choices=METHOD_TYPES)
    method.add_argument("--bank", type=payment_text)
    method.add_argument("--last4", type=last_four)
    method.add_argument("--alias", dest="aliases", type=payment_text, action="append")
    commands.add_parser("method-add", parents=[method])
    commands.add_parser("method-update", parents=[method]).add_argument("id", type=bounded_int(MAX_ID))
    commands.add_parser("method-delete").add_argument("id", type=bounded_int(MAX_ID))
    commands.add_parser("method-list")
    report = commands.add_parser("report")
    report.add_argument("--format", choices=["pdf", "csv"], default="pdf")
    report.add_argument("--month", type=month)
    report.add_argument("--output", type=Path)
    commands.add_parser("sync")
    commands.add_parser("db-status")
    commands.add_parser("db-migrate")
    commands.add_parser("db-rollback").add_argument("--to", type=bounded_int(MAX_ID))
    commands.add_parser("export").add_argument("--output", type=Path, required=True)
    return parser


def database_path() -> Path:
    return Path(os.environ.get("EXPENSES_DB") or DEFAULT_DB).expanduser()


def connect() -> sqlite3.Connection:
    custom = os.environ.get("EXPENSES_DB")
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    # Owner-only, also for files created by earlier versions. A custom folder may be
    # shared on purpose, so only the default one is restricted.
    path.chmod(0o600)
    if not custom:
        path.parent.chmod(0o700)
    db.row_factory = sqlite3.Row
    return db


def words(text: str) -> str:
    """Lowercase words without accents, padded so whole words can be searched."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return f" {' '.join(re.findall(r'[a-z0-9]+', ascii_text.lower()))} "


def match_method(db, text: str) -> tuple[int | None, str | None]:
    """Find the registered method that a free text refers to: (id, warning)."""
    methods = db.execute("SELECT * FROM payment_methods").fetchall()
    if not methods:
        return None, None
    haystack = words(text)
    digits = set(re.findall(r"(?<!\d)\d{4}(?!\d)", text))
    scores = {}
    for method in methods:
        if digits and method["last4"] and method["last4"] not in digits:
            continue  # the text names a different card
        names = [method["name"], *json.loads(method["aliases"])]
        score = max((len(words(n)) for n in names if words(n).strip() and words(n) in haystack),
                    default=0)
        if method["last4"] in digits:
            score += 1000  # the digits are the strongest evidence
        if score:
            scores[method["id"]] = score
    if not scores:
        return None, f"unknown payment method: {text}"
    best = [key for key, score in scores.items() if score == max(scores.values())]
    if len(best) > 1:
        return None, f"ambiguous payment method, it can be any of the ids {best}"
    return best[0], None


def resolve_method(db, args) -> str | None:
    """Set args.payment_method_id from the id or the text. Returns a warning, if any."""
    if args.payment_method_id:
        found = db.execute("SELECT 1 FROM payment_methods WHERE id = ?",
                           (args.payment_method_id,)).fetchone()
        if not found:
            raise ValueError(f"payment method #{args.payment_method_id} does not exist")
        return None
    if not args.payment_method:
        return None
    args.payment_method_id, warning = match_method(db, args.payment_method)
    return warning


def link_unassigned(db) -> int:
    """Link earlier expenses that now match a registered method."""
    linked = 0
    rows = db.execute("SELECT id, payment_method FROM expenses WHERE payment_method_id IS NULL"
                      " AND payment_method IS NOT NULL").fetchall()
    for row in rows:
        method_id, _ = match_method(db, row["payment_method"])
        if method_id:
            db.execute("UPDATE expenses SET payment_method_id = ? WHERE id = ?",
                       (method_id, row["id"]))
            linked += 1
    return linked


def public_method(row) -> dict:
    return {**{k: row[k] for k in ("id", "name", "type", "bank", "last4")},
            "aliases": json.loads(row["aliases"])}


def run_method(db, args) -> dict:
    if args.command == "method-list":
        rows = db.execute("SELECT * FROM payment_methods ORDER BY id")
        return {"payment_methods": [public_method(r) for r in rows]}
    if args.command == "method-delete":
        require_found_method(db.execute("DELETE FROM payment_methods WHERE id = ?", (args.id,)),
                             args.id)
        db.execute("UPDATE expenses SET payment_method_id = NULL WHERE payment_method_id = ?",
                   (args.id,))
        return {"deleted_payment_method": args.id}
    changes = {k: getattr(args, k) for k in ("name", "type", "bank", "last4") if getattr(args, k)}
    if args.aliases:
        changes["aliases"] = json.dumps([a for a in args.aliases if a], ensure_ascii=False)
    if args.command == "method-add":
        if "name" not in changes or "type" not in changes:
            raise ValueError("--name and --type are required")
        method_id = db.execute(
            f"INSERT INTO payment_methods ({', '.join(changes)})"
            f" VALUES ({', '.join('?' * len(changes))})", tuple(changes.values())).lastrowid
    else:
        if not changes:
            raise ValueError("nothing to update")
        method_id = args.id
        columns = ", ".join(f"{name} = ?" for name in changes)
        require_found_method(db.execute(f"UPDATE payment_methods SET {columns} WHERE id = ?",
                                        (*changes.values(), method_id)), method_id)
    linked = link_unassigned(db)
    row = db.execute("SELECT * FROM payment_methods WHERE id = ?", (method_id,)).fetchone()
    return {**public_method(row), "linked_expenses": linked}


def require_found_method(cursor, method_id: int) -> None:
    if cursor.rowcount == 0:
        raise ValueError(f"payment method #{method_id} does not exist")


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


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:40] or "factura"


def drive_path(remote: str, values: dict, expense_id: int, image_hash: str, extension: str) -> str:
    when = values["purchase_date"] or values["created_at"][:10]
    label = slug(values["merchant"] or values["description"] or "")
    # The hash keeps names unique even if the database is recreated and ids start over
    name = f"{when}_{label}_{values['total']:.0f}_id{expense_id}_{image_hash[:8]}.{extension}"
    separator = "" if remote.endswith((":", "/")) else "/"
    return f"{remote}{separator}{when[:4]}/{when[5:7]}/{name}"


def upload_pending(db, expense_id: int | None = None) -> dict:
    """Upload queued photos. Each success is committed and its local copy removed."""
    query = "SELECT id, drive_path, pending_file FROM expenses WHERE pending_file IS NOT NULL"
    rows = db.execute(query + (" AND id = ?" if expense_id else ""),
                      (expense_id,) if expense_id else ()).fetchall()
    uploaded, failed = [], []
    for row in rows:
        try:
            # --immutable: never modify a file that already exists in Drive
            subprocess.run(["rclone", "copyto", "--immutable", "--", row["pending_file"],
                            row["drive_path"]], check=True, capture_output=True, text=True,
                           timeout=UPLOAD_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as error:
            detail = (getattr(error, "stderr", None) or str(error))
            detail = detail if isinstance(detail, str) else str(error)
            lines = detail.strip().splitlines() or [type(error).__name__]
            failed.append({"id": row["id"], "error": lines[-1][:200]})
            continue
        with db:
            db.execute("UPDATE expenses SET pending_file = NULL WHERE id = ?", (row["id"],))
        Path(row["pending_file"]).unlink(missing_ok=True)
        uploaded.append(row["id"])
    return {"uploaded": uploaded, "pending": failed}


def add_expense(db, args) -> dict:
    if not args.total:
        raise ValueError("a total greater than zero is required")
    image_hash = None
    if args.image:
        data, extension = read_image(args.image)
        image_hash = hashlib.sha256(data).hexdigest()
        row = db.execute("SELECT id FROM expenses WHERE image_hash = ?", (image_hash,)).fetchone()
        if row:
            raise ValueError(f"this photo is already saved as expense #{row['id']}")
    args.currency = args.currency or DEFAULT_CURRENCY
    args.category = args.category or "other"
    if args.source == "text":
        args.purchase_date = args.purchase_date or date.today().isoformat()
    method_warning = resolve_method(db, args)
    warnings = find_warnings(db, args) + ([method_warning] if method_warning else [])
    values = {field: getattr(args, field) for field in FIELDS}
    values.update(created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                  status="review" if warnings else "ready", source=args.source,
                  image_hash=image_hash, items=json.dumps(args.items, ensure_ascii=False),
                  payment_method_id=args.payment_method_id)
    # Column names come from the code, never from the user
    cursor = db.execute(
        f"INSERT INTO expenses ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
        tuple(values.values()))
    expense_id = cursor.lastrowid
    remote = os.environ.get("EXPENSES_DRIVE_REMOTE")
    if remote and image_hash:
        # Keep our own copy: the agent's image cache is temporary
        folder = database_path().parent / "pending"
        pending = folder.resolve() / f"{image_hash}.{extension}"
        try:
            folder.mkdir(exist_ok=True)
            pending.write_bytes(data)
        except OSError as error:
            if pending.is_file():
                pending.unlink()  # partial copy, e.g. disk full
            warnings.append(f"photo not uploaded to Drive: {error.strerror}")
        else:
            db.execute("UPDATE expenses SET drive_path = ?, pending_file = ? WHERE id = ?",
                       (drive_path(remote, values, expense_id, image_hash, extension),
                        str(pending), expense_id))
    elif remote and args.source == "photo":
        warnings.append("photo not uploaded to Drive: no image path was given")
    saved = db.execute(f"{SELECT_EXPENSES} WHERE e.id = ?", (expense_id,)).fetchone()
    return {**public_row(saved),
            "status": values["status"], "warnings": warnings}


def public_row(row) -> dict:
    keys = ("id", "status", *FIELDS, "drive_path", "payment_method_id", "method_name",
            "method_last4")
    return {k: row[k] for k in keys}


def require_found(cursor, expense_id: int) -> None:
    if cursor.rowcount == 0:
        raise ValueError(f"expense #{expense_id} does not exist")


def export_csv(db, output: Path) -> dict:
    if output.suffix.lower() != ".csv":
        raise ValueError("the output file must end in .csv")
    columns = ["id", "created_at", "status", *FIELDS, "drive_path", "method_name",
               "method_last4"]
    rows = db.execute(f"SELECT {', '.join(columns)} FROM ({SELECT_EXPENSES}) ORDER BY id").fetchall()
    # "x" never overwrites: it fails if the path exists, including as a symlink
    with output.open("x", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([safe_cell(v) for v in row])
    return {"path": str(output.resolve()), "count": len(rows)}


def reports_folder() -> Path:
    return database_path().parent / "reports"


def purge_reports() -> None:
    """Delete old generated reports. Files the user saved with --output are never touched."""
    for report in reports_folder().glob("gastos-*"):
        try:
            if time.time() - report.stat().st_mtime > REPORT_TTL:
                report.unlink()
        except OSError:
            pass  # cleaning up must never break a command


def build_report(db, args) -> dict:
    """Every expense (or one month), oldest first, one line per purchase."""
    where, params = ("", ())
    if args.month:
        where, params = "WHERE substr(coalesce(purchase_date, created_at), 1, 7) = ?", (args.month,)
    rows = db.execute(f"{SELECT_EXPENSES} {where}"
                      " ORDER BY coalesce(e.purchase_date, e.created_at), e.id", params).fetchall()
    if not rows:
        raise ValueError("there are no expenses to report")
    output = args.output
    if output is None:
        folder = reports_folder()
        folder.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        output = folder / f"gastos-{args.month or 'todos'}-{stamp}.{args.format}"
    if output.suffix.lower() != f".{args.format}":
        raise ValueError(f"the output file must end in .{args.format}")
    if args.format == "csv":
        write_csv(rows, output)
    else:
        title = f"Reporte de gastos - {args.month or 'todos'} (generado {date.today().isoformat()})"
        write_pdf(rows, output, title)
    return {"path": str(output.resolve()), "format": args.format, "count": len(rows),
            "totals": totals_by_currency(rows)}


def run(db, args) -> dict:
    if args.command.startswith("method-"):
        return run_method(db, args)
    # Undated expenses count towards the month they were recorded
    in_month = "substr(coalesce(purchase_date, created_at), 1, 7) = ?"
    if args.command == "add":
        return add_expense(db, args)
    if args.command == "report":
        return build_report(db, args)
    if args.command == "update":
        warning = resolve_method(db, args)
        changes = {f: getattr(args, f) for f in (*FIELDS, "status") if getattr(args, f) is not None}
        if args.payment_method or args.payment_method_id:
            changes["payment_method_id"] = args.payment_method_id
        if not changes:
            raise ValueError("nothing to update")
        if changes.get("total") == 0:
            raise ValueError("a total greater than zero is required")
        columns = ", ".join(f"{name} = ?" for name in changes)
        require_found(db.execute(f"UPDATE expenses SET {columns} WHERE id = ?",
                                 (*changes.values(), args.id)), args.id)
        row = db.execute(f"{SELECT_EXPENSES} WHERE e.id = ?", (args.id,)).fetchone()
        return {**public_row(row), "warnings": [warning] if warning else []}
    if args.command == "delete":
        row = db.execute("SELECT drive_path, pending_file FROM expenses WHERE id = ?",
                         (args.id,)).fetchone()
        require_found(db.execute("DELETE FROM expenses WHERE id = ?", (args.id,)), args.id)
        if row["pending_file"]:
            Path(row["pending_file"]).unlink(missing_ok=True)
            return {"deleted": args.id}
        # The copy in Drive is deliberately kept
        return {"deleted": args.id, "kept_in_drive": row["drive_path"]}
    if args.command == "list":
        where, params = (f"WHERE {in_month}", (args.month,)) if args.month else ("", ())
        rows = db.execute(f"{SELECT_EXPENSES} {where} ORDER BY e.id DESC LIMIT ?",
                          (*params, args.limit))
        return {"expenses": [public_row(r) for r in rows]}
    if args.command == "summary":
        selected = args.month or date.today().strftime("%Y-%m")
        rows = db.execute(
            "SELECT currency, category, sum(total) AS total, count(*) AS count FROM expenses"
            f" WHERE {in_month} GROUP BY 1, 2 ORDER BY 1, 3 DESC", (selected,))
        totals = [dict(r) for r in rows]
        methods = db.execute(
            "SELECT currency, coalesce(method_name, 'unassigned') AS payment_method,"
            f" method_last4 AS last4, sum(total) AS total, count(*) AS count FROM ({SELECT_EXPENSES})"
            f" WHERE {in_month} GROUP BY currency, payment_method_id ORDER BY 1, 4 DESC", (selected,))
        return {"month": selected, "totals": totals,
                "by_payment_method": [dict(r) for r in methods]}
    return export_csv(db, args.output)


def run_schema(db, args) -> dict:
    path = database_path()
    if args.command == "db-status":
        return {"version": migrations.current_version(db), "latest": len(migrations.load()),
                "history": migrations.history(db)}
    if args.command == "db-migrate":
        return migrations.move(db, path)
    version = migrations.current_version(db)
    target = version - 1 if args.to is None else args.to
    if not 1 <= target < version:
        raise ValueError(f"cannot roll back from version {version} to {target}")
    return migrations.move(db, path, target)


def ensure_schema(db) -> None:
    """Apply pending migrations, unless the user rolled back on purpose."""
    if migrations.rolled_back(db):
        raise ValueError("the database was rolled back; run db-migrate, or use the older skill"
                         " version that matches it")
    migrations.move(db, database_path())


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # new folders, database and exports are readable by the owner only
    try:
        args = build_parser().parse_args(argv)
        db = connect()
        purge_reports()
        try:
            if args.command.startswith("db-"):
                result = run_schema(db, args)
            elif args.command == "sync":
                ensure_schema(db)
                result = upload_pending(db)
            else:
                ensure_schema(db)
                with db:
                    result = run(db, args)
                # Upload after committing, so a network failure never loses the expense
                if args.command == "add":
                    try:
                        upload = upload_pending(db, result["id"])
                    except (OSError, sqlite3.Error) as error:
                        upload = {"uploaded": [], "pending": [{"error": str(error)}]}
                    if upload["uploaded"]:
                        result["drive"] = "uploaded"
                    elif upload["pending"]:
                        result["drive"] = "pending"
                        result["warnings"].append(
                            "photo upload pending: " + upload["pending"][0]["error"])
        finally:
            db.close()
    except (ValueError, OSError, sqlite3.Error) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
