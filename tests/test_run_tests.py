"""Runs a copy of run_tests.py on a made-up test folder. Run: ./scripts/check.sh test run_tests"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/run_tests.py"
SAMPLE = """import unittest
class Sample(unittest.TestCase):
    def test_good(self): pass
    def test_bad(self): self.fail("broken on purpose")
    @unittest.skip("why")
    def test_later(self): pass
"""


class RunTestsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "scripts").mkdir()
        (self.root / "tests").mkdir()
        shutil.copy2(SCRIPT, self.root / "scripts")
        (self.root / "tests/test_sample.py").write_text(SAMPLE)

    def run_tests(self, *args: str) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, str(self.root / "scripts/run_tests.py"), *args],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        return result.returncode, result.stdout + result.stderr

    def test_a_failing_test_fails_the_run_and_is_shown(self) -> None:
        code, output = self.run_tests()
        self.assertEqual(code, 1)
        self.assertIn("broken on purpose", output)
        self.assertIn("3 tests: 1 passed, 1 failed, 1 skipped", output)

    def test_filters_by_name(self) -> None:
        code, output = self.run_tests("good", "later")
        self.assertEqual(code, 0)
        self.assertIn("2 tests: 1 passed, 0 failed, 1 skipped", output)

    def test_a_filter_matching_nothing_fails(self) -> None:
        self.assertEqual(self.run_tests("nope"), (1, "no tests match: nope\n"))

    def test_a_test_file_that_does_not_load_fails(self) -> None:
        (self.root / "tests/test_sample.py").write_text("import nosuchmodule\n")
        self.assertEqual(self.run_tests()[0], 1)


if __name__ == "__main__":
    unittest.main()
