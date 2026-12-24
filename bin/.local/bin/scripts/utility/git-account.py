#!/usr/bin/env python3
#
# git-account.py — register a git account: an identity plus the rules that select it.
# Also available as `git account` (alias in ~/.gitconfig).
#
# Why:
#   The tracked ~/.gitconfig has no default identity: the personal one applies only
#   under ~/source-code/personal/. Other accounts (GitHub orgs, Bitbucket, GitLab,
#   self-hosted) each need an identity, an SSH entry pinned to the right key, and
#   includeIf rules — tedious and easy to get subtly wrong by hand, and wrong in the
#   worst way: silently, with the wrong email.
#
# What:
#   Each account <name> ties together:
#     ~/.gitconfig.d/<name>.config    its [user] identity (git-ignored)
#     ~/.gitconfig.d/accounts.config  includeIf rules selecting it (git-ignored,
#                                     included last by ~/.gitconfig so they win)
#     ~/.ssh/config.d/<name>.conf     SSH host entry pinned to an SSH agent key
#     ~/source-code/<name>/           repos here always use the account
#
#   Remotes select the account in one of two ways (--match overrides the default):
#     host   every remote on the provider's host. For a host you have ONE account
#            on. Default for bitbucket.
#     alias  only remotes using the SSH alias <host>-<name>, e.g.
#            git@github.com-acme:org/repo.git. For a host shared by several
#            accounts. Default for github, gitlab, and self-hosted.
#
#   `setup` walks through a new machine: drops a default identity left in
#   local.config, adds accounts, covers ~/.dotfiles, and points existing repos at
#   the account's SSH alias. It asks before each change and is safe to re-run.
#
#   `add` finishes with a self-check: a throwaway repo per rule must resolve to
#   the new identity, and `ssh -G` must resolve to the right host and key.
#   Re-running `add` updates the identity and the account's rules in place;
#   existing SSH config and public keys are kept. Lines in accounts.config
#   outside the managed `# >>> account:` blocks are preserved.
#
# Dependencies: Python 3.9+ standard library, git >= 2.36 (hasconfig), ssh, ssh-add.
#
# See --help for usage.

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Match = Literal["host", "alias"]

HOME = Path.home()
GIT_DIR_D = HOME / ".gitconfig.d"
SSH_DIR = HOME / ".ssh"
SSH_DIR_D = SSH_DIR / "config.d"
ACCOUNTS = GIT_DIR_D / "accounts.config"
SOURCE_ROOT = HOME / "source-code"
LOCAL = GIT_DIR_D / "local.config"
PERSONAL = GIT_DIR_D / "personal.config"
DOTFILES = HOME / ".dotfiles"
BITWARDEN = HOME / "Library/Containers/com.bitwarden.desktop"  # same test as .zshenv

BEGIN = "# >>> account: "
END = "# <<< account: "
FOLDERS_BEGIN = "# >>> account folders (generated; after every remote rule, so the folder wins)"
FOLDERS_END = "# <<< account folders"
INCLUDE_IF = re.compile(r'^\[includeIf "(.*)"\]$')

RESERVED = ("local", "accounts")  # <name>.config would be one of the tool's own files
NAME_RE = re.compile(r"[A-Za-z0-9_]+")
HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+")
# Variables that point git at a specific repo (set in hooks, or by hand). Dropped so
# the self-check's throwaway repos and config lookups never touch a real one.
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX")


class AccountError(Exception):
    """A user-facing failure; reported as `git-account: <message>` with exit status 1."""


class Cancelled(AccountError):
    """The user ended a prompt (Ctrl-D)."""

    def __init__(self) -> None:
        super().__init__("cancelled")


@dataclass(frozen=True)
class Provider:
    web: str  # host in browser/HTTPS URLs
    ssh_host: str  # where SSH actually connects
    slug: str  # used in the public key file name: <account>_<slug>.pub
    match: Match  # default --match


PROVIDERS = {
    "github": Provider("github.com", "github.com", "github", "alias"),
    "gitlab": Provider("gitlab.com", "gitlab.com", "gitlab", "alias"),
    # Bitbucket Cloud SSH moved to ssh.bitbucket.org (bitbucket.org is HTTPS-only
    # from 2026-11-12): https://community.atlassian.com/forums/discussion/3234032/upcoming-change-to-bitbucket-cloud-ssh-access-move-from-bitbucket-org-to-ssh-bitbucket-org
    "bitbucket": Provider("bitbucket.org", "ssh.bitbucket.org", "bitbucket", "host"),
}


@dataclass(frozen=True)
class Plan:
    hosts: tuple[str, ...]  # SSH Host names in <name>.conf; the first is used for owner/repo clones
    patterns: tuple[str, ...]  # hasconfig:remote.*.url globs
    sample_url: str  # a remote the self-check expects to select the account
    hint: str  # how to clone with the account


# --- helpers ---


def tilde(path: Path) -> str:
    try:
        return f"~/{path.relative_to(HOME)}"
    except ValueError:
        return str(path)


def say(tag: str, message: str) -> None:
    print(f"{tag:<7} {message}")


def condition(rule: str) -> str | None:
    """The condition of an `[includeIf "<condition>"]` line, else None."""
    m = INCLUDE_IF.match(rule)
    return m.group(1) if m else None


def run(*args: str, cwd: Path | None = None, check: bool = False) -> subprocess.CompletedProcess[str]:
    """Runs a command with output captured; with check, a non-zero exit raises AccountError."""
    env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_VARS}
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise AccountError(f"`{' '.join(args)}` failed: {result.stderr.strip()}")
    return result


def write_file(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Restricted before any content is written: it may be private.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as f:
        os.fchmod(f.fileno(), mode)
        f.write(text)


def resolve_provider(name: str) -> Provider:
    if name in PROVIDERS:
        return PROVIDERS[name]
    for provider in PROVIDERS.values():
        if name.lower() in (provider.web, provider.ssh_host):
            return provider
    if HOST_RE.fullmatch(name):  # self-hosted SSH host, e.g. git.corp.com
        return Provider(name, name, name.split(".")[0], "alias")
    raise AccountError(f"unknown provider '{name}' (github, gitlab, bitbucket, or a host name)")


def make_plan(name: str, provider: Provider, match: Match) -> Plan:
    if match == "host":
        hosts = [provider.ssh_host]
        if provider.web != provider.ssh_host:
            hosts.append(provider.web)  # e.g. legacy git@bitbucket.org remotes
        patterns = [p for h in hosts for p in (f"git@{h}:*/**", f"ssh://git@{h}/**", f"ssh://git@{h}:*/**")]
        patterns += [f"https://{provider.web}/**", f"https://*@{provider.web}/**"]
        return Plan(
            tuple(hosts),
            tuple(patterns),
            sample_url=f"git@{provider.ssh_host}:owner/repo.git",
            hint=f"any {provider.web} URL also works",
        )
    alias = f"{provider.web}-{name}"
    return Plan(
        (alias,),
        (f"git@{alias}:*/**", f"ssh://git@{alias}/**"),
        sample_url=f"git@{alias}:owner/repo.git",
        hint=f"or git@{alias}:<owner>/<repo>.git",
    )


# --- accounts.config: managed blocks inside a file that may hold other lines ---


def read_lines() -> list[str]:
    return ACCOUNTS.read_text().splitlines() if ACCOUNTS.exists() else []


def parse_blocks(lines: Sequence[str]) -> dict[str, tuple[int, int]]:
    """Returns {account: (begin index, end index)}; raises on a malformed file."""
    spans: dict[str, tuple[int, int]] = {}
    current: str | None = None
    start = 0
    for i, line in enumerate(lines):
        where = f"{tilde(ACCOUNTS)}:{i + 1}"
        if line.startswith(BEGIN):
            if current is not None:
                raise AccountError(f"{where}: block '{current}' is missing its end marker")
            current, start = line.removeprefix(BEGIN), i
            if current in spans:
                raise AccountError(f"{where}: duplicate block for '{current}'")
        elif line.startswith(END):
            if current is None or line.removeprefix(END) != current:
                raise AccountError(f"{where}: unexpected end marker")
            spans[current] = (start, i)
            current = None
    if current is not None:
        raise AccountError(f"{tilde(ACCOUNTS)}: block '{current}' is missing its end marker")
    return spans


def blocks() -> dict[str, list[str]]:
    lines = read_lines()
    return {name: lines[begin + 1 : end] for name, (begin, end) in parse_blocks(lines).items()}


def folder_rule(name: str) -> list[str]:
    return [f'[includeIf "gitdir:~/source-code/{name}/"]', f"    path = ~/.gitconfig.d/{name}.config"]


def arrange(name: str = "", rules: Sequence[str] | None = None) -> list[str]:
    """accounts.config's lines, with account name's block set to rules (dropped if None).

    Later rules win, so the order is: the accounts' blocks, their folder rules again
    (else a later account's remote rules would override an earlier folder), then
    hand-written lines. Lines above the first block stay there.
    """
    lines = read_lines()
    if FOLDERS_BEGIN in lines:
        if FOLDERS_END not in lines:
            raise AccountError(f"{tilde(ACCOUNTS)}: '{FOLDERS_BEGIN}' is missing its end marker")
        del lines[lines.index(FOLDERS_BEGIN) : lines.index(FOLDERS_END) + 1]
    spans = parse_blocks(lines)
    first = min((begin for begin, _ in spans.values()), default=0)
    managed = {i for begin, end in spans.values() for i in range(begin, end + 1)}
    by_hand = [line for i, line in enumerate(lines) if i >= first and i not in managed]
    accounts = {account: lines[begin : end + 1] for account, (begin, end) in spans.items()}
    if rules is not None:
        accounts[name] = [BEGIN + name, *rules, END + name]
    else:
        accounts.pop(name, None)
    folders = [line for account in accounts for line in folder_rule(account)]
    if folders:
        folders = [FOLDERS_BEGIN, *folders, FOLDERS_END]
    return [*lines[:first], *(line for block in accounts.values() for line in block), *folders, *by_hand]


def write_accounts(lines: Sequence[str]) -> None:
    tmp = ACCOUNTS.with_suffix(".tmp")
    write_file(tmp, "\n".join(lines) + "\n" if lines else "", 0o600)
    tmp.replace(ACCOUNTS)


# --- SSH ---


def agent_keys() -> list[str]:
    """Public keys in the SSH agent; empty when there is no agent or no ssh-add."""
    try:
        result = run("ssh-add", "-L")
    except OSError:
        return []
    if result.returncode != 0:
        return []
    return [key for key in result.stdout.splitlines() if key.strip()]


def key_label(key: str) -> str:
    kind, _, rest = key.partition(" ")
    blob, _, comment = rest.partition(" ")
    return comment or f"{kind} …{blob[-12:]}"


def key_blob(key: str) -> str:
    parts = key.split()
    return parts[1] if len(parts) > 1 else ""


def pick_key(key_hint: str | None, *, allow_none: bool) -> str | None:
    """Returns the agent key whose label is key_hint (exact, else unique substring),
    or prompts for one. None only when allow_none and the user picks "none"."""
    keys = agent_keys()
    if not keys:
        raise AccountError("no keys in the SSH agent (is it running and unlocked?)")
    available = ", ".join(key_label(k) for k in keys)
    if key_hint:
        exact = [k for k in keys if key_label(k) == key_hint]
        found = exact or [k for k in keys if key_hint in key_label(k)]
        if not found:
            raise AccountError(f"no agent key matches '{key_hint}'; available: {available}")
        if len(found) > 1:
            raise AccountError(f"'{key_hint}' matches several keys: {', '.join(key_label(k) for k in found)}")
        return found[0]
    if not sys.stdin.isatty():
        raise AccountError(f"--key is required (available: {available})")

    print("Pick the SSH key for this account:", file=sys.stderr)
    for i, key in enumerate(keys, 1):
        print(f"  {i}) {key_label(key)}", file=sys.stderr)
    if allow_none:
        print("  0) none (use any agent key)", file=sys.stderr)
    try:
        choice = input("> ").strip()
    except EOFError:
        raise Cancelled from None
    if allow_none and choice == "0":
        return None
    if not choice.isdigit() or not 1 <= int(choice) <= len(keys):
        raise AccountError(f"invalid choice '{choice}'")
    return keys[int(choice) - 1]


def conf_values(conf: Path, keyword: str) -> list[str]:
    """Values of every `<keyword> ...` line in an ssh config file (case-insensitive)."""
    values = []
    for line in conf.read_text().splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0].lower() == keyword.lower():
            values += parts[1:]
    return values


def write_ssh_conf(
    name: str, provider: Provider, hosts: Sequence[str], key_hint: str | None, match: Match
) -> str | None:
    """Ensures ~/.ssh/config.d/<name>.conf exists, creating it pinned to an agent key.

    An existing conf is kept as is. Returns its pinned IdentityFile as written
    (e.g. `~/.ssh/acme_github.pub`), or None if it doesn't pin one.
    """
    conf = SSH_DIR_D / f"{name}.conf"
    if conf.exists():
        say("kept", f"{tilde(conf)} (already exists)")
        missing = [h for h in hosts if h not in conf_values(conf, "Host")]
        if missing:
            say("warn", f"it has no `Host {' '.join(missing)}`; edit it, or delete it and re-run")
        identities = conf_values(conf, "IdentityFile")
        return identities[0] if identities else None

    pub = SSH_DIR / f"{name}_{provider.slug}.pub"
    identity: str | None = f"~/.ssh/{pub.name}"
    if pub.exists() and pub.stat().st_size:
        say("kept", f"{tilde(pub)} (already exists)")
        loaded = {key_blob(k) for k in agent_keys()}
        if loaded and key_blob(pub.read_text()) not in loaded:
            say("warn", f"{tilde(pub)} is not in the SSH agent; auth will fail until it is")
    elif key := pick_key(key_hint, allow_none=match == "host"):
        write_file(pub, key + "\n", 0o644)
        say("wrote", tilde(pub))
    else:
        identity = None  # the user chose "none": any agent key may be offered

    lines = [
        f"# Private — git-ignored. Generated by git-account.py for the '{name}' account.",
        f"Host {' '.join(hosts)}",
        f"    HostName {provider.ssh_host}",
        "    User git",
    ]
    if identity:
        lines += ["    IdentitiesOnly yes", f"    IdentityFile {identity}"]
    write_file(conf, "\n".join(lines) + "\n", 0o600)  # ssh rejects group/world-writable configs
    say("wrote", tilde(conf))
    return identity


# --- git ---


def personal_user_name() -> str:
    """personal.config's user.name; read directly, since ~/.gitconfig has no default identity."""
    return config_name(PERSONAL)


def config_name(config: Path) -> str:
    return run("git", "config", "--file", str(config), "user.name").stdout.strip()


def effective_email(*source: str, cwd: Path | None = None) -> str:
    """The email commits would use: author.email and committer.email override user.email.

    Both are returned, as `author / committer`, if they differ.
    """

    def get(key: str) -> str:
        return run("git", "config", *source, key, cwd=cwd).stdout.strip()

    user = get("user.email")
    emails = (get("author.email") or user, get("committer.email") or user)
    return " / ".join(dict.fromkeys(e for e in emails if e))


def repo_email(repo: Path) -> str:
    return effective_email(cwd=repo)


def config_email(config: Path) -> str:
    return effective_email("--file", str(config))


def resolved_email(repo_dir: Path, url: str) -> str:
    """The email git resolves for a fresh repo in repo_dir with remote url."""
    run("git", "init", "-q", cwd=repo_dir, check=True)
    run("git", "remote", "add", "origin", url, cwd=repo_dir, check=True)
    return repo_email(repo_dir)


# --- self-check ---


def check_git(name: str, email: str, sample_url: str) -> bool:
    """Fresh repos selected by remote and by folder must resolve to the new email."""
    ok = True
    folder = SOURCE_ROOT / name
    with tempfile.TemporaryDirectory() as by_remote, tempfile.TemporaryDirectory(dir=folder) as by_folder:
        cases = (
            (f"remote {sample_url}", Path(by_remote), sample_url),
            (f"folder {tilde(folder)}/", Path(by_folder), "https://example.invalid/x/y.git"),
        )
        for what, repo, url in cases:
            got = resolved_email(repo, url)
            if got == email:
                say("check", f"{what} -> {email}")
            else:
                ok = False
                say("FAIL", f"{what} -> {got or 'no email'} (expected {email})")
    if not ok:
        version = run("git", "version").stdout.split()[-1]
        say("hint", f"needs git >= 2.36 (have {version}) and ~/.gitconfig including ~/.gitconfig.d/accounts.config")
    return ok


def check_ssh(hosts: Sequence[str], provider: Provider, identity: str | None) -> bool:
    """`ssh -G` must resolve every host to the provider, with the pinned key first."""
    ok = True
    for host in hosts:
        try:
            output = run("ssh", "-G", host, check=True).stdout
        except OSError:
            say("skip", "ssh not found; SSH entry not checked")
            return True
        resolved: dict[str, str] = {}
        for line in output.splitlines():
            key, _, value = line.partition(" ")
            resolved.setdefault(key, value)  # ssh uses the first value, e.g. of identityfile
        hostname, first_identity = resolved.get("hostname"), resolved.get("identityfile", "")
        if hostname == provider.ssh_host and identity in (None, first_identity):
            say("check", f"ssh {host} -> {hostname}" + (f" with {identity}" if identity else ""))
        else:
            ok = False
            say("FAIL", f"ssh {host} -> {hostname} with {first_identity or 'any key'}")
    if not ok:
        say("hint", "is ~/.ssh/config including ~/.ssh/config.d/*.conf, with no earlier entry for this host?")
    return ok


# --- commands ---


def check_name(name: str) -> None:
    if not NAME_RE.fullmatch(name):
        raise AccountError(f"account name must be letters, digits or _ (got '{name}')")
    # Compared ignoring case: macOS disks usually do, so `Work` and `work` share files.
    if name.lower() == "personal":
        raise AccountError("'personal' is the tracked personal identity; edit personal.config instead")
    if name.lower() in RESERVED:
        raise AccountError(f"'{name}' is reserved")
    for other in blocks():
        if name != other and name.lower() == other.lower():
            raise AccountError(f"'{name}' differs from '{other}' only by case")


def check_email(email: str) -> None:
    if not EMAIL_RE.fullmatch(email):
        raise AccountError(f"'{email}' is not an email address")


def add(
    name: str,
    provider_name: str,
    email: str,
    *,
    key_hint: str | None,
    match: Match | None,
    user_name: str | None,
    urls: Sequence[str],
) -> bool:
    """Adds or updates an account; returns whether the self-check passed."""
    check_name(name)
    check_email(email)
    bad_urls = [url for url in urls if re.search(r'[\s"\\]', url)]
    if bad_urls:
        raise AccountError(f"--url pattern must not contain spaces, quotes or backslashes: {bad_urls[0]}")
    provider = resolve_provider(provider_name)
    match = match or provider.match
    plan = make_plan(name, provider, match)

    rules = folder_rule(name)
    include = rules[1]
    for pattern in (*plan.patterns, *urls):
        rules += [f'[includeIf "hasconfig:remote.*.url:{pattern}"]', include]

    # Two accounts matching the same remote would mean git and ssh disagree on which
    # one applies (later git rule wins, first ssh entry wins): refuse.
    for other, other_rules in blocks().items():
        shared = [cond for rule in rules if rule in other_rules and (cond := condition(rule))]
        if other != name and shared:
            hint = "; use --match alias for a second account there" if match == "host" else ""
            raise AccountError(f"'{other}' already has {shared[0]}{hint}")
    if match == "host" and provider.web == "github.com":
        say("note", f"every github.com remote, including personal ones, will use '{name}'")

    # SSH first: it is the step that can fail (no matching agent key) or prompt.
    identity = write_ssh_conf(name, provider, plan.hosts, key_hint, match)

    config = GIT_DIR_D / f"{name}.config"
    if not config.exists():
        write_file(config, f"# Private — git-ignored. Identity for the {name} account.\n", 0o600)
    run("git", "config", "--file", str(config), "user.email", email, check=True)
    user_name = user_name or config_name(config) or personal_user_name()
    if user_name:
        run("git", "config", "--file", str(config), "user.name", user_name, check=True)
    say("wrote", tilde(config))

    write_accounts(arrange(name, rules))
    say("wrote", f"{tilde(ACCOUNTS)} (rules for '{name}')")
    (SOURCE_ROOT / name).mkdir(parents=True, exist_ok=True)

    git_ok = check_git(name, email, plan.sample_url)
    ssh_ok = check_ssh(plan.hosts, provider, identity)
    print(f"\nClone with: clone <owner>/<repo> {name}   ({plan.hint})")
    return git_ok and ssh_ok


def remove(name: str, *, purge: bool) -> None:
    if name not in blocks():
        raise AccountError(f"no account '{name}'")
    write_accounts(arrange(name))
    say("removed", f"rules for '{name}' from {tilde(ACCOUNTS)}")

    # Only key files this script generates (<name>_<slug>.pub; slugs have no `_`, so
    # account `work` never claims `work_x_github.pub`). Never the repos folder.
    own_key = re.compile(rf"{re.escape(name)}_[A-Za-z0-9-]+\.pub")
    keys = [p for p in SSH_DIR.glob(f"{name}_*.pub") if own_key.fullmatch(p.name)]
    files = [p for p in (GIT_DIR_D / f"{name}.config", SSH_DIR_D / f"{name}.conf", *keys) if p.exists()]
    for path in files:
        if purge:
            path.unlink()
            say("deleted", tilde(path))
        else:
            say("kept", tilde(path))
    if files and not purge:
        print("(re-run with --purge to delete them)")


def list_accounts() -> None:
    found = blocks()
    if not found:
        print("no accounts yet (see: git account --help)")
        return
    for name, rules in found.items():
        config, conf = GIT_DIR_D / f"{name}.config", SSH_DIR_D / f"{name}.conf"
        email = run("git", "config", "--file", str(config), "user.email").stdout.strip() or "no email"
        print(f"{name} <{email}>")
        for rule in rules:
            if cond := condition(rule):
                print(f"    {cond}")
        ssh = f"Host {' '.join(conf_values(conf, 'Host'))}" if conf.exists() else "no SSH entry"
        print(f"    ssh: {ssh}")


# --- setup: the guided mode ---

# author.* and committer.* override every account's user.*; the signing key belongs to one account.
IDENTITY_KEYS = (
    "user.name", "user.email", "user.signingkey",
    "author.name", "author.email", "committer.name", "committer.email",
)  # fmt: skip
EMAIL_KEYS = ("user.email", "author.email", "committer.email")
NO_NAME = ", but no user.name: commits refused"


def ask(prompt: str, check: Callable[[str], object], default: str = "") -> str:
    """Prompts until check accepts the answer (it raises AccountError to refuse one)."""
    while True:
        try:
            answer = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip() or default
        except EOFError:
            raise Cancelled from None
        try:
            check(answer)
        except AccountError as e:
            print(f"  {e}")
        else:
            return answer


def confirm(question: str, *, default: bool = True) -> bool:
    while True:
        try:
            answer = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        except EOFError:
            raise Cancelled from None
        if not answer:
            return default
        if answer in ("y", "yes", "n", "no"):
            return answer.startswith("y")


def check_new_name(name: str) -> None:
    check_name(name)
    if name in blocks():
        raise AccountError(f"'{name}' is already set up; change it with `git account add {name} ...`")


def repo_identity(repo: Path) -> str:
    """The user.email git resolves in repo, noting a missing user.name; empty if none."""
    email = repo_email(repo)
    named = run("git", "config", "user.name", cwd=repo).stdout.strip()
    return email if named or not email else f"{email}{NO_NAME}"


def identity_in(folder: Path) -> str:
    """repo_identity for a new repo in folder."""
    with tempfile.TemporaryDirectory(dir=folder) as repo:
        run("git", "init", "-q", cwd=Path(repo), check=True)
        return repo_identity(Path(repo))


def check_user_name(name: str) -> None:
    if not name:
        raise AccountError("a name is required")


def config_true(config: Path, key: str) -> bool:
    return run("git", "config", "--file", str(config), "--type=bool", key).stdout.strip() == "true"


def setup_default_identity() -> str:
    """Offers to drop local.config's identity; returns the user.name it had, if any."""
    values = {k: run("git", "config", "--file", str(LOCAL), k).stdout.strip() for k in IDENTITY_KEYS}
    keys = [k for k, value in values.items() if value]
    signing = []
    if values["user.signingkey"]:  # left on without its key, signing would make every commit fail
        signing = [k for k in ("commit.gpgsign", "tag.gpgsign") if config_true(LOCAL, k)]
        keys += signing
    elif config_true(LOCAL, "commit.gpgsign"):
        say("warn", f"{tilde(LOCAL)} signs commits but names no key; commits fail unless gpg has one for the")
        print("        account's name and email. Otherwise set user.signingkey in its <name>.config")
    if keys:
        email = values["user.email"]
        print(f"{tilde(LOCAL)} sets {f'{email} for every folder' if email else 'an identity'}: {', '.join(keys)}")
    if keys and confirm("Remove it?"):
        backup = LOCAL.with_name(f"local.config.{time.strftime('%Y%m%d-%H%M%S')}.bak")
        write_file(backup, LOCAL.read_text(), 0o600)
        for key in keys:
            run("git", "config", "--file", str(LOCAL), "--unset-all", key, check=True)
        say("removed", f"{', '.join(keys)} (backup: {tilde(backup)})")
        if signing:
            say("note", "signing is now off; to sign, set user.signingkey and commit.gpgsign in <name>.config")
        keys = []
    if not keys:
        # Also set by a file local.config includes, or by the system config: not ours to edit.
        with tempfile.TemporaryDirectory() as outside:
            origins = (run("git", "config", "--show-origin", k, cwd=Path(outside)).stdout.strip() for k in EMAIL_KEYS)
            found = next((line for line in origins if line), "")
        if found:
            origin, _, email = found.partition("\t")
            say("warn", f"git still uses {email} for every folder; remove it from {origin.removeprefix('file:')}")
        else:
            print("None set, as intended.")
    return values["user.name"]


def setup_accounts(user_name: str) -> bool:
    """Adds accounts until the user is done; returns whether every one was added and passed."""
    default_name = user_name or personal_user_name()
    for name in blocks():
        config = GIT_DIR_D / f"{name}.config"
        if not config_email(config):
            email = ask(f"{tilde(config)} has no user.email. Email", check_email)
            run("git", "config", "--file", str(config), "user.email", email, check=True)
        if not config_name(config):
            author = ask(f"{tilde(config)} has no user.name. Your name for commits", check_user_name, default_name)
            run("git", "config", "--file", str(config), "user.name", author, check=True)
    # A file from before folder rules were repeated last; with one account they can't conflict.
    outdated = len(blocks()) > 1 and FOLDERS_BEGIN not in read_lines()
    if outdated and confirm("Make each account's folder win over other accounts' remote rules?"):
        write_accounts(arrange())
        say("wrote", tilde(ACCOUNTS))
    failed: set[str] = set()
    while True:
        existing = blocks()
        for name in existing:
            print(f"{tilde(SOURCE_ROOT / name)}: {config_email(GIT_DIR_D / f'{name}.config') or 'no email'}")
        if not confirm("Add another account?" if existing else "Add an account?", default=not existing):
            return not failed
        name = ask("Folder under ~/source-code", check_new_name, "" if "work" in existing else "work")
        if not agent_keys() and not (SSH_DIR_D / f"{name}.conf").exists():
            fix = (
                "unlock Bitwarden and turn on its SSH agent in Settings"
                if BITWARDEN.is_dir()
                else "load one with `ssh-add ~/.ssh/<key>`"
            )
            say("error", f"no keys in the SSH agent; {fix}, then re-run `git account setup`")
            return False
        provider = ask("Provider (github, gitlab, bitbucket or a host)", resolve_provider)
        # Another account already has every remote on that host, so tell them apart by alias.
        claimed = any(claims_host(rules, resolve_provider(provider).ssh_host) for rules in existing.values())
        author = ask("Your name for commits", check_user_name, default_name)
        email = ask("Email", check_email)
        try:
            match = "alias" if claimed else None
            added = add(name, provider, email, key_hint=None, match=match, user_name=author, urls=())
        except Cancelled:
            raise
        except AccountError as e:
            say("error", str(e))
            added = False
        if added:
            failed.discard(name)
        else:
            failed.add(name)


def setup_dotfiles() -> bool:
    personal = config_email(PERSONAL)
    if not (DOTFILES / ".git").exists():
        print(f"No repo at {tilde(DOTFILES)}; skipped.")
    elif repo_email(DOTFILES) == personal:
        print("Already uses your personal identity.")
    elif local := [k for k in EMAIL_KEYS if run("git", "config", "--local", k, cwd=DOTFILES).stdout.strip()]:
        say("warn", f"its own .git/config sets {', '.join(local)}, which overrides everything else")
        print(f"To use your personal identity: git -C {tilde(DOTFILES)} config --unset {local[0]}, then re-run")
        return False
    elif confirm(f"Use your personal identity in {tilde(DOTFILES)}?"):
        rule = [f'[includeIf "gitdir:{tilde(DOTFILES)}/"]', f"    path = {tilde(PERSONAL)}"]
        lines = read_lines()
        if rule[0] in lines:
            say("warn", f"{tilde(ACCOUNTS)} already has that rule, but a later one wins; move it to the end")
            return False
        write_accounts([*lines, *rule])
        got = repo_email(DOTFILES)
        say("check" if got == personal else "FAIL", f"{tilde(DOTFILES)} -> {got or 'no email'}")
        return got == personal
    return True


def find_repos(root: Path) -> Iterator[Path]:
    """Repos up to three folders below root; doesn't look inside a repo."""
    for folder, dirs, _ in os.walk(root):
        path = Path(folder)
        if ".git" in dirs:
            yield path
            dirs.clear()
        elif len(path.relative_to(root).parts) >= 3:
            dirs.clear()
        else:
            dirs[:] = sorted(d for d in dirs if d != "node_modules")


def claims_host(rules: Sequence[str], host: str) -> bool:
    """Whether an account's rules select it for remotes on this SSH host or alias."""
    return f'[includeIf "hasconfig:remote.*.url:git@{host}:*/**"]' in rules


def account_plan(name: str, rules: Sequence[str]) -> tuple[Provider, Plan] | None:
    """The provider and plan `add` generated an account's rules from; None if they were edited beyond that."""
    for rule in rules:
        if m := re.search(r":git@([^:]+):\*/\*\*\"\]$", rule):  # the first pattern of every plan
            host = m.group(1)
            try:
                provider = resolve_provider(host.removesuffix(f"-{name}"))
            except AccountError:
                return None
            return provider, make_plan(name, provider, "alias" if host.endswith(f"-{name}") else "host")
    return None


def setup_remotes() -> bool:
    """Checks each account's SSH entry, then offers to point its repos at its alias so ssh uses its key."""
    ok = True
    for name, rules in blocks().items():
        generated = account_plan(name, rules)
        if generated is None:
            continue
        provider, plan = generated
        conf = SSH_DIR_D / f"{name}.conf"
        identities = conf_values(conf, "IdentityFile") if conf.exists() else []
        identity = identities[0] if len(identities) == 1 else None
        for host in plan.hosts:
            if not check_ssh([host], provider, identity):
                ok = False  # switching remotes to a broken entry would break them
                say("hint", f"to regenerate it, delete {tilde(conf)} and re-run `git account add {name} ...`")
            elif host.endswith(f"-{name}"):
                switch_remotes(name, provider, host)
    return ok


def switch_remotes(name: str, provider: Provider, alias: str) -> None:
    hosts = "|".join(re.escape(h) for h in (provider.web, provider.ssh_host))
    plain = re.compile(rf"((?:ssh://)?git@)(?:{hosts})(?=[:/])")
    email = config_email(GIT_DIR_D / f"{name}.config")
    changes = []
    for repo in find_repos(SOURCE_ROOT / name):
        if repo_email(repo) != email:
            continue  # deliberately another identity, e.g. by a hand-written folder rule
        urls = run("git", "config", "--local", "--get-regexp", r"^remote\..*\.(url|pushurl)$", cwd=repo)
        for line in urls.stdout.splitlines():
            key, _, url = line.partition(" ")
            if plain.match(url):
                changes.append((repo, key, url, plain.sub(rf"\g<1>{alias}", url, count=1)))
    if not changes:
        return
    print(f"These in {tilde(SOURCE_ROOT / name)} don't use its SSH key:")
    for repo, key, url, _ in changes:
        print(f"    {tilde(repo)} ({key.split('.', 1)[1].rpartition('.')[0]}): {url}")
    if confirm(f"Switch their remotes to {alias}?"):
        for repo, key, url, new in changes:
            run("git", "config", "--local", "--fixed-value", "--replace-all", key, new, url, cwd=repo, check=True)
        say("updated", f"{len(changes)} remote(s)")


def setup_result() -> bool:
    """Prints what git resolves per folder; returns whether each is usable and there is no default."""
    rows = []
    usable = True
    for name in ("personal", *blocks()):
        folder = SOURCE_ROOT / name
        if not folder.is_dir():
            continue
        who = identity_in(folder) or "none, commits refused"
        expected = config_email(GIT_DIR_D / f"{name}.config")
        if who != expected:
            usable = False
            if expected and not who.endswith("commits refused"):
                who += f" (expected {expected})"
        rows.append((tilde(folder), who))
    if (DOTFILES / ".git").exists():
        who = repo_identity(DOTFILES)
        rows.append((tilde(DOTFILES), who or "none, commits refused"))
        usable = usable and not who.endswith(NO_NAME)  # having none is fine: it may have been declined
    default = identity_in(Path(tempfile.gettempdir())).removesuffix(NO_NAME)
    rows.append(("anywhere else", f"{default} (default identity!)" if default else "none, commits refused"))
    width = max(len(where) for where, _ in rows)
    for where, who in rows:
        print(f"{where:<{width}}  {who}")
    return usable and not default


def setup() -> bool:
    """Walks through a machine's accounts; returns whether everything checks out."""
    if not sys.stdin.isatty():
        raise AccountError("setup asks questions, so it needs a terminal")
    managed = run("git", "config", "--global", "--includes", "--type=bool", "user.useConfigOnly").stdout.strip()
    if managed != "true":
        raise AccountError("~/.gitconfig isn't the one from the dotfiles; run ./setup.sh first")
    print("1/4 Default identity")
    user_name = setup_default_identity()
    print("\n2/4 Accounts")
    accounts_ok = setup_accounts(user_name)
    print("\n3/4 Dotfiles")
    dotfiles_ok = setup_dotfiles()
    print("\n4/4 Existing repos")
    remotes_ok = setup_remotes()
    print("\nResult")
    return setup_result() and accounts_ok and dotfiles_ok and remotes_ok


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="git account",
        description="Manage git identities for extra accounts (GitHub orgs, Bitbucket, GitLab, self-hosted).",
        epilog="examples:\n"
        "  git account setup\n"
        "  git account add work bitbucket me@corp.com\n"
        "  git account add acme github me@acme.com --key 'Acme (me)'\n"
        "  git account add oss gitlab me@example.com\n"
        "  git account add corp git.corp.com me@corp.com\n"
        "  git account remove acme --purge",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("setup", help="walk through setting up this machine (asks before each change)")

    add_cmd = commands.add_parser("add", help="add or update an account")
    add_cmd.add_argument("name", help="letters, digits or _; also the ~/source-code/<name>/ folder")
    add_cmd.add_argument("provider", help="github | gitlab | bitbucket | <self-hosted SSH host>")
    add_cmd.add_argument("email")
    add_cmd.add_argument("--key", help="SSH agent key (its `ssh-add -L` comment); prompted if omitted")
    add_cmd.add_argument("--match", choices=("host", "alias"), help="select by whole host or by SSH alias")
    add_cmd.add_argument("--user-name", help="full name (default: the account's current one, else the personal one)")
    add_cmd.add_argument(
        "--url", action="append", default=[], help="extra `hasconfig:remote.*.url` glob, e.g. 'https://git.corp.com/**'"
    )

    commands.add_parser("list", help="show accounts, their rules and SSH entries")

    remove_cmd = commands.add_parser("remove", help="remove an account's rules")
    remove_cmd.add_argument("name")
    remove_cmd.add_argument("--purge", action="store_true", help="also delete its identity, SSH entry and key file")

    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "add":
            ok = add(
                args.name,
                args.provider,
                args.email,
                key_hint=args.key,
                match=args.match,
                user_name=args.user_name,
                urls=args.url,
            )
            return 0 if ok else 1
        if args.command == "setup":
            return 0 if setup() else 1
        if args.command == "remove":
            remove(args.name, purge=args.purge)
        else:
            list_accounts()
    except (AccountError, OSError) as e:
        print(f"git-account: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
