"""Behaviour tests for bin/.local/bin/scripts/utility/git-account.py.

Each test runs the script against a throwaway HOME holding copies of the repo's
tracked git and SSH config, with a scratch ssh-agent loaded with generated keys.
Nothing outside the temporary directories is read or written.

Run: ./scripts/check.sh test   (or: python3 -m unittest discover -s tests -v)
Needs git >= 2.36, ssh, ssh-agent, ssh-keygen; zsh for the `clone` tests.
"""

from __future__ import annotations

import os
import pty
import re
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "bin/.local/bin/scripts/utility/git-account.py"
PERSONAL = "36654508+mtkhawaja@users.noreply.github.com"
KEYS = {"acme": "Acme (me)", "corp": "Corp Bitbucket"}


class GitAccountTest(unittest.TestCase):
    agent_dir: Path
    agent_env: dict[str, str]

    @classmethod
    def setUpClass(cls) -> None:
        # Short path: unix socket paths are limited to ~104 bytes.
        cls.agent_dir = Path(tempfile.mkdtemp(prefix="ga-"))
        sock = cls.agent_dir / "agent.sock"
        subprocess.run(["ssh-agent", "-a", str(sock)], check=True, capture_output=True)
        cls.agent_env = {"SSH_AUTH_SOCK": str(sock)}
        for name, label in KEYS.items():
            key = cls.agent_dir / name
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", label, "-f", str(key)], check=True)
            subprocess.run(["ssh-add", "-q", str(key)], env={**os.environ, **cls.agent_env}, check=True)

    @classmethod
    def tearDownClass(cls) -> None:
        subprocess.run(["ssh-agent", "-k"], env={**os.environ, **cls.agent_env}, capture_output=True, check=False)
        shutil.rmtree(cls.agent_dir, ignore_errors=True)

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolved: on macOS $TMPDIR is under /var -> /private/var, and git matches gitdir
        # rules against the real path, so an unresolved HOME would break ~/source-code/ rules.
        self.home = Path(tmp.name).resolve()
        # The tracked config, as setup.sh would link it (copied, so tests never write to the repo).
        shutil.copy(REPO / "git/.gitconfig", self.home / ".gitconfig")
        (self.home / ".gitconfig.d").mkdir()
        shutil.copy(REPO / "git/.gitconfig.d/personal.config", self.home / ".gitconfig.d")
        (self.home / ".ssh/config.d").mkdir(parents=True)
        # OpenSSH resolves `~` from the passwd entry, not $HOME (macOS honours $HOME; Linux
        # doesn't), so point the Include at the throwaway home and run ssh with -F.
        config = (REPO / "ssh/.ssh/config").read_text()
        (self.home / ".ssh/config").write_text(config.replace("~/.ssh/config.d/", f"{self.home}/.ssh/config.d/"))
        shim = self.home / "bin/ssh"
        shim.parent.mkdir()
        shim.write_text(f'#!/bin/sh\nexec {shutil.which("ssh")} -F "$HOME/.ssh/config" "$@"\n')
        shim.chmod(0o755)
        self.env = {
            **os.environ,
            **self.agent_env,
            "HOME": str(self.home),
            "PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG_GLOBAL"):
            self.env.pop(var, None)

    # --- helpers ---

    def ga(self, *args: str, cwd: Path | None = None, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=cwd or self.home,
            env=self.env,
            input=stdin if stdin is not None else "",
            capture_output=True,
            text=True,
            check=False,
        )

    def ok(self, *args: str) -> str:
        result = self.ga(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def fails(self, *args: str, message: str) -> None:
        result = self.ga(*args)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr + result.stdout)

    def interact(self, args: Sequence[str], answers: Sequence[tuple[str, str]], status: int = 0) -> str:
        """Runs the script on a terminal, sending each reply once its prompt appears; returns the output."""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.home)
            os.execve(sys.executable, [sys.executable, str(SCRIPT), *args], self.env)
        output, seen, pending = "", 0, list(answers)
        while True:
            if not select.select([fd], [], [], 10)[0]:
                os.kill(pid, 9)
                os.waitpid(pid, 0)
                self.fail(f"no output for 10s; unanswered prompt? Next expected: {pending[:1]}\n{output}")
            try:
                chunk = os.read(fd, 1024)
            except OSError:  # Linux raises EIO when the child exits
                break
            if not chunk:
                break
            output += chunk.decode(errors="replace")
            while pending and (at := output.find(pending[0][0], seen)) >= 0:
                seen = at + len(pending[0][0])
                os.write(fd, pending.pop(0)[1].encode() + b"\n")
        os.close(fd)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), status, output)
        self.assertEqual(pending, [], output)
        return output.replace("\r\n", "\n")

    def make_repo(self, path: str, url: str) -> Path:
        self.email_for(url, path)
        return self.home / path

    def origin(self, repo: Path) -> str:
        return self.git_config(str(repo / ".git/config"), "remote.origin.url")

    def email_for(self, url: str | None = None, path: str = "t/repo") -> str:
        repo = self.home / path
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, env=self.env, check=True)
        if url:
            subprocess.run(["git", "remote", "add", "origin", url], cwd=repo, env=self.env, check=True)
        return subprocess.run(
            ["git", "config", "user.email"], cwd=repo, env=self.env, capture_output=True, text=True, check=False
        ).stdout.strip()

    def git_config(self, file: str, key: str) -> str:
        return subprocess.run(
            ["git", "config", "--file", str(self.home / file), key], capture_output=True, text=True, check=False
        ).stdout.strip()

    def accounts(self) -> str:
        return (self.home / ".gitconfig.d/accounts.config").read_text()

    def add_work(self) -> str:
        return self.ok("add", "work", "bitbucket", "me@corp.com", "--key", KEYS["corp"])

    def add_acme(self, email: str = "me@acme.com") -> str:
        return self.ok("add", "acme", "github", email, "--key", KEYS["acme"])

    # --- add: files and self-check ---

    def test_bitbucket_host_mode_self_check(self) -> None:
        out = self.add_work()
        self.assertIn("check   remote git@ssh.bitbucket.org:owner/repo.git -> me@corp.com", out)
        self.assertIn("check   folder ~/source-code/work/ -> me@corp.com", out)
        self.assertIn("check   ssh ssh.bitbucket.org -> ssh.bitbucket.org with ~/.ssh/work_bitbucket.pub", out)
        self.assertIn("check   ssh bitbucket.org -> ssh.bitbucket.org with ~/.ssh/work_bitbucket.pub", out)

    def test_written_files(self) -> None:
        self.add_work()
        conf = self.home / ".ssh/config.d/work.conf"
        self.assertEqual(conf.stat().st_mode & 0o777, 0o600)
        self.assertIn("Host ssh.bitbucket.org bitbucket.org", conf.read_text())
        self.assertEqual(self.git_config(".gitconfig.d/work.config", "user.email"), "me@corp.com")
        self.assertEqual(self.git_config(".gitconfig.d/work.config", "user.name"), "Muneeb Khawaja")
        self.assertTrue((self.home / "source-code/work").is_dir())

    def test_alias_providers(self) -> None:
        self.assertIn("check   ssh github.com-acme -> github.com with ~/.ssh/acme_github.pub", self.add_acme())
        self.ok("add", "oss", "gitlab", "me@oss.dev", "--key", KEYS["acme"])
        self.ok("add", "corp", "git.corp.com", "me@corp.com", "--key", KEYS["acme"], "--url", "https://git.corp.com/**")
        self.assertEqual(self.email_for("git@gitlab.com-oss:me/x.git"), "me@oss.dev")
        self.assertEqual(self.email_for("git@git.corp.com-corp:team/x.git", "t/c1"), "me@corp.com")
        self.assertEqual(self.email_for("https://git.corp.com/team/x.git", "t/c2"), "me@corp.com")

    def test_interactive_key_pick(self) -> None:
        text = self.interact(("add", "pick", "github", "p@x.com"), [("> ", "1")])
        self.assertIn("1) Acme (me)", text)
        self.assertIn("wrote   ~/.ssh/pick_github.pub", text)

    # --- identity resolution ---

    def test_identity_resolution(self) -> None:
        self.add_work()
        self.add_acme()
        cases = {
            # No account selected: no identity, not even for the personal GitHub remote.
            "git@github.com:mtkhawaja/x.git": "",
            "https://github.com/mtkhawaja/x.git": "",
            None: "",
            "git@ssh.bitbucket.org:corp/x.git": "me@corp.com",
            "git@bitbucket.org:corp/x.git": "me@corp.com",
            "https://me@bitbucket.org/corp/x.git": "me@corp.com",
            "https://bitbucket.org/corp/x.git": "me@corp.com",
            "ssh://git@ssh.bitbucket.org/corp/x.git": "me@corp.com",
            "ssh://git@ssh.bitbucket.org:22/corp/x.git": "me@corp.com",
            "git@github.com-acme:acme/x.git": "me@acme.com",
        }
        for i, (url, expected) in enumerate(cases.items()):
            with self.subTest(url=url):
                self.assertEqual(self.email_for(url, f"t/{i}"), expected)

    def test_folder_selects_account(self) -> None:
        self.add_acme()
        self.assertEqual(self.email_for("https://github.com/acme/x.git", "source-code/acme/a"), "me@acme.com")
        self.assertEqual(self.email_for(None, "source-code/acme/b"), "me@acme.com")

    def test_personal_only_in_its_folder(self) -> None:
        self.assertEqual(self.email_for(None, "source-code/personal/a"), PERSONAL)
        self.assertEqual(self.email_for("https://github.com/x/y.git", "source-code/personal/b"), PERSONAL)
        self.assertEqual(self.email_for("https://github.com/x/y.git", "source-code/other/a"), "")
        self.assertEqual(self.email_for(None, "source-code/personal-notes"), "")

    def test_personal_folder_beats_account_remote(self) -> None:
        self.add_work()
        self.assertEqual(self.email_for("git@bitbucket.org:me/x.git", "source-code/personal/a"), PERSONAL)

    def test_personal_folder_beats_local_config(self) -> None:
        (self.home / ".gitconfig.d/local.config").write_text("[user]\n    email = machine@corp.com\n")
        self.assertEqual(self.email_for(None, "source-code/personal/a"), PERSONAL)

    def test_commit_without_account_is_refused(self) -> None:
        # Unset identity alone isn't enough: git would guess <login>@<hostname>.
        self.email_for("https://github.com/x/y.git", "random/repo")
        commit = ["git", "commit", "--allow-empty", "-m", "x"]
        result = subprocess.run(
            commit, cwd=self.home / "random/repo", env=self.env, capture_output=True, text=True, check=False
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("auto-detection is disabled", result.stderr)

    # --- validation: nothing is written on failure ---

    def test_validation(self) -> None:
        cases = [
            (("add", "x", "github", "a@b.c", "--key", "e"), "matches several keys"),
            (("add", "x", "github", "a@b.c", "--key", "Nope"), "no agent key matches 'Nope'"),
            (("add", "x", "github", "a@b.c"), "--key is required"),
            (("add", "x", "nope", "a@b.c"), "unknown provider 'nope'"),
            (("add", "x", "a b.c", "a@b.c"), "unknown provider 'a b.c'"),
            (("add", "x", "github", "a b@c"), "is not an email address"),
            (("add", "bad-name", "github", "a@b.c"), "account name must be"),
            (("add", "personal", "github", "a@b.c"), "edit personal.config instead"),
            (("add", "Personal", "github", "a@b.c"), "edit personal.config instead"),
            (("add", "local", "github", "a@b.c"), "'local' is reserved"),
            (("add", "Accounts", "github", "a@b.c"), "'Accounts' is reserved"),
            (("add", "x", "github", "a@b.c", "--key", KEYS["acme"], "--url", 'x" y'), "must not contain"),
            (("add", "x", "github", "a@b.c", "--match", "nope"), "invalid choice: 'nope'"),
        ]
        for args, message in cases:
            with self.subTest(args=args):
                self.fails(*args, message=message)
        self.assertFalse((self.home / ".ssh/config.d/x.conf").exists())
        self.assertFalse((self.home / ".gitconfig.d/x.config").exists())

    def test_refuses_name_differing_only_by_case(self) -> None:
        self.add_acme()  # same files as "Acme" on a case-insensitive disk
        self.fails("add", "Acme", "github", "a@b.c", "--key", KEYS["corp"], message="differs from 'acme' only by case")

    def test_provider_by_host_name(self) -> None:
        self.ok("add", "work", "bitbucket.org", "me@corp.com", "--key", KEYS["corp"])
        self.assertEqual(self.email_for("git@bitbucket.org:corp/x.git"), "me@corp.com")

    def test_exact_key_label_beats_substring(self) -> None:
        self.assertIn("wrote   ~/.ssh/ex_github.pub", self.ok("add", "ex", "github", "a@b.c", "--key", KEYS["acme"]))

    def test_refuses_overlapping_rules(self) -> None:
        self.add_work()
        self.fails(
            "add", "work2", "bitbucket", "w2@corp.com", "--key", "Corp",
            message="'work' already has hasconfig:remote.*.url:git@ssh.bitbucket.org:*/**; use --match alias",
        )  # fmt: skip
        self.assertFalse((self.home / ".ssh/config.d/work2.conf").exists())
        self.ok("add", "corp", "git.corp.com", "c@corp.com", "--key", KEYS["acme"], "--url", "https://git.corp.com/**")
        self.fails(
            "add", "ov", "github", "o@v.com", "--key", KEYS["acme"], "--url", "https://git.corp.com/**",
            message="'corp' already has hasconfig:remote.*.url:https://git.corp.com/**",
        )  # fmt: skip

    # --- accounts.config editing ---

    def test_readd_updates_in_place_and_keeps_manual_lines(self) -> None:
        self.add_work()
        self.add_acme()
        manual = '# manual\n[includeIf "gitdir:~/clients/"]\n    path = ~/.gitconfig.d/work.config\n'
        (self.home / ".gitconfig.d/accounts.config").write_text(self.accounts() + manual)
        order = re.findall(r"# >>> account: (\w+)", self.accounts())

        self.add_acme("new@acme.com")
        self.assertIn(manual, self.accounts())
        self.assertEqual(re.findall(r"# >>> account: (\w+)", self.accounts()), order)
        self.assertEqual(self.email_for("git@github.com-acme:acme/x.git"), "new@acme.com")

    def test_folders_beat_remote_rules_of_later_accounts(self) -> None:
        self.add_acme()
        manual = '[includeIf "gitdir:~/clients/"]\n    path = ~/.gitconfig.d/personal.config\n'
        (self.home / ".gitconfig.d/accounts.config").write_text(self.accounts() + manual)
        self.add_work()  # claims every Bitbucket remote
        url = "git@bitbucket.org:x/y.git"
        self.assertEqual(self.email_for(url, "source-code/acme/a"), "me@acme.com")
        self.assertEqual(self.email_for(url, "clients/a"), PERSONAL)
        self.assertEqual(self.email_for(url, "elsewhere/a"), "me@corp.com")
        self.ok("remove", "acme")
        self.assertEqual(self.email_for(None, "source-code/acme/b"), "")
        self.assertIn(manual, self.accounts())

    def test_hand_written_rule_between_accounts_keeps_winning(self) -> None:
        self.add_acme()
        manual = '# mine\n[includeIf "gitdir:~/source-code/acme/oss/"]\n    path = ~/.gitconfig.d/personal.config\n'
        (self.home / ".gitconfig.d/accounts.config").write_text(
            self.accounts().split("# >>> account folders")[0]
            + manual
            + '# >>> account: old\n[includeIf "gitdir:~/source-code/old/"]\n'
            + "    path = ~/.gitconfig.d/old.config\n# <<< account: old\n"
        )
        self.assertEqual(self.email_for(None, "source-code/acme/oss/a"), PERSONAL)
        self.add_work()
        self.assertEqual(self.email_for(None, "source-code/acme/oss/b"), PERSONAL)
        self.assertEqual(self.email_for(None, "source-code/acme/c"), "me@acme.com")
        self.assertIn(manual, self.accounts())

    def test_readd_keeps_the_account_name(self) -> None:
        self.ok("add", "acme", "github", "me@acme.com", "--key", KEYS["acme"], "--user-name", "Corp Name")
        self.add_acme("new@acme.com")
        self.assertEqual(self.git_config(".gitconfig.d/acme.config", "user.name"), "Corp Name")

    def test_malformed_accounts_config(self) -> None:
        self.add_work()
        path = self.home / ".gitconfig.d/accounts.config"
        good = path.read_text()
        path.write_text(good + "# >>> account: broken\n")
        self.fails("list", message="missing its end marker")
        path.write_text(good + "# >>> account: work\n# <<< account: work\n")
        self.fails("list", message="duplicate block for 'work'")

    # --- existing SSH entries ---

    def test_stale_ssh_entry_is_reported(self) -> None:
        self.add_acme()
        result = self.ga("add", "acme", "gitlab", "me@acme.com")  # acme.conf still says github.com-acme
        self.assertEqual(result.returncode, 1)
        self.assertIn("has no `Host gitlab.com-acme`", result.stdout)
        self.assertIn("FAIL    ssh gitlab.com-acme", result.stdout)

    def test_kept_ssh_entry_key_is_checked(self) -> None:
        self.add_acme()  # creates ~/.ssh/acme_github.pub
        (self.home / ".ssh/config.d/kc.conf").write_text(
            "Host github.com-kc\n    HostName github.com\n    IdentitiesOnly yes\n"
            "    IdentityFile ~/.ssh/acme_github.pub\n"
        )
        out = self.ok("add", "kc", "github", "k@c.com")
        self.assertIn("check   ssh github.com-kc -> github.com with ~/.ssh/acme_github.pub", out)

    # --- self-check catches a broken setup ---

    def test_self_check_fails_without_managed_gitconfig(self) -> None:
        (self.home / ".gitconfig").write_text("[user]\n  email = x@y.z\n")
        result = self.ga("add", "sc", "github", "s@c.com", "--key", KEYS["acme"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL    remote git@github.com-sc:owner/repo.git -> x@y.z (expected s@c.com)", result.stdout)

    # --- run from inside another account's repo ---

    def test_run_inside_repo_with_git_dir(self) -> None:
        self.add_work()
        subprocess.run(
            ["git", "config", "--file", str(self.home / ".gitconfig.d/work.config"), "user.name", "Work Name"],
            check=True,
        )
        repo = self.home / "source-code/work/inside"
        self.email_for(None, "source-code/work/inside")
        self.env["GIT_DIR"] = str(repo / ".git")
        out = self.ga("add", "fromrepo", "github", "f@r.com", "--key", KEYS["acme"], cwd=repo)
        self.env.pop("GIT_DIR")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.git_config(".gitconfig.d/fromrepo.config", "user.name"), "Muneeb Khawaja")
        remotes = subprocess.run(["git", "remote"], cwd=repo, env=self.env, capture_output=True, text=True, check=True)
        self.assertEqual(remotes.stdout, "", "the self-check touched the GIT_DIR repo")

    # --- setup: the guided mode ---

    ADD_ACCOUNT = (
        ("Add an account? [Y/n]", ""),
        ("Folder under ~/source-code [work]:", ""),
        ("Provider", "github"),
        ("Your name for commits [Old]:", ""),  # from the local.config identity just removed
        ("Email:", "me@corp.com"),
        ("> ", "2"),
        ("Add another account? [y/N]", ""),
    )

    def test_setup_walkthrough(self) -> None:
        local = self.home / ".gitconfig.d/local.config"
        original = "[user]\n\tname = Old\n\temail = old@corp.com\n[http]\n\tproxy = keep\n"
        local.write_text(original)
        dotfiles = self.make_repo(".dotfiles", "https://github.com/x/dotfiles.git")
        plain = self.make_repo("source-code/work/plain", "git@github.com:corp/plain.git")
        nested = self.make_repo("source-code/work/team/nested", "ssh://git@github.com/corp/nested.git")
        https = self.make_repo("source-code/work/https", "https://github.com/corp/https.git")
        personal = self.make_repo("source-code/personal/mine", "git@github.com:x/mine.git")

        out = self.interact(
            ("setup",),
            [
                ("Remove it? [Y/n]", ""),
                *self.ADD_ACCOUNT,
                ("personal identity in ~/.dotfiles? [Y/n]", ""),
                ("Switch their remotes to github.com-work? [Y/n]", ""),
            ],
        )

        self.assertEqual(self.git_config(".gitconfig.d/local.config", "user.email"), "")
        self.assertEqual(self.git_config(".gitconfig.d/local.config", "user.name"), "")
        self.assertEqual(self.git_config(".gitconfig.d/local.config", "http.proxy"), "keep")
        (backup,) = local.parent.glob("local.config.*.bak")
        self.assertEqual(backup.read_text(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.email_for(None, ".dotfiles"), PERSONAL)
        self.assertEqual(self.email_for(None, "source-code/work/plain"), "me@corp.com")
        self.assertEqual(self.git_config(".gitconfig.d/work.config", "user.name"), "Old")
        self.assertEqual(self.origin(plain), "git@github.com-work:corp/plain.git")
        self.assertEqual(self.origin(nested), "ssh://git@github.com-work/corp/nested.git")
        self.assertEqual(self.origin(https), "https://github.com/corp/https.git")
        self.assertEqual(self.origin(personal), "git@github.com:x/mine.git")
        self.assertEqual(self.origin(dotfiles), "https://github.com/x/dotfiles.git")
        self.assertRegex(out, r"~/source-code/work +me@corp\.com")
        self.assertRegex(out, r"anywhere else +none, commits refused")

        before = self.accounts()
        self.interact(("setup",), [("Add another account? [y/N]", "")])  # nothing left to ask
        self.assertEqual(self.accounts(), before)

    def test_setup_declined_changes_nothing(self) -> None:
        local = self.home / ".gitconfig.d/local.config"
        local.write_text("[user]\n\temail = old@corp.com\n")
        self.make_repo(".dotfiles", "https://github.com/x/dotfiles.git")
        out = self.interact(
            ("setup",),
            [("Remove it?", "n"), ("Add an account?", "n"), ("personal identity in ~/.dotfiles?", "n")],
            status=1,  # a default identity is still set
        )
        self.assertEqual(local.read_text(), "[user]\n\temail = old@corp.com\n")
        self.assertFalse((self.home / ".gitconfig.d/accounts.config").exists())
        self.assertRegex(out, r"anywhere else +old@corp\.com \(default identity")

    def test_setup_asks_again_after_invalid_answers(self) -> None:
        self.interact(
            ("setup",),
            [
                ("Add an account? [Y/n]", "maybe"),
                ("Add an account? [Y/n]", "y"),
                ("Folder under", "personal"),
                ("Folder under", "bad-name"),
                ("Folder under", ""),
                ("Provider", "nope"),
                ("Provider", "github"),
                ("Your name for commits [Muneeb Khawaja]:", ""),
                ("Email:", "nope"),
                ("Email:", "me@corp.com"),
                ("> ", "9"),
                ("Add an account? [Y/n]", "n"),
            ],
            status=1,  # the account was never added
        )
        self.assertFalse((self.home / ".gitconfig.d/accounts.config").exists())

    def test_setup_names_the_source_of_an_included_default(self) -> None:
        (self.home / "old.config").write_text("[user]\n\temail = old@corp.com\n")
        (self.home / ".gitconfig.d/local.config").write_text("[include]\n\tpath = ~/old.config\n")
        out = self.interact(("setup",), [("Add an account?", "n")], status=1)
        self.assertNotIn("None set", out)
        self.assertRegex(out, r"old@corp\.com for every folder.*\n?.*old\.config")

    def test_setup_reports_repo_local_identity_in_dotfiles(self) -> None:
        dotfiles = self.make_repo(".dotfiles", "https://github.com/x/dotfiles.git")
        subprocess.run(["git", "config", "user.email", "me@corp.com"], cwd=dotfiles, env=self.env, check=True)
        out = self.interact(("setup",), [("Add an account?", "n")], status=1)
        self.assertIn("git -C ~/.dotfiles config --unset user.email", out)
        self.assertFalse((self.home / ".gitconfig.d/accounts.config").exists())

    def test_setup_fills_in_a_missing_account_name(self) -> None:
        self.add_acme()
        config = self.home / ".gitconfig.d/acme.config"
        config.write_text("[user]\n\temail = me@acme.com\n")  # git would refuse to commit without a name
        self.interact(("setup",), [("acme.config has no user.name", ""), ("Add another account?", "")])
        self.assertEqual(self.git_config(".gitconfig.d/acme.config", "user.name"), "Muneeb Khawaja")

    def test_setup_fills_in_a_missing_account_identity(self) -> None:
        self.add_acme()
        (self.home / ".gitconfig.d/acme.config").unlink()
        answers = [("acme.config has no user.email", "me@acme.com"), ("has no user.name", ""), ("Add another", "")]
        self.interact(("setup",), answers)
        self.assertEqual(self.email_for(None, "source-code/acme/a"), "me@acme.com")

    def test_setup_fails_when_personal_has_no_identity(self) -> None:
        (self.home / ".gitconfig.d/personal.config").write_text("")
        (self.home / "source-code/personal").mkdir(parents=True)
        out = self.interact(("setup",), [("Add an account?", "n")], status=1)
        self.assertRegex(out, r"~/source-code/personal +none, commits refused")

    def test_setup_does_not_switch_remotes_to_a_broken_alias(self) -> None:
        (self.home / ".ssh/config.d/acme.conf").write_text("Host github.com-acme\n    HostName wrong.example.com\n")
        self.assertEqual(self.ga("add", "acme", "github", "me@acme.com").returncode, 1)
        repo = self.make_repo("source-code/acme/a", "git@github.com:acme/a.git")
        out = self.interact(("setup",), [("Add another account?", "")], status=1)  # checked again on every run
        self.assertIn("FAIL    ssh github.com-acme -> wrong.example.com", out)
        self.assertEqual(self.origin(repo), "git@github.com:acme/a.git")

    def test_setup_ignores_hand_written_ssh_hosts(self) -> None:
        self.add_acme()
        with (self.home / ".ssh/config.d/acme.conf").open("a") as conf:
            conf.write("Host build.corp.com\n    HostName 10.0.0.5\nHost github.com-other\n    HostName github.com\n")
        out = self.interact(("setup",), [("Add another account?", "")])
        self.assertIn("check   ssh github.com-acme -> github.com", out)

    def test_setup_turns_off_signing_along_with_the_old_key(self) -> None:
        # Signing without a key would make every commit fail.
        local = self.home / ".gitconfig.d/local.config"
        local.write_text(
            "[user]\n\temail = o@corp.com\n\tsigningkey = ~/.ssh/old.pub\n"
            "[gpg]\n\tformat = ssh\n[commit]\n\tgpgsign = true\n[tag]\n\tgpgsign = false\n"
        )
        out = self.interact(("setup",), [("user.signingkey, commit.gpgsign", ""), ("Add an account?", "n")])
        self.assertIn("signing is now off", out)
        repo = self.make_repo("source-code/personal/a", "git@github.com:x/a.git")
        commit = ["git", "commit", "--allow-empty", "-m", "x"]
        result = subprocess.run(commit, cwd=repo, env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_setup_warns_about_signing_without_a_key(self) -> None:
        # Kept on: gpg may have a key matching each account's email.
        local = self.home / ".gitconfig.d/local.config"
        local.write_text("[commit]\n\tgpgsign = true\n")
        out = self.interact(("setup",), [("Add an account?", "n")])
        self.assertIn("signs commits but names no key", out)
        self.assertEqual(self.git_config(".gitconfig.d/local.config", "commit.gpgsign"), "true")

    def test_setup_reports_an_included_author_override(self) -> None:
        (self.home / "old.config").write_text("[author]\n\temail = old@corp.com\n")
        (self.home / ".gitconfig.d/local.config").write_text("[include]\n\tpath = ~/old.config\n")
        (self.home / "source-code/personal").mkdir(parents=True)
        out = self.interact(("setup",), [("Add an account?", "n")], status=1)
        self.assertRegex(out, r"old@corp\.com for every folder.*\n?.*old\.config")
        self.assertRegex(out, rf"~/source-code/personal +old@corp\.com / {re.escape(PERSONAL)} \(expected {PERSONAL[:8]}")

    def test_setup_accepts_an_extra_dotless_alias(self) -> None:
        self.ok("add", "corp", "git.corp.com", "me@corp.com", "--key", KEYS["corp"], "--url", "git@corp:*/**")
        with (self.home / ".ssh/config.d/corp.conf").open("a") as conf:
            conf.write("Host corp\n    HostName git.corp.com\n")
        out = self.interact(("setup",), [("Add another account?", "")])
        self.assertIn("check   ssh git.corp.com-corp -> git.corp.com", out)

    def test_setup_reports_a_missing_ssh_entry(self) -> None:
        self.add_acme()
        (self.home / ".ssh/config.d/acme.conf").unlink()
        out = self.interact(("setup",), [("Add another account?", "")], status=1)
        self.assertIn("FAIL    ssh github.com-acme", out)

    def test_setup_adds_a_second_account_on_a_claimed_host(self) -> None:
        self.add_work()  # every Bitbucket remote
        self.interact(
            ("setup",),
            [
                ("Add another account?", "y"),
                ("Folder under", "client"),
                ("Provider", "bitbucket"),
                ("Your name", ""),
                ("Email:", "me@client.com"),
                ("> ", "1"),
                ("Add another account?", ""),
            ],
        )
        self.assertEqual(self.email_for("git@bitbucket.org-client:c/x.git"), "me@client.com")
        self.assertEqual(self.email_for("git@bitbucket.org:w/x.git", "t/w"), "me@corp.com")

    def test_setup_removes_signing_key_and_author_overrides(self) -> None:
        local = self.home / ".gitconfig.d/local.config"
        local.write_text("[user]\n\temail = o@corp.com\n\tsigningkey = OLD\n[author]\n\temail = a@corp.com\n")
        out = self.interact(("setup",), [("user.signingkey, author.email", ""), ("Add an account?", "n")])
        self.assertIn("None set", out)
        self.assertEqual(self.git_config(".gitconfig.d/local.config", "user.signingkey"), "")
        self.assertEqual(self.git_config(".gitconfig.d/local.config", "author.email"), "")

    def test_setup_makes_folders_win_in_an_older_accounts_config(self) -> None:
        self.add_acme()
        self.add_work()
        path = self.home / ".gitconfig.d/accounts.config"
        path.write_text(self.accounts().split("# >>> account folders")[0])
        self.interact(("setup",), [("folder win over", ""), ("Add another account?", "")])
        self.assertEqual(self.email_for("git@bitbucket.org:x/y.git", "source-code/acme/a"), "me@acme.com")
        self.interact(("setup",), [("Add another account?", "")])  # asked only once

    def test_setup_leaves_repos_using_another_identity(self) -> None:
        self.add_acme()
        rule = '[includeIf "gitdir:~/source-code/acme/oss/"]\n    path = ~/.gitconfig.d/personal.config\n'
        (self.home / ".gitconfig.d/accounts.config").write_text(self.accounts() + rule)
        repo = self.make_repo("source-code/acme/oss/lib", "git@github.com:me/lib.git")
        self.interact(("setup",), [("Add another account?", "")])
        self.assertEqual(self.origin(repo), "git@github.com:me/lib.git")

    def test_setup_switches_either_bitbucket_host(self) -> None:
        self.ok("add", "acme", "bitbucket", "me@acme.com", "--key", KEYS["acme"], "--match", "alias")
        new = self.make_repo("source-code/acme/a", "git@ssh.bitbucket.org:acme/a.git")
        old = self.make_repo("source-code/acme/b", "git@bitbucket.org:acme/b.git")
        self.interact(("setup",), [("Add another account?", ""), ("Switch their remotes", "")])
        self.assertEqual(self.origin(new), "git@bitbucket.org-acme:acme/a.git")
        self.assertEqual(self.origin(old), "git@bitbucket.org-acme:acme/b.git")

    def test_setup_reports_a_folder_without_a_name(self) -> None:
        (self.home / ".gitconfig.d/personal.config").write_text("[user]\n\temail = p@x.com\n")
        (self.home / "source-code/personal").mkdir(parents=True)
        out = self.interact(("setup",), [("Add an account?", "n")], status=1)
        self.assertRegex(out, r"~/source-code/personal +p@x\.com, but no user\.name")

    def test_setup_never_repeats_the_dotfiles_rule(self) -> None:
        self.make_repo(".dotfiles", "git@bitbucket.org:x/dotfiles.git")
        rule = '[includeIf "gitdir:~/.dotfiles/"]\n    path = ~/.gitconfig.d/personal.config\n'
        self.add_work()  # its rules for bitbucket.org come later, so they win
        (self.home / ".gitconfig.d/accounts.config").write_text(rule + self.accounts())
        before = self.accounts()
        out = self.interact(("setup",), [("Add another account?", ""), ("~/.dotfiles? [Y/n]", "")], status=1)
        self.assertIn("move it to the end", out)
        self.assertEqual(self.accounts(), before)

    def test_setup_without_agent_keys_continues(self) -> None:
        self.make_repo(".dotfiles", "https://github.com/x/dotfiles.git")
        self.env["SSH_AUTH_SOCK"] = str(self.home / "none.sock")
        out = self.interact(
            ("setup",),
            [("Add an account?", ""), ("Folder under", ""), ("personal identity in ~/.dotfiles?", "")],
            status=1,
        )
        self.assertIn("ssh-add", out)
        self.assertEqual(self.email_for(None, ".dotfiles"), PERSONAL)

    def test_setup_preconditions(self) -> None:
        self.fails("setup", message="needs a terminal")
        self.env["SSH_AUTH_SOCK"] = str(self.home / "none.sock")
        out = self.interact(("setup",), [("Add an account?", ""), ("Folder under", "")], status=1)
        self.assertIn("ssh-add", out)
        (self.home / "Library/Containers/com.bitwarden.desktop").mkdir(parents=True)
        out = self.interact(("setup",), [("Add an account?", ""), ("Folder under", "")], status=1)
        self.assertIn("unlock Bitwarden", out)
        (self.home / ".gitconfig").write_text("[user]\n  email = x@y.z\n")
        self.assertIn("run ./setup.sh first", self.interact(("setup",), [], status=1))

    # --- list / remove ---

    def test_list(self) -> None:
        self.assertIn("no accounts yet", self.ok("list"))
        self.add_work()
        self.add_acme()
        out = self.ok("list")
        self.assertIn("work <me@corp.com>", out)
        self.assertIn("ssh: Host github.com-acme", out)

    def test_remove_and_purge(self) -> None:
        self.ok("add", "oss", "gitlab", "me@oss.dev", "--key", KEYS["acme"])
        other_account_key = self.home / ".ssh/oss_x_github.pub"  # belongs to an account named "oss_x"
        other_account_key.touch()

        self.assertIn("kept    ~/.gitconfig.d/oss.config", self.ok("remove", "oss"))
        self.assertNotIn("# >>> account: oss\n", self.accounts())

        self.ok("add", "oss", "gitlab", "me@oss.dev")
        out = self.ok("remove", "oss", "--purge")
        self.assertIn("deleted ~/.gitconfig.d/oss.config", out)
        self.assertIn("deleted ~/.ssh/oss_gitlab.pub", out)
        self.assertTrue(other_account_key.exists())
        self.assertTrue((self.home / "source-code/oss").is_dir())
        self.fails("remove", "oss", message="no account 'oss'")

    # --- zsh `clone` uses the accounts ---

    @unittest.skipUnless(shutil.which("zsh"), "zsh not installed")
    def test_clone_picks_account(self) -> None:
        self.add_work()
        self.add_acme()
        zshrc = (REPO / "zsh/.zshrc").read_text()
        clone_fn = re.search(r"^clone\(\) \{\n.*?^\}\n", zshrc, re.MULTILINE | re.DOTALL)
        assert clone_fn is not None
        script = clone_fn.group(0) + 'git() { print -r -- "git $*"; mkdir -p "$3/.git"; }\nclone "$@"\n'
        cases = {
            ("mtkhawaja/x",): "git clone git@github.com:mtkhawaja/x.git ~/source-code/personal/x",
            ("corp/x", "work"): "git clone git@ssh.bitbucket.org:corp/x.git ~/source-code/work/x",
            ("git@ssh.bitbucket.org:corp/y.git",): "git clone git@ssh.bitbucket.org:corp/y.git ~/source-code/work/y",
            (
                "https://me@bitbucket.org/corp/z.git",
            ): "git clone https://me@bitbucket.org/corp/z.git ~/source-code/work/z",
            ("git@github.com-acme:acme/w.git",): "git clone git@github.com-acme:acme/w.git ~/source-code/acme/w",
            ("acme/v", "acme"): "git clone git@github.com-acme:acme/v.git ~/source-code/acme/v",
        }
        for args, expected in cases.items():
            with self.subTest(args=args):
                out = subprocess.run(
                    ["zsh", "-fc", script, "clone", *args], env=self.env, capture_output=True, text=True, check=False
                )
                self.assertEqual(out.stdout.splitlines()[0].replace(str(self.home), "~"), expected, out.stderr)
        typo = subprocess.run(
            ["zsh", "-fc", script, "clone", "x/y", "typo"], env=self.env, capture_output=True, text=True, check=False
        )
        self.assertIn("unknown account 'typo'", typo.stderr)


if __name__ == "__main__":
    unittest.main()
