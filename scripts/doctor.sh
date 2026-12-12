#!/bin/sh
# Check the full Stow installation without sourcing a shell or private config.
set -efu

status=0
report() {
  printf '%s  %s\n' "$1" "$2"
  if [ "$1" = ERROR ]; then status=1; fi
}

repo_dir=$(CDPATH='' cd "$(dirname "$0")/.." && pwd -P)
if [ -z "${HOME-}" ] || ! target_home=$(CDPATH='' cd "$HOME" 2>/dev/null && pwd -P); then
  report ERROR 'HOME is missing or inaccessible'
  exit 1
fi
# shellcheck disable=SC1091
. "$repo_dir/scripts/install-paths.sh"

# Only run local version queries. Starship otherwise creates its log directory
# even for --version. Suppress banners, paths and diagnostics from subprocesses.
dependency() {
  tool=${3:-$2}
  if ! command -v "$tool" >/dev/null 2>&1; then
    report "$1" "$2 missing"
    return
  fi
  if ! banner=$(cd / && env -i PATH="$PATH" LC_ALL=C HOME=/dev/null \
      STARSHIP_CACHE=/dev/null UV_OFFLINE=1 "$tool" --version </dev/null 2>/dev/null); then
    report "$1" "$2 version check failed"
    return
  fi
  version=$(printf '%s\n' "$banner" | awk 'match($0, /[0-9]+\.[0-9]+(\.[0-9]+)?/) {
    print substr($0, RSTART, RLENGTH); exit
  }')
  if [ -z "$version" ]; then
    report "$1" "$2 version unknown"
  elif [ "$2" = fzf ] && printf '%s\n' "$version" | awk -F. '{exit !($1 == 0 && $2 < 51)}'; then
    report WARN "fzf $version (zi needs 0.51 or newer)"
  else
    report OK "$2 $version"
  fi
}

for tool_name in git perl stow zsh bash starship; do
  dependency ERROR "$tool_name"
done
kitty=kitty
if ! command -v kitty >/dev/null 2>&1; then
  for candidate in "$target_home/.local/kitty.app/bin/kitty" /Applications/kitty.app/Contents/MacOS/kitty; do
    if [ -x "$candidate" ]; then kitty=$candidate; break; fi
  done
fi
dependency ERROR kitty "$kitty"
for tool_name in zoxide fzf kubie uv; do
  dependency WARN "$tool_name"
done
if command -v kubectl >/dev/null 2>&1; then
  report OK 'kubectl found (not executed)'
else
  report WARN 'kubectl missing'
fi
for plugin in zsh-autosuggestions zsh-syntax-highlighting; do
  found=no
  for prefix in /opt/homebrew /usr/local /usr; do
    if [ -r "$prefix/share/$plugin/$plugin.zsh" ]; then found=yes; break; fi
  done
  if [ "$found" = yes ]; then report OK "$plugin"; else report WARN "$plugin missing"; fi
done

config_conflict() {
  report ERROR "$1 selects a different configuration directory"
  paths_ok=no
}
paths_ok=yes
check_config_paths
if [ "$paths_ok" = yes ]; then report OK 'ZDOTDIR, KITTY_CONFIG_DIRECTORY, XDG_CONFIG_HOME'; fi
if [ -n "${STARSHIP_CONFIG-}" ]; then
  if [ -f "$STARSHIP_CONFIG" ] && [ -r "$STARSHIP_CONFIG" ]; then
    report OK 'STARSHIP_CONFIG override is readable'
  else
    report ERROR 'STARSHIP_CONFIG override is missing or unreadable'
  fi
else
  report OK 'STARSHIP_CONFIG default'
fi

for dir in $config_dirs; do
  if [ -L "$target_home/$dir" ]; then report ERROR "Stow ~/$dir must be a real directory"; fi
done
for entry in $managed bash/.bashrc; do
  relative=${entry#*/}
  if installed_link "$entry" && [ -f "$target_home/$relative" ] && [ -r "$target_home/$relative" ]; then
    report OK "Stow ~/$relative"
  else
    report ERROR "Stow ~/$relative missing, unreadable or linked elsewhere"
  fi
done
if [ -e "$target_home/.zshrc.zwc" ] || [ -L "$target_home/.zshrc.zwc" ]; then
  report ERROR 'Compiled ~/.zshrc.zwc can shadow the installed .zshrc'
fi

if [ ! -x "$target_home/.config/terminal-dotfiles/kube-environment" ]; then
  report WARN 'Kubie helper is not executable'
fi
if runtime=$(sh "$repo_dir/scripts/setup-kube-environment.sh" --check 2>/dev/null); then
  report OK "Kubie runtime $runtime"
else
  report WARN 'Kubie runtime unavailable. Run sh scripts/setup-kube-environment.sh'
fi
exit "$status"
