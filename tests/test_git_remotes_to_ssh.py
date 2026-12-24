"""Black-box tests for git-remotes-to-ssh.sh, in a throwaway repo. Run: ./scripts/check.sh test remotes"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin/.local/bin/scripts/utility/git-remotes-to-ssh.sh"
HTTPS = "https://github.com/me/repo.git"
SSH = "git@github.com:me/repo.git"


class GitRemotesToSshTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-q")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, check=True
        ).stdout.strip()

    def convert(self, *args: str, code: int = 0, cwd: Path | None = None) -> str:
        result = subprocess.run(
            ["/bin/bash", str(SCRIPT), *args],
            cwd=cwd or self.repo, env=self.env, capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def url(self, remote: str) -> str:
        return self.git("config", f"remote.{remote}.url")

    def test_converts_every_https_remote_and_reruns_safely(self) -> None:
        urls = {
            "origin": (HTTPS, SSH),
            "nested": ("https://gitlab.com/group/sub/repo", "git@gitlab.com:group/sub/repo"),
            "ssh": ("git@host.com:me/repo.git", "git@host.com:me/repo.git"),
            "local": ("/srv/repo.git", "/srv/repo.git"),
        }
        for name, (before, _) in urls.items():
            self.git("remote", "add", name, before)
        self.assertIn("2 remote(s) updated", self.convert())
        self.assertIn("0 remote(s) updated", self.convert())
        self.assertEqual({name: self.url(name) for name in urls}, {name: after for name, (_, after) in urls.items()})

    def test_drops_a_login_embedded_in_the_url(self) -> None:
        self.git("remote", "add", "origin", "https://user:secret@github.com/me/repo.git")
        self.convert()
        self.assertEqual(self.url("origin"), SSH)

    def test_converts_only_the_named_remotes(self) -> None:
        self.git("remote", "add", "origin", HTTPS)
        self.git("remote", "add", "other", HTTPS)
        self.convert("other")
        self.assertEqual((self.url("origin"), self.url("other")), (HTTPS, SSH))

    def test_dry_run_changes_nothing(self) -> None:
        self.git("remote", "add", "origin", HTTPS)
        self.assertIn("1 remote(s) would change", self.convert("--dry-run"))
        self.assertEqual(self.url("origin"), HTTPS)

    def test_reports_mistakes(self) -> None:
        self.assertIn("no remotes", self.convert(code=1))
        self.git("remote", "add", "origin", HTTPS)
        self.assertIn("no such remote: 'nope'", self.convert("nope", code=1))
        self.assertIn("unknown option '--nope'", self.convert("--nope", code=1))
        self.assertIn("not inside a git repository", self.convert(code=1, cwd=self.home))


if __name__ == "__main__":
    unittest.main()
