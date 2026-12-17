import io
import json
import wave
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from shutil import which

from voiceu.dub_projects import list_projects, load_project, save_project, save_take, source_path, take_path


@unittest.skipUnless(which("ffmpeg") and which("ffprobe"), "needs ffmpeg")
class DubProjectsTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "output"
        self.runs = self.root / "runs"
        self.output.mkdir()
        self.runs.mkdir()
        self.workspace = SimpleNamespace(output=self.output.resolve(), runs=self.runs.resolve(), dub_files={})
        self.project_id = "a" * 32
        self.folder = self.output / "dubs" / self.project_id
        self.folder.mkdir(parents=True)
        self.video = self.folder / "source.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=160x120:r=24:d=2", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", str(self.video)], check=True)
        self.adapter = self.runs / "voice"
        self.adapter.mkdir()
        (self.adapter / "adapters.safetensors").touch()

    def tearDown(self):
        self.temp.cleanup()

    def test_round_trip_atomic_draft_and_partial_voice_update(self):
        payload = {"id": self.project_id,
                   "segments": [{"start": 0.1, "end": 1.0, "text": "Changed", "speaker": "A"}],
                   "speakers": ["A"], "voices": {"A": str(self.adapter)}}
        self.assertEqual(save_project(self.workspace, payload), {"saved": True})
        save_project(self.workspace, {"id": self.project_id, "voices": {"A": ""}})
        loaded = load_project(self.workspace, self.project_id)
        self.assertEqual(loaded["segments"][0]["text"], "Changed")
        self.assertEqual(loaded["voices"], {})
        self.assertAlmostEqual(loaded["duration"], 2, delta=0.1)
        self.assertEqual(source_path(self.workspace, self.project_id), self.video.resolve())

    def test_recovers_legacy_render_payload_with_relative_voice(self):
        (self.folder / "job.json").write_text(json.dumps({
            "segments": [{"start": 0, "end": 1, "text": "Hi", "speaker": "A"}],
            "voices": {"A": str(self.adapter.resolve())},
        }))
        loaded = load_project(self.workspace, self.project_id)
        self.assertEqual(loaded["voices"], {"A": "voice"})

    def test_projects_skip_unanalyzed_and_name_legacy_from_transcript(self):
        (self.folder / "transcript.json").write_text(json.dumps({
            "segments": [{"start": 0, "end": 1, "text": "First transcript line", "speaker": "A"}]
        }))
        rows = list_projects(self.workspace)
        self.assertEqual(rows[0]["name"], "First transcript line")
        self.assertIn("T", rows[0]["updated"])
        (self.folder / "transcript.json").unlink()
        self.assertEqual(list_projects(self.workspace), [])

    def test_take_survives_switching_back_to_generated(self):
        data = io.BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(bytes(3200))
        take = save_take(self.workspace, self.project_id, data.getvalue())
        self.assertEqual(take_path(self.folder, take).read_bytes(), data.getvalue())
        for enabled in [True, False]:
            line = {"start": 0, "end": 1, "text": "Hi", "speaker": "A", "take": take, "useTake": enabled}
            save_project(self.workspace, {"id": self.project_id, "segments": [line]})
            self.assertEqual(load_project(self.workspace, self.project_id)["segments"], [line])
        with self.assertRaises(ValueError):
            save_take(self.workspace, self.project_id, b"invalid")
        for invalid in ["../source", "b" * 32]:
            with self.assertRaises(ValueError):
                save_project(self.workspace, {"id": self.project_id, "segments": [{"take": invalid}]})

    def test_rejects_path_traversal_and_bad_partial_segment(self):
        with self.assertRaises(ValueError):
            save_project(self.workspace, {"id": "../" + self.project_id, "segments": []})
        with self.assertRaises(ValueError):
            save_project(self.workspace, {"id": self.project_id, "segments": [{"start": float("nan")}]})


if __name__ == "__main__":
    unittest.main()
