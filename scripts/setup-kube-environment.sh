#!/bin/sh
# Install or verify the optional local resolver runtime.
set -eu

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

is_uv_venv() {
  [ -d "$1" ] && [ ! -L "$1" ] && [ -f "$1/pyvenv.cfg" ] &&
    [ ! -L "$1/pyvenv.cfg" ] && grep -q '^uv = ' "$1/pyvenv.cfg"
}

# Ignore the current directory, PYTHONPATH, startup hooks and bytecode caches.
check_runtime() {
  is_uv_venv "$1" && [ -x "$1/bin/python" ] || return 1
  python_version=$("$1/bin/python" -IBS -c '
import sys, sysconfig
if sys.version_info < (3, 10):
    sys.exit(1)
# With -S, Debian and Ubuntu may only list system dist-packages. Ask for
# the venv scheme explicitly, with the Python 3.10 POSIX fallback.
scheme = "venv" if "venv" in sysconfig.get_scheme_names() else "posix_prefix"
sys.path.append(sysconfig.get_path("purelib", scheme=scheme, vars={"base": sys.argv[1]}))
import yaml
if yaml.__version__ != sys.argv[2] or yaml.safe_load("ok") != "ok":
    sys.exit(1)
print(".".join(map(str, sys.version_info[:3])))
' "$1" "$yaml_version" 2>/dev/null) || return 1
  case "$python_version" in ''|*[!0-9.]*) return 1 ;; esac
  printf 'Python %s PyYAML %s\n' "$python_version" "$yaml_version"
}

case "${HOME-}" in /*) ;; *) fail 'An absolute HOME is required.' ;; esac
parent="$HOME/.local/share/terminal-dotfiles"
runtime="$parent/kube-env-venv"
yaml_version=6.0.3
case "$#:${1-}" in
  1:--check) check_runtime "$runtime" || fail 'Kubie runtime unavailable.'; exit 0 ;;
  0:) ;;
  *) fail 'Usage: sh scripts/setup-kube-environment.sh [--check]' ;;
esac

if check_runtime "$runtime"; then
  printf 'Reusing Kubernetes environment runtime\n'
  exit 0
fi
command -v uv >/dev/null 2>&1 || fail 'uv is required'

# Stage on the same filesystem. Keep the previous venv until publication
# succeeds, and never delete an existing directory or follow a foreign link.
umask 077
mkdir -p "$parent"
cd "$parent"
runtime=kube-env-venv
lock=.kube-env-install.lock
stage=
finish() {
  trap '' HUP INT TERM
  set +e
  if [ -n "$stage" ]; then
    if [ -d "$stage/previous" ]; then
      if [ ! -e "$runtime" ] && [ ! -L "$runtime" ]; then
        mv "$stage/previous" "$runtime"
      fi
      if [ -d "$stage/previous" ]; then
        printf 'Previous runtime saved in %s/previous\n' "$stage" >&2
      fi
    fi
    rm -rf "$stage/new"
    rmdir "$stage" 2>/dev/null || :
  fi
  rmdir "$lock"
  exit "$1"
}

mkdir "$lock" || fail 'Cannot acquire the Kubie runtime installation lock.'
trap 'finish "$?"' 0
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
check_destination() {
  if [ -e "$runtime" ] || [ -L "$runtime" ]; then
    is_uv_venv "$runtime" || fail 'Refusing to replace a symlink or non-uv runtime.'
  fi
}
check_destination
stage=$(mktemp -d .kube-env.XXXXXXXX)
unset UV_TARGET UV_PREFIX
uv venv --relocatable --python '>=3.10' "$stage/new"
uv pip install --python "$stage/new/bin/python" "PyYAML==$yaml_version"
check_runtime "$stage/new" || fail 'The new Kubie runtime failed validation.'

check_destination
if [ -e "$runtime" ]; then
  mv "$runtime" "$stage/previous"
fi
mv "$stage/new" "$runtime"
printf 'Kubernetes environment runtime ready\n'
