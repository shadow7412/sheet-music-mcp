"""Render instrument labels with the same engraver used in production."""
import base64
import html
import re
import shutil
import subprocess
import tempfile
import unittest
import unicodedata
from pathlib import Path
from xml.etree import ElementTree as ET

import server
from test_harmony import chord_fixture, svg_labels
from test_score import fixture


def xml(root):
    return ET.tostring(root, encoding="unicode")


def narrow(root):
    defaults = root.find("defaults")
    if defaults is None:
        defaults = ET.Element("defaults")
        root.insert(list(root).index(root.find("part-list")), defaults)
        scaling = ET.SubElement(defaults, "scaling")
        ET.SubElement(scaling, "millimeters").text = "7"
        ET.SubElement(scaling, "tenths").text = "40"
    layout = defaults.find("page-layout")
    if layout is not None:
        defaults.remove(layout)
    layout = ET.SubElement(defaults, "page-layout")
    ET.SubElement(layout, "page-height").text = "1697"
    ET.SubElement(layout, "page-width").text = "1200"
    margins = ET.SubElement(layout, "page-margins", type="both")
    for side, amount in (("left", "5"), ("right", "5"), ("top", "60"), ("bottom", "60")):
        ET.SubElement(margins, side + "-margin").text = amount


def pdf_chars(result):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "score.pdf"
        path.write_bytes(base64.b64decode(result.content[1].resource.blob))
        output = subprocess.check_output(
            ["gs", "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=txtwrite",
             "-dTextFormat=0", "-sOutputFile=-", str(path)]
        ).decode("utf-8")
    return [(tuple(map(float, bbox.split())), html.unescape(char))
            for bbox, char in re.findall(r'<char bbox="([^"]+)" c="([^"]*)"\s*/>', output)]


@unittest.skipUnless(all(shutil.which(cmd) for cmd in ("lilypond", "musicxml2ly", "gs")), "Engraver not installed")
class LabelLayoutTest(unittest.TestCase):
    def assert_pdf_names(self, root, *names):
        chars = pdf_chars(server.render_score(xml(root), "pdf"))
        text = unicodedata.normalize("NFKC", "".join(char for _, char in chars))
        for name in names:
            self.assertIn(name, text)
        for bbox, char in chars:
            self.assertGreaterEqual(min(bbox[0], bbox[2]), 0, (bbox, char))
            self.assertLessEqual(max(bbox[0], bbox[2]), 596, (bbox, char))

    def test_long_name_and_later_abbreviation(self):
        root = ET.fromstring(chord_fixture())
        part = root.find("./part-list/score-part")
        part.find("part-name").text = "Trumpet in Bb"
        ET.SubElement(part, "part-abbreviation").text = "Later system abbreviation"
        root.findall("./part/measure")[1].insert(0, ET.Element("print", {"new-system": "yes"}))
        narrow(root)
        self.assert_pdf_names(root, "Trumpet in Bb", "Later system abbreviation")
        labels = svg_labels(server.render_score(xml(root), "svg"))
        self.assertIn("Trumpet in Bb", labels)
        self.assertIn("Later system abbreviation", labels)

    def test_group_and_staff_names(self):
        root = ET.fromstring(fixture())
        parts = root.find("part-list")
        group = ET.Element("part-group", type="start", number="1")
        ET.SubElement(group, "group-name").text = "Full ensemble"
        ET.SubElement(group, "group-symbol").text = "brace"
        parts.insert(0, group)
        parts.append(ET.Element("part-group", type="stop", number="1"))
        for part, name in zip(parts.findall("score-part"), ("Trumpet in Bb", "Long second instrument name")):
            part.find("part-name").text = name
        narrow(root)
        self.assert_pdf_names(root, "Full ensemble", "Trumpet in Bb", "Long second instrument name")
        # Also verify the original ff-ligature label in the SVG, which
        # preserves text. Some Ghostscript versions map ff to U+00FB.
        parts.findall("score-part")[1].find("part-name").text = "Long second staff name"
        labels = svg_labels(server.render_score(xml(root), "svg"))
        self.assertIn("Long second staff name", labels)

    def test_imported_wider_system_indent(self):
        root = ET.fromstring(chord_fixture())
        narrow(root)
        layout = ET.SubElement(root.find("defaults"), "system-layout")
        margins = ET.SubElement(layout, "system-margins")
        ET.SubElement(margins, "left-margin").text = "300"
        ET.SubElement(margins, "right-margin").text = "0"
        result = server.render_score(xml(root), "svg")
        svg = ET.fromstring(base64.b64decode(result.content[1].resource.blob))
        # Staff lines begin after the imported 52.5 mm indentation.
        # SVG coordinates are in staff spaces; convert to physical mm.
        ns = "{http://www.w3.org/2000/svg}"
        starts = []
        for group in svg.iter(ns + "g"):
            for line in group.findall(ns + "line"):
                if abs(float(line.get("x2", 0)) - float(line.get("x1", 0))) > 20:
                    match = re.search(r"translate\(([-.0-9]+),", group.get("transform", ""))
                    if match:
                        starts.append(float(match[1]) + float(line.get("x1", 0)))
        self.assertTrue(starts)
        page_mm = float(svg.attrib["width"].removesuffix("mm"))
        units = float(svg.attrib["viewBox"].split()[2])
        self.assertGreaterEqual(min(starts) * page_mm / units, 52.5)

    def test_unfit_name_fails_instead_of_clipping(self):
        root = ET.fromstring(chord_fixture())
        root.find("./part-list/score-part/part-name").text = "Very wide label " * 30
        with self.assertRaisesRegex(ValueError, "leaves no room for music"):
            server.render_score(xml(root), "pdf")

    def test_long_unicode_label(self):
        root = ET.fromstring(chord_fixture())
        label = 'VERSE ONE — a long descriptive left-side label'
        root.find("./part-list/score-part/part-name").text = label
        narrow(root)
        self.assert_pdf_names(root, label)
