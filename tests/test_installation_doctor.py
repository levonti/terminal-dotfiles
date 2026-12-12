"""Exercise repeated installs and offline diagnostics in disposable homes."""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SETUP = "setup-kube-environment.sh"
DOCTOR = "doctor.sh"


def snapshot(root):
    return {p.relative_to(root): (s.st_ino, s.st_mtime_ns, s.st_size)
            for p in root.rglob("*") for s in [p.lstat()]}


class InstallationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dotfiles setup ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.home = self.work / "home"
        self.home.mkdir()
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.runtime = self.home / ".local/share/terminal-dotfiles/kube-env-venv"
        self.env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}",
            "UV_NO_CONFIG": "1", "UV_OFFLINE": "1", "UV_NO_INDEX": "1",
            "UV_CACHE_DIR": str(self.work / "cache"), "UV_LINK_MODE": "copy",
            "UV_FIND_LINKS": self.work.as_uri(),
        }

    def run_script(self, script, *args, expected=0, **overrides):
        result = subprocess.run(
            ["/bin/sh", str(SCRIPTS / script), *args], cwd=self.work,
            env={**self.env, **overrides}, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def wheel(self, module_version="6.0.3"):
        # Drive real uv without a network or a previously populated cache.
        info = "pyyaml-6.0.3.dist-info"
        with zipfile.ZipFile(self.work / "pyyaml-6.0.3-py3-none-any.whl", "w") as wheel:
            wheel.writestr("yaml/__init__.py", f"__version__ = '{module_version}'\n"
                           "def safe_load(text): return text\n")
            wheel.writestr(f"{info}/METADATA", "Metadata-Version: 2.1\nName: PyYAML\nVersion: 6.0.3\n")
            wheel.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            wheel.writestr(f"{info}/RECORD", "".join(f"{name},,\n" for name in wheel.namelist()))

    def install_links(self):
        self.run_script("install.sh", "--check")
        self.run_script("install.sh", "--migrate")
        self.run_script("install-bash.sh")

    def three_installs(self):
        self.wheel()
        for i in range(3):
            self.install_links()
            self.run_script(SETUP)
            self.assertIn("PyYAML 6.0.3", self.run_script(SETUP, "--check"))
            if i == 0:
                original = snapshot(self.runtime)
            else:
                self.assertEqual(snapshot(self.runtime), original)

    def test_three_noninteractive_installs_in_empty_home(self):
        self.three_installs()
        self.assertFalse(list(self.home.glob(".terminal-dotfiles-backup.*")))

    def test_three_noninteractive_installs_with_local_settings_and_runtime(self):
        self.wheel()
        self.run_script(SETUP)
        files = [".zshrc.local", ".zshrc.local.post", ".config/kitty/kitty.local.conf",
                 ".kube/kubie.yaml", ".config/terminal-dotfiles/kube-environments.yaml"]
        for name in [*files, ".zshrc", ".bashrc"]:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("local settings\n")
        (self.runtime / "local").touch()
        before = snapshot(self.runtime)
        self.three_installs()
        self.assertEqual(snapshot(self.runtime), before)
        backup, = self.home.glob(".terminal-dotfiles-backup.*")
        for name in [*files, ".bashrc.local", backup / ".zshrc"]:
            self.assertEqual((self.home / name).read_text(), "local settings\n")

    def test_failures_preserve_previous_working_runtime(self):
        self.wheel()
        self.run_script(SETUP)
        module, = self.runtime.glob("lib/python*/site-packages/yaml/__init__.py")
        module.write_text(module.read_text().replace("6.0.3", "6.0.2"))
        previous = snapshot(self.runtime)
        self.run_script(SETUP, "--check", expected=1)
        self.run_script(SETUP, UV_FIND_LINKS="", expected=1)
        self.assertEqual(snapshot(self.runtime), previous)
        self.tool("mv", 'case "$1" in */new) exit 73 ;; esac\nexec /bin/mv "$@"')
        self.run_script(SETUP, expected=73)
        self.assertEqual(snapshot(self.runtime), previous)
        self.assertEqual(list(self.runtime.parent.iterdir()), [self.runtime])
        subprocess.run([self.runtime / "bin/python", "-IB", "-c",
                        "import yaml; assert yaml.__version__ == '6.0.2'"],
                       env=self.env, check=True, timeout=10)
        (self.bin / "mv").unlink()
        self.run_script(SETUP)
        self.run_script(SETUP, "--check")
        saved, = self.runtime.parent.glob(".kube-env.*/previous")
        self.assertEqual(snapshot(saved), previous)

    def test_invalid_candidate_is_never_published(self):
        self.wheel(module_version="6.0.2")
        self.assertIn("failed validation", self.run_script(SETUP, expected=1))
        self.assertFalse(self.runtime.exists())

    def test_foreign_runtime_is_untouched(self):
        self.runtime.parent.mkdir(parents=True)
        self.runtime.symlink_to(self.work / "missing")
        self.run_script(SETUP, expected=1)
        self.assertEqual(self.runtime.readlink(), self.work / "missing")
        self.runtime.unlink()
        self.runtime.mkdir()
        (self.runtime / "local").touch()
        before = snapshot(self.runtime)
        self.run_script(SETUP, expected=1)
        self.assertEqual(snapshot(self.runtime), before)

    def doctor_profile(self):
        self.install_links()
        for name in ("sh", "env", "dirname", "awk", "grep"):
            (self.bin / name).symlink_to(shutil.which(name))
        for name in ("git", "perl", "stow", "zsh", "bash", "kitty", "starship"):
            self.tool(name, 'test "$*" = --version || exit 7\necho "test 1.2.3 private-marker"')
        for name in ("kubectl", "curl", "wget"):
            self.tool(name, 'echo called > "$HOME/unexpected"; exit 1')
        self.env["PATH"] = str(self.bin)

    def test_doctor_optional_components_and_required_errors(self):
        self.doctor_profile()
        self.tool("fzf", "echo 0.44.0")
        before = snapshot(self.work)
        result = self.run_script(DOCTOR)
        self.assertEqual(snapshot(self.work), before)
        self.assertEqual(result.count("OK  Stow ~/"), 8)
        self.assertIn("WARN  fzf 0.44.0", result)
        self.assertIn("WARN  kubie missing", result)
        self.assertIn("WARN  Kubie runtime", result)
        self.assertNotIn("private-marker", result)
        (self.bin / "stow").unlink()
        (self.home / ".bashrc").unlink()
        link = self.home / ".config/terminal-dotfiles/kube_environment.py"
        link.unlink()
        link.symlink_to(self.home / ".zshrc")
        (self.home / ".zshrc.zwc").touch()
        result = self.run_script(DOCTOR, expected=1)
        for label in ("stow missing", "Stow ~/.bashrc", "Stow ~/.config/terminal-dotfiles/kube_environment.py",
                      "~/.zshrc.zwc"):
            self.assertIn(label, result)

    def test_doctor_path_precedence_and_redaction(self):
        self.doctor_profile()
        other = self.home / "private-marker"
        (other / "kitty").mkdir(parents=True)
        (other / "kitty/kitty.conf").touch()
        result = self.run_script(DOCTOR, expected=1, ZDOTDIR=str(other),
                                 XDG_CONFIG_HOME=str(other), STARSHIP_CONFIG=str(other))
        for name in ("ZDOTDIR", "XDG_CONFIG_HOME", "STARSHIP_CONFIG"):
            self.assertIn("ERROR  " + name, result)
        self.assertNotIn("private-marker", result)
        self.assertIn("ERROR  KITTY_CONFIG_DIRECTORY", self.run_script(
            DOCTOR, expected=1, KITTY_CONFIG_DIRECTORY=str(other)))
        local = other / "starship.toml"
        local.touch()
        self.run_script(DOCTOR, ZDOTDIR=str(self.home), KITTY_CONFIG_DIRECTORY="~/.config/kitty/",
                        XDG_CONFIG_HOME=str(other), STARSHIP_CONFIG=str(local))

    def test_doctor_reads_runtime_without_cache_writes_or_local_hooks(self):
        self.wheel()
        self.run_script(SETUP)
        self.doctor_profile()
        (self.home / ".zshrc.local").write_text('echo called > "$HOME/unexpected"\n')
        site, = self.runtime.glob("lib/python*/site-packages")
        (site / "local.pth").write_text("import pathlib; pathlib.Path('unexpected').touch()\n")
        before = snapshot(self.work)
        result = self.run_script(DOCTOR, KUBIE_ACTIVE="1", KUBECONFIG="private-marker")
        self.assertIn("OK  Kubie runtime Python", result)
        self.assertIn("PyYAML 6.0.3", result)
        self.assertNotIn("private-marker", result)
        self.assertEqual(snapshot(self.work), before)
        (site / "yaml/__init__.py").write_text("print('private-marker')\nraise SystemExit(0)\n")
        result = self.run_script(DOCTOR)
        self.assertIn("WARN  Kubie runtime", result)
        self.assertNotIn("private-marker", result)
