from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

import numpy as np
import soundfile as sf

from voiceu.dub_render import (
    _compact_pauses, _reduced_lora_strength, _render, _synthesize_recover, _trim_words,
)
from voiceu.cli import SparkTokenLimitError


@skipUnless(which("ffmpeg") and which("ffprobe"), "needs ffmpeg and ffprobe")
class DubRenderTests(TestCase):
    def test_token_limit_retries_punctuation_then_splits_and_joins(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "line.wav"
            calls = []
            def synthesize(args, model):
                calls.append(args.text)
                if len(args.text.split()) > 3:
                    raise SparkTokenLimitError("Spark-TTS reached token limit")
                sf.write(args.output, np.full(1600, 0.1, dtype=np.float32), 16000)
            args = SimpleNamespace(text="Absolutely no interest in military history.", output=str(output))
            _synthesize_recover(args, object(), synthesize, output)
            audio, rate = sf.read(output)
            self.assertEqual(rate, 16000)
            self.assertGreater(len(audio), 3200)
            self.assertEqual(calls.count(args.text), 2)
            self.assertLessEqual(len(calls), 6)

    def test_token_limit_short_line_fails_with_guidance(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "line.wav"
            calls = []
            def synthesize(args, model):
                calls.append(args.text)
                raise SparkTokenLimitError("Spark token limit")
            args = SimpleNamespace(text="No interest.", output=str(output))
            with self.assertRaisesRegex(SparkTokenLimitError, "Shorten the line"):
                _synthesize_recover(args, object(), synthesize, output)
            self.assertEqual(len(calls), 3)

    def test_token_recovery_does_not_swallow_other_errors(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "line.wav"
            calls = []
            def synthesize(args, model):
                calls.append(args.text)
                raise RuntimeError("broken model")
            args = SimpleNamespace(text="Hello.", output=str(output))
            with self.assertRaisesRegex(RuntimeError, "broken model"):
                _synthesize_recover(args, object(), synthesize, output)
            self.assertEqual(len(calls), 1)

    def test_lora_strength_is_reduced_only_during_retry_and_restored(self):
        module = SimpleNamespace(lora_a=object(), scale=1.0)
        model = SimpleNamespace(model=SimpleNamespace(named_modules=lambda: [("layer", module)]))
        observed = []
        def synthesize(args, unused):
            observed.append(module.scale)
            if module.scale == 1.0 or len(args.text.split()) > 3:
                raise SparkTokenLimitError("token limit")
            sf.write(args.output, np.full(1600, 0.1, dtype=np.float32), 16000)
        with TemporaryDirectory() as directory:
            output = Path(directory) / "line.wav"
            args = SimpleNamespace(text="Absolutely no interest in military history.", output=str(output))
            _synthesize_recover(args, model, synthesize, output)
        self.assertEqual(observed[0], 1.0)
        self.assertTrue(all(value == 0.55 for value in observed[1:]))
        self.assertEqual(module.scale, 1.0)

    def test_whisper_trims_leading_and_trailing_additions(self):
        rate = 1000
        audio = np.arange(4000, dtype=np.float32)
        words = [
            {"word": " um", "start": 0.1, "end": 0.35},
            {"word": " Hello", "start": 0.6, "end": 1.0},
            {"word": " there", "start": 1.1, "end": 1.5},
            {"word": " hmm", "start": 2.1, "end": 2.4},
        ]
        trimmed = _trim_words(audio, rate, "Hello there.", words)
        self.assertEqual(trimmed[0], 555)
        self.assertEqual(trimmed[-1], 1599)

    def test_whisper_fused_boundary_keeps_expected_audio(self):
        audio = np.arange(2000, dtype=np.float32)
        words = [{"word": "motherload", "start": 0.2, "end": 1.2}]
        trimmed = _trim_words(audio, 1000, "mother lode", words)
        self.assertIs(trimmed, audio)

    def test_whisper_boundary_mishear_keeps_unmatched_expected_words(self):
        audio = np.arange(2000, dtype=np.float32)
        words = [
            {"word": " I", "start": 0.1, "end": 0.2},
            {"word": " saw", "start": 0.3, "end": 0.4},
            {"word": " his", "start": 0.5, "end": 0.8},
            {"word": " scroll", "start": 0.9, "end": 1.2},
        ]
        trimmed = _trim_words(audio, 1000, "I saw this girl.", words)
        self.assertEqual(trimmed[0], 55)
        self.assertEqual(trimmed[-1], 1299)

    def test_compacts_long_internal_pause_without_trimming_speech(self):
        rate = 1000
        speech = np.full(500, 0.2, dtype=np.float32)
        audio = np.concatenate((speech, np.zeros(1000, dtype=np.float32), speech))
        compact = _compact_pauses(audio, rate)
        self.assertLessEqual(len(compact), 1140)
        self.assertAlmostEqual(float(np.max(compact)), 0.2)

    def test_recorded_line_preserves_onset_and_stops_at_clip_end(self):
        import subprocess
        with TemporaryDirectory() as directory:
            root = Path(directory)
            video, output = root / "source.mp4", root / "dubbed.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=c=black:s=160x120:d=2", "-c:v", "libx264", str(video)], check=True)
            take = "a" * 32
            tone = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000) * 0.2
            tone[:4000] = 0
            sf.write(root / f"take-{take}.wav", tone, 16000)
            line = {"start": .5, "end": 1, "speaker": "A", "text": "", "take": take}
            _render(video, [line], {}, output, self.fail)
            decoded = root / "decoded.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(output), "-vn", "-ar", "16000",
                            str(decoded)], check=True)
            audio, _ = sf.read(decoded)
            self.assertLess(np.max(np.abs(audio[:11200])), .01)
            self.assertGreater(np.max(np.abs(audio[12800:15200])), .1)
            self.assertLess(np.max(np.abs(audio[16800:])), .01)

    def test_real_video_render_aligns_voice_and_replaces_audio(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "source.mp4"
            output = root / "dubbed.mp4"
            voice = root / "saved-model"
            voice.mkdir()
            import subprocess
            subprocess.run([
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                "color=c=black:s=160x120:r=24:d=2", "-f", "lavfi", "-i",
                "sine=frequency=110:duration=2", "-shortest", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-c:a", "aac", str(video),
            ], check=True)

            def stub_tts(model, text, destination):
                self.assertEqual(model, voice)
                # This is deliberately longer than the dialogue window, exercising fit.
                samples = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000) * 0.2
                sf.write(destination, samples.astype(np.float32), 16000)

            with patch("voiceu.dub_render._word_times", return_value=[]):
                result = _render(video, [
                    {"start": 0.5, "end": 1.0, "text": "Hello", "speaker": "a"},
                ], {"a": str(voice)}, output, stub_tts)
            self.assertEqual(result, output)
            self.assertTrue(output.is_file())
            probe = subprocess.run([
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
                "-of", "csv=p=0", str(output),
            ], check=True, capture_output=True, text=True).stdout
            self.assertIn("video", probe)
            self.assertIn("h264", probe)
            self.assertIn("audio", probe)
            dubbed = root / "decoded.wav"
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(output),
                            "-vn", "-ac", "1", str(dubbed)], check=True)
            audio, rate = sf.read(dubbed)
            self.assertGreater(len(audio) / rate, 1.9)
            self.assertLess(np.max(np.abs(audio[:int(rate * 0.35)])), 0.01)
            self.assertGreater(np.max(np.abs(audio[int(rate * 0.55):int(rate * 0.9)])), 0.05)

    def test_borrowed_gap_prevents_adjacent_lines_from_overlapping(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            video, output, voice = root / "source.mp4", root / "dubbed.mp4", root / "voice"
            voice.mkdir()
            import subprocess
            subprocess.run([
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                "color=c=black:s=160x120:r=24:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                str(video),
            ], check=True)

            def long_tts(model, text, destination):
                samples = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000) * 0.2
                sf.write(destination, samples.astype(np.float32), 16000)

            with patch("voiceu.dub_render._word_times", return_value=[]):
                _render(video, [
                    {"start": 0.4, "end": 0.5, "text": "First", "speaker": "a"},
                    {"start": 0.9, "end": 1.0, "text": "Second", "speaker": "a"},
                ], {"a": str(voice)}, output, long_tts)
            decoded = root / "decoded.wav"
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(output),
                            "-vn", "-ac", "1", str(decoded)], check=True)
            audio, rate = sf.read(decoded)
            guard = audio[int(rate * 0.86):int(rate * 0.89)]
            self.assertLess(float(np.sqrt(np.mean(guard ** 2))), 0.03)

    def test_manual_timing_does_not_borrow_gap(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            video, output, voice = root / "source.mp4", root / "dubbed.mp4", root / "voice"
            voice.mkdir()
            import subprocess
            subprocess.run([
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                "color=c=black:s=160x120:r=24:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                str(video),
            ], check=True)

            def long_tts(model, text, destination):
                samples = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000) * 0.2
                sf.write(destination, samples.astype(np.float32), 16000)

            with patch("voiceu.dub_render._word_times", return_value=[]):
                _render(video, [
                    {"start": 0.4, "end": 0.5, "text": "First", "speaker": "a", "manualTiming": True},
                    {"start": 0.9, "end": 1.0, "text": "Second", "speaker": "a"},
                ], {"a": str(voice)}, output, long_tts)
            decoded = root / "decoded.wav"
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(output),
                            "-vn", "-ac", "1", str(decoded)], check=True)
            audio, rate = sf.read(decoded)
            outside = audio[int(rate * 0.55):int(rate * 0.85)]
            self.assertLess(float(np.sqrt(np.mean(outside ** 2))), 0.03)

    def test_rejects_missing_speaker(self):
        with TemporaryDirectory() as directory:
            video = Path(directory) / "video.mp4"
            video.touch()
            with self.assertRaisesRegex(ValueError, "No saved voice"):
                _render(video, [{"start": 0, "end": 1, "text": "Hi", "speaker": "x"}], {},
                        Path(directory) / "out.mp4", lambda *args: None)
