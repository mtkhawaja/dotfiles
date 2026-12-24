"""Black-box tests for commit_as_executable.sh, in a throwaway repo. Run: ./scripts/check.sh test executable"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin/.local/bin/scripts/utility/commit_as_executable.sh"


class CommitAsExecutableTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.env = {"HOME": str(self.repo), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        for name in ("tool.sh", "other.txt"):
            (self.repo / name).write_text("one\n")
            (self.repo / name).chmod(0o644)
        self.git("add", ".")
        self.git("commit", "-qm", "start")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, check=True
        ).stdout.strip()

    def commit(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(SCRIPT), *args], cwd=self.repo, env=self.env, capture_output=True, text=True, check=False
        )

    def check_commits_only_the_mode(self) -> None:
        (self.repo / "other.txt").write_text("two\n")
        self.git("add", "other.txt")
        result = self.commit("tool.sh")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.git("ls-tree", "HEAD", "tool.sh").startswith("100755"))
        self.assertEqual(self.git("show", "--format=", "--name-only", "HEAD"), "tool.sh")
        self.assertEqual(self.git("status", "--porcelain"), "M  other.txt")

    def test_commits_the_mode_and_nothing_else(self) -> None:
        self.check_commits_only_the_mode()

    def test_works_where_git_ignores_file_modes(self) -> None:  # as on Windows
        self.git("config", "core.fileMode", "false")
        self.check_commits_only_the_mode()

    def test_rejects_a_missing_file(self) -> None:
        for args in ((), ("nope.sh",)):
            with self.subTest(args=args):
                result = self.commit(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("File does not exist", result.stdout)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")


if __name__ == "__main__":
    unittest.main()
