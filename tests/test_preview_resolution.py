"""The MCP widget receives real high-resolution images, not scaled pixels."""
import base64
import os
import shutil
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from PIL import Image
from io import BytesIO

import server
from test_harmony import chord_fixture, svg_labels


def decode_image(encoded):
    return Image.open(BytesIO(base64.b64decode(encoded)))


@unittest.skipUnless(shutil.which("lilypond") and shutil.which("musicxml2ly"), "LilyPond not installed")
class PreviewResolutionTest(unittest.TestCase):
    def test_density_for_png_download_and_vector_previews(self):
        root = ElementTree.fromstring(chord_fixture())
        root.find("./part-list/score-part/part-name").text = "Trumpet in Bb"
        ElementTree.SubElement(root.find("./part-list/score-part"), "part-abbreviation").text = "Tpt"
        root.findall("./part/measure")[1].insert(0, ElementTree.Element("print", {"new-system": "yes"}))
        xml = ElementTree.tostring(root, encoding="unicode")
        with patch.dict(os.environ, {"SCORE_PNG_DPI": "101"}):
            old = server.render_score(xml, "png")
        old_size = decode_image(old.content[1].data).size
        with patch.dict(os.environ, {"SCORE_PNG_DPI": "240"}):
            for format in ("png", "pdf", "svg"):
                with self.subTest(format=format):
                    result = server.render_score(xml, format)
                    widget = result.meta["scorePreview"]
                    previews = widget["pages"] or widget["files"]
                    self.assertEqual(len(previews), result.structuredContent["pageCount"])
                    for page in previews:
                        image = decode_image(page["data"])
                        self.assertEqual(image.format, "PNG")
                        self.assertEqual(image.size, tuple(round(x * 240 / 101) for x in old_size))
                        self.assertTrue(all(abs(value - 240) < 1 for value in image.info["dpi"]))
                        image.verify()
                    if format == "png":
                        self.assertEqual(result.content[1].data, widget["files"][0]["data"])
                    elif format == "pdf":
                        self.assertTrue(base64.b64decode(result.content[1].resource.blob).startswith(b"%PDF"))
                    else:
                        self.assertIn("Trumpet in Bb", svg_labels(result))
                        self.assertIn("Tpt", svg_labels(result))
                    if format != "png":
                        self.assertEqual(result.content[1].resource.blob, widget["files"][0]["data"])

    def test_default_and_invalid_operator_dpi(self):
        with patch.dict(os.environ):
            os.environ.pop("SCORE_PNG_DPI", None)
            self.assertEqual(server._png_resolution(), "-dresolution=240")
        for invalid in ("0", "-1", "abc", "1.5"):
            with self.subTest(invalid=invalid), patch.dict(os.environ, {"SCORE_PNG_DPI": invalid}):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    server._png_resolution()
