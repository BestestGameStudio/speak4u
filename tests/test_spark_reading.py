from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
import soundfile as sf

from voiceu.narration import _pace
from voiceu.spark_reading import spark_passages


def plan(*pages, pdf=True, split=False):
    return list(spark_passages(pages, pdf=pdf, split=split))


class SparkReadingTests(TestCase):
    def test_page_continuation(self):
        self.assertEqual(plan("We reached", "the station. Then we left."), [
            (0, "We reached the station.", "sentence"), (1, "Then we left.", "sentence")])
        self.assertEqual(plan("We reached", "the", "station.")[0][1], "We reached the station.")
        self.assertEqual(plan("We reached")[0][1], "We reached")

    def test_preserve_boundaries(self):
        for settings in (dict(split=True), dict(pdf=False)):
            self.assertEqual(len(plan("We reached", "the station.", **settings)), 2)
        for pages in [("All done.", "next page."), ("Unfinished", "", "new page"),
                      ("Introduction", "CHAPTER ONE")]:
            self.assertEqual(len(plan(*pages)), 2)

    def test_cleanup(self):
        self.assertEqual(plan("The coﬀee was ﬁne. Con\u00ad\ntinue the well-\nknown story.")[0][1],
                         "The coffee was fine. Continue the well-known story.")

    def test_balances_sentences_without_stranding_a_fragment(self):
        sentences = ["One " * n + "end." for n in (17, 13, 4)]
        text = " ".join(sentences)
        phrases = plan(text)
        self.assertEqual([len(p[1].split()) for p in phrases], [18, 19])
        self.assertEqual(" ".join(p[1] for p in phrases), text)

    def test_long_clause_and_paragraph(self):
        text = " ".join(["one"] * 20 + ["two,"] + ["three"] * 20) + ".\n\nNext thought."
        self.assertEqual([b for _, _, b in plan(text)], ["clause", "paragraph", "sentence"])

    def test_natural_tail_within_limits(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "clip.wav"
            def duration(boundary, silence):
                sf.write(path, np.pad(np.full(16000, 0.1), (0, silence)), 16000)
                _pace(path, "Test.", boundary)
                return sf.info(path).duration
            self.assertEqual(duration("sentence", 4000), 1.25)
            self.assertEqual(duration("sentence", 0), 1.16)
            self.assertEqual(duration("clause", 8000), 1.16)
            self.assertEqual(duration("paragraph", 0), 1.30)
