import json
import unittest

import numpy as np

from voiceu.weight_analysis import fit, trial_plan, validate
from voiceu.weight_features import SCALES, measure
from voiceu.weight_model import coordinates


class WeightSpaceTest(unittest.TestCase):
    def test_shape_of_rank_and_layer_probe_design(self):
        modules = {
            f"model.layers.{layer}.{projection}": {
                "layer": layer, "projection": projection, "lora_b": [16, 10],
            }
            for layer in range(24)
            for projection in ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj")
        }
        axes = coordinates(modules)
        self.assertEqual(len(axes), 29)
        names = [axis["id"] for axis in axes]
        self.assertIn("late.v_proj", names)
        self.assertIn("rank.14-vs-15", names)
        self.assertEqual(len(trial_plan(len(axes), 0.75, 123)) * 2, 70)

    def test_mixture_outcomes_do_not_change_fit(self):
        probes = trial_plan(3, 0.75, 123)
        axes = [{"id": label} for label in ("q", "k", "v")]

        def observations(mixture_multiplier):
            pairs = []
            for probe in probes:
                for _ in range(2):
                    pitch = np.dot(probe["weights"], [2, 0, 0])
                    if probe["kind"] == "mixture":
                        pitch *= mixture_multiplier
                    plus = dict.fromkeys(SCALES, 0)
                    plus["pitch_st"] = float(pitch)
                    pairs.append(({"delta": plus}, {"delta": {k: -v for k, v in plus.items()}}))
            return pairs

        first = fit(probes, observations(1), axes, 0.75, 0.1, 2.0)
        other = fit(probes, observations(-1), axes, 0.75, 0.1, 2.0)
        self.assertEqual(first["directions"], other["directions"])
        self.assertEqual(first["axis_effects"]["pitch_st"][0]["coordinate"], "q")
        test = first["mixture_test"]["pitch_st"]
        self.assertEqual(test["test_pairs"], 6)
        self.assertLess(test["rmse"], test["zero_change_rmse"])
        self.assertGreater(other["mixture_test"]["pitch_st"]["rmse"], test["zero_change_rmse"])

    def test_validation_rejects_speaker_drift(self):
        plus, minus = (dict.fromkeys(SCALES, 0.0) for _ in range(2))
        plus["pitch_st"], minus["pitch_st"] = np.float64(2), np.float64(-2)
        base = {"repeat_delta": dict.fromkeys(SCALES, 0.0)}

        def result():
            pairs = [("new-prompt", dose, {"delta": plus}, {"delta": minus}) for dose in (0.5, 1)]
            return validate("pitch_st", pairs, [base, base])

        self.assertTrue(json.loads(json.dumps(result()))["passes_acoustic_screen"])
        plus["centroid_hz"] = None
        self.assertFalse(result()["passes_acoustic_screen"])
        plus["centroid_hz"] = 0
        minus["speaker_cosine"] = -0.08
        self.assertFalse(result()["passes_acoustic_screen"])

    def test_pitch_only_fit_proposes_direction_without_collateral_features(self):
        probes = trial_plan(3, 0.75, 123)
        axes = [{"id": label} for label in ("q", "k", "v")]
        scales = {"pitch_st": 1.0}
        observations = []
        for probe in probes:
            change = 2 * probe["weights"][0]
            observations.extend([
                ({"delta": {"pitch_st": change}}, {"delta": {"pitch_st": -change}})
                for _ in range(2)
            ])

        analysis = fit(probes, observations, axes, 0.75, 0.1, 2.0, scales)
        self.assertEqual(set(analysis["coefficients_per_step"]), {"pitch_st"})
        self.assertEqual(set(analysis["axis_effects"]), {"pitch_st"})
        self.assertEqual(analysis["directions"]["pitch_st"]["weights"], [0.75, 0, 0])
        self.assertEqual(analysis["directions"]["pitch_st-axis"]["coordinate"], "q")
        self.assertAlmostEqual(analysis["directions"]["pitch_st"]["predicted_delta"]["pitch_st"], 1.5 / 1.1)

    def test_pitch_only_screen_requires_measured_opposite_direction_changes(self):
        scales = {"pitch_st": 1.0}
        baseline = {"repeat_delta": {"pitch_st": 0}}

        def result(positive, negative):
            half = ("new-prompt", 0.5, {"delta": {"pitch_st": 0.75}}, {"delta": {"pitch_st": -0.75}})
            full = ("new-prompt", 1, {"delta": {"pitch_st": positive}}, {"delta": {"pitch_st": negative}})
            return validate("pitch_st", [half, full], [baseline, baseline], scales)

        passed = result(1.5, -1.5)
        self.assertTrue(passed["passes_acoustic_screen"])
        self.assertEqual(passed["monotonic_cases"], 1)
        self.assertIsNone(passed["cases"][1]["collateral_rms_in_scale_units"])
        self.assertFalse(result(1.5, 0.25)["passes_acoustic_screen"])
        self.assertFalse(result(1.5, None)["passes_acoustic_screen"])

    def test_pitch_and_energy_measurements_track_waveform(self):
        rate = 16000
        time = np.arange(rate) / rate
        first, *_ = measure(0.3 * np.sin(2 * np.pi * 150 * time), rate, "One")
        second, *_ = measure(0.6 * np.sin(2 * np.pi * 300 * time), rate, "One")
        self.assertAlmostEqual(second["pitch_st"] - first["pitch_st"], 12, delta=0.3)
        self.assertAlmostEqual(second["energy_db"] - first["energy_db"], 6.02, places=2)
        self.assertEqual(first["rate_wpm"], 60)

    def test_pitch_only_measurement_matches_legacy_pitch(self):
        rate = 16000
        time = np.arange(rate) / rate
        wave = 0.3 * np.sin(2 * np.pi * 180 * time)
        pitch, pitch_quality, trimmed = measure(wave, rate, "One", pitch_only=True)
        legacy, legacy_quality, legacy_trimmed = measure(wave, rate, "One")

        self.assertEqual(pitch, {"pitch_st": legacy["pitch_st"]})
        self.assertEqual(set(legacy), set(SCALES) - {"speaker_cosine"})
        self.assertEqual(pitch_quality, legacy_quality)
        np.testing.assert_array_equal(trimmed, legacy_trimmed)


if __name__ == "__main__":
    unittest.main()
