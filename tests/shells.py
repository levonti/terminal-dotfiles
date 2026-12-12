"""Use the same interactive shells in the privacy, prompt and SSH tests."""

from pathlib import Path
import shutil


BASH_SHELLS = list(dict.fromkeys(
    str(Path(path).resolve()) for path in (shutil.which("bash"), "/bin/bash")
    if path and Path(path).is_file()
))
ZSH = shutil.which("zsh")
SHELLS = BASH_SHELLS + (["zsh"] if ZSH else [])
