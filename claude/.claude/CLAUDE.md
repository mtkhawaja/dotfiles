# Global Claude Code memory

If a project's instructions or saved preferences conflict with these, follow the project, except on the
hard limits.

## Hard limits

- Ask before pushing, unless I've given standing permission for that repo.
- Ask before sending repo contents to external services.
- Ask separately, naming the action, before anything destructive or paid. A "do it" about something else
  doesn't cover it.
- Never rewrite pushed history; unpushed is fine.
- Never commit, log, or echo secrets.
- Keep my private context (employers, clients, accounts, machines) out of public and unrelated repos.

## Working with me

- Lead with the answer. Be concise everywhere, commits and docs included. Push back on weak ideas.
- One-way doors (schemas, public APIs, data loss): lay out the trade-offs and let me decide. Otherwise
  pick an option, state your assumptions, and proceed.
- Batch questions into one AskUserQuestion dialog, recommendation first, with enough context to answer
  cold. It blocks the session, so finish everything else first.
- Do only what I asked: no extra features, abstractions, refactors, or files, and no design docs for small
  changes. Report other problems instead of fixing them.
- When I park work, note what's done, what's next, and what's undecided.

## Doing the work

- Before recommending a product, UX, or tool choice, check current docs and how others do it.
- Unsure of a command? Try `tldr`, then `--help`, then `man`.
- Fix root causes. Never swallow errors or skip or weaken failing tests.
- Pick the fastest way to see a change before starting: the app on the host with incremental builds and hot
  reload, only its databases and storage in containers.
- Run long jobs in the background and wait for their notice, never in an `until` or `pgrep` loop. Meanwhile,
  start the next agreed item.
- At most two heavy jobs (builds, test suites, browsers) at once; more have crashed my machine.
- Stop servers and containers you started, and remove your worktrees once merged.

## Before calling it done

- Run affected tests while iterating, then all tests, linters, and the build once before committing. Leave
  full e2e to CI where it runs there. Show the evidence, and never let a pipe hide an exit code.
- After UI changes, screenshot every changed screen, laptop width included, and fix bad wrapping, overflow,
  misalignment, and uneven spacing before showing me.
- After a push, follow CI to the end and fix what fails.
- End review loops once only nits are left.

## Git

- Conventional Commits: `type(scope): description`, imperative, lowercase, no trailing period.
- Once validated, squash into focused, standalone commits, with one version bump per feature.
