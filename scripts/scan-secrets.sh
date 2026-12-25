#!/usr/bin/env bash
#
# scan-secrets.sh — keep secrets out of this public repository.
#
# Usage: scan-secrets.sh staged | push [remote] | history
#
#   staged    what is about to be committed; runs as .githooks/pre-commit
#   push      commits about to be pushed; runs as .githooks/pre-push, refs on stdin
#   history   every commit; runs in CI
#
# Looks for known token formats (gitleaks) and for the exact values in this machine's .secrets,
# most of which have no recognizable format. Never prints a secret. setup.sh enables the hooks.
set -euo pipefail

readonly MIN_VALUE_LENGTH=8 # shorter values would match ordinary text
# Show every change as plain text, whatever the git config or .gitattributes say.
readonly PLAIN_DIFF=(--text --no-color --no-ext-diff --no-textconv)
failed=0

err() {
  echo "scan-secrets: $*" >&2
}

#######################################
# Prints each variable set in a .secrets file and its value, NUL-separated, then "END".
# The file is zsh code (escapes, references to other variables), so zsh has to evaluate it,
# as .zshenv does for every shell.
# Arguments:
#   $1: path to .secrets
#######################################
own_values() {
  # shellcheck disable=SC2016 # expanded by zsh
  zsh -fc '
    zsh -fn "$1" || exit 1
    names=(${(f)"$(sed -nE "s/^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=.*/\2/p" "$1")"})
    source "$1" >/dev/null
    for name in $names; do print -rN -- "$name" "${(P)name}"; done
    print -rN -- END ""
  ' zsh "$1" 2>/dev/null
}

#######################################
# Reduces a diff on stdin to the lines it adds, so that removing a secret is allowed.
#######################################
added_lines() {
  LC_ALL=C sed -n 's/^+//p'
}

#######################################
# Fails if the text on stdin contains a value from .secrets. Names the variable only.
#######################################
check_own_values() {
  local secrets text name value complete=0
  secrets="$(git rev-parse --path-format=absolute --git-common-dir)/../.secrets"
  text="$(cat)"
  [[ -e "${secrets}" ]] || return 0
  text+=$'\n'"$(LC_ALL=C tr -d '\134' <<<"${text}")" # \134 is a backslash: also match copied escapes
  while IFS= read -r -d '' name && IFS= read -r -d '' value; do
    [[ "${name}" == "END" ]] && complete=1
    [[ "${name}" == *_USERNAME ]] && continue # not secret, and often a public account name
    if ((${#value} >= MIN_VALUE_LENGTH)) && [[ "${text}" == *"${value}"* ]]; then
      err "found the value of ${name} from .secrets"
      failed=1
    fi
  done < <(own_values "${secrets}")
  if ((complete == 0)); then
    err "can't read .secrets, so can't check for its values; try: zsh -n .secrets"
    failed=1
  fi
}

#######################################
# Scans the text on stdin with both checks. Dropping NUL bytes makes UTF-16 readable.
#######################################
scan_text() {
  local input
  input="$(LC_ALL=C tr -d '\0')"
  gitleaks stdin --no-banner --log-level warn --redact --verbose <<<"${input}" || failed=1
  check_own_values <<<"${input}"
}

#######################################
# Scans the commits selected by the given `git log` arguments: their messages and changes,
# including those made in a merge itself, which `git log -p` skips without -m.
# `gitleaks git` names the file and commit but skips binary files; scan_text covers those.
#######################################
scan_commits() {
  gitleaks git --no-banner --log-level warn --redact --verbose --log-opts="-m $*" . || failed=1
  scan_text < <(git log -p -m "${PLAIN_DIFF[@]}" --format= "$@" | added_lines)
  scan_text < <(git log --format=%B "$@")
}

scan_staged() {
  local ignored
  ignored="$(git ls-files --cached --ignored --exclude-standard)"
  if [[ -n "${ignored}" ]]; then
    err "these files are git-ignored because they are private; unstage them with git rm --cached:"
    err "${ignored}"
    failed=1
  fi
  gitleaks git --staged --no-banner --log-level warn --redact --verbose . || failed=1
  scan_text < <(git diff --cached "${PLAIN_DIFF[@]}" | added_lines)
}

#######################################
# Scans what the remote doesn't have yet, including secrets that a later commit removed.
# Arguments:
#   $1: remote name, or its URL if it has none
#######################################
scan_push() {
  local local_oid
  while read -r _ local_oid _; do
    [[ "${local_oid}" =~ ^0+$ ]] && continue # deleting a branch
    scan_commits "${local_oid}" --not "--remotes=$1"
    if [[ "$(git cat-file -t "${local_oid}")" == "tag" ]]; then
      scan_text < <(git cat-file tag "${local_oid}")
    fi
  done
}

main() {
  if ! gitleaks git --help >/dev/null 2>&1; then
    err "gitleaks 8.19 or later is required (Ubuntu's apt package is too old):"
    err "brew install gitleaks, or https://github.com/gitleaks/gitleaks/releases"
    exit 1
  fi
  case "${0##*/}:${1:-}" in
    pre-commit:* | *:staged) scan_staged ;;
    pre-push:*) scan_push "$1" ;;
    *:push) scan_push "${2:-origin}" ;;
    *:history)
      scan_commits --all
      scan_text < <(git for-each-ref --format='%(contents)' refs/tags)
      ;;
    *)
      err "usage: scan-secrets.sh staged | push [remote] | history"
      exit 2
      ;;
  esac
  if ((failed)); then
    err "blocked: possible secret. If one was already committed, remove it from history before pushing."
    exit 1
  fi
}

main "$@"
