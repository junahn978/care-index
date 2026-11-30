"""Fails when a line of the requirements file isn't an exact pin, or when the Python running it has a different version
of any package the file pins.

verify.sh runs it first, because the main checkout's .venv is shared by every worktree: a branch that changes a pin
would otherwise be tested on whatever version happens to be installed. A line it can't read as a pin fails rather than
being skipped, so an unpinned dependency can't slip past the check.

Usage: .venv/bin/python scripts/check_python_pins.py backend/requirements-dev.txt
"""
import re
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

# a comment the way pip reads one: a # at the start of the line or after whitespace, to the end of the line
COMMENT = re.compile(r"(^|\s+)#.*$")
# "fastapi==0.141.1" or "PyJWT[crypto]==2.15.1": the name, any extras, and one exact version. A range (>=), a
# wildcard (==2.*), an environment marker or spaces around == don't match
PIN = re.compile(r"([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==([A-Za-z0-9.!+_-]+)")


# every line of the file that isn't blank or a comment, as (file, line number, text), following -r includes the way
# pip does: relative to the including file
def requirement_lines(path: Path):
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        line = COMMENT.sub("", line).strip()
        if line.startswith("-r "):
            yield from requirement_lines(path.parent / line[3:].strip())
        elif line:
            yield path, number, line


def main(requirements: str) -> int:
    not_pins = []
    wrong = []
    for path, number, line in requirement_lines(Path(requirements)):
        match = PIN.fullmatch(line)
        if match is None:
            not_pins.append(f"  {path}:{number}: {line}")
            continue
        name, pinned = match.groups()
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = None
        if installed != pinned:
            wrong.append(f"  {name}: pinned {pinned}, installed {installed or 'nothing'}")

    if not_pins:
        print("Each line must be blank, a comment, -r <file> or an exact pin like name==1.2.3. These aren't:")
        print("\n".join(not_pins))
    if wrong:
        print(f"The installed packages don't match {requirements}:")
        print("\n".join(wrong))
        print(f"Install the pinned versions with: {sys.executable} -m pip install -r {requirements}")
    if not_pins or wrong:
        return 1

    print(f"Every package pinned in {requirements} is installed at its pinned version")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
