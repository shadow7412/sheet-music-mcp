# Sheet Music MCP

Transpose and engrave MusicXML without needing a desktop notation application. music21 handles the musical changes; LilyPond handles the layout.

## Run

```sh
docker build -t sheet-music-mcp .
docker run --rm -p 127.0.0.1:8000:8000 --read-only \
  --tmpfs /tmp:rw,nosuid,nodev --cap-drop ALL --security-opt no-new-privileges \
  sheet-music-mcp
```

The MCP endpoint is `http://localhost:8000/mcp` (Streamable HTTP). Add it to your MCP client or Agent Gateway as an HTTP target. In a Docker network the target can use the container name instead of localhost.

The server has no built-in login. Keep it behind your authenticated gateway or on a trusted private network. Don't mount personal files or credentials into it.

CI builds the container and tests it, including real engraving and an MCP client connection. A successful main build publishes `ghcr.io/shadow7412/sheet-music-mcp:latest`; version tags publish their own image tags. A private package requires GitHub registry credentials.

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

The optional `font_profile` on `render_score` selects default LilyPond text fonts, DejaVu Serif (`serif`) or Liberation Sans (`sans`). Notation glyphs currently use Emmentaler in every profile. Additional music fonts can be compared later.

Photo recognition is not included. Transcribe or import the image into MusicXML first. This server does not accept arbitrary executable LilyPond source.

## Development

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

For engraving tests, install LilyPond and its `musicxml2ly` utility. The Docker build includes them. Set `SCORE_RENDER_TIMEOUT_SECONDS` if a large score needs longer than the default 90 seconds per engraving command.
