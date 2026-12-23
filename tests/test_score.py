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
        png = server.render_score(xml, "png")
        self.assertTrue(base64.b64decode(png.content[1].data).startswith(b"\x89PNG"))
        svg = server.render_score(xml, "svg")
        self.assertIn(b"<svg", base64.b64decode(svg.content[1].resource.blob))
        src = server.export_score(xml, "lilypond")
        self.assertIn(b"\\version", base64.b64decode(src.content[1].resource.blob))


if __name__ == "__main__":
    unittest.main()
