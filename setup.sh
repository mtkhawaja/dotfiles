#!/usr/bin/env bash

set -e
set -o pipefail

LOG_DIR="${HOME}/.dotfiles-setup"
mkdir -p "$LOG_DIR"
LOGFILE="${LOG_DIR}/$(date +%Y%m%d-%H%M%S).log"

log() {
  local level=$1
  local message=$2
  echo "[$(date +"%Y-%m-%d %H:%M:%S")] [${level}] $message" | tee -a "$LOGFILE"
}

log_failure_and_exit() {
  log "ERROR" "$1 ❌"
  exit 1
}

log_success() {
  log "SUCCESS" "$1 ✅"
}

log_pending() {
  log "PENDING" "$1 ⌛"
}

log_info() {
  log "INFO" "$1"
}

backup_existing_configuration_files() {
  local dotfiles_home="$1"
  shift
  local file folder managed backup
  for file in "$@"; do
    if [[ -e "$file" ]] || [[ -L "$file" ]]; then
      # Leave managed files to Stow, including files inside a folded directory.
      # Moving those would remove the source file from the repository itself.
      managed=0
      for folder in "${STOW_PACKAGES[@]}"; do
        if [[ "$file" -ef "$dotfiles_home/$folder/${file#"$HOME"/}" ]]; then
          managed=1
          break
        fi
      done
      [[ "$managed" == 1 ]] && continue
      if [[ -d "$file" && ! -L "$file" ]]; then
        log_failure_and_exit "Expected a configuration file, found directory: '${file}'"
      fi
      if [[ -z "$BACKUP_DIR" ]]; then
        BACKUP_DIR="$(mktemp -d "${LOG_DIR}/backup.XXXXXXXX")"
        log_info "Saving existing configurations to: '${BACKUP_DIR}'"
      fi
      backup="${BACKUP_DIR}/${#BACKUP_ORIGINALS[@]}-${file##*/}"
      mv -- "$file" "$backup" || log_failure_and_exit "Failed to back up '${file}'"
      BACKUP_ORIGINALS+=("$file")
      BACKUP_PATHS+=("$backup")
      log_success "Backed up '${file}' to '${backup}'"
    fi
  done
}

restore_configuration_backups() {
  local i
  for ((i = ${#BACKUP_ORIGINALS[@]} - 1; i >= 0; i--)); do
    mv -- "${BACKUP_PATHS[i]}" "${BACKUP_ORIGINALS[i]}" \
      || log "ERROR" "Could not restore '${BACKUP_ORIGINALS[i]}'; backup remains at '${BACKUP_PATHS[i]}'"
  done
}

stow_dotfiles() {
  local dotfiles_home="$1"
  local stow_folders=("${@:2}")
  if ! command -v stow &>/dev/null; then
    log_failure_and_exit "GNU Stow is not installed. Please install it first."
  fi
  pushd "$dotfiles_home" >/dev/null || log_failure_and_exit "Failed to change directory to: '${dotfiles_home}'"
  for folder in "${stow_folders[@]}"; do
    if [[ ! -d "$folder" ]]; then
      log_failure_and_exit "Stow folder does not exist: '${folder}'"
    fi
    log_pending "Attempting restow: '${folder}'"
    local stow_options=()
    # Keep application runtime state outside the repo on a fresh install.
    if [[ "$folder" == "claude" || "$folder" == "rex" || "$folder" == "sonar" ]]; then
      stow_options+=(--no-folding)
    fi
    stow --target="$HOME" --restow "${stow_options[@]}" "${folder}" \
      || log_failure_and_exit "Failed to stow: '${folder}'"
    log_success "Successfully stowed: '${folder}'"
  done
  popd >/dev/null || log_failure_and_exit "Failed to change directory to previous directory"
}

# Stow the OS-appropriate gnupg package so ~/.gnupg/gpg-agent.conf is symlinked
# like every other dotfile. The two packages (gnupg-macos, gnupg-linux) share the
# same internal path (.gnupg/gpg-agent.conf); only the pinentry-program differs.
configure_gpg_agent() {
  local dotfiles_home="$1"
  local gnupg_dir="$HOME/.gnupg"
  local pkg
  if [[ "$(uname -s)" == "Darwin" ]]; then
    pkg="gnupg-macos"
  else
    pkg="gnupg-linux"
  fi

  # Ensure ~/.gnupg is a real dir with safe perms BEFORE stowing, so stow links
  # gpg-agent.conf *inside* it instead of folding ~/.gnupg into a repo symlink
  # (which would drag your keyrings under version control / wrong perms).
  mkdir -p "$gnupg_dir"
  chmod 700 "$gnupg_dir"

  stow_dotfiles "$dotfiles_home" "$pkg"

  # Warn (don't fail) if the configured pinentry isn't actually installed yet.
  local pinentry
  pinentry="$(awk '/^pinentry-program/ {print $2; exit}' "${dotfiles_home}/${pkg}/.gnupg/gpg-agent.conf")"
  if [[ -n "$pinentry" && ! -x "$pinentry" ]]; then
    log_info "WARNING: pinentry-program '${pinentry}' is not executable; GPG prompts may fail until it is installed."
  fi

  # Reload the agent so it picks up the new config; tolerate failure (it may not
  # be running yet) and a missing gpgconf entirely.
  if command -v gpgconf >/dev/null 2>&1; then
    gpgconf --kill gpg-agent >/dev/null 2>&1 || true
  fi
}

# Link ~/.ssh/config (+ tracked public keys) while keeping ~/.ssh a real directory.
# Existing files are never overwritten. Work GitHub accounts and private servers go
# in ~/.ssh/config.d/*.conf, which the tracked config Includes but which is
# deliberately NOT version-controlled here.
configure_ssh_config() {
  local dotfiles_home="$1"
  local ssh_dir="$HOME/.ssh"
  local src_dir src target

  # Keep ~/.ssh a real dir with safe perms so files are linked *inside* it, rather
  # than folding ~/.ssh into a repo symlink (which would drag known_hosts / control
  # sockets under version control). config.d itself IS linked as a whole, to the
  # repo's tracked-but-git-ignored ssh/.ssh/config.d, so private includes dropped
  # there are guaranteed a home yet never committed.
  mkdir -p "$ssh_dir"
  chmod 700 "$ssh_dir"

  src_dir="$(cd "$dotfiles_home/ssh/.ssh" && pwd)" || log_failure_and_exit "Missing ssh package in: '${dotfiles_home}'"
  for src in "$src_dir"/* "$src_dir"/.[!.]*; do
    [[ -e "$src" ]] || continue
    target="$ssh_dir/${src##*/}"
    if [[ "$target" -ef "$src" ]]; then
      continue
    elif [[ -e "$target" || -L "$target" ]]; then
      log_info "WARNING: '${target}' already exists; leaving it untouched"
    else
      ln -s "$src" "$target" || log_failure_and_exit "Failed to link '${target}'"
      log_success "Linked '${target}'"
    fi
  done
}

# Migrate a pre-existing ~/.gitconfig (backed up this run) into the git-ignored
# ~/.gitconfig.d/local.config, which the tracked ~/.gitconfig includes, so the
# machine's own settings survive. A missing local.config is fine. Warn if it sets
# an identity: ~/.gitconfig has no default one, and this would become it.
configure_git_local_config() {
  local local_config="$HOME/.gitconfig.d/local.config" i

  for i in "${!BACKUP_ORIGINALS[@]}"; do
    [[ -e "$local_config" || -L "$local_config" ]] && break
    if [[ "${BACKUP_ORIGINALS[i]}" == "$HOME/.gitconfig" ]]; then
      (
        umask 077
        set -o noclobber
        cat "${BACKUP_PATHS[i]}" >"$local_config"
      ) \
        || log_failure_and_exit "Failed to create '${local_config}'"
      log_success "Migrated your previous ~/.gitconfig to '${local_config}'"
    fi
  done
  local email_keys='^(user|author|committer)\.email$'
  if [[ -f "$local_config" ]] \
    && git -C / config --file "$local_config" --includes --get-regexp "$email_keys" >/dev/null; then
    log_info "WARNING: '${local_config}' sets a git identity for every folder. \
Run 'git account setup' in a new shell to fix it."
  fi
}

#######################################
# Turns on this repo's secret-scanning git hooks (.githooks/), which git never does by itself.
# Arguments:
#   $1: the dotfiles repo
#######################################
configure_git_hooks() {
  local dotfiles_home="$1" current
  [[ -e "${dotfiles_home}/.git" ]] || return 0 # a plain copy has nothing to commit
  current="$(git -C "$dotfiles_home" config core.hooksPath || true)"
  if [[ -z "$current" ]]; then
    git -C "$dotfiles_home" config core.hooksPath .githooks
    log_success "Enabled the secret-scanning git hooks in '${dotfiles_home}'"
  elif [[ "$current" != ".githooks" ]]; then
    log_info "WARNING: core.hooksPath is '${current}', so the secret-scanning hooks in .githooks/ don't run."
  fi
  if ! command -v gitleaks >/dev/null; then
    log_info "WARNING: gitleaks is not installed; commits to the dotfiles repo are blocked until it is."
  fi
}

main() {
  DOTFILES_HOME=${DOTFILES_HOME:-"${HOME}/.dotfiles"}

  if [[ ! -d "$DOTFILES_HOME" ]]; then
    log_failure_and_exit "Dotfiles directory does not exist: '${DOTFILES_HOME}'"
  fi

  if [[ -z ${CONFIG_FILES_TO_REMOVE+x} ]]; then
    CONFIG_FILES_TO_REMOVE=(
      "$HOME/.zshrc"
      "$HOME/.gnupg/gpg-agent.conf"
      "$HOME/.zshenv"
      "$HOME/.gitconfig"
      "$HOME/.gitignore_global"
      "$HOME/.claude/settings.json"
      "$HOME/.config/ccstatusline/settings.json"
      "$HOME/.config/rex/init.lua"
      "$HOME/.sonar/sonarqube-cli/cli-config.properties"
    )
  fi

  if [[ -z ${STOW_FOLDERS+x} ]]; then
    STOW_FOLDERS=(
      "zsh"
      "bin"
      "nvim"
      "tmux"
      "git"
      "aerospace"
      "ccstatusline"
      "ghostty"
      "rex"
      "sonar"
      "claude"
    )
  fi

  log_info ""
  log_info "--------------------------------------------------------------------------------"
  log_info "Starting dotfiles setup..."
  log_info "Logging to: '${LOGFILE}'"
  log_info "Dotfiles home: '${DOTFILES_HOME}'"
  log_info "Configuration files to back up: '${CONFIG_FILES_TO_REMOVE[*]}'"
  log_info "Stow folders: '${STOW_FOLDERS[*]}'"
  log_info "--------------------------------------------------------------------------------"
  log_info ""

  # Validate every package before moving any existing configuration.
  command -v stow >/dev/null 2>&1 || log_failure_and_exit "GNU Stow is not installed. Please install it first."
  local gnupg_package="gnupg-linux" folder
  [[ "$(uname -s)" == "Darwin" ]] && gnupg_package="gnupg-macos"
  # ssh is linked by configure_ssh_config, which skips existing files instead of stowing.
  STOW_PACKAGES=("${STOW_FOLDERS[@]}" "$gnupg_package")
  for folder in "${STOW_PACKAGES[@]}" ssh; do
    [[ -d "$DOTFILES_HOME/$folder" ]] || log_failure_and_exit "Stow folder does not exist: '${folder}'"
  done

  BACKUP_DIR=""
  BACKUP_ORIGINALS=()
  BACKUP_PATHS=()
  # Temporarily move conflicts aside for Stow's dry run. If it fails, restore
  # the originals; after preflight, retain the backups for manual recovery.
  trap restore_configuration_backups EXIT
  backup_existing_configuration_files "$DOTFILES_HOME" "${CONFIG_FILES_TO_REMOVE[@]}"
  stow --dir="$DOTFILES_HOME" --target="$HOME" --simulate --restow --no-folding "${STOW_PACKAGES[@]}" \
    || log_failure_and_exit "Stow preflight failed; restoring existing configurations"
  trap - EXIT

  # Bootstrap local secrets once; preserve existing files and symlinks.
  if [[ ! -f "$DOTFILES_HOME/.secrets.example" ]]; then
    log_info "No .secrets.example in '${DOTFILES_HOME}'; skipping secrets bootstrap"
  elif [[ ! -e "$DOTFILES_HOME/.secrets" && ! -L "$DOTFILES_HOME/.secrets" ]]; then
    (
      umask 077
      set -o noclobber
      cat "$DOTFILES_HOME/.secrets.example" >"$DOTFILES_HOME/.secrets"
    ) \
      || log_failure_and_exit "Failed to create local secrets file"
  fi

  stow_dotfiles "${DOTFILES_HOME}" "${STOW_FOLDERS[@]}"
  [[ " ${STOW_FOLDERS[*]} " == *" git "* ]] && configure_git_local_config
  configure_gpg_agent "${DOTFILES_HOME}"
  configure_ssh_config "${DOTFILES_HOME}"
  configure_git_hooks "${DOTFILES_HOME}"

  log_success "Dotfiles setup completed successfully!"
  if [[ ! -e "$HOME/.gitconfig.d/accounts.config" ]]; then
    log_info "Next: open a new shell and run 'git account setup' to choose which git identity each folder uses."
  fi
  return 0
}

main "$@"
