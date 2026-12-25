"""Startup tests for the zsh package, in a throwaway HOME with a stub oh-my-zsh.

A linter can't tell whether a shell still starts; these do. Run: ./scripts/check.sh test zsh
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FILES = (".zshenv", ".zprofile", ".zshrc")


@unittest.skipUnless(shutil.which("zsh"), "zsh not installed")
class ZshStartupTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        package = self.home / ".dotfiles/zsh"
        package.mkdir(parents=True)
        for name in FILES:  # linked as Stow does: .zshenv finds .secrets through its symlink
            shutil.copy(REPO / "zsh" / name, package)
            (self.home / name).symlink_to(package / name)
        # .zshrc relies on oh-my-zsh for compinit only; plugins are not ours to test.
        omz = self.home / ".oh-my-zsh/oh-my-zsh.sh"
        omz.parent.mkdir()
        omz.write_text('autoload -Uz compinit && compinit -u -d "$HOME/.zcompdump"\n')

    def zsh(self, *args: str) -> str:
        """Runs zsh, which must succeed and print nothing to stderr; returns its stdout."""
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "TERM": "xterm-256color"}
        result = subprocess.run(
            ["zsh", *args],
            cwd=self.home, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        return result.stdout

    def test_interactive_shell_starts_cleanly(self) -> None:
        for flags in ("-ic", "-lic"):
            with self.subTest(flags=flags):
                out = self.zsh(flags, "whence -w clone; alias dot; print $HISTSIZE")
                self.assertEqual(out, "clone: function\ndot='cd ~/.dotfiles'\n100000\n")

    def test_scripts_get_path_and_secrets_silently(self) -> None:
        (self.home / ".dotfiles/.secrets").write_text("export TEST_TOKEN=from-secrets\n")
        out = self.zsh("-c", "print -l $TEST_TOKEN $path").splitlines()  # any output from .zshenv would come first
        self.assertEqual(out[0], "from-secrets")
        self.assertIn(f"{self.home}/.local/bin/scripts/utility", out)

    def test_scripts_get_cli_settings(self) -> None:
        out = self.zsh("-c", "print $GLAB_SEND_TELEMETRY $GLAB_CHECK_UPDATE $CF_SEND_TELEMETRY")
        self.assertEqual(out, "false false false\n")

    def test_nested_shells_do_not_repeat_path_entries(self) -> None:
        path = self.zsh("-c", "zsh -c 'zsh -c \"print -l \\$path\"'").splitlines()
        self.assertEqual(len(path), len(set(path)), path)


if __name__ == "__main__":
    unittest.main()
