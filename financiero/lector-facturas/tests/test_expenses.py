import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "expenses.py"


class ExpensesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_script(self, *args, **extra):
        env = {**os.environ, "EXPENSES_DB": str(self.folder / "test.db"),
               "EXPENSES_DRIVE_REMOTE": "", **extra}
        process = subprocess.run([sys.executable, str(SCRIPT), *args],
                                 capture_output=True, text=True, env=env)
        return json.loads(process.stdout)

    def test_text_expense_lifecycle(self):
        added = self.run_script("add", "--source", "text", "--total", "200000",
                                "--description", "cervezas", "--category", "leisure")
        self.assertEqual((added["id"], added["currency"], added["warnings"]), (1, "COP", []))
        self.assertEqual(self.run_script("update", "1", "--total", "180000")["total"], 180000)
        self.assertEqual(self.run_script("summary")["totals"][0]["total"], 180000)
        self.assertTrue(self.run_script("delete", "1")["ok"])
        self.assertEqual(self.run_script("list")["expenses"], [])

    def test_text_is_normalized(self):
        added = self.run_script("add", "--source", "text", "--total", "5",
                                "--description", "  cervezas \t\n  frias ", "--merchant", "   ",
                                "--currency", " usd ")
        self.assertEqual((added["description"], added["merchant"], added["currency"]),
                         ("cervezas frias", None, "USD"))
        updated = self.run_script("update", "1", "--city", "\tSanta   Marta ")
        self.assertEqual(updated["city"], "Santa Marta")

    def test_photo_warnings_and_repeated_image(self):
        image = self.folder / "photo.jpg"
        image.write_bytes(b"\xff\xd8\xff fake jpeg")
        args = ("add", "--source", "photo", "--total", "100", "--item", "a=10", "--image", str(image))
        added = self.run_script(*args)
        self.assertEqual(added["status"], "review")
        self.assertEqual(len(added["warnings"]), 3)
        self.assertIn("already saved", self.run_script(*args)["error"])

    def test_errors_are_json(self):
        for args in (("add", "--source", "text"), ("add", "--source", "text", "--total", "nan"),
                     ("delete", "9"), ("summary", "--month", "x"), ("unknown",)):
            self.assertFalse(self.run_script(*args)["ok"], args)

    def fake_drive(self, exit_code):
        """A stand-in rclone that logs its arguments."""
        rclone = self.folder / "rclone"
        rclone.write_text(f'#!/bin/sh\necho "$@" >> "{self.folder}/calls"\n'
                          f'echo "no network" >&2\nexit {exit_code}\n')
        rclone.chmod(0o755)
        return {"EXPENSES_DRIVE_REMOTE": "gdrive:Facturas",
                "PATH": f"{self.folder}{os.pathsep}{os.environ['PATH']}"}

    def test_failed_upload_is_kept_and_retried(self):
        image = self.folder / "photo.jpg"
        image.write_bytes(b"\xff\xd8\xff fake jpeg")
        added = self.run_script("add", "--source", "photo", "--total", "200000", "--merchant",
                                "Éxito Ñ/..", "--date", "2026-12-20", "--image", str(image),
                                **self.fake_drive(1))
        self.assertEqual((added["ok"], added["drive"], added["status"]), (True, "pending", "ready"))
        image.unlink()  # the agent's cache expires
        self.assertEqual(len(list((self.folder / "pending").iterdir())), 1)
        self.assertEqual(self.run_script("sync", **self.fake_drive(0))["uploaded"], [1])
        self.assertEqual(list((self.folder / "pending").iterdir()), [])
        path = self.run_script("list")["expenses"][0]["drive_path"]
        self.assertRegex(path, r"^gdrive:Facturas/2026/12/2026-12-20_exito-n_200000_id1_\w{8}\.jpg$")
        self.assertIn("copyto --immutable", (self.folder / "calls").read_text())
        self.assertEqual(self.run_script("delete", "1")["kept_in_drive"], path)

    def test_drive_problems_never_lose_the_expense(self):
        def add(number, **env):
            image = self.folder / f"{number}.jpg"
            image.write_bytes(b"\xff\xd8\xff" + str(number).encode())
            return self.run_script("add", "--source", "photo", "--total", str(number), "--merchant",
                                   "x", "--date", "2026-12-20", "--image", str(image), **env)

        remote = "gdrive:Facturas"
        missing = add(1, EXPENSES_DRIVE_REMOTE=remote, PATH=str(self.folder / "empty"))
        silent = self.fake_drive(1)
        (self.folder / "rclone").write_text("#!/bin/sh\necho >&2\nexit 1\n")
        blank = add(2, **silent)
        for result in (missing, blank):
            self.assertEqual((result["ok"], result["drive"]), (True, "pending"), result)
        # The local queue cannot be created: a file is in the way
        for file in (self.folder / "pending").iterdir():
            file.unlink()
        (self.folder / "pending").rmdir()
        (self.folder / "pending").write_text("")
        blocked = add(3, **silent)
        self.assertTrue(blocked["ok"])
        self.assertIn("not uploaded", blocked["warnings"][0])
        self.assertEqual(len(self.run_script("list")["expenses"]), 3)

    def test_payment_methods(self):
        def add(method):
            return self.run_script("add", "--source", "text", "--total", "10",
                                   "--payment-method", method)

        self.assertEqual(add("visa bancol")["warnings"], [])  # nothing registered yet
        visa = self.run_script("method-add", "--name", "VISA Bancolombia", "--type", "credit",
                               "--last4", "1234", "--alias", "visa bancol", "--alias", "visa")
        self.assertEqual((visa["last4"], visa["linked_expenses"]), ("1234", 1))
        self.run_script("method-add", "--name", "VISA Davivienda", "--type", "debit",
                        "--last4", "9876", "--alias", "visa")
        self.assertEqual(add("tarjeta VISA Bancol")["method_name"], "VISA Bancolombia")
        self.assertEqual(add("tarjeta ****9876")["method_name"], "VISA Davivienda")
        ambiguous = add("visa")
        self.assertIn("ambiguous", ambiguous["warnings"][-1])
        fixed = self.run_script("update", str(ambiguous["id"]), "--payment-method-id", "2")
        self.assertEqual(fixed["method_last4"], "9876")
        self.assertIn("unknown", add("nequi")["warnings"][-1])
        self.assertEqual(add("visa 4111 1111 1111 1111")["payment_method"], "visa ****1111")
        full = self.run_script("method-add", "--name", "x", "--type", "cash",
                               "--last4", "4111111111111111")
        self.assertNotIn("4111", full["error"])
        summary = self.run_script("summary")["by_payment_method"]
        self.assertIn("VISA Bancolombia", [row["payment_method"] for row in summary])
        self.run_script("method-delete", "1")
        self.assertIsNone(self.run_script("list", "--limit", "100")["expenses"][-1]["method_name"])

    def legacy_database(self):
        """The table as the first version created it, before migrations existed."""
        db = sqlite3.connect(self.folder / "test.db")
        db.execute("""CREATE TABLE expenses (
            id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
            source TEXT NOT NULL, image_hash TEXT UNIQUE, items TEXT,
            description TEXT, merchant TEXT, tax_id TEXT, address TEXT, city TEXT,
            purchase_date TEXT, total REAL, tax REAL, currency TEXT,
            payment_method TEXT, category TEXT)""")
        db.execute("INSERT INTO expenses (created_at, status, source, total, description)"
                   " VALUES ('2026-12-01', 'ready', 'text', 7, 'old')")
        db.commit()
        db.close()

    def test_legacy_data_is_migrated_and_backed_up(self):
        self.legacy_database()
        self.assertEqual(self.run_script("list")["expenses"][0]["description"], "old")
        status = self.run_script("db-status")
        self.assertEqual((status["version"], len(status["history"])), (4, 4))
        self.assertEqual(len(list((self.folder / "backups").iterdir())), 1)

    def test_rollback_and_migrate_again(self):
        self.run_script("add", "--source", "text", "--total", "7")
        self.run_script("method-add", "--name", "Nequi", "--type", "wallet")
        down = self.run_script("db-rollback", "--to", "1")
        self.assertEqual((down["from"], down["to"]), (4, 1))
        self.assertTrue(Path(down["backup"]).is_file())
        self.assertIn("rolled back", self.run_script("list")["error"])
        self.assertFalse(self.run_script("db-rollback")["ok"])
        self.assertTrue(self.run_script("db-migrate")["ok"])
        self.assertEqual(self.run_script("list")["expenses"][0]["total"], 7)
        self.assertEqual(self.run_script("method-list")["payment_methods"], [])

    def test_bank_column_keeps_existing_methods(self):
        self.run_script("method-add", "--name", "VISA", "--type", "credit", "--bank", "Bancolombia")
        self.assertEqual(self.run_script("db-rollback")["to"], 3)
        self.run_script("db-migrate")
        method = self.run_script("method-list")["payment_methods"][0]
        self.assertEqual((method["name"], method["bank"]), ("VISA", None))
        updated = self.run_script("method-update", "1", "--bank", "Bancolombia")
        self.assertEqual(updated["bank"], "Bancolombia")

    def test_failed_migration_changes_nothing(self):
        sys.path.insert(0, str(SCRIPT.parent))
        self.addCleanup(sys.path.remove, str(SCRIPT.parent))
        import migrations

        def broken(db):
            db.execute("CREATE TABLE half_done (x)")
            raise ValueError("boom")

        self.run_script("add", "--source", "text", "--total", "7")
        path = self.folder / "test.db"
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        steps = migrations.load() + [(5, "broken", SimpleNamespace(up=broken))]
        with self.assertRaises(ValueError):
            migrations.move(db, path, migrations=steps)
        self.assertEqual(migrations.current_version(db), 4)
        self.assertEqual(migrations.columns(db, "half_done"), set())

    def test_photo_without_path_warns(self):
        added = self.run_script("add", "--source", "photo", "--total", "1", "--merchant", "x",
                                "--date", "2026-12-20", **self.fake_drive(0))
        self.assertIn("not uploaded", added["warnings"][0])
        self.assertFalse((self.folder / "calls").exists())

    def test_report_defaults_to_pdf(self):
        self.assertIn("no expenses", self.run_script("report")["error"])
        for number in range(60):
            self.run_script("add", "--source", "text", "--total", str(1000 + number),
                            "--date", "2026-12-20", "--merchant", "Éxito (Calle \\ 5)",
                            "--description", "cervezas", "--payment-method", "VISA")
        report = self.run_script("report")
        self.assertEqual((report["format"], report["count"]), ("pdf", 60))
        data = Path(report["path"]).read_bytes()
        self.assertTrue(data.startswith(b"%PDF-") and data.endswith(b"%%EOF\n"))
        self.assertGreater(data.count(b"/Type /Page /Parent"), 1)
        self.assertIn("Éxito".encode("cp1252"), data)
        # Every cross-reference offset points at its object
        table = data[int(data.rsplit(b"startxref\n", 1)[1].split()[0]):]
        for number, offset in enumerate(re.findall(rb"(\d{10}) 00000 n", table), 1):
            self.assertTrue(data[int(offset):].startswith(b"%d 0 obj" % number))

    def test_old_reports_are_removed(self):
        self.run_script("add", "--source", "text", "--total", "5")
        first = Path(self.run_script("report")["path"])
        kept = self.folder / "mine.pdf"
        self.run_script("report", "--output", str(kept))
        for path in (first, kept):
            os.utime(path, (0, 0))
        self.run_script("list")
        self.assertFalse(first.exists())
        self.assertTrue(kept.exists())

    def test_csv_report(self):
        self.run_script("add", "--source", "text", "--total", "5", "--date", "2026-11-02",
                        "--merchant", "=1+1", "--description", "a", "--payment-method", "nequi")
        report = self.run_script("report", "--format", "csv", "--month", "2026-11")
        lines = Path(report["path"]).read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(lines, ["fecha,nombre,descripcion,medio_de_pago,total,moneda",
                                 "2026-11-02,'=1+1,a,nequi,5.0,COP"])
        self.assertFalse(self.run_script("report", "--month", "2026-01")["ok"])
        self.assertFalse(self.run_script("report", "--output", report["path"])["ok"])

    def test_export_never_overwrites(self):
        target = self.folder / "other.csv"
        target.write_text("keep")
        link = self.folder / "link.csv"
        link.symlink_to(target)
        for path in (target, link, self.folder / "notes.txt"):
            self.assertFalse(self.run_script("export", "--output", str(path))["ok"], path)
        self.assertEqual(target.read_text(), "keep")

    def test_files_are_private(self):
        database = self.folder / "test.db"
        database.touch(mode=0o644)
        database.chmod(0o644)
        self.run_script("export", "--output", str(self.folder / "out.csv"))
        for path in (database, self.folder / "out.csv"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600, path)

    def test_rejects_bad_images(self):
        text = self.folder / "secret.jpg"
        text.write_text("root:x:0:0")
        huge = self.folder / "huge.jpg"
        with huge.open("wb") as file:
            file.write(b"\xff\xd8\xff")
            file.truncate(33 * 1024 * 1024)
        for path in (text, huge, self.folder, Path("/dev/zero")):
            result = self.run_script("add", "--source", "photo", "--total", "1", "--image", str(path))
            self.assertFalse(result["ok"], path)

    def test_number_limits(self):
        huge_id = "9" * 30
        for args in (("delete", huge_id), ("update", huge_id, "--city", "x"),
                     ("list", "--limit", "-1"), ("add", "--source", "text", "--total", "1e308")):
            self.assertFalse(self.run_script(*args)["ok"], args)

    def test_export_neutralizes_formulas(self):
        self.run_script("add", "--source", "text", "--total", "1", "--description", "=1+1")
        output = self.folder / "out.csv"
        self.assertEqual(self.run_script("export", "--output", str(output))["count"], 1)
        self.assertIn("'=1+1", output.read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
