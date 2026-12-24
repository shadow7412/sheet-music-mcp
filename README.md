# Sheet Music MCP

Transpose and engrave MusicXML without needing a desktop notation application. music21 handles the musical changes; LilyPond handles the layout.

## Run

```sh
docker run --rm -p 127.0.0.1:8000:8000 --read-only \
  --tmpfs /tmp:rw,nosuid,nodev --cap-drop ALL --security-opt no-new-privileges \
  ghcr.io/shadow7412/sheet-music-mcp:latest
```

The MCP endpoint is `http://localhost:8000/mcp` (Streamable HTTP). Add it to your MCP client or Agent Gateway as an HTTP target. In a Docker network the target can use the container name instead of localhost.

The server has no built-in login. Keep it behind your authenticated gateway or on a trusted private network. Don't mount personal files or credentials into it.

CI builds and tests the image, then publishes it to [GitHub Container Registry](https://github.com/shadow7412/sheet-music-mcp/pkgs/container/sheet-music-mcp). No registry login is needed. For reproducible deployments, use the `sha-<commit>` tag or an image digest.

## Tools

| Tool | Use |
|---|---|
| `render_score` | Engrave MusicXML to PDF, PNG or SVG. |
| `transpose_score` | Change pitch by interval, key or target instrument. |
| `extract_part` | Save one instrument part as MusicXML. |
| `inspect_score` | List instruments, keys, meters, pitch ranges and unusual bar lengths. |
| `export_score` | Export MusicXML, MIDI or LilyPond source. |

All accept uncompressed partwise MusicXML text. Transposition and extraction return MusicXML so you can keep editing; file outputs contain the bytes rather than a path on the server.

A typical sequence:

1. Call `inspect_score` to check the score.
2. Call `transpose_score` with `by_interval: "P8"` for an octave up, or `target_instrument: "Trumpet"` (one part, preserves sounding pitch).
3. Pass the returned MusicXML into `render_score` with `format: "pdf"`.

MCP Apps-compatible clients can display every engraved page inline, with buttons to download the requested files. Clients without UI support still receive the original MCP file content.

The default notation face is **Profondo** with **DejaVu Serif** for both chords and lyrics. On `render_score`, `music_font: "emmentaler"` selects LilyPond's original notation; `font_profile: "sans"` selects Liberation Sans, `"serif"` selects DejaVu Serif, and `"classic"` restores the previous mixed C059/Nimbus Sans text style. The operator can set `SCORE_MUSIC_FONT=emmentaler` to change the notation default.

Profondo is Abraham Lee's 2014 adaptation of Steinberg's Bravura for LilyPond, licensed under the SIL Open Font License 1.1. The image installs the original font files and braces from [the pinned upstream revision](https://github.com/OpenLilyPondFonts/profondo/tree/8cfb668d16baaae167e634006b3c621db8f299c6), checks each SHA-256 against `build/profondo.sha256`, and preserves OFL.txt and FONTLOG.md in `/usr/share/doc/sheet-music-mcp/profondo/`. No font modifications are made.

Photo recognition is not included. Transcribe or import the image into MusicXML first. This server does not accept arbitrary executable LilyPond source.

## Run locally

Build the image from source:

```sh
git clone https://github.com/shadow7412/sheet-music-mcp.git
cd sheet-music-mcp
```

```sh
docker build -t sheet-music-mcp .
docker run --rm -p 127.0.0.1:8000:8000 --read-only \
  --tmpfs /tmp:rw,nosuid,nodev --cap-drop ALL --security-opt no-new-privileges \
  sheet-music-mcp
```

Or run the Python server directly:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python server.py
```

Run the tests with:

```sh
python -m unittest discover -s tests -v
```

For the Python server and engraving tests, install LilyPond 2.26 or newer and its `musicxml2ly` utility. The Docker image uses Debian’s pinned LilyPond 2.24.1 with a build-time correction to its triad mapping: unpatched 2.24.x can render major and minor chords as power chords. The newer converter fixes this upstream. Set `SCORE_RENDER_TIMEOUT_SECONDS` if a large score needs longer than the default 90 seconds per engraving command.


For a direct Python installation, install Profondo in your LilyPond music-font directory with:

```sh
python build/install_profondo.py /path/to/lilypond/share/lilypond/VERSION/fonts /path/to/font-notices/profondo
```

Use a writable local LilyPond installation. This includes OTF, SVG and WOFF files; if you prefer the stock notation font, set `SCORE_MUSIC_FONT=emmentaler` instead. A missing Profondo font produces an explicit engraving error, not a silent substitution.

Instrument and staff-group labels are measured with the selected engraving
font before layout. The renderer reserves sufficient space for the first
system's full names and later systems' abbreviations, while retaining wider
MusicXML system indents. If a label leaves no room for the music, use a
shorter label or a wider page rather than clipping it.
PNG downloads and inline previews of PDF/SVG are rendered directly at 240 DPI
(about 1984 × 2806 pixels on A4). The PDF/SVG downloads remain vector files.
Set `SCORE_PNG_DPI` to a positive integer to trade raster detail against
image payload size without changing the music or page layout.

Default engraving uses a 24-point staff (including scores with MusicXML's
conventional 7 mm / 40 tenths scaling). Nonstandard MusicXML scaling remains
authoritative unless the optional MCP `render_score` parameter `staff_size`
(in points) is supplied to intentionally override it. This changes staff
spacing and notation glyphs, not source text sizing; ordinary lyrics, chord
names and instrument labels retain their 20-point-equivalent size. Page
dimensions and imported margins do not change; LilyPond reflows music as
needed. The default engine-generated engraving tagline is omitted, while
supplied copyright, credits and other header fields are kept.
