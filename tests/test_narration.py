import json
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

import numpy as np
import soundfile as sf

from voiceu.narration import render


class NarrationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.voice = self.root / "voice"
        self.voice.mkdir()
        self.load = Mock()
        self.speech = Mock(side_effect=self.write)

    def write(self, args, model):
        samples = np.sin(np.arange(8000) * 0.1) * 0.1
        sf.write(args.output, np.pad(samples, (8000, 8000)), 16000)

    def read(self, name, export=False, split=False):
        folder = self.root / name
        folder.mkdir()
        plan = folder / "sections.json"
        plan.write_text(json.dumps(dict(book="Book", sections=["Hello.", "", "Goodbye."],
                                        titles=["One", "Blank", "Three"])))
        args = SimpleNamespace(plan=plan, cache=self.cache, adapter=self.voice,
                               export=folder / "mp3" if export else None, split=split)
        render(args, self.load, self.speech, ("test", "qwen3_tts"))
        return folder

    def test_reuse_and_voice_change(self):
        first = self.read("first")
        self.assertLess(sf.info(first / "0.wav").duration, 0.9)
        self.read("second")
        self.load.assert_called_once()
        self.assertEqual(self.speech.call_count, 2)
        (self.voice / "speaker_tokens.json").write_text("[]")
        self.read("third")
        self.assertEqual(self.speech.call_count, 4)

    @skipUnless(which("ffmpeg"), "needs ffmpeg")
    def test_mp3_and_partial_export(self):
        one = self.read("one", export=True)
        split = self.read("split", export=True, split=True)
        tracks = sorted((split / "mp3").glob("*.mp3"))
        self.assertEqual(len(tracks), 2)
        self.assertAlmostEqual(sf.info(one / "mp3/Book.mp3").duration,
                               sum(sf.info(t).duration for t in tracks), places=2)
        (self.voice / "speaker_tokens.json").write_text("[]")
        def interrupt(args, model):
            if args.text == "Goodbye.":
                raise KeyboardInterrupt
            self.write(args, model)
        self.speech.side_effect = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.read("interrupted", export=True, split=True)
        self.assertEqual(len(list((self.root / "interrupted/mp3").glob("*.mp3"))), 1)


def load_test_voice(args, adapter):
    return True


def write_test_voice(args, model):
    import time
    if args.text == "First.":
        time.sleep(0.2)
    seconds = {"First.": 1, "Second.": 2, "Third.": 3}[args.text]
    sf.write(args.output, np.full(16000 * seconds, 0.1), 16000)


@skipUnless(which("ffmpeg"), "needs ffmpeg")
class ParallelExportTests(TestCase):
    def test_order_cache_and_repeated_passages(self):
        with TemporaryDirectory() as home:
            root = Path(home)
            cache = root / "cache"
            cache.mkdir()
            adapter = root / "voice"
            adapter.mkdir()
            texts = ["First.", "Second.", "First.", "Third.", "Second."]
            plan = root / "plan.json"
            plan.write_text(json.dumps(dict(book="Book", titles=texts, sections=texts)))
            args = SimpleNamespace(plan=plan, cache=cache, adapter=adapter, workers=2,
                                   export=root / "out", split=True)
            render(args, load_test_voice, write_test_voice, ("test", "spark"))
            tracks = sorted(args.export.glob("*.mp3"))
            self.assertEqual([round(sf.info(t).duration) for t in tracks], [1, 2, 1, 3, 2])
            self.assertEqual(len(list(cache.glob("*.wav"))), 3)
            self.assertTrue((root / "0.wav").samefile(root / "2.wav"))
