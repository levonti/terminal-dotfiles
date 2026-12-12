#!/usr/bin/env bash
set -euo pipefail

test "$(id -u)" != 0
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export HOME="$scratch" TMPDIR="$scratch"

shellcheck scripts/*.sh
zsh --version
zsh -n zsh/.zshrc
bash -n bash/.bashrc
bash -c 'echo "PATH Bash $BASH_VERSION"; (( BASH_VERSINFO[0] >= 5 ))'
if [[ $(uname -s) == Darwin ]]; then
  /bin/bash -n bash/.bashrc
  /bin/bash -c 'echo "System Bash $BASH_VERSION"; [[ $BASH_VERSION == 3.2.* ]]'
fi

uv venv --offline --python '>=3.10' "$HOME/venv"
uv pip install --python "$HOME/venv/bin/python" PyYAML==6.0.3
"$HOME/venv/bin/python" -B tests/run_ci.py
