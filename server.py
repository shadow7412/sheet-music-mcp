"""Score operations and headless engraving through MCP."""
from __future__ import annotations

import base64
import hashlib
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from defusedxml import ElementTree
from mcp.server.fastmcp import FastMCP
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, ImageContent, TextContent
from music21 import converter, harmony, instrument, interval, key, meter, stream

FORMAT_MIME = {
    "pdf": "application/pdf",
    "png": "image/png",
    "svg": "image/svg+xml",
    "musicxml": "application/vnd.recordare.musicxml+xml",
    "ly": "text/plain",
    "mid": "audio/midi",
}
PREVIEW_URI = "ui://sheet-music/preview-v1.html"
FontProfile = Literal["default", "serif", "sans", "classic"]
MusicFont = Literal["default", "emmentaler", "profondo"]
# Roman is used for lyrics, sans for chord symbols. Keep the previous
# mixed default as an explicit choice.
FONT_PROFILES: dict[str, tuple[str, str]] = {
    "default": ("DejaVu Serif", "DejaVu Serif"),
    "serif": ("DejaVu Serif", "DejaVu Serif"),
    "sans": ("Liberation Sans", "Liberation Sans"),
    "classic": ("C059", "Nimbus Sans"),
}
MUSIC_FONTS = frozenset(("emmentaler", "profondo"))

mcp = FastMCP(
    "Sheet Music",
    instructions="Accept MusicXML score text; return editable MusicXML and actual rendered file contents. "
    "Inspect or transpose before rendering. Optical music recognition is not included.",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "8000")),
    stateless_http=True,
    json_response=True,
)


@mcp.resource(
    PREVIEW_URI,
    name="Sheet music preview",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": True, "csp": {"connectDomains": [], "resourceDomains": []}}},
)
def preview_widget() -> str:
    return (Path(__file__).parent / "ui" / "score.html").read_text(encoding="utf-8")


def parse_score(musicxml: str) -> stream.Score:
    """Validate XML before parsing so entities and external references stay disabled."""
    root = ElementTree.fromstring(musicxml, forbid_entities=True, forbid_external=True)
    if root.tag != "score-partwise":
        raise ValueError("Expected uncompressed partwise MusicXML (<score-partwise>).")
    # Serialization drops DTD declarations; the parser sees only the validated tree.
    clean = ElementTree.tostring(root, encoding="unicode")
    score = converter.parseData(clean, format="musicxml")
    if not isinstance(score, stream.Score) or not score.parts:
        raise ValueError("The MusicXML does not contain a score with parts.")
    return score


def to_xml(score: stream.Score) -> str:
    with TemporaryDirectory(prefix="score-") as tmp:
        path = Path(tmp) / "score.musicxml"
        score.write("musicxml", fp=path)
        return path.read_text(encoding="utf-8")


def _response(files: list[tuple[str, bytes, str]]) -> CallToolResult:
    """Embed binary data instead of returning unreachable container file paths."""
    contents = [TextContent(type="text", text="Files: " + ", ".join(name for name, _, _ in files))]
    for name, data, mime in files:
        encoded = base64.b64encode(data).decode("ascii")
        digest = hashlib.sha256(data).hexdigest()
        if mime == "image/png":
            contents.append(ImageContent(type="image", data=encoded, mimeType=mime))
        else:
            contents.append(
                EmbeddedResource(
                    type="resource",
                    resource=BlobResourceContents(
                        uri=f"music://artifact/{digest}/{name}",
                        mimeType=mime,
                        blob=encoded,
                    ),
                )
            )
    return CallToolResult(content=contents)


def _run(args: list[str], folder: Path) -> None:
    # This prevents a malformed score from occupying a renderer indefinitely.
    # Operators with unusually large scores can raise the deadline.
    timeout = float(os.environ.get("SCORE_RENDER_TIMEOUT_SECONDS", "90"))
    try:
        result = subprocess.run(
            args, cwd=folder, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Engraving timed out; try a shorter score or raise the renderer deadline.") from exc
    except FileNotFoundError as exc:
        raise ValueError(f"Missing engraver executable: {args[0]}") from exc
    if result.returncode:
        raise ValueError(f"{args[0]} failed: {result.stderr[-2000:]}")


def _engraving_source(
    xml: str,
    folder: Path,
    font_profile: FontProfile = "default",
    music_font: MusicFont = "default",
) -> Path:
    # Never accept executable LilyPond/Scheme supplied by a caller.
    root = ElementTree.fromstring(xml, forbid_entities=True, forbid_external=True)
    if root.tag != "score-partwise":
        raise ValueError("Expected uncompressed partwise MusicXML.")
    selected = os.environ.get("SCORE_MUSIC_FONT", "profondo") if music_font == "default" else music_font
    if selected not in MUSIC_FONTS:
        raise ValueError("Unsupported notation font. Choose profondo or emmentaler.")
    roman, sans = FONT_PROFILES[font_profile]
    input_path = folder / "input.musicxml"
    source = folder / "score.ly"
    input_path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))
    _run(["musicxml2ly", "-o", source.name, input_path.name], folder)

    # These values come from fixed tables, not executable user input.
    style = ""
    if selected == "profondo":
        # A missing notation font should fail explicitly rather than render
        # a different face. Each optical design size must be installed.
        style += r"""
#(for-each
  (lambda (size)
    (if (not (ly:find-file (format #f "profondo-~a.otf" size)))
        (ly:error "Profondo notation font is not installed. See the font installation instructions."))
    (if (and (eq? (ly:get-option 'backend) 'svg)
             (not (ly:find-file (format #f "profondo-~a.svg" size))))
        (ly:error "Profondo SVG fonts are not installed. See the font installation instructions.")))
  '(11 13 14 16 18 20 23 26 brace))
"""
    style += (
        '\\paper { #(define fonts (set-global-fonts '
        f'#:music "{selected}" #:brace "{selected}" #:roman "{roman}" #:sans "{sans}")) }}\n'
    )
    # musicxml2ly may emit set-global-staff-size after its version line,
    # resetting a font tree applied there. Apply the override after those
    # declarations and immediately before the generated score instead.
    lines = source.read_text(encoding="utf-8").splitlines(keepends=True)
    pos = next((i for i, line in enumerate(lines) if line.lstrip().startswith("\\score {")), None)
    if pos is None:
        raise ValueError("Cannot locate the generated LilyPond score for font selection.")
    lines.insert(pos, style)
    source.write_text("".join(lines), encoding="utf-8")
    return source


@mcp.tool(meta={
    "ui": {"resourceUri": PREVIEW_URI},
    "openai/outputTemplate": PREVIEW_URI,
    "openai/toolInvocation/invoking": "Engraving score…",
    "openai/toolInvocation/invoked": "Score ready",
})
def render_score(
    musicxml: str,
    format: Literal["pdf", "png", "svg"] = "pdf",
    font_profile: FontProfile = "default",
    music_font: MusicFont = "default",
) -> CallToolResult:
    """Engrave a partwise MusicXML score with LilyPond. Displays score pages inline in MCP Apps hosts.
    Returns the requested PDF, PNG or SVG files. Never invent a sandbox path for these files.
    font_profile selects text fonts for chords and lyrics (default DejaVu Serif).
    music_font selects notation glyphs (default Profondo; Emmentaler remains selectable).
    Use PNG for visual checking.
    """
    with TemporaryDirectory(prefix="engrave-") as tmp:
        directory = Path(tmp)
        source = _engraving_source(musicxml, directory, font_profile, music_font)
        _run(["lilypond", "-dno-point-and-click", f"--{format}", "-o", "score", source.name], directory)
        def pages(ext: str) -> list[Path]:
            return sorted(directory.glob(f"score*.{ext}"), key=lambda p: (
                p.stem.count("-"), int(p.stem.rsplit("-", 1)[-1]) if p.stem.rsplit("-", 1)[-1].isdigit() else 0, p.name
            ))
        paths = pages(format)
        if not paths:
            raise ValueError("LilyPond returned successfully but emitted no score.")
        originals = [(p.name, p.read_bytes(), FORMAT_MIME[format]) for p in paths]
        if format == "png":
            previews = originals
        else:
            # Rasterize the same engraving for display, keeping PDF/SVG as the download.
            _run(["lilypond", "-dno-point-and-click", "--png", "-o", "score", source.name], directory)
            previews = [(p.name, p.read_bytes(), FORMAT_MIME["png"]) for p in pages("png")]
            if not previews:
                raise ValueError("LilyPond returned successfully but emitted no preview.")
        result = _response(originals)
        def widget_file(file: tuple[str, bytes, str]) -> dict[str, str]:
            name, data, mime = file
            return {"name": name, "data": base64.b64encode(data).decode("ascii"), "mimeType": mime}
        result.meta = {"scorePreview": {
            "pages": [widget_file(f) for f in previews] if format != "png" else None,
            "files": [widget_file(f) for f in originals],
        }}
        result.structuredContent = {"format": format, "pageCount": len(previews),
                                    "files": [name for name, _, _ in originals]}
        return result


@mcp.tool()
def transpose_score(
    musicxml: str,
    by_interval: str | int | None = None,
    target_key: str | None = None,
    source_key: str | None = None,
    target_instrument: str | None = None,
) -> str:
    """Return transposed editable MusicXML. Set exactly one of by_interval (e.g. M2, P8, -2),
    target_key (e.g. F# major; optional source_key), or target_instrument (e.g. Trumpet).
    Instrument conversion preserves sounding pitch and writes the requested instrument's notation.
    """
    score = parse_score(musicxml)
    if sum(x is not None for x in (by_interval, target_key, target_instrument)) != 1:
        raise ValueError("Choose exactly one transposition method.")
    if target_instrument is not None:
        if len(score.parts) != 1:
            raise ValueError("Extract one part before converting its instrument.")
        sounding = score.toSoundingPitch(inPlace=False)
        part = sounding.parts[0]
        replacement = instrument.fromString(target_instrument)
        if replacement is None:
            raise ValueError("Unknown instrument.")
        for existing in list(part.recurse().getElementsByClass(instrument.Instrument)):
            existing.activeSite.remove(existing)
        part.insert(0, replacement)
        part.atSoundingPitch = True
        sounding.atSoundingPitch = True
        return to_xml(sounding.toWrittenPitch(inPlace=False))
    if target_key is not None:
        def parse_key(value: str) -> key.Key:
            bits = value.replace("♭", "-").replace("♯", "#").split()
            tonic = bits[0].replace("b", "-") if len(bits[0]) > 1 else bits[0]
            mode = bits[1].lower() if len(bits) > 1 else None
            return key.Key(tonic, mode)
        old = parse_key(source_key) if source_key else None
        if old is None:
            signature = score.recurse().getElementsByClass(key.KeySignature).first()
            if signature is None:
                raise ValueError("Specify source_key when the score has no key signature.")
            old = signature if isinstance(signature, key.Key) else signature.asKey()
        new = parse_key(target_key)
        if old.mode != new.mode:
            raise ValueError("Transposition does not change major/minor mode; supply a matching target mode.")
        by_interval = interval.Interval(old.tonic, new.tonic)
    return to_xml(score.transpose(by_interval, inPlace=False))


@mcp.tool()
def extract_part(musicxml: str, part_index: int) -> str:
    """Extract one part by zero-based index from inspect_score; return editable MusicXML."""
    score = parse_score(musicxml)
    if part_index < 0 or part_index >= len(score.parts):
        raise ValueError("Invalid part index. Use inspect_score to list the available parts.")
    result = stream.Score()
    if score.metadata is not None:
        result.insert(0, score.metadata)
    # Copy so that the original score context does not leak into the excerpt.
    import copy
    result.insert(0, copy.deepcopy(score.parts[part_index]))
    return to_xml(result)


@mcp.tool()
def inspect_score(musicxml: str) -> dict:
    """List parts, written pitch ranges, key and meter changes, and bars with duration discrepancies.
    Short pickup and intentionally incomplete bars are reported for review, not treated as invalid.
    """
    score = parse_score(musicxml)
    parts = []
    for i, part in enumerate(score.parts):
        pitches = [p for event in part.recurse().notes if not isinstance(event, harmony.Harmony) for p in event.pitches]
        measures = list(part.getElementsByClass(stream.Measure))
        discrepancies = []
        for m in measures:
            ts = m.timeSignature or m.getContextByClass(meter.TimeSignature)
            if ts is None:
                continue
            actual = m.highestTime
            expected = ts.barDuration.quarterLength
            if actual != expected:
                discrepancies.append({
                    "measure": str(m.measureNumberWithSuffix()),
                    "actual_quarters": str(actual),
                    "expected_quarters": str(expected),
                    "possible_pickup": bool(m.paddingLeft),
                })
        parts.append({
            "index": i,
            "name": part.partName or str(part.id),
            "measure_count": len(measures),
            "pitch_range": [min(pitches).nameWithOctave, max(pitches).nameWithOctave] if pitches else None,
            "duration_discrepancies": discrepancies,
            "time_signatures": [x.ratioString for x in part.recurse().getElementsByClass(meter.TimeSignature)],
            "key_signatures": [x.sharps for x in part.recurse().getElementsByClass(key.KeySignature)],
        })
    return {"parts": parts, "rhythm_note": "Short bars can be deliberate pickups or endings."}


@mcp.tool()
def export_score(
    musicxml: str, format: Literal["musicxml", "lilypond", "midi"] = "musicxml"
) -> CallToolResult:
    """Export editable MusicXML, LilyPond engraving source, or MIDI for practice/playback."""
    score = parse_score(musicxml)
    if format == "musicxml":
        return _response([("score.musicxml", to_xml(score).encode(), FORMAT_MIME["musicxml"])])
    with TemporaryDirectory(prefix="score-export-") as tmp:
        directory = Path(tmp)
        if format == "lilypond":
            file = _engraving_source(musicxml, directory)
            ext = "ly"
        else:
            file = directory / "score.mid"
            # MIDI is in sounding pitch; music21 handles instrument transposition.
            score.write("midi", fp=file)
            ext = "mid"
        return _response([(file.name, file.read_bytes(), FORMAT_MIME[ext])])


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
