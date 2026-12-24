"""Score operations and headless engraving through MCP."""
from __future__ import annotations

import base64
import hashlib
import json
import math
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


def _instrument_indent_style(root) -> str:
    """Reserve space for printed names using LilyPond's own font metrics."""
    def name(node, tag):
        display = node.find(tag + "-display")
        if display is not None:
            return " ".join(item.text or "" for item in display.findall("display-text"))
        return node.findtext(tag, "")

    long_names = []
    short_names = []
    for node in root.findall("./part-list/score-part"):
        full = name(node, "part-name")
        if full != "MusicXML Part":
            long_names.append(full)
        short_names.append(name(node, "part-abbreviation"))
    for node in root.findall("./part-list/part-group"):
        long_names.append(name(node, "group-name"))
        short_names.append(name(node, "group-abbreviation"))
    for node in root.findall("./part/measure/print"):
        long_names.append(name(node, "part-name"))
        short_names.append(name(node, "part-abbreviation"))

    def positive(value, default=0.0):
        try:
            number = float(value)
            return number if math.isfinite(number) and number > 0 else default
        except (TypeError, ValueError):
            return default

    scaling = (positive(root.findtext("./defaults/scaling/millimeters"), 7.0)
               / positive(root.findtext("./defaults/scaling/tenths"), 40.0))
    margin_path = "system-layout/system-margins/left-margin"
    default_indent = positive(root.findtext("./defaults/" + margin_path))
    first_indent = later_indent = default_indent
    for part in root.findall("part"):
        for index, measure in enumerate(part.findall("measure")):
            for item in measure.findall("print"):
                value = positive(item.findtext(margin_path))
                if index == 0:
                    first_indent = max(first_indent, value)
                else:
                    later_indent = max(later_indent, value)

    def scheme_names(names):
        # MusicXML is data, never executable Scheme; quote each independently.
        lines = sorted({line for label in names for line in label.splitlines() if line.strip()})
        return "'(" + " ".join(json.dumps(line, ensure_ascii=False) for line in lines) + ")"

    return (
        "#(define score-long-names " + scheme_names(long_names) + ")\n"
        "#(define score-short-names " + scheme_names(short_names) + ")\n"
        f"#(define score-first-imported-indent {first_indent * scaling})\n"
        f"#(define score-later-imported-indent {later_indent * scaling})\n"
        + r"""
#(define score-paper (ly:parser-lookup '$defaultpaper))
#(define (score-number symbol fallback)
   (let ((value (ly:output-def-lookup score-paper symbol fallback)))
     (if (number? value) value fallback)))
#(define score-text-props (ly:output-def-lookup score-paper 'text-font-defaults))
#(define score-scale (score-number 'output-scale 1))
#(define (score-label-width text)
   (interval-length
     (ly:stencil-extent
       (ly:text-interface::interpret-markup score-paper (list score-text-props) text) X)))
#(define (score-label-indent names)
   (if (null? names) 0
       ;; InstrumentName.padding is .3 staff spaces; allow one further space
       ;; for a system delimiter and rounding near the printable boundary.
       (* score-scale (+ 1.3 (apply max (map score-label-width names))))))
#(define score-left-default (score-number 'left-margin-default 10))
#(define score-right-default (score-number 'right-margin-default 10))
#(define score-page-width (score-number 'paper-width 210))
#(define score-left (score-number 'left-margin score-left-default))
#(define score-right (score-number 'right-margin score-right-default))
#(define score-line-width (score-number 'line-width (- score-page-width score-left score-right)))
% Imported margins can be extremely small. Reserve standard margin room
% inside the line, including on later systems (e.g. for bar numbers).
#(define score-margin-extra (max 0 (- score-left-default score-left)))
#(define score-first-indent
   (max (score-number 'indent 0) score-first-imported-indent
        (+ score-margin-extra (score-label-indent score-long-names))))
#(define score-later-indent
   (max (score-number 'short-indent 0) score-later-imported-indent
        (+ score-margin-extra (score-label-indent score-short-names))))
#(if (>= (max score-first-indent score-later-indent) score-line-width)
     (ly:error "Instrument label or imported indent leaves no room for music. Use shorter labels or a wider page."))
\paper {
  indent = #score-first-indent
  short-indent = #score-later-indent
}
"""
    )


def _png_resolution() -> str:
    # The same density serves downloaded PNGs and inline previews of vector
    # files. Allow operators to trade payload size for pixel density.
    raw = os.environ.get("SCORE_PNG_DPI", "240")
    try:
        dpi = int(raw)
        if dpi <= 0:
            raise ValueError
    except ValueError as exc:
        raise ValueError("SCORE_PNG_DPI must be a positive integer.") from exc
    return f"-dresolution={dpi}"


def _uses_standard_staff_size(root) -> bool:
    scaling = root.find("./defaults/scaling")
    if scaling is None:
        return True
    try:
        # MusicXML's conventional 7 mm per forty tenths corresponds to
        # LilyPond's 20pt default. Preserve any non-standard source size.
        ratio = float(scaling.findtext("millimeters")) / float(scaling.findtext("tenths"))
    except (TypeError, ValueError, ZeroDivisionError):
        return False
    return math.isclose(ratio, 7 / 40, rel_tol=1e-9)


def _suppress_engine_tagline(lines: list[str]) -> None:
    # Put the tagline setting first in the converter's header, so any
    # explicitly supplied tagline later in that header takes precedence.
    # Existing copyright, credits and other fields stay untouched.
    header = next((i for i, line in enumerate(lines) if line.lstrip().startswith("\\header {")), None)
    if header is not None:
        lines.insert(header + 1, "    tagline = ##f\n")
    else:
        lines.insert(1, "\\header { tagline = ##f }\n")


def _staff_size_style(root, staff_size: float | None) -> str:
    # Keep the source's own text scale before overriding the music staff.
    # Standard scores retain 20pt-equivalent text at any staff size.
    style = r"""
#(define score-text-factor
   (/ (ly:output-def-lookup (ly:parser-lookup '$defaultpaper) 'staff-height)
      (* 20 (ly:output-def-lookup (ly:parser-lookup '$defaultpaper) 'pt))))
"""
    if staff_size is None:
        if not _uses_standard_staff_size(root):
            return style
        staff_size = 24
    if not math.isfinite(staff_size) or staff_size <= 0:
        raise ValueError("staff_size must be a finite positive number of points.")
    # The converter has already declared paper dimensions and margins.
    # Check the actual printable page before requesting a larger font tree.
    return style + f"""
#(let* ((paper (ly:parser-lookup '$defaultpaper))
        (numeric (lambda (name fallback)
                   (let ((value (ly:output-def-lookup paper name fallback)))
                     (if (number? value) value fallback))))
        (available (- (numeric 'paper-height 297)
                      (numeric 'top-margin (numeric 'top-margin-default 0))
                      (numeric 'bottom-margin (numeric 'bottom-margin-default 0))))
        (height (* {staff_size!r} (numeric 'pt (/ 25.4 72.27)))))
   (if (>= height available)
       (ly:error "Requested staff size leaves no room for music on the page.")
       (set-global-staff-size {staff_size!r})))
"""


def _engraving_source(
    xml: str,
    folder: Path,
    font_profile: FontProfile = "default",
    music_font: MusicFont = "default",
    staff_size: float | None = None,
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
    style = _staff_size_style(root, staff_size)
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
    # LilyPond's stock set-global-fonts uses one factor for all roles.
    # Use the same font-tree construction in the pinned 2.24 engraver
    # (the constructor is module-private), giving music and Pango text
    # independent factors so enlarging the staff does not enlarge lyrics.
    style += f"""
\\paper {{
  #(define fonts
     (let ((tree ((@@ (lily) make-font-tree-node) 'font-encoding 'fetaMusic))
           (music-factor (/ (ly:output-def-lookup (ly:parser-lookup '$defaultpaper) 'staff-height)
                            (* 20 pt))))
       (add-music-fonts tree 'feta "{selected}" "{selected}" feta-design-size-mapping music-factor)
       (add-pango-fonts tree 'roman "{roman}" score-text-factor)
       (add-pango-fonts tree 'sans "{sans}" score-text-factor)
       (add-pango-fonts tree 'typewriter
          (if (eq? (ly:get-option 'backend) 'svg) "monospace" "LilyPond Monospace")
          score-text-factor)
       tree))
  text-font-size = #(* 11 score-text-factor)
}}
"""
    style += _instrument_indent_style(root)
    # musicxml2ly may emit set-global-staff-size after its version line,
    # resetting a font tree applied there. Apply the override after those
    # declarations and immediately before the generated score instead.
    lines = source.read_text(encoding="utf-8").splitlines(keepends=True)
    _suppress_engine_tagline(lines)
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
    staff_size: float | None = None,
) -> CallToolResult:
    """Engrave a partwise MusicXML score with LilyPond. Displays score pages inline in MCP Apps hosts.
    Returns the requested PDF, PNG or SVG files. Never invent a sandbox path for these files.
    font_profile selects text fonts for chords and lyrics (default DejaVu Serif).
    music_font selects notation glyphs (default Profondo; Emmentaler remains selectable).
    staff_size optionally overrides engraving staff height in points (24 by default,
    or the source's nonstandard MusicXML scaling when omitted). Text sizing is retained.
    PNG and inline raster previews default to 240 DPI for visual checking.
    """
    with TemporaryDirectory(prefix="engrave-") as tmp:
        directory = Path(tmp)
        source = _engraving_source(musicxml, directory, font_profile, music_font, staff_size)
        png_resolution = _png_resolution()
        raster_args = [png_resolution] if format == "png" else []
        _run(["lilypond", "-dno-point-and-click", *raster_args, f"--{format}", "-o", "score", source.name], directory)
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
            _run(["lilypond", "-dno-point-and-click", png_resolution, "--png", "-o", "score", source.name], directory)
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
