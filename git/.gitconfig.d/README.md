# `~/.gitconfig.d/` — git identities

There is **no default identity**. The personal one applies only under
`~/source-code/personal/`; other accounts (GitHub orgs, Bitbucket, GitLab,
self-hosted) are selected by folder or remote. Anywhere else, `git commit` fails with
"Author identity unknown" rather than using the wrong account. Everything here except `personal.config`, the sample and this README
is git-ignored.

| File | Purpose |
|---|---|
| `personal.config` | Personal identity (tracked), used only under `~/source-code/personal/` |
| `local.config` | Optional machine overrides. Don't set `[user]` here: it would be a default everywhere |
| `<name>.config` | One account's `[user]` identity |
| `accounts.config` | The `includeIf` rules that select each account; managed by `git account` (sample: `accounts.config.example`) |

`~/.gitconfig` includes `local.config`, then `accounts.config`, then
`personal.config` (for its folder only); later ones win.

## Other folders

To use an identity in another folder, add a rule to the end of `accounts.config`, below
the generated `# >>>` blocks:

```ini
[includeIf "gitdir:~/.dotfiles/"]
    path = ~/.gitconfig.d/personal.config
```

The trailing slash matters: without it the rule never matches. Rules for folders inside
`~/source-code/personal/` have no effect: everything there is personal.

## New machine

After `./setup.sh`, open a new shell and run `git account setup`. It walks through
removing a leftover default identity, adding accounts, using the personal identity in
`~/.dotfiles`, and pointing existing repos at an account's SSH alias. It asks before
each change, skips what's already done, and writes only to git-ignored files and the
repos it lists.

An account's SSH key must already be in the machine's agent (`ssh-add -L`): unlock
Bitwarden where it's installed, otherwise `ssh-add` the key.

## Accounts

```bash
git account add work bitbucket me@corp.com      # every Bitbucket remote is work
git account add acme github me@acme.com         # GitHub org account; prompts for the SSH key
git account add corp git.corp.com me@corp.com   # self-hosted
git account list
git account remove acme [--purge]               # --purge also deletes its files
```

`git account --help` lists every option. An account is selected by:

- **Folder**: anything under `~/source-code/<name>/`, with or without a remote.
  The most reliable rule: immune to HTTPS clones, `git init` before
  `git remote add`, and host renames.
- **Remote** (`--match` overrides the default):
  - `host` (Bitbucket's default): every remote on that host, SSH or HTTPS. For a
    host you have one account on. Covers both `ssh.bitbucket.org` and legacy
    `git@bitbucket.org` ([host change](https://community.atlassian.com/forums/discussion/3234032/upcoming-change-to-bitbucket-cloud-ssh-access-move-from-bitbucket-org-to-ssh-bitbucket-org)).
  - `alias` (default otherwise): only remotes using the SSH alias
    `<host>-<name>`. For hosts shared by several accounts, like GitHub.

`add` writes the identity, the SSH entry (`~/.ssh/config.d/<name>.conf`) and the
rules, then self-checks that git and ssh resolve to the new account, exiting
non-zero if not. It refuses a remote rule another account already has, since git
and ssh would then disagree. Re-running it updates the account in place; lines you
add to `accounts.config` outside the `# >>> account:` blocks are kept.

`clone <owner/repo|url> [account]` (in `.zshrc`) infers the account from the URL
and clones into `~/source-code/<account>/`.

## Verify

```bash
git config --show-origin --get user.email   # which file supplied the identity
```

## Signing keys

Each account signs with the `user.signingkey` in its own `<name>.config`; none is
inherited from `personal.config`. Nothing is signed automatically (`commit.gpgsign`
is unset); set an account's own key before enabling signing for it.
