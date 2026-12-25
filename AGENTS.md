# AGENTS.md

This file provides guidance to coding agents (e.g. Claude Code) when working with code in this repository.

## Overview

Cross-platform (macOS and Ubuntu/WSL) dotfiles managed with [GNU Stow](https://www.gnu.org/software/stow/). Each top-level directory is a stow package
whose contents get symlinked into `$HOME`.

## Setup

```bash
# Symlink all dotfiles (un-stows then re-stows each package)
./setup.sh
```

`setup.sh` validates all packages, backs up unmanaged configs under `~/.dotfiles-setup/backup.*`
(mode 0700), and dry-runs Stow. A failed preflight restores the configs; successful preflight
retains backups for manual recovery. It then creates a git-ignored `.secrets` (mode 0600) from
`.secrets.example` if absent; `zsh/.zshenv` sources it so exported tokens reach every shell.
It defaults to stowing: `zsh`, `bin`, `nvim`, `tmux`, `git`, `aerospace`, `ccstatusline`, `ghostty`, `rex`, `sonar`, `claude`.
Supports overrides (`DOTFILES_HOME`, `STOW_FOLDERS`, `CONFIG_FILES_TO_REMOVE`); Stow always targets `$HOME`. The
gnupg (`gnupg-macos` / `gnupg-linux`, selected by OS) and `ssh` packages are installed by dedicated
functions (`configure_gpg_agent`, `configure_ssh_config`) rather than `STOW_FOLDERS`, so `~/.gnupg` /
`~/.ssh` stay real dirs instead of being folded into symlinks.

**Aim for idempotent operations.** Setup scripts and tools (`setup.sh`, `git account`) must be safe to
re-run: check the current state first, change only what differs, never duplicate or overwrite the user's
own lines, and pick up where an interrupted run stopped. Test it by running twice and comparing the files.

## Checks

```bash
./scripts/check.sh lint         # shellcheck (bash) + shfmt + zsh -n + markdownlint + ruff + pyright + JSON; same as CI
./scripts/check.sh python       # ruff + pyright only
./scripts/check.sh static       # syntax/JSON only; no shellcheck, npx or uvx needed
./scripts/check.sh test         # all unit tests, in parallel; needs git, stow, zsh, gitleaks, ssh-agent, ssh-keygen
./scripts/check.sh test signing # only tests whose name contains "signing"
```

While working, run the matching tests and `check.sh python`; before committing, run `lint` and the full
`test` (they are independent, so run them at the same time). ruff and pyright settings are in
`pyproject.toml`, their pinned versions in `check.sh`.

Language servers, for this repo only: pyright (enabled in `.claude/settings.json`; needs
`pyright-langserver` on PATH, `uv tool install pyright`) and bash (the `.claude/skills/bash-lsp` plugin;
runs through `npx`, `.sh` and `.bash` files only). zsh has none.

**Stowed files are live.** `~/.gitconfig`, `~/.zshrc`, `~/.claude/settings.json` and the rest are symlinks
into this repo, so an edit here takes effect on this machine at once. Never test `setup.sh` or `git
account` against the real `$HOME`: clone the repo into a temporary directory and set `HOME` (and
`DOTFILES_HOME`) to it.

`tests/` covers the utilities, `setup.sh` and the zsh config black-box, never touching real config:
`test_git_account.py` uses a throwaway `HOME` (copies of the tracked git/SSH config) and a scratch
`ssh-agent`; `test_aws_creds_to_default.py` fakes the clipboard with stub tools on `PATH`;
`test_setup.py` runs `setup.sh` twice on a copy of the repo; `test_zsh.py` starts real shells;
`test_check.py` runs `check.sh` on a small repo with stub linters.

**No secrets, ever: this repo is public.** `scripts/scan-secrets.sh` runs as the `pre-commit` and `pre-push`
hooks (`.githooks/`, enabled by `setup.sh`; needs `gitleaks`) and in CI. It blocks known token formats, any
value from `.secrets`, and force-added git-ignored files. Never bypass it with `--no-verify`. If a secret was
pushed, rotate it first: removing the commit is not enough. Mark a false positive with `gitleaks:allow`.

**Credentials belong to the tool that uses them.** When adding or configuring a tool, use its own login
(keychain-backed if possible), then its own untracked config file (mode 0600). Use an environment variable in
`.secrets` only when the tool offers nothing else: `.zshenv` exports it to every process. Never suggest
exporting a token in a tracked file or typing one into a command, where shell history keeps it.

**Every script needs tests**, whether bash, zsh or Python: add or update them in the same commit as the
script. `foo-bar.sh` is tested in `tests/test_foo_bar.py`; `check.sh lint`, and so CI, fails without it. Write them in Python `unittest`, run the real script, check its results (files, exit code,
output), and confirm the test fails when the script is broken.

**Shells**: zsh for everything interactive (no `.bashrc`), bash for scripts, which must run on macOS's
bash 3.2 (no `mapfile`, `declare -A`, `${var,,}`...). Both follow the
[Google Shell Style Guide](https://google.github.io/styleguide/shellguide.html) with one in-house change:
lines may be up to 120 characters, not 80. `check.sh lint` enforces the layout (`shfmt -i 2 -ci -bn`, plus
`-ln zsh` for zsh), `[[ ]]`, the line limit, `lower_snake_case()` function names without the `function`
keyword, and common bash 4+ features. The rest of the guide is up to you.

shellcheck can't parse zsh, so zsh files get shfmt, `zsh -n` and the startup tests in `tests/test_zsh.py`
instead. markdownlint config is `.markdownlint-cli2.jsonc` (line length off; `nvim/` and `docs/superpowers/`
ignored). CI (`.github/workflows/ci.yml`) runs the same script with a pinned shellcheck.

## Package Layout

| Directory       | Symlink target                         | Notes                                                                              |
|-----------------|----------------------------------------|------------------------------------------------------------------------------------|
| `zsh/`          | `~/.zshenv`, `~/.zshrc`                | oh-my-zsh; env vars in `.zshenv` (including all `glab` and `cf` settings: their own config folders can hold logins), aliases/plugins in `.zshrc`                      |
| `git/`          | `~/.gitconfig`, `~/.gitignore_global`  | Personal config tracked; work identity via `includeIf` from git-ignored `~/.gitconfig.d/` — see below |
| `aerospace/`    | `~/.aerospace.toml`                    | AeroSpace tiling WM; workspaces named by purpose, app-id rules auto-assign windows |
| `ghostty/`      | `~/.config/ghostty/`                   | XDG path; stowed via standard `setup.sh` like all other packages                   |
| `rex/`          | `~/.config/rex/init.lua`               | Rex terminal multiplexer; stowed with `--no-folding` so runtime files stay out of the repo |
| `sonar/`        | `~/.sonar/sonarqube-cli/cli-config.properties` | SonarQube CLI settings, written by `sonar config set`; `--no-folding` like `rex/`. Don't run `sonar integrate git` without `--local`: it sets a global `core.hooksPath` in the tracked `~/.gitconfig` |
| `tmux/`         | `~/.tmux.conf`                         | Minimal config; always launched with `-2` flag for 256-color                       |
| `nvim/`         | `~/.config/nvim/`                      | Git submodule pointing to `https://github.com/mtkhawaja/nvim-config.git`           |
| `gnupg-macos/`, `gnupg-linux/` | `~/.gnupg/gpg-agent.conf`     | GPG agent config; OS-appropriate package picked by `configure_gpg_agent` (differ only in `pinentry-program`) |
| `bin/`          | `~/.local/bin/`                        | Custom shell scripts; `utility/` scripts are on `$PATH` via `.zshenv`              |
| `ccstatusline/` | `~/.config/ccstatusline/settings.json` | Claude Code status line config (ccstatusline)                                      |
| `claude/`       | `~/.claude/` (selected files)          | Portable Claude Code config; see below — secrets deliberately excluded             |
| `ssh/`          | `~/.ssh/config`, `~/.ssh/*.pub`        | Public personal SSH config; private work/server entries excluded — see below       |

### Git package (`git/`)

`~/.gitconfig` deliberately sets **no default identity** (`user.useConfigOnly`): commits outside a
selected folder or remote fail instead of using the wrong account. It includes, last so they win: an
optional git-ignored `local.config` (machine overrides; `setup.sh` moves a pre-existing `~/.gitconfig`
there and warns if it sets an identity), git-ignored `accounts.config`, and the tracked
`personal.config` for `~/source-code/personal/` only. Other accounts are added with `git account add <name>
<github|gitlab|bitbucket|host> <email>` (`git-account.py` in `bin/` utility), which writes the
identity, an SSH entry and `includeIf` rules (folder `~/source-code/<name>/` plus remote), then
self-checks them. Details: `git/.gitconfig.d/README.md`.

Gotchas: `hasconfig:remote.*.url` needs git ≥ 2.36, and globs need `*/**` after the host (git's
`**` only spans `/` adjacent to one). Stow folds `~/.gitconfig.d` into a symlink to the repo folder,
whose `.gitignore` ignores everything but the README, `personal.config` and `accounts.config.example`.

### SSH package (`ssh/`)

Tracks the **public, personal** parts of `~/.ssh/`: `config` and `*.pub`. Private keys live in
the SSH agent: the **Bitwarden desktop agent** on Macs that have Bitwarden (`zsh/.zshenv` sets
`$SSH_AUTH_SOCK`; `config` sets `IdentityAgent` so GUI apps use it too), otherwise the machine's own
agent. The tracked `config` pins `Host github.com` (personal) to its key with
`IdentitiesOnly` + `IdentityFile *.pub`. Check a pinned key against `https://github.com/<user>.keys`.

`config` starts with `Include ~/.ssh/config.d/*.conf`: private entries (account aliases like
`github.com-<name>`, servers) go there, git-ignored. Details: `ssh/.ssh/config.d/README.md`.

`configure_ssh_config` in `setup.sh` (not Stow) keeps `~/.ssh` a real 700 dir and symlinks each
top-level entry (`config`, `*.pub`, `config.d`) inside it, never overwriting an existing file.

### Claude Code package (`claude/`)

Tracks only the **portable** parts of `~/.claude/`: `settings.json` (model, hooks, statusLine,
`enabledPlugins`, `extraKnownMarketplaces`, theme), a global `CLAUDE.md`, and `commands/`,
`agents/`, `skills/`, `hooks/`. Hook scripts include the opt-in `ui-check` Stop hook, which wraps
`bin/.local/bin/scripts/utility/ui-check` (see its header).

Stow runs with `--no-folding` so Claude Code's runtime directories stay outside the repo; rerun
setup after adding files. `claude/.stow-local-ignore` excludes `skills/synced/`, Claude Code's own
skill-sync output (stowing it caused preflight conflicts). Tracking `settings.json` carries enabled
plugins to a fresh install: Claude Code re-clones them from `enabledPlugins` /
`extraKnownMarketplaces` on next launch.

**Secrets are deliberately excluded** (never placed in the package, so no `.gitignore` needed):
`settings.local.json` (machine perms + secret `env`), `~/.claude.json` (MCP servers / OAuth /
bearer tokens), `.credentials.json` / Keychain, the regenerable `plugins/` cache, and runtime
state (`history.jsonl`, `projects/`, `sessions/`, `security/`, `telemetry/`, …). Rule of thumb:
**secret `env` → `settings.local.json` (untracked); portable config → `settings.json` (tracked)** —
Claude Code merges the two.

## Key Tool Versions / Managers

- **Shell**: zsh + oh-my-zsh (`robbyrussell` theme)
- **Runtime managers**: sdkman (JVM), nvm (Node), uv (Python), bun, Go (`GOPATH`). Their bin dirs go
  on PATH in `.zshenv` so scripts and `ssh host 'cmd'` see them; the slow init (the `sdk` function,
  nvm via the oh-my-zsh `nvm` plugin, completions) loads only in `.zshrc`.
- **SSH agent**: Bitwarden desktop where installed, else the machine's own (`.zshenv`, `~/.ssh/config`;
  never add the `ssh-agent` plugin)
- **Platforms**: one config for macOS and Linux; OS-specific bits are guarded with
  `[[ "$OSTYPE" == darwin* ]]` (zsh) or `uname -s` (`setup.sh`). Keep new config portable.
- **Homebrew**: macOS on Apple Silicon only (`/opt/homebrew`; Linux uses apt); `.zshenv` sets the `brew shellenv` exports
  statically (faster for every shell — see the comment there)

## Adding a New Package

1. Create a directory at the repo root with the files in their relative-to-`$HOME` paths.
2. Add it to `STOW_FOLDERS` in `setup.sh` (or stow it manually: `stow <package>`).
3. If the target directory is not `$HOME`, write a dedicated install script.

## AeroSpace Notes

Keybindings, workspaces and the bundle-ID lookup for `on-window-detected` rules are in
`aerospace/README.md`.
