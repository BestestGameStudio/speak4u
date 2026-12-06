import json
import unittest
from pathlib import Path

import numpy as np

from voiceu.melody import finish_melody, fit_melody_line, read_melody


class MelodyTest(unittest.TestCase):
    def test_sustained_vowel_has_one_pitch_after_stretching(self):
        rate = 16_000
        time = np.arange(rate) / rate
        wave = 0.35 * np.sin(2 * np.pi * 149 * time)
        rendered = fit_melody_line(wave, rate, [0, len(wave)], [0, 24_000], (55,))
        middle = rendered[5_000:19_000]
        spectrum = np.abs(np.fft.rfft(middle * np.hanning(len(middle))))
        hz = np.fft.rfftfreq(len(middle), 1 / rate)
        lead = spectrum[(hz > 193) & (hz < 199)].max()
        lower = spectrum[(hz > 85) & (hz < 115)].max()
        self.assertGreater(lead, 30 * lower)

    def test_finishing_reduces_a_loud_burst_without_ducking_the_whole_take(self):
        from scipy.signal import resample_poly

        rate = 16_000
        time = np.arange(rate) / rate
        voice = 0.09 * np.sin(2 * np.pi * 196 * time)
        burst = slice(8_000, 8_320)
        voice[burst] += 0.74 * np.hanning(320) * np.sin(2 * np.pi * 4300 * time[burst])

        result = finish_melody(voice, rate)

        self.assertLess(np.abs(resample_poly(result, 4, 1)).max(), 0.63)
        self.assertLess(np.linalg.norm(result[burst]), 0.65 * np.linalg.norm(voice[burst]))
        np.testing.assert_allclose(result[1_000:3_000], voice[1_000:3_000], atol=0.001)

    def test_twinkle_score_preserves_melody_and_rhythm_when_transposed(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "twinkle-mitra.json"
        score = json.loads(path.read_text(encoding="utf-8"))
        tempo, original = read_melody(score)
        lower_tempo, lower = read_melody(score, transpose=-12)

        self.assertEqual((tempo, lower_tempo), (110, 110))
        self.assertEqual(len(original), 6)
        self.assertEqual(sum(len(line.pitches) for line in original), 42)
        self.assertEqual(original[0].pitches, (60, 60, 67, 67, 69, 69, 67))
        self.assertEqual(original[1].pitches, (65, 65, 64, 64, 62, 62, 60))
        self.assertEqual(original[2].pitches, (67, 67, 65, 65, 64, 64, 62))
        self.assertEqual(original[3].pitches, original[2].pitches)
        self.assertEqual(original[4:], original[:2])
        for written, transposed in zip(original, lower):
            self.assertEqual(transposed.pitches, tuple(pitch - 12 for pitch in written.pitches))
            self.assertEqual(transposed.syllables, written.syllables)
            self.assertEqual(transposed.beats, (1, 1, 1, 1, 1, 1, 2))

    def test_rejects_notes_that_do_not_match_syllables(self):
        score = {
            "tempo": 100,
            "melody": [{
                "lyric": "Twinkle star",
                "syllables": [2, 1],
                "notes": [{"pitch": 60, "beats": 1}] * 2,
            }],
        }
        with self.assertRaisesRegex(ValueError, "one note per syllable"):
            read_melody(score)

    def test_retunes_connected_vowels_and_preserves_consonant(self):
        rate = 16_000
        time = np.arange(round(0.25 * rate)) / rate

        def vowel(frequency):
            phase = 2 * np.pi * frequency * time
            return np.hanning(time.size) * (0.45 * np.sin(phase) + 0.12 * np.sin(2 * phase))

        gap = np.zeros(round(0.12 * rate))
        consonant = np.random.default_rng(78).normal(0, 0.025, 520)
        gap[500:1020] = consonant
        speech = np.concatenate((vowel(163), gap, vowel(191)))
        unchanged = speech.copy()
        source_edges = np.array([0, len(time) + len(gap) // 2, len(speech)])
        target_edges = np.array([0, round(0.45 * rate), rate])

        rendered = fit_melody_line(speech, rate, source_edges, target_edges, (60, 67))

        self.assertEqual(rendered.shape, (rate,))
        self.assertTrue(np.isfinite(rendered).all())
        np.testing.assert_array_equal(speech, unchanged)
        for start, stop, frequency in [(0.10, 0.31, 261.626), (0.60, 0.83, 391.995)]:
            segment = rendered[round(start * rate):round(stop * rate)]
            self.assertGreater(np.sqrt(np.mean(segment**2)), 0.02)
            spectrum = np.abs(np.fft.rfft(segment * np.hanning(segment.size), n=65_536))
            observed = np.argmax(spectrum) * rate / 65_536
            self.assertAlmostEqual(observed, frequency, delta=4)
        around_boundary = rendered[round(0.34 * rate):round(0.56 * rate)]
        offset = np.argmax(np.correlate(around_boundary, consonant - consonant.mean(), mode="valid"))
        retained = around_boundary[offset:offset + len(consonant)]
        self.assertGreater(np.corrcoef(consonant, retained)[0, 1], 0.90)
