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

    def test_photo_warnings_and_repeated_image(self):
        image = self.folder / "photo.jpg"
        image.write_bytes(b"fake image")
        args = ("add", "--source", "photo", "--total", "100", "--item", "a=10", "--image", str(image))
        added = self.run_script(*args)
        self.assertEqual(added["status"], "review")
        self.assertEqual(len(added["warnings"]), 3)
        self.assertIn("already saved", self.run_script(*args)["error"])

    def test_errors_are_json(self):
        for args in (("add", "--source", "text"), ("add", "--source", "text", "--total", "nan"),
                     ("delete", "9"), ("summary", "--month", "x"), ("unknown",)):
            self.assertFalse(self.run_script(*args)["ok"], args)

    def test_export_neutralizes_formulas(self):
        self.run_script("add", "--source", "text", "--total", "1", "--description", "=1+1")
        output = self.folder / "out.csv"
        self.assertEqual(self.run_script("export", "--output", str(output))["count"], 1)
        self.assertIn("'=1+1", output.read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
