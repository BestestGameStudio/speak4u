import unittest
from unittest.mock import Mock

import numpy as np

from voiceu.dub_analysis import (
    _cluster, _refine_turn_boundaries, _round_nonoverlapping,
    _silence_chunk_boundaries, _transcribe_chunks, _turn_segments, _voice_feature,
)


class DubAnalysisTest(unittest.TestCase):
    def test_cosine_clustering_groups_repeated_voices_in_first_seen_order(self):
        first = np.array([1.0, 0.0])
        second = np.array([0.0, 1.0])
        features = [first, first * .99 + second * .01, second, first]
        features = [item / np.linalg.norm(item) for item in features]
        self.assertEqual(_cluster(features, speaker_count=2), [1, 1, 2, 1])

    def test_voice_feature_skips_silent_audio(self):
        feature = _voice_feature(np.zeros(32, dtype=np.float32), 16_000)
        self.assertIsNone(feature)

    def test_turn_split_discards_tiny_fragments_after_splitting(self):
        turns = _turn_segments([{
            "start": 0, "end": 3, "text": " Hello there. Bye now.",
            "words": [
                {"word": " Hello", "start": 0.1, "end": 0.5},
                {"word": " there.", "start": 0.55, "end": 0.9},
                {"word": " Bye", "start": 2, "end": 2.3},
                {"word": " now.", "start": 2.35, "end": 2.7},
            ],
        }])
        turns += _turn_segments([{"start": 3, "end": 3.1, "text": " fragment"}])
        self.assertEqual([turn["text"] for turn in turns], ["Hello there.", "Bye now."])

    def test_turn_split_keeps_fast_but_valid_speech(self):
        segment = {
            "start": 0, "end": 0.5, "text": "one two three four five six",
            "words": [
                {"word": f" {word}", "start": index * 0.05, "end": index * 0.05 + 0.03}
                for index, word in enumerate("one two three four five six".split())
            ],
        }
        self.assertEqual(len(_turn_segments([segment])), 1)

    def test_turn_split_discards_whisper_silence_hallucinations(self):
        segment = {"start": 0, "end": 0.8, "text": "some words", "no_speech_prob": 0.95}
        self.assertEqual(_turn_segments([segment]), [])

    def test_auto_clustering_finds_two_speakers_in_four_turns(self):
        a = np.array([1., 0., 0.])
        b = np.array([0., 1., 0.])
        self.assertEqual(_cluster([a, b, a, b]), [1, 2, 1, 2])

    def test_auto_clustering_keeps_four_similar_turns_as_one_speaker(self):
        base = np.array([1., 0., 0.])
        features = [base, base + [0., .01, 0.], base + [0., 0., .01], base]
        self.assertEqual(_cluster(features), [1, 1, 1, 1])

    def test_explicit_clustering_supports_three_speakers(self):
        features = [np.eye(3)[index] for index in [0, 1, 2, 0, 1, 2]]
        labels = _cluster(features, speaker_count=3)
        self.assertEqual(labels, [1, 2, 3, 1, 2, 3])

    def test_chunk_transcription_passes_prompt_and_offsets_words(self):
        whisper = Mock()
        whisper.transcribe.return_value = {"segments": [{
            "start": 0.2, "end": 0.8, "text": " Hello",
            "words": [{"start": 0.2, "end": 0.8, "word": " Hello"}],
        }]}
        result = _transcribe_chunks(np.ones(32_000), 16_000, whisper,
                                    initial_prompt="MABEL, Stripe", max_chunk_seconds=1)
        self.assertEqual(result[-1]["start"], 1.2)
        self.assertEqual(result[-1]["words"][0]["end"], 1.8)
        self.assertEqual(whisper.transcribe.call_args.kwargs["initial_prompt"], "MABEL, Stripe")

    def test_boundary_refinement_keeps_speech_and_rounding_removes_overlap(self):
        rate = 1000
        audio = np.zeros(2000, dtype=np.float32)
        audio[500:1000] = 0.2
        audio[1100:1500] = 0.2
        turns = _refine_turn_boundaries(audio, rate, [
            {"start": 0.55, "end": 0.9}, {"start": 1.2, "end": 1.4},
        ])
        rows = _round_nonoverlapping([dict(turn) for turn in turns], 2.0)
        self.assertLessEqual(rows[0]["start"], 0.55)
        self.assertGreaterEqual(rows[0]["end"], 0.9)
        self.assertLessEqual(rows[0]["end"], rows[1]["start"])
        self.assertEqual(rows[0]["start"], round(rows[0]["start"], 3))


if __name__ == "__main__":
    unittest.main()
