"""Run preparation and fine-tuning as one local job, independent of the client."""
from collections import deque
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import sys
from threading import Thread
from uuid import uuid4

from . import AUDIO_EXTENSIONS
from .book_preview import BookPreview
from .models import SPARK_MODEL, TRAINING_MODELS
from .web import Workspace, inside, recording_name, saved_voice_files


def training_clips(manifest):
    if not manifest.is_file() or manifest.is_symlink():
        return 0
    try:
        rows = [json.loads(line) for line in manifest.read_text().splitlines() if line.strip()]
        if all(Path(row["audio"]).is_file() and row["text"].strip() for row in rows):
            return sum(row["split"] == "train" for row in rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return 0


def catalogue(workspace):
    folders = {}
    for folder in sorted(workspace.recordings.iterdir() if workspace.recordings.exists() else []):
        if not folder.is_dir() or folder.is_symlink() or folder.name.startswith("."):
            continue
        recordings = [p for p in folder.rglob("*") if p.suffix.lower() in AUDIO_EXTENSIONS and p.is_file()]
        manifest = inside(workspace.data, folder.name) / "manifest.jsonl"
        clips = training_clips(manifest)
        folders[folder.name] = {
            "files": len(recordings), "clips": clips, "manifest": manifest.exists(),
            "changed": bool(clips and any(p.stat().st_mtime > manifest.stat().st_mtime for p in recordings)),
        }
    return {"folders": folders, "models": TRAINING_MODELS, "default": SPARK_MODEL,
            "runs": [p.name for p in workspace.runs.glob("*")]}


class TrainingWorkspace(Workspace):
    def __init__(self, root):
        super().__init__(root)
        self.books = BookPreview()

    def save_reading(self, job_id, count):
        import soundfile as sf

        with self.lock:
            job = self.reading_job
            if not job or job["id"] != job_id or not 0 < count <= len(job["clips"]):
                raise ValueError("Choose audio from the current reading.")
            source = Path(self.reading.name)
            title = json.loads((source / "sections.json").read_text(encoding="utf-8"))["book"]

        # Only published clips are complete. Leave the generation lock free while copying.
        folder = inside(self.output, "audiobooks")
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w .-]", "_", title)[:48].strip(" .") or "Book"
        destination = folder / f"{name}-{job_id[:8]}-{count}.wav"
        if not destination.is_file():
            rate = sf.info(source / "0.wav").samplerate
            with TemporaryDirectory(dir=folder) as temp:
                draft = Path(temp) / "audio.partial"
                with sf.SoundFile(draft, "w", rate, 1, format="WAV", subtype="PCM_16") as output:
                    for index in range(count):
                        with sf.SoundFile(source / f"{index}.wav") as clip:
                            if clip.samplerate != rate or clip.channels != 1:
                                raise ValueError("Passage audio formats differ.")
                            if (len(output) + len(clip)) * 2 >= 2**32 - 44:
                                raise ValueError("This reading exceeds the WAV size limit.")
                            for block in clip.blocks(blocksize=65536, dtype="int16"):
                                output.write(block)
                draft.replace(destination)
        return destination.relative_to(self.output).as_posix()

    def reference_audio(self, key):
        inventory = self.inventory()
        if key.startswith("saved/"):
            adapter = key.removeprefix("saved/")
            if any(a["path"] == adapter and a["family"] == "qwen3_tts" and a["hasVoice"]
                   for a in inventory["adapters"]):
                directory = inside(self.runs, adapter)
                files = saved_voice_files(directory, "qwen3_tts")
                if files:
                    return inside(directory, files[0])
        elif any(item["path"] == key for item in inventory["references"]):
            kind, name = key.split("/", 1)
            return inside(self.reference_roots[kind], name)
        raise ValueError("Choose a reference WAV from the list.")

    def start(self, request):
        if request.get("action") in {"dub-analyze", "dub-render", "speak", "listen"}:
            return super().start(request)
        if request.get("action") != "train":
            raise ValueError("Unsupported job.")
        replace = request.get("replaceClips", False)
        if not isinstance(replace, bool):
            raise ValueError("Specify whether to replace clips.")
        with self.lock:
            if self.process is not None:
                raise ValueError("Wait for the current job to finish or stop it first.")
            folder = recording_name(request.get("folder"), "folder")
            source = self.recordings / folder
            if source.is_symlink() or not source.is_dir():
                raise ValueError("Choose a recordings folder.")
            data = inside(self.data, folder)
            manifest = data / "manifest.jsonl"
            if manifest.is_symlink():
                raise ValueError("Cannot use a linked manifest.")
            train = self.training_args(request, manifest)
            prepare = replace or not manifest.exists()
            if not prepare and not training_clips(manifest):
                raise ValueError("Check the transcripts or explicitly choose to replace the clips.")
            args = ["prepare", "--", str(source), str(data)] if prepare else train
            self.process = self._launch_stage(args)
            self.job = {
                "id": uuid4().hex, "action": "train", "stage": args[0], "status": "running",
                "folder": folder, "run": request["run"], "steps": request["steps"],
                "model": request.get("model", SPARK_MODEL), "progress": None,
                "log": deque(maxlen=100), "output": None,
            }
            Thread(target=self._run, args=(manifest,), daemon=True).start()

    def _launch_stage(self, args):
        return self.launch([sys.executable, "-u", "-m", "voiceu.cli", *args])

    def _run(self, manifest):
        while True:
            code = self.read_output(self.process)
            # Stop and handoff share the same lock. No idle slot between processes.
            with self.lock:
                if self.job["status"] == "stopping":
                    self.job["status"] = "stopped"
                elif code:
                    self.job["status"] = "failed"
                elif self.job["stage"] == "prepare":
                    try:
                        if not training_clips(manifest):
                            raise ValueError("Preparation produced no usable training clips.")
                        self.process = self._launch_stage(self.training_args(self.job, manifest))
                    except (OSError, ValueError) as error:
                        self.job["log"].append(str(error))
                        self.job["status"] = "failed"
                    else:
                        self.job.update(stage="train", progress=None)
                        continue
                else:
                    self.job.update(status="done", output=f"runs/{self.job['run']}/final_adapter")
                self.process = None
                return
