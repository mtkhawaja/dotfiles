"""Tests scan-secrets.sh through real `git commit` and `git push`, in throwaway repos.

Run: ./scripts/check.sh test scan_secrets
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# Assembled here so that this file doesn't trip the scanner itself.
TOKEN = "ghp_" + "x7Kq2LmZ9vRt4WcY" + "8NbH3sJd6FgP1aQe5TuV"
OWN = "correct-horse battery"


@unittest.skipUnless(shutil.which("gitleaks") and shutil.which("zsh"), "gitleaks or zsh not installed")
class ScanSecretsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "repo"
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        for folder in (".githooks", "scripts"):
            (self.repo / folder).mkdir(parents=True)
        shutil.copy2(REPO / "scripts/scan-secrets.sh", self.repo / "scripts")
        for hook in ("pre-commit", "pre-push"):
            (self.repo / ".githooks" / hook).symlink_to(os.readlink(REPO / ".githooks" / hook))
        subprocess.run(["git", "init", "-q", "--bare", str(self.home / "remote.git")], env=self.env, check=True)
        self.git("init", "-q", "-b", "main")
        for key, value in {
            "user.name": "Test",
            "user.email": "test@example.com",
            "core.hooksPath": ".githooks",
            "remote.origin.url": str(self.home / "remote.git"),
            "remote.origin.fetch": "+refs/heads/*:refs/remotes/origin/*",
        }.items():
            self.git("config", key, value)
        (self.repo / ".gitignore").write_text(".secrets\n")
        (self.repo / ".secrets").write_text(
            f"# note\nexport MY_PASSWORD=\"{OWN}\"\nPLAIN=plain-value-1 # x\nSHORT='main'\nA_USERNAME=public-name\n"
            'export ESCAPED="\\$ab&cd%^ef\\$gh"\nexport JOINED="${PLAIN}-$SHORT"\n'
            "export MULTI='first line\nsecond line'\n"
        )

    def git(self, *args: str, code: int = 0) -> str:
        result = subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, check=False
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, output)
        for secret in (TOKEN, OWN, "plain-value-1"):
            self.assertNotIn(secret, output)
        return output

    def commit(self, text: str, *args: str, code: int = 0) -> str:
        (self.repo / "file.txt").write_text(text)
        self.git("add", ".")
        return self.git("commit", "-qm", "change", *args, code=code)

    def test_ordinary_work_goes_through(self) -> None:
        self.commit("main public-name\n")
        self.git("push", "-q", "origin", "main")
        self.commit("more\n")
        self.git("push", "-q", "origin", "main", "main:other")
        self.git("push", "-q", "origin", ":other")

    def test_commit_is_blocked(self) -> None:
        for text, expected in {
            f"token = {TOKEN}\n": "github-pat",
            f"pw: {OWN}\n": "value of MY_PASSWORD",
            "a plain-value-1 b\n": "value of PLAIN",
            "a $ab&cd%^ef$gh b\n": "value of ESCAPED",
            'copied="\\$ab&cd%^ef\\$gh"\n': "value of ESCAPED",
            "a plain-value-1-main b\n": "value of JOINED",
            "a\nfirst line\nsecond line\nb\n": "value of MULTI",
        }.items():
            with self.subTest(expected=expected):
                self.assertIn(expected, self.commit(text, code=1))
        self.git("rev-parse", "--verify", "-q", "HEAD", code=1)

    def test_commit_is_blocked_when_the_secrets_file_cannot_be_read(self) -> None:
        (self.repo / ".secrets").write_text('export A="unclosed\n')
        self.assertIn("can't read .secrets", self.commit("hi\n", code=1))

    def test_a_force_added_private_file_is_blocked(self) -> None:
        (self.repo / ".secrets").write_text("A=b\n")
        self.git("add", "-f", ".secrets")
        self.assertIn("git-ignored", self.git("commit", "-qm", "oops", code=1))

    def test_push_is_blocked_even_if_a_later_commit_removed_the_secret(self) -> None:
        self.commit("start\n")
        self.git("push", "-q", "origin", "main")
        for text, expected in ((TOKEN, "github-pat"), (OWN, "value of MY_PASSWORD")):
            with self.subTest(expected=expected):
                self.commit(f"key = {text}\n", "--no-verify")
                self.commit("removed\n")
                self.assertIn(expected, self.git("push", "origin", "main", code=1))
                self.git("reset", "-q", "--hard", "origin/main")
        self.assertEqual(self.git("ls-remote", "origin", "main").split()[0], self.git("rev-parse", "HEAD").strip())

    def test_push_is_blocked_by_a_secret_in_a_message(self) -> None:
        self.commit("start\n")
        self.git("push", "-q", "origin", "main")
        for text, expected in ((TOKEN, "github-pat"), (OWN, "value of MY_PASSWORD")):
            with self.subTest(expected=expected):
                self.git("commit", "-q", "--allow-empty", "-m", f"use {text}")
                self.assertIn(expected, self.git("push", "origin", "main", code=1))
                self.git("reset", "-q", "--hard", "origin/main")
                self.git("tag", "-a", "v1", "-m", f"use {text}")
                self.assertIn(expected, self.git("push", "origin", "v1", code=1))
                self.git("tag", "-d", "v1")
        self.git("tag", "-a", "v1", "-m", "first release")
        self.git("push", "-q", "origin", "v1")

    def test_push_is_blocked_by_a_secret_added_in_a_merge(self) -> None:
        self.commit("start\n")
        self.git("push", "-q", "origin", "main")
        for text, expected in ((TOKEN, "github-pat"), (OWN, "value of MY_PASSWORD")):
            with self.subTest(expected=expected):
                self.git("checkout", "-qB", "side")
                self.git("commit", "-q", "--allow-empty", "-m", "side")
                self.git("checkout", "-q", "main")
                self.git("merge", "-q", "--no-ff", "--no-commit", "side")
                self.commit(f"key = {text}\n", "--no-verify")
                self.assertIn(expected, self.git("push", "origin", "main", code=1))
                self.git("reset", "-q", "--hard", "origin/main")

    def test_binary_files_and_diff_settings_hide_nothing(self) -> None:
        (self.repo / ".gitattributes").write_text("*.txt diff=quiet\n")
        self.commit("start\n")
        self.git("push", "-q", "origin", "main")
        utf16 = "".join(f"{c}\0" for c in TOKEN)
        for setting, text, expected in (
            ("color.ui=always", OWN, "value of MY_PASSWORD"),
            ("color.ui=always", TOKEN, "github-pat"),
            ("diff.external=true", OWN, "value of MY_PASSWORD"),
            ("diff.external=true", TOKEN, "github-pat"),
            ("diff.quiet.textconv=true", OWN, "value of MY_PASSWORD"),
            ("diff.quiet.textconv=true", TOKEN, "github-pat"),
            ("diff.quiet.binary=true", OWN, "value of MY_PASSWORD"),
            ("diff.quiet.binary=true", TOKEN, "github-pat"),
            ("diff.quiet.binary=false", f"\0binary {OWN}", "value of MY_PASSWORD"),
            ("diff.quiet.binary=false", f"\0binary {TOKEN}", "github-pat"),
            ("diff.quiet.binary=false", utf16, "github-pat"),
        ):
            with self.subTest(setting=setting, text=text):
                name, value = setting.split("=")
                self.git("config", name, value)
                self.assertIn(expected, self.commit(f"{text}\n", code=1))
                self.commit(f"{text}\n", "--no-verify")
                self.assertIn(expected, self.git("push", "origin", "main", code=1))
                self.git("config", "--unset", name)
                self.git("reset", "-q", "--hard", "origin/main")

    def test_a_secret_can_be_removed(self) -> None:
        self.commit(f"key = {OWN}\n", "--no-verify")
        self.commit("clean\n")

    def test_history_scan_covers_every_branch(self) -> None:
        def scan() -> int:
            return subprocess.run(
                ["/bin/bash", "scripts/scan-secrets.sh", "history"],
                cwd=self.repo, env=self.env, capture_output=True, check=False,
            ).returncode  # fmt: skip

        self.commit("start\n")
        self.assertEqual(scan(), 0)
        self.git("checkout", "-qb", "side")
        self.commit(f"key = {TOKEN}\n", "--no-verify")
        self.git("checkout", "-q", "main")
        self.assertEqual(scan(), 1)

    def test_commit_is_blocked_when_gitleaks_is_missing_or_too_old(self) -> None:
        tools = self.home / "tools"
        tools.mkdir()
        for tool in ("git", "bash", "env"):
            found = shutil.which(tool)
            assert found
            (tools / tool).symlink_to(found)
        self.env["PATH"] = str(tools)
        self.assertIn("gitleaks 8.19 or later is required", self.commit("hi\n", code=1))
        (tools / "gitleaks").write_text("#!/bin/sh\necho 'unknown command' >&2\nexit 1\n")
        (tools / "gitleaks").chmod(0o755)
        self.assertIn("gitleaks 8.19 or later is required", self.commit("hi\n", code=1))


if __name__ == "__main__":
    unittest.main()
