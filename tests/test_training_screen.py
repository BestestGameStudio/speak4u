from io import BytesIO, StringIO
from threading import Event
from time import sleep
from unittest.mock import Mock, patch
import json
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
import unittest

from voiceu.training import TrainingWorkspace, catalogue
from voiceu.models import SPARK_MODEL


class TrainingAssetsTest(unittest.TestCase):
    def test_modules_added_after_startup_are_served(self):
        from packages.training.__main__ import ROOT, TrainingHandler

        handler = Mock(host="localhost", headers={"Host": "localhost"})
        with NamedTemporaryFile(dir=ROOT, suffix=".js") as module:
            module.write(b"export default true")
            module.flush()
            handler.path = "/training/" + Path(module.name).name
            TrainingHandler.do_GET(handler)
            handler.respond.assert_called_once_with(200, b"export default true", "text/javascript")
            handler.path = "/training/../training/" + Path(module.name).name
            TrainingHandler.do_GET(handler)
            handler.send_error.assert_called_once_with(404)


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

    def test_preview_only_serves_listed_references_and_saved_qwen_audio(self):
        workspace = self.workspace
        workspace.references.mkdir()
        clip = workspace.references / "sample.wav"
        clip.touch()
        self.assertEqual(workspace.reference_audio("uploaded/sample.wav"), clip)
        adapter = workspace.runs / "Alex" / "final_adapter"
        adapter.mkdir(parents=True)
        (adapter / "adapters.safetensors").touch()
        (adapter / "adapter_config.json").write_text('{"base_family":"qwen3_tts"}')
        (adapter / "reference.wav").touch()
        (adapter / "reference.txt").write_text("Hello")
        key = "saved/Alex/final_adapter"
        self.assertEqual(workspace.reference_audio(key), adapter / "reference.wav")
        (adapter / "bound_reference.wav").touch()
        self.assertEqual(workspace.reference_audio(key), adapter / "bound_reference.wav")
        for invalid in ("uploaded/../references/sample.wav", key + "/reference.txt", "uploaded/missing.wav"):
            with self.assertRaises(ValueError):
                workspace.reference_audio(invalid)

    def test_save_reading_copies_only_published_passages_in_order(self):
        import numpy as np
        import soundfile as sf

        workspace = self.workspace
        workspace.reading = TemporaryDirectory()
        self.addCleanup(workspace.reading.cleanup)
        root = Path(workspace.reading.name)
        (root / "sections.json").write_text(json.dumps({"book": "Chapter 1"}))
        workspace.reading_job = {"id": "sample", "clips": [[0, 1], [1, 1]], "status": "stopped"}
        for index in range(3):
            sf.write(root / f"{index}.wav", np.full(8000, index + 1, dtype="int16"), 8000)
        for key, count in [("old", 1), ("sample", 0), ("sample", 3)]:
            with self.assertRaises(ValueError):
                workspace.save_reading(key, count)
        first = workspace.save_reading("sample", 1)
        both = workspace.save_reading("sample", 2)
        self.assertEqual(both, workspace.save_reading("sample", 2))
        workspace.reading.cleanup()
        self.assertEqual(sf.info(workspace.output / first).frames, 8000)
        samples, rate = sf.read(workspace.output / both, dtype="int16")
        self.assertEqual(rate, 8000)
        np.testing.assert_array_equal(samples, np.repeat([1, 2], 8000))

    def test_interrupted_speech_keeps_only_complete_segments(self):
        import numpy as np
        import soundfile as sf
        from voiceu.cli import _speech_output

        path = self.workspace.root / "sample.wav"
        for keep, complete in [(True, False), (False, True), (True, True)]:
            with self.assertRaises(KeyboardInterrupt):
                with _speech_output(path, 16000, keep) as chunks:
                    if complete:
                        chunks.append((np.ones(8000) * .25, 0))
                    raise KeyboardInterrupt
            self.assertEqual(path.exists(), keep and complete)
        self.assertEqual(sf.info(path).frames, 8000)

    def test_unrelated_jobs_rejected(self):
        with self.assertRaises(ValueError):
            self.workspace.start({"action": "bind-voice"})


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

    def test_reading_streams_page_indices_and_stop_targets_the_reader(self):
        adapter = self.workspace.runs / "Alex" / "final_adapter"
        adapter.mkdir(parents=True)
        (adapter / "adapters.safetensors").touch()
        (adapter / "adapter_config.json").write_text("{}")
        (adapter / "speaker_tokens.json").write_text("[]")
        self.prepare.stdout = StringIO("Passage 1/2 0 1.5\nPassage 2/2 2 2.0\n")
        self.workspace.start({"action": "listen", "adapter": "Alex/final_adapter", "book": "Example",
                              "titles": ["Page 5", "Page 6", "Page 7"], "sections": ["Start.", "", "End."]})
        self.addCleanup(self.workspace.reading_cache.cleanup)
        self.addCleanup(self.workspace.reading.cleanup)
        job = self.wait_for(progress=[2, 2])
        self.assertEqual(job["clips"], [[0, 1.5], [2, 2.0]])
        args = self.workspace.launch.call_args.args[0]
        plan = Path(args[args.index("narrate") + 1])
        self.assertEqual(json.loads(plan.read_text())["sections"], ["Start.", "", "End."])
        self.assertNotIn("--export", args)
        with patch("voiceu.web.os.killpg") as interrupt:
            self.workspace.stop("older-job")
            interrupt.assert_not_called()
            self.workspace.stop(job["id"])
            interrupt.assert_called_once()
        self.prepare.finish.set()
        self.wait_for(status="stopped")

    def test_generation_uses_selected_model_and_clip_in_shared_job_slot(self):
        adapter = self.workspace.runs / "Style" / "final_adapter"
        adapter.mkdir(parents=True)
        (adapter / "adapters.safetensors").touch()
        (adapter / "adapter_config.json").write_text("{}")
        self.workspace.start({"action": "speak", "text": "Try this", "adapter": "Style/final_adapter",
                              "reference": "recordings/Alex/take.wav", "referenceText": "Hello"})
        args = self.workspace.launch.call_args.args[0]
        self.assertEqual(args[args.index("speak"):-1], [
            "speak", "--adapter", str(adapter), "--reference", str(self.workspace.recordings / "Alex/take.wav"),
            "--reference-text=Hello", "--", "Try this",
        ])
        with self.assertRaisesRegex(ValueError, "current job"):
            self.workspace.start(self.request)
        self.prepare.finish.set()
        result = self.wait_for(status="done")
        self.assertEqual(self.workspace.output / result["output"], Path(args[-1]))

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
