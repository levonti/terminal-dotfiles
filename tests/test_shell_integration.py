"""Interactive shell regressions with disposable profiles and local clients."""

import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

from shells import SHELLS, ZSH


ROOT = Path(__file__).resolve().parents[1]
KUBECTL = shutil.which("kubectl")


def profile(home):
    (home / ".zshrc").symlink_to(ROOT / "zsh/.zshrc")
    (home / "bin").mkdir()
    (home / "completions").mkdir()
    # Keep system completion functions, but exclude any packaged _kubectl.
    # Restore this list when .zshrc has finished prepending Homebrew paths.
    (home / ".zshrc.local").write_text("""
path=("$HOME/bin")
fixture_fpath=("$HOME/completions")
for dir in $fpath; do
  [[ -f $dir/_kubectl ]] || fixture_fpath+=("$dir")
done
alias compinit='fpath=("$fixture_fpath[@]"); compinit -i -D'
""")
    (home / ".bashrc.local").write_text('PATH="$HOME/bin"\n')
    return dict(HOME=str(home), PATH=str(home / "bin"), TERM="xterm-256color", LANG="en_US.UTF-8")


@unittest.skipUnless(ZSH, "Zsh is required")
class CompletionTests(unittest.TestCase):
    @unittest.skipUnless(KUBECTL, "kubectl is required to generate real Zsh completions")
    def test_tab_with_and_without_packaged_completion(self):
        for packaged in (True, False):
            with self.subTest(packaged=packaged), TemporaryDirectory() as directory:
                self.check_tab(Path(directory).resolve(), packaged)

    def check_tab(self, home, packaged):
        env = profile(home)
        env.update(GENERATOR=KUBECTL, KUBECONFIG=os.devnull)
        if packaged:
            handler = home / "completions/_kubectl"
            handler.write_bytes(subprocess.check_output(
                [KUBECTL, "completion", "zsh"], cwd=home, env=env, timeout=10))
        # Only the offline script generator reaches the actual binary.
        # Enter after Tab must execute the local stub with exactly one word.
        stub = home / "bin/kubectl"
        stub.write_text(r'''#!/bin/sh
printf '%s\n' "$#" "$@" >> "$HOME/calls"
case "$#:$*" in
  '2:completion zsh') exec "$GENERATOR" completion zsh ;;
  '2:__complete ge') printf 'get\n:4\n' ;;
  '1:get') exit 0 ;;
  *) exit 91 ;;
esac
''')
        stub.chmod(0o755)
        (home / ".zshrc.local.post").write_text("PROMPT='tab-ready> '\n")
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(home)
            os.execve(ZSH, ["zsh", "-di"], env)

        def wait_for_prompt():
            deadline = monotonic() + 10
            output = b""
            while b"tab-ready> " not in output:
                if monotonic() > deadline:
                    self.fail(f"No prompt in completion PTY: {output[-500:]!r}")
                if select.select([fd], [], [], 0.1)[0]:
                    output += os.read(fd, 8192)

        try:
            wait_for_prompt()
            expected = [] if packaged else ["2", "completion", "zsh"]
            for command in (b"kubectl", b"k"):
                os.write(fd, command + b" ge\t\n")
                wait_for_prompt()
                expected += ["2", "__complete", "ge", "1", "get"]
                self.assertEqual((home / "calls").read_text().splitlines(), expected)
        finally:
            os.close(fd)
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)

    def test_startup_without_kubectl(self):
        with TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            result = subprocess.run([ZSH, "-dic", """
(( $+functions[compdef] && ! $+commands[kubectl] )) &&
  [[ $aliases[k] == kubectl && -z $_comps[kubectl] ]]
"""], cwd=home, env=profile(home), capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("kubectl", result.stderr)


class SSHTests(unittest.TestCase):
    def test_local_client_arguments_term_and_status(self):
        for shell in SHELLS:
            with self.subTest(shell=shell), TemporaryDirectory() as directory:
                self.check_client(shell, Path(directory).resolve())

    def check_client(self, shell, home):
        env = profile(home)
        env["TERM"] = "xterm-kitty"
        config = home / ".config/terminal-dotfiles"
        config.mkdir(parents=True)
        (config / "ssh.zsh").symlink_to(ROOT / "zsh/.config/terminal-dotfiles/ssh.zsh")
        client = home / "bin/ssh"
        client.write_text(r'''#!/bin/sh
printf '%s\0' "$TERM" "$@" >> "$HOME/client"
exit 42
''')
        client.chmod(0o755)
        args = [ZSH, "-dic"] if shell == "zsh" else [
            shell, "--noprofile", "--rcfile", ROOT / "bash/.bashrc", "-ic"]
        argv = ["-J", "jump.invalid", "user@host.invalid", "two words", "", "*", "'quoted'"]
        script = 'ssh "$@"; code=$?; printf "%s" "$TERM" > "$HOME/parent"; exit "$code"'
        result = subprocess.run([*args, script, "fixture", *argv], cwd=home, env=env,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual((home / "client").read_bytes().split(b"\0"),
                         [b"xterm-256color", *[arg.encode() for arg in argv], b""])
        self.assertEqual((home / "parent").read_text(), "xterm-kitty")
