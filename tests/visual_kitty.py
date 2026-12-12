"""Одноразовое окно для ручной приёмки. См. docs/visual-acceptance.md."""

import argparse
from importlib.util import find_spec
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from kube_fixture import ROOT, install

TABS = ("project", "warning", "api", "build", "docs", "logs", "infra", "editor")


def prepare(home):
    starship = shutil.which("starship")
    if not starship:
        raise RuntimeError("Для проверки нужен Starship в PATH")
    install(home)
    config = home / ".config"
    kitty = config / "kitty"
    tools = home / ".local/bin"
    sources = home / ".kube/configs/lab/prod"
    for directory in (kitty, tools, sources, home / ".local/state", home / ".cache", home / "tmp"):
        directory.mkdir(parents=True)
    # On Linux the real binary may be in the user's ~/.local/bin.
    (tools / "starship").symlink_to(Path(starship).resolve())
    for tab in TABS:
        (home / tab).mkdir()
    (home / "editor/demo.txt").write_text("Terminal demo\nBuild output\n")
    shutil.copy(ROOT / "starship/.config/starship.toml", config)
    shutil.copy(ROOT / "zsh/.config/terminal-dotfiles/ssh.zsh", config / "terminal-dotfiles")
    shutil.copy(ROOT / "zsh/.zshrc", home / "shared.zsh")
    shutil.copy(ROOT / "kitty/.config/kitty/kitty.conf", kitty)

    # Patch only the disposable copy. Keep the timer, calculations and rendering.
    renderer = (ROOT / "kitty/.config/kitty/tab_bar.py").read_text()
    marker = "counters = read_counters()"
    if renderer.count(marker) != 1:
        raise RuntimeError("Проверьте подмену счётчиков сети")
    (kitty / "tab_bar.py").write_text(renderer.replace(
        marker, 't = monotonic()\n            counters = {"demo": (int(t * 125000), int(t * 31250))}'))

    (home / ".kube/kubie.yaml").write_text(
        'behavior: {validate_namespaces: false}\nconfigs: {include: ["~/.kube/configs/**/*.yaml"]}\n')
    (home / "active").write_text(
        'current-context: core01\n'
        'contexts: [{name: core01, context: {cluster: c, user: u, namespace: app}}]\n'
        "clusters: [{name: c, cluster: {server: 'https://example.invalid'}}]\n"
        'users: [{name: u, user: {}}]\n')
    shutil.copy(home / "active", sources / "demo.yaml")
    (home / "broken").write_text("[")
    (tools / "kubectl").write_text('#!/bin/sh\n[ "$*" = "completion zsh" ] && exit 0\nexit 99\n')
    (tools / "ssh").write_text('#!/bin/sh\nprintf "SSH fixture TERM=%s\\n" "$TERM"\nexit 42\n')
    for name in ("kubectl", "ssh"):
        (tools / name).chmod(0o700)
    (home / ".zshrc").write_text("""\
[[ ${HOME:A} = ${TD_HOME:A} && ${PWD:A} = ${TD_HOME:A}/$TD_TAB &&
   ${ZDOTDIR:A} = ${TD_HOME:A} && ${XDG_CONFIG_HOME:A} = ${TD_HOME:A}/.config &&
   ${XDG_DATA_HOME:A} = ${TD_HOME:A}/.local/share && ${XDG_CACHE_HOME:A} = ${TD_HOME:A}/.cache &&
   ${XDG_STATE_HOME:A} = ${TD_HOME:A}/.local/state && ${TMPDIR:A} = ${TD_HOME:A}/tmp &&
   ${KITTY_CONFIG_DIRECTORY:A} = ${TD_HOME:A}/.config/kitty &&
   ${STARSHIP_CONFIG:A} = ${TD_HOME:A}/.config/starship.toml ]] || exit 95
alias compinit='compinit -i'
source "$HOME/shared.zsh"
unalias compinit
[[ $commands[ssh] = "$HOME/.local/bin/ssh" && $commands[kubectl] = "$HOME/.local/bin/kubectl" ]] || exit 96
""")
    env = dict(HOME=home, TD_HOME=home, ZDOTDIR=home, XDG_CONFIG_HOME=config,
               XDG_DATA_HOME=home / ".local/share", XDG_CACHE_HOME=home / ".cache",
               XDG_STATE_HOME=home / ".local/state", TMPDIR=home / "tmp",
               KITTY_CONFIG_DIRECTORY=kitty, STARSHIP_CONFIG=config / "starship.toml",
               SHELL="/bin/zsh", LANG="en_US.UTF-8", PYTHONDONTWRITEBYTECODE="1",
               PATH=f"{tools}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")
    # Kitty can set HOME again when creating a child, especially on macOS.
    exports = "".join(f"export {key}={shlex.quote(str(value))}\n" for key, value in env.items())
    (home / "start").write_text("set -eu\numask 077\n" + exports + """\
export TD_TAB="$1"
cd -P "$TD_HOME/$TD_TAB"
[ "$(pwd -P)" = "$TD_HOME/$TD_TAB" ] || exit 94
case "$TD_TAB" in
  project) export KUBIE_ACTIVE=1 KUBECONFIG="$HOME/active" KUBIE_KUBECONFIG="$HOME/active" ;;
  warning) export KUBIE_ACTIVE=1 KUBECONFIG="$HOME/broken" KUBIE_KUBECONFIG="$HOME/broken" ;;
esac
exec /bin/zsh -di
""")
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kitty", type=Path, help="Путь к исполняемому файлу Kitty")
    parser.add_argument("style", choices=("fade", "custom"))
    parser.add_argument("tabs", type=int, choices=(1, 8))
    args = parser.parse_args()
    if sys.prefix == sys.base_prefix:
        parser.error("Сначала создайте окружение через uv venv")
    if find_spec("yaml") is None:
        parser.error("В окружении требуется PyYAML")
    with TemporaryDirectory(prefix="td-visual-") as directory:
        home = Path(directory).resolve()
        env = prepare(home)
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY"):
            if name in os.environ:
                env[name] = os.environ[name]
        session = "\nnew_tab\n".join(
            shlex.join(["launch", "/bin/sh", str(home / "start"), tab]) for tab in TABS[:args.tabs])
        subprocess.run([args.kitty.absolute(), "--config", home / ".config/kitty/kitty.conf",
                        "--directory", home, "--session", "-", "-o", "update_check_interval=0",
                        "-o", "macos_quit_when_last_window_closed=yes", "-o", "remember_window_size=no",
                        "-o", f"tab_bar_style={args.style}", "-o",
                        "tab_bar_min_tabs=1" if args.style == "custom" else "tab_bar_min_tabs=2"],
                       input=session + "\n", text=True, check=True, env=env, cwd=home)


if __name__ == "__main__":
    main()
