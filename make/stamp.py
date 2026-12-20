"""python3 make/stamp.py v1.2.3: install.sh as that release carries it, on stdout.

The script in the repository clones main; a release's copy clones the release's own tag. Only the REF line
changes. The release workflow (.github/workflows/release.yml) attaches the result. Standard library only.
"""

import re
import sys
from pathlib import Path

LINE = re.compile(r"(?m)^REF=\$\{SAGE_REF:-main\} #.*$")


def stamp(script: str, tag: str) -> str:
    """Return the script with the tag in place of main; exits on any other tag form or REF line."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):  # it goes into a shell script: digits and dots only
        sys.exit(f"stamp: {tag!r} is not a version tag like v1.2.3")
    stamped, count = LINE.subn(f"REF=${{SAGE_REF:-{tag}}} # the release this script came with: its own tag", script)
    if count != 1:
        sys.exit("stamp: install.sh has no REF line of the known form; nothing is stamped")
    return stamped


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: stamp.py v1.2.3")
    sys.stdout.write(stamp((Path(__file__).resolve().parents[1] / "install.sh").read_text(), sys.argv[1]))
