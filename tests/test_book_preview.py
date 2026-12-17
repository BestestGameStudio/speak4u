from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile

import pymupdf

from voiceu.book_preview import BookPreview
from voiceu.narration import passage_ranges
from voiceu.spark_reading import spark_passages


def illustration():
    image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 240, 90), False)
    image.set_rect(image.irect, (33, 122, 184))
    image.set_rect((80, 10, 130, 60), (255, 190, 80))
    return image.tobytes("png")


def illustrated_epub():
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", """<container version="1.0"
          xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
          <rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles>
          </container>""")
        archive.writestr("book.opf", """<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
          <metadata/><manifest>
          <item id="page" href="story.xhtml" media-type="application/xhtml+xml"/>
          <item id="image" href="art.png" media-type="image/png"/>
          </manifest><spine><itemref idref="page"/></spine></package>""")
        archive.writestr("story.xhtml", """<html xmlns="http://www.w3.org/1999/xhtml">
          <head><title>A day outside</title></head><body><h1>Morning</h1>
          <img src="art.png" alt="An illustration"/>
          <p>The sun came out above the water.</p><p>We went down to the shore.</p>
          </body></html>""")
        archive.writestr("art.png", illustration())
    return stream.getvalue()


def illustrated_pdf():
    with pymupdf.open() as doc:
        cover = doc.new_page(width=360, height=480)
        cover.insert_image((60, 80, 300, 170), stream=illustration())
        page = doc.new_page(width=360, height=480)
        page.insert_text((40, 60), "Morning", fontsize=24)
        page.insert_image((60, 80, 300, 170), stream=illustration())
        page.insert_text((40, 210), "The sun came out above the water.", fontsize=15)
        page.insert_text((40, 250), "We went down to the shore.", fontsize=15)
        page = doc.new_page(width=360, height=480)
        page.insert_text((40, 60), "The end.", fontsize=18)
        page.set_rotation(90)
        return doc.tobytes()


class BookPreviewTests(TestCase):
    def setUp(self):
        self.preview = BookPreview()
        self.addCleanup(self.preview.worker.shutdown)

    def test_image_only_cover_and_rotated_text(self):
        book = self.preview.open(illustrated_pdf())
        cover, story, rotated = book["pages"]
        self.assertEqual(cover["text"], "")
        self.assertTrue(self.preview.render(book["id"], 0).startswith(b"\x89PNG"))
        self.assertEqual(len(story["boxes"]), len(story["text"].split()))
        self.assertGreater(rotated["boxes"][0][0], 400)
        with self.assertRaises(ValueError):
            self.preview.render(book["id"], -1)

    def test_epub_art_and_text_share_layout(self):
        book = self.preview.open(illustrated_epub())
        page = book["pages"][0]
        self.assertIn("Morning", page["text"])
        self.assertEqual(len(page["boxes"]), len(page["text"].split()))
        image = pymupdf.Pixmap(self.preview.render(book["id"], 0))
        self.assertIn(bytes((33, 122, 184)), image.samples)

    def test_spans_follow_source_words_through_normalization(self):
        sections = ["Morning\n\nThe well-\nknown coﬀee.\n\nLast line.", "", "Another page."]
        parts = list(spark_passages(sections, pdf=True, split=True))
        self.assertEqual(list(passage_ranges(sections, parts)), [(0, 5), (5, 7), (0, 2)])
