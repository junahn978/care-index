"""Fails when the Python running it has a different version of any package that the requirements file pins with ==.

verify.sh runs it first, because the main checkout's .venv is shared by every worktree: a branch that changes a pin
would otherwise be tested on whatever version happens to be installed.

Usage: .venv/bin/python scripts/check_python_pins.py backend/requirements-dev.txt
"""
import re
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

# "fastapi==0.141.1" or "PyJWT[crypto]==2.15.1": the name, any extras, and the pinned version
PIN = re.compile(r"([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==(\S+)")


# every (name, version) pinned in the file, following -r includes the way pip does: relative to the including file
def pins(path: Path):
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line.startswith("-r "):
            yield from pins(path.parent / line[3:].strip())
        elif match := PIN.fullmatch(line):
            yield match.group(1), match.group(2)


def main(requirements: str) -> int:
    wrong = []
    for name, pinned in pins(Path(requirements)):
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = None
        if installed != pinned:
            wrong.append(f"  {name}: pinned {pinned}, installed {installed or 'nothing'}")

    if wrong:
        print(f"The installed packages don't match {requirements}:")
        print("\n".join(wrong))
        print(f"Install the pinned versions with: {sys.executable} -m pip install -r {requirements}")
        return 1

    print(f"Every package pinned in {requirements} is installed at its pinned version")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
