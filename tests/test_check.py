"""Runs a copy of check.sh on a small throwaway repo that breaks one rule at a time.

shellcheck, npx and uvx are stubs, so this covers check.sh's own rules and that a failing
tool fails the run, not what those tools find. Run: ./scripts/check.sh test test_check
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/check.sh"
BASH = "#!/usr/bin/env bash\n"
TEST = "def test_it(): pass\n"


@unittest.skipUnless(shutil.which("zsh") and shutil.which("jq"), "zsh or jq not installed")
class CheckTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        for tool in ("shellcheck", "npx", "uvx"):
            self.stub(tool, "exit 0")
        self.write("scripts/check.sh", SCRIPT.read_text())
        self.write("tests/test_check.py", TEST)
        self.write("bin/tool", BASH + "echo hi\n")
        self.write("tests/test_tool.py", TEST)
        self.write("zsh/.zshrc", "alias a=b\n")
        self.write("data.json", "{}\n")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def stub(self, tool: str, body: str) -> None:
        path = self.root / "stubs" / tool
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def write(self, name: str, text: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def check(self, *args: str) -> tuple[int, str]:
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        env = {"HOME": str(self.root), "PATH": f"{self.root}/stubs:{os.environ['PATH']}"}
        result = subprocess.run(
            ["/bin/bash", str(self.repo / "scripts/check.sh"), *args],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
        )  # fmt: skip
        return result.returncode, result.stdout + result.stderr

    def assert_fails(self, expected: str, *args: str) -> None:
        code, output = self.check(*args)
        self.assertNotEqual(code, 0, output)
        self.assertIn(expected, output)

    def test_a_clean_repo_passes(self) -> None:
        code, output = self.check("lint")
        self.assertEqual(code, 0, output)
        self.assertIn("All checks passed.", output)

    def test_a_failing_tool_fails_lint(self) -> None:
        for tool in ("shellcheck", "npx", "uvx"):
            with self.subTest(tool=tool):
                self.stub(tool, f"echo {tool} complains; exit 1")
                self.assert_fails(f"{tool} complains", "lint")
                self.stub(tool, "exit 0")

    def test_bash_style_rules(self) -> None:
        old = "needs bash 4 or later"
        for line, expected in {
            f"echo {'a' * 116}": "longer than 120",
            "fooBar() { :; }": "lower_snake_case",
            "function foo() { :; }": "lower_snake_case",
            "mapfile -t x": old,
            "declare -A x": old,
            'echo "${x,,}"': old,
            "ls |& cat": old,
            "ls &>>log": old,
        }.items():
            with self.subTest(line=line):
                self.write("bin/tool", f"{BASH}{line}\n")
                self.assert_fails(expected, "lint")
        self.write("bin/tool", f"{BASH}echo {'a' * 115}\n")
        self.assertEqual(self.check("lint")[0], 0)

    def test_zsh_style_rules(self) -> None:
        for line, expected in {
            f"echo {'a' * 116}": "longer than 120",
            "fooBar() { :; }": "lower_snake_case",
            "if [ -n $x ]; then :; fi": "use [[ ]]",
        }.items():
            with self.subTest(line=line):
                self.write("zsh/.zshrc", f"{line}\n")
                self.assert_fails(expected, "lint")

    def test_static_catches_syntax_errors(self) -> None:
        for name, text in {"bin/tool": BASH + "if\n", "zsh/.zshrc": "if\n", "data.json": "{\n"}.items():
            with self.subTest(name=name):
                before = (self.repo / name).read_text()
                self.write(name, text)
                self.assertNotEqual(self.check("static")[0], 0)
                self.write(name, before)

    def test_every_script_needs_a_test_file(self) -> None:
        for name, text in {
            "bin/new-tool": BASH,
            "bin/new-tool.sh": "echo hi\n",
            "hooks/new_tool": "#!/usr/bin/env python3\n",
            "scripts/new_tool.py": "print()\n",
            "bin/new-tool.zsh": "#!/usr/bin/env zsh\n",
        }.items():
            with self.subTest(name=name):
                self.write(name, text)
                self.assert_fails(f"{name} has no tests; add them in tests/test_new_tool.py", "static")
                self.write("tests/test_new_tool.py", "")  # an empty file is not enough
                self.assert_fails(f"{name} has no tests", "static")
                self.write("tests/test_new_tool.py", TEST)
                code, output = self.check("static")
                self.assertEqual(code, 0, output)
                (self.repo / name).unlink()
                (self.repo / "tests/test_new_tool.py").unlink()

    def test_test_group_passes_filters_and_the_exit_code_on(self) -> None:
        self.write("scripts/run_tests.py", "import sys\nprint(sys.argv[1:])\nsys.exit(len(sys.argv) - 1)\n")
        self.assertEqual(self.check("test")[0], 0)
        self.assert_fails("['a', 'b']", "test", "a", "b")

    def test_rejects_an_unknown_group(self) -> None:
        self.assert_fails("unknown check group 'nope'", "nope")


if __name__ == "__main__":
    unittest.main()
