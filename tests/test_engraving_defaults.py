"""Default engraving changes should leave authored credits and sizing intact."""
import asyncio
import base64
import shutil
import unittest
import re
from collections import Counter
from io import BytesIO
from xml.etree import ElementTree as ET

from PIL import Image
from fontTools.pens.boundsPen import BoundsPen
from fontTools.svgLib.path import parse_path

import server
from test_harmony import chord_fixture, svg_labels
from test_layout import pdf_chars


def labelled_fixture():
    root = ET.fromstring(chord_fixture())
    part = root.find("./part-list/score-part")
    part.find("part-name").text = "Trumpet in Bb"
    ET.SubElement(part, "part-abbreviation").text = "Tpt"
    root.findall("./part/measure")[1].insert(0, ET.Element("print", {"new-system": "yes"}))
    identification = ET.Element("identification")
    ET.SubElement(identification, "creator", type="composer").text = "Test composer"
    ET.SubElement(identification, "rights").text = "Copyright test notice"
    root.insert(list(root).index(root.find("part-list")), identification)
    return root


def physical_text_sizes(result):
    """Measure SVG text in physical mm rather than in staff-space units."""
    page = ET.fromstring(base64.b64decode(result.content[1].resource.blob))
    width_mm = float(page.attrib["width"].removesuffix("mm"))
    staff_space_mm = width_mm / float(page.attrib["viewBox"].split()[2])
    sizes = {}
    for text in page.iter("{http://www.w3.org/2000/svg}text"):
        sizes["".join(text.itertext()).strip()] = float(text.attrib["font-size"]) * staff_space_mm
    return page, staff_space_mm, sizes


def notehead_width(page, staff_space):
    # The existing fixture has ten identical quarter-note heads. The most
    # frequent path in its SVG is the notehead, not a chord/lyric text or line.
    paths = [(item.get("d"), item.get("transform")) for item in
             page.iter("{http://www.w3.org/2000/svg}path") if item.get("transform", "").startswith("scale(")]
    ((data, transform), count), = Counter(paths).most_common(1)
    if count != 10:
        raise AssertionError(f"Expected ten repeated noteheads, found {count}")
    pen = BoundsPen(None)
    parse_path(data, pen)
    scale = float(re.search(r"scale\(([-.0-9]+),", transform)[1])
    return (pen.bounds[2] - pen.bounds[0]) * scale * staff_space


@unittest.skipUnless(shutil.which("lilypond") and shutil.which("musicxml2ly"), "LilyPond not installed")
class EngravingDefaultsTest(unittest.TestCase):
    def test_default_and_authored_sizing(self):
        root = labelled_fixture()
        variants = []
        for scale_mm in (None, "7", "6.3"):
            if scale_mm is not None:
                defaults = root.find("defaults")
                if defaults is None:
                    defaults = ET.Element("defaults")
                    root.insert(list(root).index(root.find("part-list")), defaults)
                    scaling = ET.SubElement(defaults, "scaling")
                    ET.SubElement(scaling, "millimeters")
                    ET.SubElement(scaling, "tenths").text = "40"
                defaults.find("scaling/millimeters").text = scale_mm
            result = server.render_score(ET.tostring(root, encoding="unicode"), "svg")
            self.assertEqual(result.structuredContent["pageCount"], 1)
            page, staff_space, sizes = physical_text_sizes(result)
            self.assertEqual(page.attrib["width"], "210.00mm")
            self.assertEqual(page.attrib["height"], "297.00mm")
            labels = svg_labels(result)
            for label in ("Trumpet in Bb", "Tpt", "Copyright test notice", "Test composer", "Here", "C"):
                self.assertIn(label, labels)
            self.assertFalse(any("Music engraving by LilyPond" in label for label in labels))
            variants.append((staff_space, sizes))
        # Both conventional 7mm/40 and implicit defaults are now 24pt.
        # Explicit 6.3mm/40 is 18pt; its source text scale remains 18pt-equivalent.
        implicit, standard, custom = variants
        self.assertAlmostEqual(implicit[0], standard[0], places=4)
        self.assertAlmostEqual(standard[0] / custom[0], 24 / 18, places=3)
        self.assertAlmostEqual(standard[0], 24 * 25.4 / 72.27 / 4, places=2)
        for label in ("Trumpet in Bb", "Tpt", "Here", "C"):
            self.assertAlmostEqual(implicit[1][label], standard[1][label], places=3)
            self.assertAlmostEqual(standard[1][label] / custom[1][label], 20 / 18, places=3)

    def test_explicit_staff_size_overrides_authoring_through_mcp(self):
        root = labelled_fixture()
        defaults = ET.Element("defaults")
        root.insert(list(root).index(root.find("part-list")), defaults)
        scaling = ET.SubElement(defaults, "scaling")
        ET.SubElement(scaling, "millimeters").text = "6.3"
        ET.SubElement(scaling, "tenths").text = "40"
        xml = ET.tostring(root, encoding="unicode")

        async def render(size):
            tool = next(t for t in await server.mcp.list_tools() if t.name == "render_score")
            self.assertIn("staff_size", tool.inputSchema["properties"])
            self.assertNotIn("staff_size", tool.inputSchema.get("required", []))
            return await server.mcp.call_tool("render_score", {
                "musicxml": xml, "format": "svg", "staff_size": size
            })

        twenty = asyncio.run(render(20))
        twenty_four = asyncio.run(render(24))
        a_page, a_staff, a_text = physical_text_sizes(twenty)
        b_page, b_staff, b_text = physical_text_sizes(twenty_four)
        self.assertEqual((a_page.attrib["width"], a_page.attrib["height"]),
                         (b_page.attrib["width"], b_page.attrib["height"]))
        self.assertAlmostEqual(a_staff, 20 * 25.4 / 72.27 / 4, places=2)
        self.assertAlmostEqual(b_staff / a_staff, 1.2, places=3)
        # Optical glyph designs vary slightly with size; noteheads must
        # actually increase along with staff spacing, not remain at 20pt.
        self.assertAlmostEqual(notehead_width(b_page, b_staff) / notehead_width(a_page, a_staff), 1.2, delta=0.08)
        for label in ("Trumpet in Bb", "Tpt", "Here", "C"):
            self.assertAlmostEqual(b_text[label] / a_text[label], 1.0, places=3)

    def test_explicit_size_pdf_and_png(self):
        xml = ET.tostring(labelled_fixture(), encoding="unicode")
        for format in ("pdf", "png"):
            with self.subTest(format=format):
                result = server.render_score(xml, format, staff_size=20)
                self.assertEqual(result.structuredContent["pageCount"], 1)
                payload = result.meta["scorePreview"]
                preview = (payload["pages"] or payload["files"])[0]
                image = Image.open(BytesIO(base64.b64decode(preview["data"])))
                self.assertEqual(image.size, (1984, 2806))
                image.verify()
                if format == "pdf":
                    pdf = base64.b64decode(result.content[1].resource.blob)
                    self.assertRegex(pdf, rb"/BaseFont\s*/[A-Z]+\+profondo-20")
                    self.assertRegex(pdf, rb"/BaseFont\s*/[A-Z]+\+DejaVuSerif")

    def test_invalid_and_physically_impossible_size(self):
        xml = ET.tostring(labelled_fixture(), encoding="unicode")
        for invalid in (-1, 0, float("inf"), float("nan")):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "finite positive"):
                server.render_score(xml, staff_size=invalid)
        with self.assertRaisesRegex(ValueError, "leaves no room for music on the page"):
            server.render_score(xml, staff_size=100000)

    @unittest.skipUnless(shutil.which("gs"), "Ghostscript not installed")
    def test_pdf_rights_and_no_engine_tagline(self):
        root = labelled_fixture()
        result = server.render_score(ET.tostring(root, encoding="unicode"), "pdf")
        chars = pdf_chars(result)
        text = "".join(char for _, char in chars)
        self.assertIn("Copyright test notice", text)
        self.assertIn("Test composer", text)
        self.assertNotIn("Music engraving by LilyPond", text)
        self.assertNotIn("www.lilypond.org", text)
        self.assertIn("Trumpet in Bb", text)
        self.assertIn("Tpt", text)
        for bbox, _ in chars:
            self.assertGreaterEqual(min(bbox[0], bbox[2]), 0)
            self.assertLessEqual(max(bbox[0], bbox[2]), 596)
