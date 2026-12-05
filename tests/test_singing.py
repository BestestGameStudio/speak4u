import unittest

import numpy as np

from voiceu.singing import fit_phrase, fit_syllable, read_score
from voiceu.weight_features import InvalidAudio


class SingingTest(unittest.TestCase):
    def test_reads_syllables_and_rests_in_score_order(self):
        score = {
            "tempo": 110,
            "notes": [
                {"pitch": 60, "beats": 0.5, "lyric": " la "},
                {"pitch": None, "beats": 0.25},
                {"pitch": 71, "beats": 2, "lyric": "ah"},
            ],
        }
        tempo, notes = read_score(score)
        self.assertEqual(tempo, 110)
        self.assertEqual(
            [(note.pitch, note.beats, note.lyric) for note in notes],
            [(60, 0.5, "la"), (None, 0.25, ""), (71, 2, "ah")],
        )

    def test_rejects_invalid_scores(self):
        note = {"pitch": 60, "beats": 1, "lyric": "la"}
        invalid = [
            ({"tempo": 0, "notes": [note]}, "tempo"),
            ({"tempo": 120, "notes": []}, "between 1 and 32"),
            ({"tempo": 120, "notes": [note] * 33}, "between 1 and 32"),
            ({"tempo": 120, "notes": [{**note, "pitch": 72}]}, "C3 through B4"),
            ({"tempo": 120, "notes": [{**note, "beats": 0.1}]}, "note length"),
            ({"tempo": 120, "notes": [{**note, "lyric": "two words"}]}, "one short sung syllable"),
            ({"tempo": 120, "notes": [{**note, "pitch": None}]}, "at least one sung note"),
        ]
        for score, message in invalid:
            with self.subTest(score=score), self.assertRaisesRegex(ValueError, message):
                read_score(score)

    def test_reads_full_lyric_lines_with_independent_notes(self):
        score = {
            "tempo": 120,
            "phrases": [
                {"pitch": 60, "beats": 8, "lyric": "  Twinkle twinkle little star  "},
                {"pitch": 64, "beats": 4, "lyric": "How I wonder what you are"},
            ],
        }
        tempo, phrases = read_score(score)
        self.assertEqual(tempo, 120)
        self.assertEqual(
            [(phrase.pitch, phrase.beats, phrase.lyric) for phrase in phrases],
            [(60, 8, "Twinkle twinkle little star"), (64, 4, "How I wonder what you are")],
        )

    def test_rejects_invalid_phrases(self):
        phrase = {"pitch": 60, "beats": 8, "lyric": "Twinkle twinkle little star"}
        invalid = [
            [],
            [phrase] * 9,
            [{**phrase, "lyric": "  "}],
            [{**phrase, "lyric": "a" * 121}],
            [{**phrase, "pitch": None}],
            [{**phrase, "pitch": 47}],
            [{**phrase, "pitch": 72}],
            [{**phrase, "beats": 0.5}],
        ]
        for phrases in invalid:
            with self.subTest(phrases=phrases), self.assertRaises(ValueError):
                read_score({"tempo": 120, "phrases": phrases})
        with self.assertRaises(ValueError):
            read_score({"tempo": 120, "phrases": [phrase], "notes": []})

    def test_retunes_both_voiced_regions_and_keeps_the_consonant_and_pause(self):
        rate = 16_000
        time = np.arange(round(0.30 * rate)) / rate

        def vowel(frequency):
            phase = 2 * np.pi * frequency * time
            return np.hanning(time.size) * (0.45 * np.sin(phase) + 0.18 * np.sin(2 * phase))

        interlude = np.zeros(round(0.36 * rate))
        interlude[160:1760] = np.random.default_rng(1).normal(0, 0.025, 1600)
        consonant = interlude[480:1120]
        speech = np.concatenate((vowel(167), interlude, vowel(207)))
        original = speech.copy()
        frequency = 329.628
        length = round(1.5 * rate)

        phrase = fit_phrase(speech, rate, frequency, length)

        self.assertEqual(phrase.shape, (length,))
        self.assertTrue(np.isfinite(phrase).all())
        np.testing.assert_array_equal(speech, original)
        self.assertLess(np.max(np.abs(phrase[round(0.70 * rate):round(0.80 * rate)])), 0.002)
        # Find the noise cue between the vowels without assuming its new timestamp.
        gap = phrase[round(0.48 * rate):round(0.70 * rate)]
        centered = consonant - consonant.mean()
        offset = np.argmax(np.correlate(gap, centered, mode="valid"))
        rendered_consonant = gap[offset:offset + len(consonant)]
        self.assertGreater(np.corrcoef(consonant, rendered_consonant)[0, 1], 0.95)
        for start, stop in ((0.17, 0.40), (1.10, 1.33)):
            segment = phrase[round(start * rate):round(stop * rate)]
            self.assertGreater(np.sqrt(np.mean(segment**2)), 0.025)
            spectrum = np.abs(np.fft.rfft(segment * np.hanning(segment.size), n=65_536))
            spectrum[0] = 0
            measured = np.argmax(spectrum) * rate / 65_536
            self.assertAlmostEqual(measured, frequency, delta=2)

    def test_stretches_a_vowel_and_sustains_the_requested_pitch(self):
        rate = 16_000
        time = np.arange(round(rate * 0.21)) / rate
        phase = 2 * np.pi * 193 * time
        vowel = 0.04 + np.hanning(time.size) * (
            0.45 * np.sin(phase) + 0.24 * np.sin(2 * phase) + 0.12 * np.sin(3 * phase + 0.6)
        )
        original = vowel.copy()
        length = round(1.25 * rate)
        for frequency in (130.813, 261.626, 493.883):
            with self.subTest(frequency=frequency):
                note = fit_syllable(vowel, rate, frequency, length)
                self.assertEqual(note.shape, (length,))
                self.assertTrue(np.isfinite(note).all())
                for start, stop in ((0.2, 0.5), (0.75, 1.05)):
                    segment = note[round(start * rate):round(stop * rate)]
                    self.assertGreater(np.sqrt(np.mean(segment**2)), 0.025)
                    spectrum = np.abs(np.fft.rfft(segment * np.hanning(segment.size), n=65_536))
                    spectrum[0] = 0
                    measured = np.argmax(spectrum) * rate / 65_536
                    self.assertAlmostEqual(measured, frequency, delta=2)
        np.testing.assert_array_equal(vowel, original)

    def test_rejects_audio_without_a_sustained_vowel(self):
        with self.assertRaisesRegex(InvalidAudio, "No sustained vowel"):
            fit_syllable(np.zeros(16_000), 16_000, 261.626, 8_000)
