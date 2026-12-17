from io import BytesIO, StringIO
from threading import Event
from time import sleep
from unittest.mock import Mock, patch
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from voiceu.training import TrainingWorkspace, catalogue
from voiceu.models import SPARK_MODEL


class TrainingScreenTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = TrainingWorkspace(Path(folder.name).resolve())

    def test_prepare_then_reuse_and_protect_existing_run(self):
        workspace = self.workspace
        self.assertFalse(catalogue(workspace)["folders"])
        workspace.upload_recording("Alex", "take.wav", BytesIO(b"sample"), 6)
        self.assertEqual(catalogue(workspace)["folders"]["Alex"]["files"], 1)
        prepare, _ = workspace.command({"action": "prepare", "folder": "Alex"})
        self.assertEqual(prepare, ["prepare", "--", str(workspace.recordings / "Alex"), str(workspace.data / "Alex")])
        manifest = workspace.data / "Alex" / "manifest.jsonl"
        manifest.parent.mkdir(parents=True)
        clip = manifest.with_name("clip.wav")
        clip.touch()
        manifest.write_text(json.dumps({"audio": str(clip), "text": "Hello", "split": "train"}))
        self.assertEqual(catalogue(workspace)["folders"]["Alex"]["clips"], 1)
        request = {"action": "train", "run": "Alex", "folder": "Alex", "steps": 200}
        train, _ = workspace.command(request)
        run = workspace.runs / "Alex"
        self.assertEqual(train, ["train", str(manifest), str(run), "--steps", "200", "--model", SPARK_MODEL])
        run.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "new run"):
            workspace.command(request)
        clip.unlink()
        info = catalogue(workspace)["folders"]["Alex"]
        self.assertTrue(info["manifest"])
        self.assertEqual(info["clips"], 0)

    def test_unrelated_jobs_rejected(self):
        with self.assertRaises(ValueError):
            self.workspace.start({"action": "speak"})


class TrainingJobTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = TrainingWorkspace(Path(folder.name).resolve())
        self.workspace.upload_recording("Alex", "take.wav", BytesIO(b"sample"), 6)
        self.request = {"action": "train", "run": "Alex", "folder": "Alex", "steps": 12}
        self.manifest = self.workspace.data / "Alex" / "manifest.jsonl"
        self.manifest.parent.mkdir(parents=True)
        self.prepare = self.worker("Preparing recording 1/1")
        self.train = self.worker("Training: 50%| 6/12")
        self.workspace.launch = Mock(side_effect=[self.prepare, self.train])
        self.addCleanup(self.train.finish.set)
        self.addCleanup(self.prepare.finish.set)

    @staticmethod
    def worker(line):
        process = Mock()
        process.stdout = StringIO(line + "\n")
        process.finish = Event()
        process.wait.side_effect = lambda: 0 if process.finish.wait(5) else 1
        return process

    def write_manifest(self):
        clip = self.workspace.recordings / "Alex" / "take.wav"
        self.manifest.write_text(json.dumps({"audio": str(clip), "text": "Hello", "split": "train"}))

    def wait_for(self, **fields):
        for _ in range(200):
            job = self.workspace.status()
            if all(job[k] == value for k, value in fields.items()):
                return job
            sleep(.01)
        self.fail(f"Expected {fields}, got {job}")

    def test_dubbing_shares_the_training_job_slot(self):
        dub_id = "a" * 32
        folder = self.workspace.output / "dubs" / dub_id
        folder.mkdir(parents=True)
        video = folder / "source.mp4"
        video.touch()
        self.workspace.dub_files[dub_id] = video
        self.workspace.start({"action": "dub-analyze", "id": dub_id})
        self.assertEqual(self.workspace.status()["dubId"], dub_id)
        self.assertIn("voiceu.dub_job", self.workspace.launch.call_args.args[0])
        with self.assertRaisesRegex(ValueError, "current job"):
            self.workspace.start(self.request)
        self.prepare.finish.set()
        self.wait_for(status="done")
        self.workspace.launch.assert_called_once()

    def test_no_client_needed_for_handoff(self):
        self.workspace.start(self.request)
        first = self.wait_for(stage="prepare", progress=[1, 1])
        with self.assertRaises(ValueError):
            self.workspace.start(self.request)
        self.write_manifest()
        self.prepare.finish.set()
        # No poll, second submit or client callback drives the transition.
        self.train.finish.set()
        final = self.wait_for(status="done")
        self.assertEqual(final["id"], first["id"])
        self.assertEqual(final["progress"], [6, 12])
        self.assertEqual(final["output"], "runs/Alex/final_adapter")
        self.assertEqual([c.args[0][4] for c in self.workspace.launch.call_args_list], ["prepare", "train"])

    def test_reuse_and_explicit_rebuild(self):
        self.write_manifest()
        self.workspace.start(self.request)
        self.assertEqual(self.workspace.status()["stage"], "train")
        self.prepare.finish.set()
        self.wait_for(status="done")
        self.train.wait.side_effect = lambda: self.train.finish.wait(5) and 1
        self.workspace.start({**self.request, "replaceClips": True})
        self.assertEqual(self.workspace.status()["stage"], "prepare")
        self.train.finish.set()
        self.wait_for(status="failed")

    def test_invalid_request_or_incomplete_transcripts_do_not_replace_data(self):
        self.manifest.write_text("invalid")
        for changes in [{}, {"replaceClips": "false"}, {"replaceClips": True, "steps": 0}]:
            with self.assertRaises(ValueError):
                self.workspace.start({**self.request, **changes})
        self.workspace.launch.assert_not_called()

    def test_cancel_prevents_handoff_even_on_clean_exit(self):
        self.workspace.start(self.request)
        self.write_manifest()
        with patch("voiceu.web.os.killpg"):
            self.workspace.stop()
        self.prepare.finish.set()
        self.wait_for(status="stopped")
        self.workspace.launch.assert_called_once()

    def test_missing_preparation_output_prevents_training(self):
        self.workspace.start(self.request)
        self.prepare.finish.set()
        self.wait_for(status="failed")
        self.workspace.launch.assert_called_once()

    def test_failed_training_launch_releases_job_slot(self):
        self.workspace.launch.side_effect = [self.prepare, OSError("failed to start")]
        self.workspace.start(self.request)
        self.write_manifest()
        self.prepare.finish.set()
        final = self.wait_for(status="failed")
        self.assertEqual(final["log"][-1], "failed to start")
        self.assertIsNone(self.workspace.process)
