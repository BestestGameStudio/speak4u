import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless

from voiceu.dub_job import duration, prepare, validate_render


@skipUnless(__import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe"), "needs ffmpeg")
class DubJobTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.video = self.root / "source.mp4"
        import subprocess
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=160x120:r=24:d=2", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", str(self.video)], check=True)
        self.runs = self.root / "runs"
        self.model = self.runs / "voice"
        self.model.mkdir(parents=True)
        (self.model / "adapters.safetensors").touch()
        (self.model / "adapter_config.json").write_text(json.dumps({"model_type":"qwen3_tts"}))
        # Spark voice bindings are represented by the speaker token metadata.
        (self.model / "speaker_tokens.json").write_text("{}")

    def tearDown(self):
        self.temp.cleanup()

    def test_duration_and_valid_edits(self):
        self.assertAlmostEqual(duration(self.video), 2, delta=0.1)
        request = {"segments":[{"start":0.2,"end":1.0,"text":"Edited words","speaker":"A"}],
                   "voices":{"A":str(self.model)}}
        segments, voices = validate_render(request, self.video, self.runs)
        self.assertEqual(segments[0]["text"], "Edited words")
        self.assertFalse(segments[0]["manualTiming"])
        self.assertEqual(voices["A"], str(self.model.resolve()))

    def test_only_generated_lines_require_a_voice(self):
        take = "a" * 32
        (self.root / f"take-{take}.wav").touch()
        recorded = {"start": 0, "end": 1, "text": "", "speaker": "A", "take": take}
        lines, voices = validate_render({"segments": [recorded], "voices": {}}, self.video, self.runs)
        self.assertEqual(lines[0]["take"], take)
        self.assertFalse(voices)
        generated = {**recorded, "start": 1, "end": 2, "text": "Hi", "useTake": False}
        request = {"segments": [recorded, generated], "voices": {"A": str(self.model)}}
        lines, _ = validate_render(request, self.video, self.runs)
        self.assertNotIn("take", lines[1])
        with self.assertRaises(ValueError):
            validate_render({**request, "voices": {}}, self.video, self.runs)

    def test_manual_times_are_preserved_and_segments_sorted(self):
        request = {"segments":[
            {"start":1.0,"end":1.5,"text":"Second","speaker":"A","manualTiming":True},
            {"start":0.1,"end":0.8,"text":"First","speaker":"A"},
        ], "voices":{"A":str(self.model)}}
        segments, _ = validate_render(request, self.video, self.runs)
        self.assertEqual([row["text"] for row in segments], ["First", "Second"])
        self.assertTrue(segments[1]["manualTiming"])

    def test_rejects_overlapping_segments_and_invalid_manual_flag(self):
        segments = [
            {"start":0.2,"end":1.2,"text":"First","speaker":"A"},
            {"start":1.1,"end":1.5,"text":"Second","speaker":"A"},
        ]
        with self.assertRaisesRegex(ValueError, "cannot overlap"):
            validate_render({"segments":segments,"voices":{"A":str(self.model)}}, self.video, self.runs)
        segments[1]["start"] = 1.2
        segments[1]["manualTiming"] = "true"
        with self.assertRaisesRegex(ValueError, "Manual timing"):
            validate_render({"segments":segments,"voices":{"A":str(self.model)}}, self.video, self.runs)

    def test_rejects_out_of_video_or_nonfinite_timestamp(self):
        for start, end in [(1.9, 2.1), (float("nan"), 1.0), (1.0, 1.0)]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                validate_render({"segments":[{"start":start,"end":end,"text":"Hi","speaker":"A"}],
                                 "voices":{"A":str(self.model)}}, self.video, self.runs)

    def test_rejects_voice_outside_workspace_and_incomplete_assignment(self):
        base = {"segments":[{"start":0,"end":1,"text":"Hi","speaker":"A"}]}
        with self.assertRaises(ValueError):
            validate_render({**base,"voices":{"A":"/tmp/unknown"}}, self.video, self.runs)
        with self.assertRaises(ValueError):
            validate_render({**base,"voices":{}}, self.video, self.runs)

    def test_prepare_passes_optional_speaker_count_to_job_payload(self):
        dub_id = "a" * 32
        folder = self.root / "output" / "dubs" / dub_id
        folder.mkdir(parents=True)
        source = folder / "source.mp4"
        source.write_bytes(b"video")
        workspace = SimpleNamespace(output=self.root / "output", runs=self.runs,
                                    dub_files={dub_id: source})
        args, output, actual_id = prepare(workspace, {"action":"dub-analyze", "id":dub_id,
                                                       "speakerCount":4})
        self.assertIsNone(output)
        self.assertEqual(actual_id, dub_id)
        self.assertEqual(json.loads((folder / "job.json").read_text()),
                         {"speakerCount":4, "transcriptionHint":""})
        prepare(workspace, {"action":"dub-analyze", "id":dub_id,
                            "transcriptionHint":"Polish names"})
        self.assertEqual(json.loads((folder / "job.json").read_text())["transcriptionHint"], "Polish names")
        with self.assertRaises(ValueError):
            prepare(workspace, {"action":"dub-analyze", "id":dub_id, "speakerCount":13})
