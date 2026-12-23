"""Regression tests for engraved chord names, not just MusicXML parsing."""
import base64
import shutil
import unittest
from xml.etree import ElementTree

import server


def chord_fixture():
    chords = [
        ("C", "major", ""),
        ("D", "power", ""),
        ("E", "minor", ""),
        ("F", "augmented", ""),
        ("G", "diminished", ""),
        ("A", "dominant", ""),
        ("B", "major", "<bass><bass-step>F</bass-step><bass-alter>1</bass-alter></bass>"),
        ("C", "major", "<inversion>1</inversion><bass><bass-step>E</bass-step></bass>"),
        ("D", "major", "<degree><degree-value>6</degree-value><degree-alter>0</degree-alter><degree-type>add</degree-type></degree>"),
        ("E", "major", "<degree><degree-value>3</degree-value><degree-alter>0</degree-alter><degree-type>subtract</degree-type></degree>"),
    ]
    words = "Here comes the music with all our lovely true chords".split()
    notes = []
    for (root, kind, extra), word in zip(chords, words):
        notes.append(
            f"<harmony><root><root-step>{root}</root-step></root><kind>{kind}</kind>{extra}</harmony>"
            f"<note><pitch><step>{root}</step><octave>4</octave></pitch><duration>1</duration>"
            f"<type>quarter</type><lyric number=\"1\"><syllabic>single</syllabic><text>{word}</text></lyric></note>"
        )
    attributes = (
        "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
        "<time><beats>5</beats><beat-type>4</beat-type></time>"
        "<clef><sign>G</sign><line>2</line></clef></attributes>"
    )
    measures = (
        f'<measure number="1">{attributes}{"".join(notes[:5])}</measure>'
        f'<measure number="2">{"".join(notes[5:])}</measure>'
    )
    return (
        '<score-partwise version="4.0"><work><work-title>Chord quality regression</work-title></work>'
        '<part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>'
        f'<part id="P1">{measures}</part></score-partwise>'
    )


def svg_labels(result):
    labels = []
    for item in result.content:
        if item.type != "resource":
            continue
        root = ElementTree.fromstring(base64.b64decode(item.resource.blob))
        for text in root.findall(".//{http://www.w3.org/2000/svg}text"):
            labels.append("".join(text.itertext()).strip())
    return labels


@unittest.skipUnless(shutil.which("lilypond") and shutil.which("musicxml2ly"), "LilyPond not installed")
class ChordEngravingTest(unittest.TestCase):
    def test_chord_names_and_lyrics(self):
        xml = chord_fixture()
        result = server.render_score(xml, "svg")
        labels = svg_labels(result)
        # A power chord and a major chord explicitly omitting its third
        # are the only two fifth-only chords. Neither normal major nor
        # minor, augmented or diminished triads should acquire a "5".
        self.assertEqual(labels.count("5"), 2, labels)
        self.assertIn("m", labels)
        self.assertIn("+", labels)
        self.assertIn("°", labels)
        self.assertIn("7", labels)
        self.assertIn("6", labels)
        self.assertEqual(labels.count("/"), 2, labels)
        for word in ("Here", "music", "lovely", "true", "chords"):
            self.assertIn(word, labels)
        # Verify a genuine editable MusicXML export keeps harmony kinds.
        output = server.export_score(xml, "musicxml").content[1].resource.blob
        root = ElementTree.fromstring(base64.b64decode(output))
        kinds = [node.text for node in root.findall(".//harmony/kind")]
        self.assertIn("major", kinds)
        self.assertIn("power", kinds)
        self.assertIn("minor", kinds)

    def test_transposed_major_and_power_engrave_differently(self):
        # Use a minimal independent fixture so transposition itself is tested
        # without unrelated music21 limitations around complex degrees.
        xml = chord_fixture()
        root = ElementTree.fromstring(xml)
        measure = root.find(".//measure")
        for item in list(measure)[5:]:
            measure.remove(item)
        part = root.find(".//part")
        part.remove(part.findall("measure")[1])
        measure.find("./attributes/time/beats").text = "2"
        transposed = server.transpose_score(ElementTree.tostring(root, encoding="unicode"), by_interval="M2")
        labels = svg_labels(server.render_score(transposed, "svg"))
        self.assertIn("D", labels)
        self.assertIn("E", labels)
        self.assertEqual(labels.count("5"), 1, labels)


if __name__ == "__main__":
    unittest.main()
