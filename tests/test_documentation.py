"""Check the published examples offline, independently of the user's profile."""

import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
READMES = (ROOT / "README.md", ROOT / "README.ru.md")
GUIDES = sorted((ROOT / "docs").glob("*.md"))
INSTALL = """export PATH="$HOME/.local/bin:$PATH"
stow --no-folding --simulate --verbose --target="$HOME" zsh kitty starship &&
  stow --no-folding --target="$HOME" zsh kitty starship &&
  sh scripts/install-bash.sh &&
  sh scripts/doctor.sh"""


def blocks(path, language):
    return re.findall(r"^```" + language + r"\n(.*?)\n```$", path.read_text(), re.M | re.S)


class DocumentationTests(unittest.TestCase):
    def test_relative_links_and_heading_fragments(self):
        # Project docs use inline links and unique, plain Markdown headings.
        for path in [*ROOT.glob("*.md"), *GUIDES]:
            prose = re.sub(r"^```.*?^```$", "", path.read_text(), flags=re.M | re.S)
            prose = re.sub(r"`[^`\n]*`", "", prose)
            for link in re.findall(r"\]\(([^)\s]+)\)", prose):
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                with self.subTest(page=path.name, link=link):
                    target = (path.parent / unquote(url.path)).resolve() if url.path else path
                    self.assertTrue(target.is_relative_to(ROOT) and target.is_file(), link)
                    if url.fragment:
                        headings = re.findall(r"^#{1,6} (.+)$", target.read_text(), re.M)
                        anchors = {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
                                   for title in headings}
                        self.assertIn(unquote(url.fragment), anchors)

    def test_shell_examples_and_readme_parity(self):
        for path in [*READMES, *GUIDES]:
            for index, script in enumerate(blocks(path, "sh")):
                with self.subTest(page=path.name, example=index):
                    subprocess.run(["sh", "-n"], input=script, text=True, check=True)
        self.assertEqual(*[blocks(path, "sh") for path in READMES])
        for path in READMES:
            for target in ("TODO.md", "docs/assessment.md", "docs/versions.md", "docs/ci.md"):
                self.assertIn(f"]({target})", path.read_text())

    def test_readme_install_matches_stow_links(self):
        # Run only a fixed recipe, never arbitrary commands from Markdown.
        with TemporaryDirectory(prefix="dotfiles docs ") as directory:
            home = Path(directory).resolve()
            kitty = home / ".local/bin/kitty"
            kitty.parent.mkdir(parents=True)
            kitty.write_text("#!/bin/sh\n[ \"$*\" = --version ] && echo 'kitty 0.50.0'\n")
            kitty.chmod(0o755)
            env = {"HOME": str(home), "PATH": os.environ["PATH"]}
            result = subprocess.run(["sh", "-ec", INSTALL], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            links = {p.relative_to(home): p.resolve() for p in home.rglob("*") if p.is_symlink()}
            self.assertEqual(len(links), 8)
            self.assertEqual(result.stdout.count("OK  Stow ~/"), 8)
            for path in READMES:
                with self.subTest(page=path.name):
                    self.assertIn(INSTALL, blocks(path, "sh"))
                    rows = re.findall(r"^\| `(\w+)` \| ([^|]+) \|", path.read_text(), re.M)
                    listed = {Path(name): ROOT / package / name for package, files in rows
                              for name in re.findall(r"`~/([^`]+)`", files)}
                    self.assertEqual(listed, links)

    def test_local_starship_example(self):
        example, = blocks(ROOT / "docs/kubie.md", "toml")
        with TemporaryDirectory() as directory:
            config = Path(directory) / "starship.local.toml"
            config.write_text(example)
            env = {"HOME": directory, "PATH": os.environ["PATH"], "STARSHIP_CONFIG": str(config),
                   "TERM": "xterm-256color", "LANG": "en_US.UTF-8"}
            label = "[TEST] LAB demo / app"
            for active in (False, True):
                if active:
                    env["TERMINAL_DOTFILES_KUBE_PROMPT"] = label
                result = subprocess.run(["starship", "prompt"], cwd=directory, env=env,
                                        check=True, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.stdout.count(label), int(active), result.stderr)
