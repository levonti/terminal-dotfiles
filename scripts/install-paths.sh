#!/bin/sh
# Shared by the migration preflight and the read-only doctor. Callers
# provide repo_dir, target_home and their own config_conflict handler.
: "${repo_dir:?}" "${target_home:?}"

# Fixed relative paths, so word splitting is intentional. Inspect parents
# before children and keep unrelated files out of the Stow operation.
# shellcheck disable=SC2034
config_dirs='.config .config/kitty .config/terminal-dotfiles'
# shellcheck disable=SC2034
managed='zsh/.zshrc zsh/.config/terminal-dotfiles/ssh.zsh zsh/.config/terminal-dotfiles/kube-environment zsh/.config/terminal-dotfiles/kube_environment.py kitty/.config/kitty/kitty.conf kitty/.config/kitty/tab_bar.py starship/.config/starship.toml'

installed_link() {
  # dash and Bash support -ef for checking the symlink's target.
  # shellcheck disable=SC3013
  [ -L "$target_home/${1#*/}" ] && [ "$target_home/${1#*/}" -ef "$repo_dir/$1" ]
}

check_config_dir() {
  # dash and Bash support -ef for comparing directories through symlinks.
  # shellcheck disable=SC3013
  if [ "${2%/}" != "$3" ] && [ ! "$2" -ef "$3" ]; then
    config_conflict "$@"
  fi
}

expand_kitty_path() {
  case "$1" in
    '~') printf '%s\n' "$target_home" ;;
    \~/*) printf '%s/%s\n' "$target_home" "${1#*/}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

check_config_paths() {
  check_config_dir ZDOTDIR "${ZDOTDIR-$target_home}" "$target_home"
  kitty_dir="$target_home/.config/kitty"
  if [ -n "${KITTY_CONFIG_DIRECTORY-}" ]; then
    check_config_dir KITTY_CONFIG_DIRECTORY "$(expand_kitty_path "$KITTY_CONFIG_DIRECTORY")" "$kitty_dir"
  elif [ -n "${XDG_CONFIG_HOME-}" ]; then
    xdg_kitty_dir="$(expand_kitty_path "$XDG_CONFIG_HOME")/kitty"
    if [ -e "$xdg_kitty_dir/kitty.conf" ]; then
      check_config_dir XDG_CONFIG_HOME "$xdg_kitty_dir" "$kitty_dir"
    fi
  fi
}
