# dotfiles

Cross-platform dotfiles for macOS and Linux (Ubuntu, including WSL), symlinked into `$HOME` with
[GNU Stow](https://www.gnu.org/software/stow/). Each top-level directory is a Stow package laid out
relative to `$HOME`.

Installing the tools themselves (Homebrew or apt, Stow, oh-my-zsh, runtimes) is handled by
[dev-environment](https://github.com/mtkhawaja/dev-environment). This repo only provides their config.

## Quick start

```bash
git clone --recurse-submodules git@github.com:mtkhawaja/dotfiles.git ~/.dotfiles
~/.dotfiles/setup.sh
```

`setup.sh` is safe to re-run. It:

1. Moves any existing, unmanaged config it would replace to `~/.dotfiles-setup/backup.*` (logs live in
   `~/.dotfiles-setup/` too).
2. Dry-runs Stow and restores the backups if that fails.
3. Creates `.secrets` from `.secrets.example` (mode 0600, git-ignored) if it doesn't exist.
4. Stows the packages, then installs `~/.gnupg/gpg-agent.conf` and `~/.ssh/config` into real directories.
5. Turns on git hooks that block commits and pushes containing secrets. They need
   [gitleaks](https://github.com/gitleaks/gitleaks) 8.19 or later (`brew install gitleaks`; on Ubuntu use
   the release binary, the `apt` package is too old).

Overrides: `DOTFILES_HOME` (repo location, default `~/.dotfiles`), `STOW_FOLDERS` and
`CONFIG_FILES_TO_REMOVE` (bash arrays).

## Platforms

The same config is stowed on every OS; files branch on the OS at runtime where they must:

- `setup.sh` picks `gnupg-macos` or `gnupg-linux` (they differ only in `pinentry-program`).
- `.zshenv` sets up Homebrew and the Bitwarden desktop SSH agent on macOS only; Linux uses
  apt-installed tools and the machine's own SSH agent.
- `.zshrc` adds the `macos` oh-my-zsh plugin on macOS only.
- `aerospace` is macOS-only; stowing it on Linux is harmless.

Keep new config portable, or guard it with `[[ "$OSTYPE" == darwin* ]]`.

## Packages

| Package        | Installs to                            | What                                                     |
|----------------|----------------------------------------|----------------------------------------------------------|
| `zsh`          | `~/.zshenv`, `~/.zshrc`                | oh-my-zsh shell; [zsh/README.md](zsh/README.md)          |
| `git`          | `~/.gitconfig`, `~/.gitconfig.d/`      | Per-account identities; [README](git/.gitconfig.d/README.md) |
| `ssh`          | `~/.ssh/config`, `~/.ssh/*.pub`        | Public SSH config; [README](ssh/.ssh/config.d/README.md) |
| `bin`          | `~/.local/bin/`                        | Personal scripts; [bin/.local/README.md](bin/.local/README.md) |
| `nvim`         | `~/.config/nvim/`                      | Submodule: [nvim-config](https://github.com/mtkhawaja/nvim-config) |
| `tmux`         | `~/.tmux.conf`                         | Minimal tmux config                                      |
| `aerospace`    | `~/.aerospace.toml`                    | AeroSpace tiling WM (macOS); [aerospace/README.md](aerospace/README.md) |
| `ghostty`      | `~/.config/ghostty/`                   | Ghostty terminal                                         |
| `rex`          | `~/.config/rex/init.lua`               | Rex terminal multiplexer                                 |
| `sonar`        | `~/.sonar/sonarqube-cli/cli-config.properties` | SonarQube CLI settings; login stays in the OS keychain |
| `ccstatusline` | `~/.config/ccstatusline/settings.json` | Claude Code status line                                  |
| `claude`       | `~/.claude/` (selected files)          | Portable Claude Code config (no secrets)                 |
| `gnupg-macos`, `gnupg-linux` | `~/.gnupg/gpg-agent.conf` | GPG agent; picked by OS                                 |

## Secrets

Keep each credential with the tool that uses it, in this order of preference:

1. The tool's own login (`gh auth login`, `glab auth login`...), ideally backed by the system keychain.
2. The tool's own config file, readable only by you (mode 0600) and outside this repo.
3. `.secrets` at the repo root, only when the tool accepts nothing but an environment variable. `~/.zshenv`
   exports it to every shell, so every program you run can read it. It is git-ignored; see `.secrets.example`.

 Machine-specific Claude Code settings and credentials
stay in `~/.claude/settings.local.json` and `~/.claude.json`, which are never tracked.

For GitLab, SonarQube and Cloudflare, log in once per machine; the token goes to the system keychain:

```bash
glab auth login                                      # GitLab; choose the browser (OAuth) login
sonar auth login --org <org>                         # SonarQube Cloud
sonar auth login --server https://sonar.example.com  # SonarQube Server
cf auth login                                        # Cloudflare; separate from a `wrangler` login
```

- Without a keychain, `glab` and `cf` save the login as plain text in their own config folders, outside this repo.
- `GITLAB_TOKEN`, `SONARQUBE_CLI_TOKEN` and `CLOUDFLARE_API_TOKEN` override the saved login, so unset them after logging in.
- `sonar` keeps the server and organization in `~/.sonar/sonarqube-cli/state.json`, which it manages itself;
  they can't go in the tracked `cli-config.properties`.
- The Maven, Gradle and `sonar-scanner` scanners don't use this login. They read `SONAR_TOKEN` and
  `SONAR_HOST_URL`; put those in `.secrets` if you need them.

## Checks

```bash
./scripts/check.sh lint    # shellcheck, zsh -n, markdownlint, JSON parse (what CI runs)
./scripts/check.sh static  # syntax and JSON only; no shellcheck or npx
./scripts/check.sh test    # Python unit tests in tests/
```

## Adding a package

Create `<name>/` with files at their paths relative to `$HOME`, add it to `STOW_FOLDERS` in `setup.sh`,
and re-run `setup.sh`. Design notes and gotchas for agents and maintainers are in [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE.md)
