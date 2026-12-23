"""Build-time correction for the triad mapping in LilyPond 2.24.1.

The converter's :5, :m5, :aug5 and :dim5 spellings omit the third,
so those kinds engrave incorrectly. Explicit thirds/fifths work with
the 2.24 parser and its existing chord-degree modification syntax.
LilyPond 2.26 fixes this upstream with different spellings and changes
to degree serialization. Do not apply this patch to another version.
"""
import re
import subprocess
import sys
from pathlib import Path


OLD = """    'major': ':5',
    'minor': ':m5',
    'augmented': ':aug5',
    'diminished': ':dim5',"""
NEW = """    'major': ':3.5',
    'minor': ':3-.5',
    'augmented': ':3.5+',
    'diminished': ':3-.5-',"""


def patch(source: Path, command: str) -> None:
    version = subprocess.check_output([command, "--version"], text=True)
    if not re.search(r"^musicxml2ly \(LilyPond\) 2\.24\.1$", version, re.MULTILINE):
        raise RuntimeError("Expected musicxml2ly 2.24.1; recheck the triad patch before upgrading.")
    text = source.read_text(encoding="utf-8")
    if text.count(OLD) != 1:
        raise RuntimeError("Unexpected chordkind mapping; recheck the upstream converter.")
    source.write_text(text.replace(OLD, NEW), encoding="utf-8")


if __name__ == "__main__":
    # First argument is the actual Python converter, second its executable.
    # Debian installs both at /usr/bin/musicxml2ly; upstream standalone
    # distributions have a shell launcher and a separate Python script.
    patch(Path(sys.argv[1]), sys.argv[2])
