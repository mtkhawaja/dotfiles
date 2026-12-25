"""Runs setup.sh for real, in a throwaway HOME holding a copy of this repo.

On macOS it runs under /bin/bash, which is 3.2: the oldest bash the scripts support.
Run: ./scripts/check.sh test setup
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOGS = ".dotfiles-setup"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"


@unittest.skipUnless(shutil.which("stow"), "GNU Stow not installed")
class SetupTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.dotfiles = self.home / ".dotfiles"
        # Tracked and new files only, so never .secrets or private account files.
        listing = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=REPO, capture_output=True, text=True, check=True,
        )  # fmt: skip
        for name in filter(None, listing.stdout.split("\0")):
            source, target = REPO / name, self.dotfiles / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_symlink() or source.is_file():
                shutil.copy2(source, target, follow_symlinks=False)
            elif source.is_dir():  # the nvim submodule
                target.mkdir()

    def run_setup(self) -> str:
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"]}
        result = subprocess.run(
            [BASH, str(self.dotfiles / "setup.sh")],
            cwd=self.home, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def snapshot(self) -> dict[str, tuple[int, str]]:
        """Every file and link under HOME except the logs: its mode, and its content or target."""
        found = {}
        for folder, dirs, files in os.walk(self.home):
            dirs[:] = [d for d in dirs if d != LOGS]
            for name in (*files, *dirs):
                path = Path(folder, name)
                mode = path.lstat().st_mode
                if path.is_symlink():
                    found[str(path)] = (mode, os.readlink(path))
                elif path.is_file():
                    found[str(path)] = (mode, path.read_bytes().hex())
        return found

    def test_links_configs_and_changes_nothing_when_rerun(self) -> None:
        self.run_setup()
        for name in (
            ".zshrc",
            ".gitconfig",
            ".config/rex/init.lua",
            ".sonar/sonarqube-cli/cli-config.properties",
            ".claude/settings.json",
            ".ssh/config",
        ):
            self.assertTrue((self.home / name).resolve().is_relative_to(self.dotfiles), name)
        for name in (".ssh", ".gnupg", ".claude", ".config/rex", ".sonar/sonarqube-cli"):
            self.assertFalse((self.home / name).is_symlink(), f"{name} must stay outside the repo")
        self.assertEqual((self.dotfiles / ".secrets").stat().st_mode & 0o777, 0o600)
        before = self.snapshot()
        self.run_setup()
        self.assertEqual(self.snapshot(), before)

    def test_enables_the_git_hooks_but_keeps_another_hooks_path(self) -> None:
        def git(*args: str) -> str:
            command = ["git", "-C", str(self.dotfiles), *args]
            return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()

        git("init", "-q")
        self.assertIn("Enabled the secret-scanning git hooks", self.run_setup())
        self.assertEqual(git("config", "--local", "core.hooksPath"), ".githooks")
        self.assertNotIn("Enabled the secret-scanning", self.run_setup())
        git("config", "core.hooksPath", "mine")
        self.assertIn("core.hooksPath is 'mine'", self.run_setup())
        self.assertEqual(git("config", "--local", "core.hooksPath"), "mine")

    def test_migrates_an_existing_gitconfig_and_warns(self) -> None:
        original = "[user]\n\temail = old@corp.com\n"
        (self.home / ".gitconfig").write_text(original)
        self.assertIn("sets a git identity for every folder. Run 'git account setup'", self.run_setup())
        self.assertEqual((self.home / ".gitconfig.d/local.config").read_text(), original)
        (backup,) = (self.home / LOGS).glob("backup.*/*.gitconfig")
        self.assertEqual(backup.read_text(), original)


if __name__ == "__main__":
    unittest.main()
