"""Exercise font selection through actual engraving, including MusicXML roundtrips."""
import asyncio
import base64
import os
import re
import shutil
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import server
from test_harmony import chord_fixture
from test_score import fixture


def svg_family(result, label):
    for item in result.content:
        if item.type != "resource":
            continue
        page = ElementTree.fromstring(base64.b64decode(item.resource.blob))
        for text in page.findall(".//{http://www.w3.org/2000/svg}text"):
            if "".join(text.itertext()).strip() == label:
                return text.attrib["font-family"]
    raise AssertionError(f"Missing engraved label: {label}")


@unittest.skipUnless(shutil.which("lilypond") and shutil.which("musicxml2ly"), "LilyPond not installed")
class FontTest(unittest.TestCase):
    def setUp(self):
        # Export through music21 to exercise the global staff size generated
        # by musicxml2ly (which used to reset the chosen font).
        self.xml = server.to_xml(server.parse_score(chord_fixture()))

    def test_text_default_and_explicit_profiles(self):
        for profile, roman, sans in (
            ("default", "DejaVu Serif", "DejaVu Serif"),
            ("serif", "DejaVu Serif", "DejaVu Serif"),
            ("sans", "Liberation Sans", "Liberation Sans"),
            ("classic", "C059", "Nimbus Sans"),
        ):
            with self.subTest(profile=profile):
                result = server.render_score(self.xml, "svg", profile, "emmentaler")
                self.assertEqual(svg_family(result, "Here"), roman)
                self.assertEqual(svg_family(result, "C"), sans)

    def test_configured_notation_font_and_actual_pdf(self):
        expected = os.environ.get("SCORE_MUSIC_FONT", "profondo")
        async def render():
            return await server.mcp.call_tool("render_score", {"musicxml": self.xml, "format": "pdf"})
        result = asyncio.run(render())
        self.assertFalse(result.isError)
        pdf = base64.b64decode(result.content[1].resource.blob)
        # PDF font dictionaries expose the PostScript names even though the
        # actual font data is subsetted. This verifies that the font was used.
        self.assertRegex(pdf, re.compile(rb"/BaseFont\s*/[A-Z]+\+" + expected.encode() + rb"-\d+", re.I))
        self.assertRegex(pdf, rb"/BaseFont\s*/[A-Z]+\+DejaVuSerif")
        if expected == "profondo":
            self.assertNotRegex(pdf, re.compile(rb"/BaseFont\s*/[A-Z]+\+emmentaler-\d+", re.I))
        svg = server.render_score(self.xml, "svg")
        self.assertEqual(svg_family(svg, "Here"), "DejaVu Serif")
        self.assertEqual(svg_family(svg, "C"), "DejaVu Serif")
        png = server.render_score(self.xml, "png")
        self.assertTrue(base64.b64decode(png.content[1].data).startswith(b"\x89PNG"))

    def test_explicit_emmentaler_overrides_default(self):
        result = server.render_score(self.xml, "pdf", music_font="emmentaler")
        pdf = base64.b64decode(result.content[1].resource.blob)
        self.assertRegex(pdf, re.compile(rb"/BaseFont\s*/[A-Z]+\+emmentaler-\d+", re.I))
        self.assertNotRegex(pdf, re.compile(rb"/BaseFont\s*/[A-Z]+\+profondo-\d+", re.I))

    def test_matching_brace_family(self):
        # Group the existing two-part score without changing its music.
        root = ElementTree.fromstring(fixture())
        part_list = root.find("part-list")
        start = ElementTree.Element("part-group", {"type": "start", "number": "1"})
        ElementTree.SubElement(start, "group-symbol").text = "brace"
        ElementTree.SubElement(start, "group-barline").text = "yes"
        part_list.insert(0, start)
        part_list.append(ElementTree.Element("part-group", {"type": "stop", "number": "1"}))
        result = server.render_score(ElementTree.tostring(root, encoding="unicode"), "pdf")
        pdf = base64.b64decode(result.content[1].resource.blob)
        expected = os.environ.get("SCORE_MUSIC_FONT", "profondo")
        self.assertRegex(pdf, re.compile(rb"/BaseFont\s*/[A-Z]+\+" + expected.encode() + rb"-brace", re.I))

    def test_invalid_operator_configuration(self):
        with patch.dict(os.environ, {"SCORE_MUSIC_FONT": 'bad"font'}):
            with self.assertRaisesRegex(ValueError, "Unsupported notation font"):
                server.render_score(self.xml)
