"""Count helper calls in the installed prompt hooks, without a cluster or a desktop."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from kube_fixture import ROOT, install


BASH = list(dict.fromkeys(Path(p).resolve() for p in (shutil.which("bash"), "/bin/bash")
                          if p and Path(p).is_file()))
ZSH = shutil.which("zsh")


@unittest.skipUnless(shutil.which("starship"), "Prompt integration requires Starship")
class KubePromptTests(unittest.TestCase):
    def test_one_resolution_per_prompt(self):
        for shell in [*BASH, *([ZSH] if ZSH else [])]:
            for kitty in (True, False):
                with self.subTest(shell=shell, kitty=kitty), TemporaryDirectory() as directory:
                    self.check_cycle(shell, kitty, Path(directory).resolve())

    def check_cycle(self, shell, kitty, home):
        install(home)
        config = home / ".config/terminal-dotfiles"
        helper = config / "kube-environment"
        helper.rename(config / "resolver")
        helper.write_text('#!/bin/sh\nprintf x >> "$HOME/calls"\n'
                          'exec "$HOME/.config/terminal-dotfiles/resolver" "$@"\n')
        helper.chmod(0o755)
        (home / "calls").touch()
        guard = home / ".local/bin/kubectl"
        guard.parent.mkdir(parents=True)
        guard.write_text('#!/bin/sh\n[ "$*" = "completion zsh" ] && exit 0\n'
                         'touch "$HOME/api-attempted"\nexit 1\n')
        guard.chmod(0o755)
        sources = home / ".kube/configs/lab/prod"
        sources.mkdir(parents=True)
        (home / ".kube/kubie.yaml").write_text(
            'behavior: {validate_namespaces: false}\nconfigs: {include: ["~/.kube/configs/**/*.yaml"]}\n')
        for name in ("first", "second"):
            (sources / f"{name}.yaml").write_text(
                f"current-context: {name}\n"
                f"contexts: [{{name: {name}, context: {{cluster: c, user: u, namespace: app}}}}]\n"
                "clusters: [{name: c, cluster: {server: 'https://example.invalid'}}]\n"
                "users: [{name: u, user: {}}]\n")

        env = dict(HOME=str(home), PATH=os.environ["PATH"], TERM="xterm-256color",
                   LANG="en_US.UTF-8", STARSHIP_CONFIG=str(ROOT / "starship/.config/starship.toml"),
                   TERMINAL_DOTFILES_KUBE_PROMPT="stale", KUBECONFIG=str(home / "active"),
                   KUBIE_KUBECONFIG=str(home / "active"))
        if kitty:
            env["KITTY_WINDOW_ID"] = "42"
        user_hook = "user_hook() { ((user_count += 1)); }\n"
        if shell == ZSH:
            (home / ".zshrc.local").write_text(user_hook + "precmd_functions+=(user_hook)\n")
            if kitty:
                with (home / ".zshrc.local").open("a") as local:
                    local.write("precmd_functions+=(_terminal_dotfiles_refresh_kube_prompt)\n")
            args = [shell, "-dfic"]
            env["SHARED_RC"] = str(ROOT / "zsh/.zshrc")
            init = """alias compinit='compinit -i'
source "$SHARED_RC"
refresh() { for hook in "${precmd_functions[@]}"; do "$hook"; done; }
render() { print -P -- "$PROMPT"; }
"""
        else:
            # Starship runs the user callback before the preserved PROMPT_COMMAND.
            # Simulate a local hook switching kubeconfig immediately before rendering.
            (home / ".bashrc.local").write_text(user_hook + r"""
starship_precmd_user_func=user_hook
select_config() {
  ((local_count += 1))
  if [[ $local_count == 2 ]]; then export KUBECONFIG="$KUBIE_KUBECONFIG"; fi
}
if (( BASH_VERSINFO[0] >= 5 )); then
  PROMPT_COMMAND=(':' select_config)
else
  PROMPT_COMMAND=select_config
fi
export KUBECONFIG="$HOME/not-active-yet"
""")
            args = [shell, "--noprofile", "--rcfile", ROOT / "bash/.bashrc", "-ic"]
            init = """render() { printf '%s' "$PS1"; }
refresh() {
  for hook in "${PROMPT_COMMAND[@]}"; do eval "$hook"; done
  [[ $local_count == "$user_count" ]] || exit 7
}
"""
        script = init + r'''
snapshot() {
  refresh > "$1.state"
  render > "$1.rendered"
  printf '%s\n' "$user_count" "$(<calls)" "${TERMINAL_DOTFILES_KUBE_PROMPT-}" > "$1.prompt"
}
snapshot outside
export KUBIE_ACTIVE=1
cp .kube/configs/lab/prod/first.yaml active
snapshot enter
sed 's/namespace: app/namespace: changed/' .kube/configs/lab/prod/first.yaml > active
snapshot namespace
cp .kube/configs/lab/prod/second.yaml active
snapshot context
printf 'context_labels: {second: short}\nenvironments: {prod: {label: NEW, color: aabbcc}}\n' > .config/terminal-dotfiles/kube-environments.yaml
snapshot policy
printf 'contexts: [\n' > active
snapshot invalid
cp .kube/configs/lab/prod/second.yaml active
export KUBECONFIG="$HOME/other"
snapshot foreign
export KUBECONFIG="$KUBIE_KUBECONFIG"
unset KUBIE_ACTIVE
snapshot exit
export KUBIE_ACTIVE=1
snapshot reenter
mv .config/terminal-dotfiles/resolver disabled
snapshot failure
'''
        result = subprocess.run([*args, script], cwd=home, env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((home / "api-attempted").exists())
        cases = [
            ("outside", 0, "", "", "", ""),
            ("enter", 1, "PROD", "LAB", "first", "app"),
            ("namespace", 2, "PROD", "LAB", "first", "changed"),
            ("context", 3, "PROD", "LAB", "second", "app"),
            ("policy", 4, "NEW", "LAB", "short", "app"),
            ("invalid", 5, "?ENV", "?CAT", "", ""),
            ("foreign", 6, "", "", "", ""),
            ("exit", 6, "", "", "", ""),
            ("reenter", 7, "NEW", "LAB", "short", "app"),
            ("failure", 8, "", "", "", ""),
        ]
        for index, (step, calls, label, category, context, namespace) in enumerate(cases, 1):
            count, log, prompt = (home / f"{step}.prompt").read_text().splitlines()
            self.assertEqual((count, log), (str(index), "x" * calls), step)
            title = context + (" / " + namespace if namespace else "")
            expected = f"[{label}] {category} {title}".rstrip() if label else ""
            self.assertEqual(re.sub(r"\x1b\[[0-9;]*m", "", prompt), expected, step)
            rendered = (home / f"{step}.rendered").read_text()
            badges = re.findall(r"\[(PROD|NEW|\?ENV)\]", rendered)
            self.assertEqual(badges, [label] if label else [], step)
            self.assertNotIn("stale", rendered)
            records = re.findall(r"SetUserVar=terminal_dotfiles_state=([^\a]+)\a",
                                 (home / f"{step}.state").read_text())
            self.assertEqual(len(records), int(kitty), step)
            if kitty:
                state = json.loads(base64.b64decode(records[0], validate=True))
                self.assertEqual((state["phase"], state["command"], state["kube_env"], state["kube_category"],
                                  state["context"], state["kube_namespace"]),
                                 ("prompt", "", label, category, title, namespace), step)
