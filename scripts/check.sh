#!/usr/bin/env bash
#
# check.sh — repository checks, runnable locally and in CI (same entry point).
#
# Usage:
#   check.sh          Run everything (lint)
#   check.sh lint     shellcheck + shell style (bash and zsh) + markdownlint + python + static
#                     (needs shellcheck, npx, uvx, jq)
#   check.sh python   ruff + pyright, pinned; settings in pyproject.toml (needs uvx)
#   check.sh static   bash -n + zsh -n syntax + JSON parse + every script has tests (needs bash, zsh, jq;
#                     the shellcheck/markdownlint steps run in CI as pinned actions)
#   check.sh test [text ...]
#                     unit tests in tests/, in parallel; only those whose name contains
#                     a text, if given (needs python3, git, ssh-agent, ssh-keygen)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
readonly SCRIPT_DIR
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
readonly REPO_ROOT

cd "${REPO_ROOT}"

say() {
  echo "==> $*"
}

err() {
  echo "FAIL: $*" >&2
}

#######################################
# Asserts a required tool is installed.
# Arguments:
#   $1: command name
#######################################
require() {
  command -v "$1" >/dev/null 2>&1 || {
    err "$1 is required"; exit 1
  }
}

#######################################
# Lists tracked shell scripts shellcheck can actually parse (bash/sh), including
# those in bin/ without an extension. zsh files
# (fix-ssh.sh, .zshrc, .zshenv) are excluded — shellcheck rejects them (SC1071).
#######################################
bash_scripts() {
  local f
  while IFS= read -r f; do
    case "$(head -n1 "$f")" in
      *"/bin/bash"* | *"/bin/sh"* | *"env bash"* | *"env sh"*) echo "$f" ;;
    esac
  done < <(git ls-files '*.sh' bin)
}

#######################################
# Lists tracked zsh scripts to syntax-check with `zsh -n` (shellcheck can't parse
# zsh, so this is how zsh files are validated). Matches the zsh dotfiles by name
# (.zshrc has no shebang) plus any file carrying a zsh shebang.
#######################################
zsh_scripts() {
  local f
  while IFS= read -r f; do
    case "${f##*/}" in
      .zshrc | .zshenv | *.zsh)
        echo "$f"
        continue
        ;;
    esac
    case "$(head -n1 "$f" 2>/dev/null)" in
      *"env zsh" | *"/zsh") echo "$f" ;;
    esac
  done < <(git ls-files)
}

# --- checks ---

check_shellcheck() {
  say "shellcheck (bash/sh scripts)"
  local files
  files="$(bash_scripts)"
  if [[ -n "${files}" ]]; then
    echo "${files}" | xargs shellcheck
  fi
}

#######################################
# Prints lines of the given files matching a pattern, and fails if there are any.
# Arguments:
#   $1: extended regular expression
#   $2: what is wrong with a match
#   $3: files, one per line
#######################################
forbid() {
  if echo "$3" | xargs grep -nHE "$1"; then
    err "$2"
    return 1
  fi
}

#######################################
# Google shell style (https://google.github.io/styleguide/shellguide.html) for bash
# and zsh, except that lines may be 120 characters. Bash scripts must also run on
# macOS's bash 3.2; CI's bash is newer, so look for later features by name.
#######################################
check_shell_style() {
  say "shell style (shfmt, line length, function names, bash 3.2)"
  local bash_files zsh_files all failed=0
  bash_files="$(bash_scripts)"
  zsh_files="$(zsh_scripts)"
  all="${bash_files}"$'\n'"${zsh_files}"
  echo "${bash_files}" | xargs uvx --from shfmt-py==4.3.0 shfmt -ln bash -i 2 -ci -bn -d || failed=1
  echo "${zsh_files}" | xargs uvx --from shfmt-py==4.3.0 shfmt -ln zsh -i 2 -ci -bn -d || failed=1

  forbid '^.{121}' "lines longer than 120 characters" "${all}" || failed=1
  forbid '^[[:space:]]*(function[[:space:]]|[[:alnum:]_]*[A-Z][[:alnum:]_]*[[:space:]]*\(\))' \
    "declare functions as lower_snake_case(), without the function keyword" "${all}" || failed=1
  # For bash, .shellcheckrc turns on the same rule; shellcheck can't read zsh.
  forbid '^[^#]*(^|[[:space:]!])\[[[:space:]]' "use [[ ]] rather than [ ]" "${zsh_files}" || failed=1

  # Written so that no pattern matches its own source line.
  local newer='^[^#]*(\b([m]apfile|[r]eadarray|[c]oproc)\b'
  newer+='|\b(declare|local|typeset)[[:space:]]+-[a-zA-Z]*[Agn]'
  newer+='|[$][{][^}]*(,,|\^\^|@[QEPAa][}])|[&]>>|[|][&]|\[\[ -v )'
  forbid "${newer}" "needs bash 4 or later; macOS has 3.2" "${bash_files}" || failed=1
  return "${failed}"
}

check_bash_syntax() {
  say "bash -n syntax check"
  local files
  files="$(bash_scripts)"
  if [[ -n "${files}" ]]; then
    echo "${files}" | xargs -n1 bash -n
  fi
}

check_zsh_syntax() {
  say "zsh -n syntax check"
  local files
  files="$(zsh_scripts)"
  if [[ -n "${files}" ]]; then
    echo "${files}" | xargs -n1 zsh -n
  fi
}

check_json() {
  say "tracked JSON parses"
  git ls-files '*.json' | xargs -n1 jq -e . >/dev/null
}

#######################################
# Every bash, zsh or Python script needs tests: bin/foo-bar.sh in tests/test_foo_bar.py.
# Dotfiles such as .zshrc are not scripts (tests/test_zsh.py covers them), nor are links to scripts.
#######################################
check_scripts_have_tests() {
  say "every script has tests"
  local f name test_file failed=0
  while IFS= read -r f; do
    [[ -f "$f" && ! -L "$f" && "${f##*/}" != .* ]] || continue
    case "$f" in
      tests/*) continue ;;
      *.sh | *.bash | *.zsh | *.py) ;;
      *) LC_ALL=C grep -qaE '^#!.*[/ ](bash|sh|zsh|python3?)( |$)' < <(head -n1 "$f") || continue ;;
    esac
    name="${f##*/}"
    name="${name%.*}"
    test_file="tests/test_${name//-/_}.py"
    if ! git grep -q 'def test_' -- "${test_file}"; then
      err "$f has no tests; add them in ${test_file}"
      failed=1
    fi
  done < <(git ls-files)
  return "${failed}"
}

check_markdown() {
  say "markdownlint (config from .markdownlint-cli2.jsonc)"
  # Pinned for reproducibility (CI and local agree); config is auto-discovered.
  npx --yes markdownlint-cli2@0.22.1 "**/*.md"
}

check_ruff() {
  say "ruff (Python lint)"
  uvx ruff@0.17.8 check bin scripts tests
}

check_pyright() {
  say "pyright (Python types)"
  uvx pyright@1.1.414
}

check_tests() {
  say "unit tests (tests/)"
  python3 scripts/run_tests.py "$@"
}

# --- entrypoints ---

run_static() {
  require jq
  require zsh
  check_bash_syntax
  check_zsh_syntax
  check_json
  check_scripts_have_tests
}

run_python() {
  require uvx
  check_ruff
  check_pyright
}

run_lint() {
  require shellcheck
  require npx
  require uvx
  check_shellcheck
  check_shell_style
  check_markdown
  run_python
  run_static
}

run_test() {
  require python3
  require git
  require ssh-agent
  require ssh-keygen
  check_tests "$@"
}

main() {
  case "${1:-lint}" in
    lint) run_lint ;;
    python) run_python ;;
    static) run_static ;;
    test) run_test "${@:2}" ;;
    *)
      err "unknown check group '$1' (expected: lint, python, static, test)"
      exit 1
      ;;
  esac
  echo "All checks passed."
}

main "$@"
