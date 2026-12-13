"""Build the example issue and check the result. Run: python -m unittest discover tests"""

import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build_epub  # noqa: E402


class ExampleIssue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name) / "issue.epub"
        build_epub.main([
            "--html", str(ROOT / "example" / "issue.html"),
            "--newsletter", "The Slow Letter", "--author", "Ana Example",
            "--title", "Reading Is a Place & Other Notes",
            "--date", "2026-01-04", "--lang", "en", "--ui-lang", "en", "--out", str(out),
        ])
        cls.book = zipfile.ZipFile(out)
        cls.text = cls.book.read("EPUB/text/content.xhtml").decode("utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.book.close()
        cls.tmp.cleanup()

    def test_every_page_is_valid_xml(self):
        for name in self.book.namelist():
            if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                ElementTree.fromstring(self.book.read(name))

    def test_email_leftovers_are_gone(self):
        for leftover in ("nsubscribe", "View this email", "Hidden preview", "You are receiving"):
            self.assertNotIn(leftover, self.text)

    def test_the_text_is_complete(self):
        for part in ("Every newsletter I love", "Attention is mostly", "I hope it finds you in a good chair"):
            self.assertIn(part, self.text)

    def test_subtitle_and_byline(self):
        self.assertIn("A short letter about paper, patience &amp; light", self.text)
        self.assertIn("Ana Example  ·  4 Jan 2026", self.text)

    def test_cover_fills_a_kindle_screen(self):
        cover = Image.open(io.BytesIO(self.book.read("EPUB/images/cover.jpg")))
        self.assertEqual(cover.size, (1860, 2480))


if __name__ == "__main__":
    unittest.main()
