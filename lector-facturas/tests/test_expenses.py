import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "expenses.py"


class ExpensesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_script(self, *args):
        env = {**os.environ, "EXPENSES_DB": str(self.folder / "test.db")}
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
