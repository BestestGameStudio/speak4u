import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from voiceu.lyric_alignment import align_syllables
from voiceu.weight_features import InvalidAudio


class LyricAlignmentTest(unittest.TestCase):
    def test_aligns_the_supplied_line_at_the_source_sample_rate(self):
        rate = 12_000
        lyric = "Twinkle, twinkle!"
        audio = np.zeros(rate)
        for start, stop in [(0.05, 0.17), (0.25, 0.43), (0.55, 0.67), (0.75, 0.93)]:
            indices = np.arange(round(start * rate), round(stop * rate))
            audio[indices] = 0.2 * np.sin(indices * (2 * np.pi * 190 / rate))
        timings = [
            SimpleNamespace(word=" Twinkle,", start=0.03, end=0.45),
            SimpleNamespace(word=" twinkle!", start=0.55, end=0.96),
        ]
        with patch("voiceu.lyric_alignment.lyric_word_timings", return_value=timings) as align:
            boundaries = align_syllables(audio, rate, lyric, [2, 2], "/cached-whisper")

        align.assert_called_once()
        aligned_audio, aligned_lyric, aligned_model = align.call_args.args
        self.assertEqual(aligned_lyric, lyric)
        self.assertEqual(aligned_model, "/cached-whisper")
        self.assertEqual(aligned_audio.shape, (16_000,))
        self.assertEqual(boundaries.shape, (5,))
        self.assertEqual((boundaries[0], boundaries[-1]), (0, len(audio)))
        self.assertTrue(np.all(np.diff(boundaries) > 0))
        np.testing.assert_allclose(boundaries[1:-1] / rate, [0.22, 0.50, 0.75], atol=0.04)

    def test_reports_unusable_word_timings_as_alignment_failure(self):
        audio = np.full(16_000, 0.1)
        timings = [
            SimpleNamespace(word=" star,", start=0.0, end=0.0),
            SimpleNamespace(word=" shine!", start=0.0, end=0.0),
        ]
        with patch("voiceu.lyric_alignment.lyric_word_timings", return_value=timings):
            with self.assertRaisesRegex(InvalidAudio, "[Aa]lign|timestamp|timing"):
                align_syllables(audio, 16_000, "Star, shine!", [1, 1], "/cached-whisper")

    def test_rejects_missing_lyrics_in_the_timing_result(self):
        audio = np.full(16_000, 0.1)
        timing = SimpleNamespace(word=" Star,", start=0.1, end=0.4)
        with patch("voiceu.lyric_alignment.lyric_word_timings", return_value=[timing]):
            with self.assertRaisesRegex(InvalidAudio, "written lyrics"):
                align_syllables(audio, 16_000, "Star, shine!", [1, 1], "/cached-whisper")
