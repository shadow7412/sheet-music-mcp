import asyncio
import base64
import os
import shutil
import unittest
from pathlib import Path

from music21 import instrument, key, meter, note, stream
import server


def fixture():
    score = stream.Score()
    for inst, pitches in [
        (instrument.Piano(), ["C4", "D4", "E4", "F4"]),
        (instrument.Flute(), ["G4", "A4", "B4", "C5"]),
    ]:
        part = stream.Part()
        part.insert(0, inst)
        measure = stream.Measure(number=1)
        measure.insert(0, key.Key("C"))
        measure.insert(0, meter.TimeSignature("4/4"))
        for pitch in pitches:
            measure.append(note.Note(pitch, quarterLength=1))
        part.append(measure)
        score.insert(0, part)
    return server.to_xml(score)


def pitches(xml):
    score = server.parse_score(xml)
    return [p.nameWithOctave for n in score.parts[0].recurse().notes for p in n.pitches]


class ScoreTest(unittest.TestCase):
    def setUp(self):
        self.xml = fixture()

    def test_inspect_and_extract(self):
        data = server.inspect_score(self.xml)
        self.assertEqual(len(data["parts"]), 2)
        self.assertEqual(data["parts"][0]["pitch_range"], ["C4", "F4"])
        self.assertFalse(data["parts"][0]["duration_discrepancies"])
        self.assertEqual(pitches(server.extract_part(self.xml, 1)), ["G4", "A4", "B4", "C5"])

    def test_inspect_short_bars_and_harmony(self):
        xml = """<score-partwise version="4.0">
            <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
            <part id="P1">
              <measure number="0" implicit="yes">
                <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
                <harmony><root><root-step>C</root-step></root><kind>major</kind></harmony>
                <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
              </measure>
              <measure number="1">
                <note><pitch><step>E</step><octave>5</octave></pitch><duration>3</duration><type>half</type><dot/></note>
              </measure>
            </part></score-partwise>"""
        data = server.inspect_score(xml)["parts"][0]
        self.assertEqual(data["pitch_range"], ["G4", "E5"])
        self.assertEqual([d["measure"] for d in data["duration_discrepancies"]], ["0", "1"])
        self.assertTrue(data["duration_discrepancies"][0]["possible_pickup"])

    def test_transpose_octave_and_key(self):
        single = server.extract_part(self.xml, 0)
        self.assertEqual(pitches(server.transpose_score(single, by_interval="P8")), ["C5", "D5", "E5", "F5"])
        self.assertEqual(pitches(server.transpose_score(single, source_key="C major", target_key="D major")), ["D4", "E4", "F#4", "G4"])

    def test_transposing_instrument_written_and_sounding(self):
        single = server.extract_part(self.xml, 0)
        trumpet = server.transpose_score(single, target_instrument="Trumpet")
        self.assertEqual(pitches(trumpet), ["D4", "E4", "F#4", "G4"])
        self.assertEqual(pitches(server.transpose_score(trumpet, target_instrument="Piano")), ["C4", "D4", "E4", "F4"])

    def test_export(self):
        midi = server.export_score(self.xml, "midi").content[1].resource
        self.assertTrue(base64.b64decode(midi.blob).startswith(b"MThd"))
        xml = server.export_score(self.xml).content[1].resource
        self.assertEqual(len(server.parse_score(base64.b64decode(xml.blob).decode()).parts), 2)

    def test_invalid_input(self):
        with self.assertRaises(Exception):
            server.parse_score('<!DOCTYPE score-partwise [<!ENTITY bad SYSTEM "file:///etc/passwd">]><score-partwise>&bad;</score-partwise>')
        with self.assertRaises(ValueError):
            server.transpose_score(self.xml, by_interval="P8", target_key="F major")

    def test_mcp_call(self):
        async def call():
            tools = await server.mcp.list_tools()
            self.assertEqual({t.name for t in tools}, {"render_score", "transpose_score", "extract_part", "inspect_score", "export_score"})
            result = await server.mcp.call_tool("export_score", {"musicxml": self.xml, "format": "midi"})
            self.assertFalse(result.isError)
            self.assertTrue(base64.b64decode(result.content[1].resource.blob).startswith(b"MThd"))
        asyncio.run(call())


@unittest.skipUnless(shutil.which("lilypond") and shutil.which("musicxml2ly"), "LilyPond not installed")
class EngravingTest(unittest.TestCase):
    def test_actual_outputs_and_font_profiles(self):
        xml = fixture()
        for profile in ["default", "serif", "sans"]:
            with self.subTest(profile=profile):
                result = server.render_score(xml, "pdf", profile)
                self.assertTrue(base64.b64decode(result.content[1].resource.blob).startswith(b"%PDF"))
                widget = result.meta["scorePreview"]
                self.assertEqual(widget["files"][0]["data"], result.content[1].resource.blob)
                self.assertEqual(result.structuredContent["pageCount"], len(widget["pages"]))
                self.assertTrue(base64.b64decode(widget["pages"][0]["data"]).startswith(b"\x89PNG"))
        png = server.render_score(xml, "png")
        self.assertTrue(base64.b64decode(png.content[1].data).startswith(b"\x89PNG"))
        self.assertEqual(png.meta["scorePreview"]["files"][0]["data"], png.content[1].data)
        svg = server.render_score(xml, "svg")
        self.assertIn(b"<svg", base64.b64decode(svg.content[1].resource.blob))
        src = server.export_score(xml, "lilypond")
        self.assertIn(b"\\version", base64.b64decode(src.content[1].resource.blob))


if __name__ == "__main__":
    unittest.main()
