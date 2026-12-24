"""Black-box tests for fix-ssh.sh, on throwaway folders only. Run: ./scripts/check.sh test fix_ssh"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin/.local/bin/scripts/utility/fix-ssh.sh"


@unittest.skipUnless(shutil.which("zsh"), "zsh not installed")
class FixSshTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.ssh = self.home / ".ssh"

    def fix(self, *args: str, code: int = 0) -> str:
        """Runs the script, which logs to stderr, and returns that log."""
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "TERM": "xterm-256color"}
        result = subprocess.run(
            ["zsh", "-f", str(SCRIPT), *args],
            cwd=self.home, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stderr

    def add(self, path: Path, mode: int) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n")
        path.chmod(mode)
        return path

    def assert_mode(self, path: Path, expected: int) -> None:
        self.assertEqual(oct(path.stat().st_mode & 0o777), oct(expected), path.name)

    def test_sets_the_mode_for_each_kind_of_file(self) -> None:
        expected = {
            "config": 0o600,
            "authorized_keys": 0o600,
            "authorized_keys2": 0o600,
            "known_hosts": 0o644,
            "known_hosts.old": 0o644,
            "id_ed25519.pub": 0o644,
            "id_ed25519": 0o600,
            "work key": 0o600,  # unknown names are treated as private keys
        }
        for name in expected:
            self.add(self.ssh / name, 0o666)
        self.ssh.chmod(0o755)
        for _ in range(2):  # a second run must leave the same result
            self.fix()
            self.assert_mode(self.ssh, 0o700)
            for name, mode in expected.items():
                self.assert_mode(self.ssh / name, mode)

    def test_leaves_symlink_targets_and_subfolders_alone(self) -> None:
        tracked = self.add(self.home / "repo/config", 0o664)
        nested = self.add(self.ssh / "config.d/work.conf", 0o664)
        nested.parent.chmod(0o755)
        (self.ssh / "config").symlink_to(tracked)
        self.fix()
        self.assert_mode(tracked, 0o664)
        self.assert_mode(nested, 0o664)
        self.assert_mode(nested.parent, 0o755)

    def test_uses_the_folder_given_instead_of_the_default(self) -> None:
        default = self.add(self.ssh / "id_rsa", 0o644)
        other = self.add(self.home / "other keys/id_rsa", 0o644)
        self.fix(str(other.parent))
        self.assert_mode(other, 0o600)
        self.assert_mode(default, 0o644)

    def test_creates_a_missing_folder(self) -> None:
        self.assertIn("complete", self.fix())
        self.assert_mode(self.ssh, 0o700)

    def test_rejects_a_path_that_is_not_a_folder(self) -> None:
        file = self.add(self.home / "file", 0o644)
        self.assertIn("not a directory", self.fix(str(file), code=1))
        self.assert_mode(file, 0o644)


if __name__ == "__main__":
    unittest.main()
