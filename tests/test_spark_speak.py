from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import soundfile as sf

from voiceu.cli import SparkTokenLimitError, _write_speech


class SparkSpeakTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "output.wav"
        self.layer = SimpleNamespace(lora_a=object(), scale=1.0)
        self.spark = SimpleNamespace(sample_rate=16000, model=SimpleNamespace(
            named_modules=lambda: [("layer", self.layer)]))
        self.text = "Can you send me 600 dollars?"

    @patch("voiceu.cli._generate_segment")
    def test_speak_recovers_only_failed_phrase_and_keeps_voice(self, generate):
        calls = []
        tokens = list(range(32))

        def segment(model, text, speaker, limit, voice, prefix=None):
            calls.append((text, self.layer.scale))
            self.assertEqual(limit, 400)
            if len(calls) > 1:
                self.assertEqual(voice, tokens)
            if text == self.text:
                raise SparkTokenLimitError("limit")
            return np.full(1600, 0.1), tokens

        generate.side_effect = segment
        _write_speech(self.spark, f"Hello.\n\n{self.text}\n\nThanks.", self.output,
                      max_tokens=400, speak_mode=True)
        self.assertEqual(calls, [("Hello.", 1), (self.text, 1), (self.text, .55),
                                 ("Can you send,", .55), ("me 600 dollars?", .55), ("Thanks.", 1)])
        self.assertGreater(sf.info(self.output).frames, 4 * 1600)

    @patch("voiceu.cli._generate_segment", side_effect=SparkTokenLimitError("limit"))
    def test_exhausted_recovery_restores_voice_without_writing_partial_audio(self, generate):
        with self.assertRaises(SparkTokenLimitError):
            _write_speech(self.spark, self.text, self.output, speak_mode=True)
        self.assertEqual(generate.call_count, 3)
        self.assertEqual(self.layer.scale, 1)
        self.assertFalse(self.output.exists())

    @patch("voiceu.cli._generate_segment", side_effect=SparkTokenLimitError("limit"))
    def test_dub_keeps_its_own_retry_policy(self, generate):
        with self.assertRaises(SparkTokenLimitError):
            _write_speech(self.spark, self.text, self.output)
        generate.assert_called_once()
