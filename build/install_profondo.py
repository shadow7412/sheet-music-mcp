"""Install the unmodified, SIL OFL 1.1 Profondo music font at a pinned revision.

The manifest covers all optical weights, braces, SVG/WOFF, and notices.
Fetch individual font files rather than the repository's sample scores.
"""
import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

REVISION = "8cfb668d16baaae167e634006b3c621db8f299c6"
URL = f"https://raw.githubusercontent.com/OpenLilyPondFonts/profondo/{REVISION}/"


def install(font_root: Path, notice_root: Path) -> None:
    entries = [
        line.split(maxsplit=1)
        for line in Path(__file__).with_name("profondo.sha256").read_text().splitlines()
    ]

    def fetch(entry):
        sha, relative = entry
        with urlopen(URL + relative, timeout=60) as response:
            payload = response.read()
        if hashlib.sha256(payload).hexdigest() != sha:
            raise RuntimeError(f"Profondo upstream integrity check failed for {relative}")
        return relative, payload

    # Network downloads are independent; validate them all before installing.
    with ThreadPoolExecutor() as pool:
        files = list(pool.map(fetch, entries))
    for relative, data in files:
        path = (font_root if "/" in relative else notice_root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


if __name__ == "__main__":
    install(Path(sys.argv[1]), Path(sys.argv[2]))
