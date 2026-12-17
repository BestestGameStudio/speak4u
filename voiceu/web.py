"""Serve the voiceu workspace on loopback and run one CLI job at a time."""

import argparse
from collections import deque
from datetime import datetime
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from . import AUDIO_EXTENSIONS
from .models import (
    QWEN_BOUND_REFERENCE, QWEN_REFERENCE_AUDIO, QWEN_REFERENCE_TEXT,
    SPARK_MODEL, TRAINING_MODELS, adapter_family,
)


MAX_UPLOAD_BYTES = 512 * 1024 * 1024


def inside(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("The selected path is outside its workspace folder.")
    return path


def recording_name(name, label):
    if not isinstance(name, str):
        raise ValueError(f"Enter a {label} name.")
    name = name.strip()
    if (not name or name.startswith(".") or len(name.encode()) > 220
            or re.search(r"[/\\:\x00-\x1f\x7f]", name)):
        raise ValueError(f"Use a plain {label} name without slashes, colons, or hidden prefixes.")
    return name


def saved_voice_files(directory, family):
    if family == "qwen3_tts":
        if (directory / QWEN_BOUND_REFERENCE).is_file():
            return [QWEN_BOUND_REFERENCE]
        files = [QWEN_REFERENCE_AUDIO, QWEN_REFERENCE_TEXT]
    else:
        files = ["speaker_tokens.json"]
    return files if all((directory / file).is_file() for file in files) else []


class Workspace:
    def __init__(self, root):
        self.root = root
        self.recordings = inside(root, "VoiceRecordings")
        self.data = inside(root, "data")
        self.references = inside(root, "references")
        self.reference_uploads = inside(self.references, ".uploads")
        self.reference_roots = {
            "uploaded": self.references, "recordings": self.recordings, "prepared": self.data,
        }
        self.runs = inside(root, "runs")
        self.output = inside(root, "output")
        self.lock = Lock()
        self.process = None
        self.job = None
        self.dub_files = {}
        self.reading_cache = None
        self.reading = None
        self.reading_job = None

    @staticmethod
    def files(root, pattern):
        return sorted(
            str(path.relative_to(root)) for path in root.glob(pattern)
            if path.is_file() and path.resolve().is_relative_to(root)
        )

    def prepared_transcripts(self):
        transcripts = {}
        for name in self.files(self.data, "**/manifest.jsonl"):
            manifest = inside(self.data, name)
            try:
                lines = manifest.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError):
                continue
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                audio, text = row.get("audio"), row.get("text")
                if isinstance(audio, str) and isinstance(text, str) and 0 < len(text.strip()) <= 2000:
                    path = (self.root / audio).resolve()
                    if path.is_relative_to(self.data):
                        transcripts[path] = text.strip()
        return transcripts

    def uploaded_transcript(self, file):
        try:
            path = inside(self.references, Path(file).with_suffix(".txt"))
            return path.read_text(encoding="utf-8").strip()[:2000]
        except (OSError, ValueError):
            return ""

    def inventory(self):
        adapters = []
        for name in self.files(self.runs, "**/adapters.safetensors"):
            directory = Path(name).parent
            path = inside(self.runs, directory)
            if not (path / "adapter_config.json").is_file():
                continue
            try:
                family = adapter_family(path)
            except (OSError, ValueError):
                continue
            adapters.append({
                "path": str(directory),
                "family": family,
                "hasVoice": bool(saved_voice_files(path, family)),
                "checkpoint": "checkpoints" in directory.parts,
            })
        transcripts = self.prepared_transcripts()
        experiments = []
        for file in self.files(self.output, "*/plan.json"):
            name = Path(file).parent.name
            try:
                self.experiment(name)
            except ValueError:
                continue
            experiments.append(name)
        experiments.reverse()
        return {
            "adapters": adapters,
            "parallelNarration": True,
            "trainingModels": TRAINING_MODELS,
            "defaultTrainingModel": SPARK_MODEL,
            "folders": {
                str(folder.relative_to(self.recordings)): (
                    self.data / folder.name / "manifest.jsonl"
                ).is_file()
                for folder in sorted(self.recordings.glob("*"))
                if folder.is_dir() and folder.resolve().is_relative_to(self.recordings)
            },
            "references": [
                {
                    "path": f"{label}/{file}", "label": f"{file} ({label})",
                    "transcript": self.uploaded_transcript(file) if label == "uploaded"
                    else transcripts.get(inside(root, file), "") if label == "prepared" else "",
                }
                for label, root in self.reference_roots.items()
                for file in self.files(root, "*.wav" if label == "uploaded" else "**/*.wav")
            ],
            "outputs": sorted(
                (file for file in self.files(self.output, "**/*.wav") if Path(file).parts[0] not in experiments),
                reverse=True,
            )[:100],
            "experiments": experiments,
        }

    def experiment(self, name):
        path = inside(self.output, recording_name(name, "experiment"))
        try:
            plan = json.loads(inside(path, "plan.json").read_text(encoding="utf-8"))
            if plan["schema"] != 1 or not plan["cases"]["holdout"]:
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError("Choose an existing weight-space experiment.") from exc
        return path, plan

    def experiment_results(self, name):
        path, plan = self.experiment(name)
        results = {}
        for key in ("fit", "validation", "report"):
            file = inside(path, key + ".json")
            results[key] = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else None
        audio = {}
        for case in plan["cases"]["holdout"]:
            folder = inside(path, Path("renders") / case["id"])
            audio[case["id"]] = {
                file.stem: str(file.relative_to(self.output))
                for file in folder.glob("*.wav")
                if file.is_file() and file.resolve().is_relative_to(path)
            }
        return {
            **results, "cases": [
                {"id": case["id"], "text": case["text"], "reference": Path(case["reference"]).name}
                for case in plan["cases"]["holdout"]
            ],
            "audio": audio, "adapter": Path(plan["adapter"]).parent.name,
            "coordinates": len(plan["coordinates"]), "perturbations": 2 * len(plan["probes"]),
        }

    def weight_command(self, request, inventory, selected, ref_path, stamp):
        if request["action"] == "resume-weight-space":
            destination, plan = self.experiment(request.get("experiment"))
            adapter = inside(self.runs, plan["adapter"])
            if adapter_family(adapter) != "spark":
                raise ValueError("Weight Space requires a Spark-TTS adapter.")
            cases = plan["cases"]
            references = dict.fromkeys(Path(case["reference"]) for split in cases.values() for case in split)
            if any(not any(path.resolve().is_relative_to(root) for root in self.reference_roots.values())
                   for path in references):
                raise ValueError("Resume experiments whose references are in this workspace.")
            discovery = cases["discovery"][0]["reference"]
            args = ["--model", plan["base_model"], "--reference", discovery]
            for ref in references:
                if ref != Path(discovery):
                    args.extend(["--holdout-reference", str(ref)])
            for split in ("discovery", "holdout"):
                for sentence in dict.fromkeys(case["text"] for case in cases[split]):
                    args.append(f"--{split}-text={sentence}")
            for key in ("step", "seed", "ridge", "collateral", "max_tokens"):
                args.extend(["--" + key.replace("_", "-"), str(plan[key])])
        else:
            if not selected or not ref_path:
                raise ValueError("Choose an adapter and a discovery reference.")
            if selected["family"] != "spark":
                raise ValueError("Weight Space requires a Spark-TTS adapter.")
            adapter = inside(self.runs, selected["path"])
            refs = request.get("holdouts")
            known = {item["path"] for item in inventory["references"]}
            if (not isinstance(refs, list) or not 1 <= len(refs) <= 2
                    or not all(isinstance(item, str) and item in known for item in refs)
                    or len(set(refs)) != len(refs) or request["reference"] in refs):
                raise ValueError("Choose different reference WAVs for discovery and holdout.")
            destination = inside(self.output, stamp + "-weight-space")
            args = ["--reference", str(ref_path)]
            for ref in refs:
                kind, name = ref.split("/", 1)
                args.extend(["--holdout-reference", str(inside(self.reference_roots[kind], name))])
            for split in ("discovery", "holdout"):
                text = request.get(split + "Text", "")
                if not isinstance(text, str) or len(text) > 1000:
                    raise ValueError("Use two short sentences per split, one per line.")
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                if lines and len(lines) != 2:
                    raise ValueError("Use two short sentences per split, one per line.")
                args.extend(f"--{split}-text={line}" for line in lines)
            step, seed = request.get("step"), request.get("seed")
            if type(step) not in (int, float) or not 0 < step <= 1 or type(seed) is not int or not 0 <= seed < 2**32:
                raise ValueError("Use a gain above zero and at most one, and a seed between 0 and 4294967295.")
            max_tokens = request.get("maxTokens", 400)
            if type(max_tokens) is not int or max_tokens < 1:
                raise ValueError("Enter a positive generation token limit.")
            args.extend(["--step", str(step), "--seed", str(seed), "--max-tokens", str(max_tokens)])
        return ["weight-space", "run", str(adapter), str(destination), *args], destination.name

    def upload_recording(self, folder, filename, reader, size):
        folder = recording_name(folder, "folder")
        saved = self.save_upload(self.recordings / folder, filename, reader, size)
        return {"folder": folder, "name": saved}

    def save_upload(self, destination, filename, reader, size):
        name = Path(recording_name(filename, "file"))
        if name.suffix.lower() not in AUDIO_EXTENSIONS:
            raise ValueError("Choose a WAV, M4A, MP3, FLAC, AIFF, or OGG audio file.")
        if not 0 < size <= MAX_UPLOAD_BYTES:
            raise ValueError("Each recording must be nonempty and no larger than 512 MB.")

        with self.lock:
            if self.process is not None:
                raise ValueError("Wait for the current job to finish before uploading recordings.")
            if destination.is_symlink():
                raise ValueError("Choose a recordings folder in this workspace.")
            destination.mkdir(parents=True, exist_ok=True)

        with NamedTemporaryFile(dir=destination, prefix=".upload-", suffix=".part", delete=False) as file:
            temporary = Path(file.name)
            try:
                remaining = size
                while remaining:
                    chunk = reader.read(min(remaining, 65536))
                    if not chunk:
                        raise ValueError("The upload ended early. Choose the file again.")
                    file.write(chunk)
                    remaining -= len(chunk)
                file.close()
                with self.lock:
                    if self.process is not None:
                        raise ValueError("Wait for the current job to finish before uploading recordings.")
                    for number in range(1, 10001):
                        saved = name.name if number == 1 else f"{name.stem} ({number}){name.suffix}"
                        try:
                            os.link(temporary, destination / saved)
                            return saved
                        except FileExistsError:
                            continue
                    raise ValueError("Too many recordings share this name. Rename the file and try again.")
            finally:
                temporary.unlink(missing_ok=True)

    def command(self, request):
        action = request.get("action")
        if action == "transcribe-reference":
            name = recording_name(request.get("upload", ""), "file")
            source = inside(self.reference_uploads, name)
            if not source.is_file() or source.suffix.lower() not in AUDIO_EXTENSIONS:
                raise ValueError("The uploaded recording is missing.")
            output = f"{source.stem} ({uuid4().hex[:8]}).wav"
            return ["transcribe-reference", str(source), str(inside(self.references, output))], f"uploaded/{output}"
        inventory = self.inventory()
        adapter = request.get("adapter") or ""
        reference = request.get("reference") or ""
        selected = next((item for item in inventory["adapters"] if item["path"] == adapter), None)
        if adapter and selected is None:
            raise ValueError("Choose an existing adapter.")
        if reference and not any(item["path"] == reference for item in inventory["references"]):
            raise ValueError("Choose a reference WAV from the list.")
        ref_path = None
        if reference:
            kind, name = reference.split("/", 1)
            ref_path = inside(self.reference_roots[kind], name)
        adapter_args = ["--adapter", str(inside(self.runs, adapter))] if adapter else []
        ref_args = ["--reference", str(ref_path)] if ref_path else []
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:6]
        output = None
        if action in ("weight-space", "resume-weight-space"):
            return self.weight_command(request, inventory, selected, ref_path, stamp)
        if action == "listen":
            if not selected or not selected["hasVoice"]:
                raise ValueError("Choose an adapter with a saved voice.")
            sections = request.get("sections")
            if (not isinstance(sections, list) or len(sections) > 10000
                    or not all(isinstance(t, str) for t in sections)
                    or not any(t.strip() for t in sections)):
                raise ValueError("Choose pages or chapters with readable text.")
            titles = request.get("titles")
            book = request.get("book")
            mode = request.get("export")
            if (not isinstance(titles, list) or len(titles) != len(sections)
                    or not all(isinstance(t, str) and len(t) <= 256 for t in titles)
                    or not isinstance(book, str) or len(book) > 512 or mode not in (None, "one", "split")):
                raise ValueError("Invalid book or export settings.")
            options = []
            if mode:
                if not shutil.which("ffmpeg"):
                    raise ValueError("Install ffmpeg to export MP3 files.")
                name = re.sub(r"[^\w .-]", "_", book)[:60].strip(" .") or "Book"
                output = f"audiobooks/{name}-{stamp}"
                workers = request.get("workers", 1)
                if type(workers) is not int or workers not in (1, 2):
                    raise ValueError("Choose one or two export workers.")
                options = ["--export", str(inside(self.output, output)), "--workers", str(workers)]
                if mode == "split":
                    options.append("--split")
            if self.reading_cache is None:
                self.reading_cache = TemporaryDirectory(prefix="voiceu-audio-")
            if self.reading:
                self.reading.cleanup()
            self.reading = TemporaryDirectory(prefix="voiceu-reading-")
            plan = Path(self.reading.name) / "sections.json"
            plan.write_text(json.dumps(dict(sections=sections, titles=titles, book=book,
                                            highlight=request.get("highlight") is True)), encoding="utf-8")
            return ["narrate", str(plan), "--cache", self.reading_cache.name, *adapter_args, *options], output
        if action == "sing":
            from .singing import read_score

            if not selected or selected["family"] != "spark":
                raise ValueError("Choose a Spark-TTS adapter for singing.")
            if not selected["hasVoice"] and not ref_path:
                raise ValueError("Choose a reference WAV for this adapter.")
            score = request.get("score")
            read_score(score)
            output = stamp + "-singing.wav"
            self.output.mkdir(exist_ok=True)
            args = ["sing", str(inside(self.output, output)), *adapter_args, *ref_args,
                    "--score-json", json.dumps(score)]
        elif action == "speak":
            text = request.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 12000:
                raise ValueError("Enter between 1 and 12,000 characters of text.")
            if selected and not selected["hasVoice"] and not reference:
                raise ValueError("Choose a reference WAV for this adapter.")
            reference_text = request.get("referenceText", "")
            if not isinstance(reference_text, str) or len(reference_text) > 2000:
                raise ValueError("Keep the reference transcript under 2,000 characters.")
            if reference_text.strip():
                if ref_path is None:
                    raise ValueError("Choose the WAV that matches the reference transcript.")
                ref_args.append("--reference-text=" + reference_text.strip())
            pronunciation_text = request.get("pronunciation", "")
            if not isinstance(pronunciation_text, str) or len(pronunciation_text) > 4000:
                raise ValueError("Keep pronunciation overrides under 4,000 characters.")
            speech_args = []
            for line in pronunciation_text.splitlines():
                if line.strip():
                    term, _, spoken = line.partition("=")
                    if not term.strip() or not spoken.strip():
                        raise ValueError("Write one pronunciation per line, like NASDAQ=naz-dak.")
                    speech_args.append("--pronunciation=" + line.strip())
            if request.get("longerPhrases") is True:
                speech_args.append("--longer-phrases")
            output = stamp + ".wav"
            self.output.mkdir(exist_ok=True)
            args = ["speak", *adapter_args, *ref_args, *speech_args, "--", text, str(inside(self.output, output))]
        elif action == "bind-voice":
            if not (selected and reference):
                raise ValueError("Choose an adapter and a reference WAV.")
            args = ["bind-voice", str(inside(self.runs, adapter)), str(ref_path)]
            if selected["family"] == "qwen3_tts":
                transcript = request.get("referenceText", "")
                if not isinstance(transcript, str) or len(transcript) > 2000:
                    raise ValueError("Keep the reference transcript under 2,000 characters.")
                args.append("--reference-text=" + transcript.strip())
            output = adapter
        elif action in ("prepare", "train", "resume", "evaluate"):
            folder = request.get("folder")
            if not isinstance(folder, str) or folder not in inventory["folders"]:
                raise ValueError("Choose a recordings folder.")
            data = inside(self.data, folder)
            manifest = inside(data, "manifest.jsonl")
            if action == "prepare":
                args = ["prepare", "--", str(inside(self.recordings, folder)), str(data)]
            else:
                if not manifest.is_file():
                    raise ValueError("Prepare the recordings before training or evaluation.")
                if action == "evaluate":
                    if not selected:
                        raise ValueError("Choose an adapter to evaluate.")
                    destination = inside(self.output, stamp + "-evaluation")
                    args = ["evaluate", str(manifest), str(inside(self.runs, adapter)), str(destination)]
                else:
                    args = self.training_args(request, manifest, selected, adapter)
        else:
            raise ValueError("Unknown action.")
        return args, output

    def training_args(self, request, manifest, selected=None, adapter=None):
        name = request.get("run", "")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name):
            raise ValueError("Use letters, numbers, underscores or hyphens for the run name.")
        run = inside(self.runs, name)
        steps = request.get("steps")
        if type(steps) is not int or steps < 1:
            raise ValueError("Enter a positive number of steps.")
        args = ["train", str(manifest), str(run), "--steps", str(steps)]
        if request["action"] == "resume":
            if not selected:
                raise ValueError("Choose a checkpoint or saved adapter to resume from.")
            args.extend(["--resume", str(inside(self.runs, adapter))])
        else:
            model = request.get("model", SPARK_MODEL)
            if not isinstance(model, str) or model not in TRAINING_MODELS:
                raise ValueError("Choose a training base model.")
            args.extend(["--model", model])
        if run.exists():
            raise ValueError("Choose a new run name. Existing adapters stay available in the picker.")
        return args

    def start(self, request):
        with self.lock:
            if self.process is not None:
                raise ValueError("Wait for the current job to finish or stop it first.")
            if request.get("action") in {"dub-analyze", "dub-render"}:
                from .dub_job import prepare
                command, output, dub_id = prepare(self, request)
                executable = [sys.executable, "-u", *command]
            else:
                executable_args, output = self.command(request)
                executable = [sys.executable, "-u", "-m", "voiceu.cli", *executable_args]
                dub_id = None
            process = self.launch(executable)
            self.process = process
            self.job = {
                "id": uuid4().hex, "action": request["action"], "status": "running",
                "progress": None, "log": deque(maxlen=100), "output": output,
            }
            if dub_id:
                self.job["dubId"] = dub_id
            if request["action"] == "listen":
                self.job["clips"] = []
                self.reading_job = self.job
            Thread(target=self.read_job, args=(process,), daemon=True).start()

    def launch(self, executable):
        env = {**os.environ, "HF_HUB_DISABLE_TELEMETRY": "1"}
        return subprocess.Popen(
            executable, cwd=self.root,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            errors="replace", env=env, start_new_session=True,
        )

    def read_output(self, process):
        with process.stdout:
            for line in process.stdout:
                line = line.strip()
                if not line:
                    continue
                with self.lock:
                    self.job["log"].append(line[-1200:])
                    if self.job["action"] == "listen":
                        match = re.fullmatch(r"Passage (\d+)/(\d+) (\d+) ([0-9.]+)(?: (\d+) (\d+))?", line)
                        if match:
                            done, total, section, duration, start, end = match.groups()
                            clip = [int(section), float(duration)]
                            if start is not None:
                                clip.extend([int(start), int(end)])
                            self.job["clips"].append(clip)
                            self.job["progress"] = [int(done), int(total)]
                        continue
                    if self.job["action"] == "evaluate" and not line.startswith("Evaluating clip "):
                        continue
                    if self.job["action"] == "dub-render":
                        match = re.fullmatch(r"Dubbing line (\d+)/(\d+)", line)
                    else:
                        match = re.search(
                            r"^(?:Training:.*?\|\s*|Generating segment |Preparing recording |Evaluating clip |Singing (?:note|phrase) )(\d+)/(\d+)",
                            line,
                        )
                    if match:
                        self.job["progress"] = [int(value) for value in match.groups()]
        return process.wait()

    def read_job(self, process):
        code = self.read_output(process)
        with self.lock:
            stopping = self.job["status"] == "stopping"
            if stopping and self.job["action"] == "speak" and not (self.output / self.job["output"]).is_file():
                self.job["output"] = None
            self.job["status"] = "stopped" if stopping else "done" if code == 0 else "failed"
            self.process = None

    def status(self):
        with self.lock:
            if self.job is None:
                return None
            result = {**self.job, "log": list(self.job["log"])}
            if result["action"] == "listen" and result["output"] and self.process is None:
                result["files"] = self.files(inside(self.output, result["output"]), "*.mp3")
            return result

    def stop(self, job_id=None):
        with self.lock:
            if job_id is not None and (not self.job or self.job["id"] != job_id):
                return
            if self.process is not None and self.job["status"] != "stopping":
                try:
                    os.killpg(self.process.pid, signal.SIGINT)
                except ProcessLookupError:
                    return
                self.job["status"] = "stopping"


class Handler(BaseHTTPRequestHandler):
    def __init__(self, workspace, *args, **kwargs):
        self.workspace = workspace
        super().__init__(*args, **kwargs)

    @property
    def host(self):
        return f"127.0.0.1:{self.server.server_port}"

    def respond(self, code, content, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def json(self, value, code=200):
        self.respond(code, json.dumps(value).encode(), "application/json")

    def send_media(self, path, content_type):
        with path.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            start, end = 0, size - 1
            requested = self.headers.get("Range")
            if requested:
                match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", requested)
                if match:
                    first, last = match.groups()
                    if first:
                        start = int(first)
                        end = min(end, int(last)) if last else end
                    elif last:
                        start = max(0, size - int(last))
                if not match or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            remaining = end - start + 1
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(remaining))
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            file.seek(start)
            while remaining:
                block = file.read(min(65536, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def do_GET(self):
        if self.headers.get("Host") != self.host:
            self.send_error(403)
            return
        target = urlsplit(self.path)
        if target.path == "/":
            self.respond(200, Path(__file__).with_name("web.html").read_bytes(), "text/html; charset=utf-8")
        elif target.path == "/recorder-worklet.js":
            self.respond(200, Path(__file__).with_name("recorder-worklet.js").read_bytes(), "text/javascript; charset=utf-8")
        elif target.path == "/listen.js":
            self.respond(200, Path(__file__).with_name("listen.js").read_bytes(), "text/javascript; charset=utf-8")
        elif target.path == "/singing-editor.js":
            self.respond(200, Path(__file__).with_name("singing-editor.js").read_bytes(), "text/javascript; charset=utf-8")
        elif target.path == "/dub.js":
            self.respond(200, Path(__file__).with_name("dub.js").read_bytes(), "text/javascript; charset=utf-8")
        elif target.path == "/api/inventory":
            self.json(self.workspace.inventory())
        elif target.path == "/api/job":
            self.json(self.workspace.status())
        elif target.path == "/api/dub/projects":
            from .dub_projects import list_projects
            self.json({"projects": list_projects(self.workspace)})
        elif target.path == "/api/dub/project":
            project_id = parse_qs(target.query).get("id", [""])[0]
            try:
                from .dub_projects import load_project
                self.json(load_project(self.workspace, project_id))
            except (ValueError, OSError, json.JSONDecodeError, KeyError):
                self.send_error(404)
        elif target.path == "/api/dub/take":
            from .dub_projects import project_folder, take_path
            params = parse_qs(target.query)
            try:
                folder = project_folder(self.workspace, params["id"][0])
                self.send_media(take_path(folder, params["take"][0]), "audio/wav")
            except (BrokenPipeError, ConnectionResetError):
                return
            except (KeyError, ValueError, OSError):
                self.send_error(404)
        elif target.path == "/api/dub/source":
            project_id = parse_qs(target.query).get("id", [""])[0]
            try:
                from .dub_projects import source_path
                path = source_path(self.workspace, project_id)
                self.send_media(path, {
                    ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
                    ".mkv": "video/x-matroska", ".m4v": "video/mp4", ".avi": "video/x-msvideo",
                }.get(path.suffix.lower(), "application/octet-stream"))
            except (BrokenPipeError, ConnectionResetError):
                return
            except (ValueError, OSError):
                self.send_error(404)
        elif target.path == "/api/dub/transcript":
            dub_id = parse_qs(target.query).get("id", [""])[0]
            try:
                if dub_id not in self.workspace.dub_files:
                    raise ValueError
                path = inside(self.workspace.output, f"dubs/{dub_id}/transcript.json")
                transcript = json.loads(path.read_text(encoding="utf-8"))
                if "duration" not in transcript:
                    from .dub_job import duration
                    transcript["duration"] = duration(self.workspace.dub_files[dub_id])
                self.json(transcript)
            except (ValueError, OSError, json.JSONDecodeError):
                self.send_error(404)
        elif target.path == "/api/dub/video":
            dub_id = parse_qs(target.query).get("id", [""])[0]
            try:
                if dub_id not in self.workspace.dub_files:
                    raise ValueError
                path = inside(self.workspace.output, f"dubs/{dub_id}/dubbed.mp4")
                if not path.is_file(): raise ValueError
                self.send_media(path, "video/mp4")
            except (BrokenPipeError, ConnectionResetError):
                return
            except (ValueError, OSError):
                self.send_error(404)
        elif target.path == "/api/experiment":
            name = parse_qs(target.query).get("name", [""])[0]
            try:
                self.json(self.workspace.experiment_results(name))
            except (ValueError, OSError, TypeError, KeyError):
                self.json({"error": "The experiment could not be read."}, 404)
        elif target.path == "/reading":
            query = parse_qs(target.query)
            index = query.get("clip", [""])[0]
            with self.workspace.lock:
                job = self.workspace.reading_job or {}
                if (query.get("id") != [job.get("id")] or not re.fullmatch(r"[0-9]{1,8}", index)
                        or int(index) >= len(job.get("clips", []))):
                    self.send_error(404)
                    return
                path = Path(self.workspace.reading.name) / f"{index}.wav"
            try:
                self.send_media(path, "audio/wav")
            except (BrokenPipeError, ConnectionResetError, FileNotFoundError):
                return
        elif target.path in ("/audio", "/mp3"):
            try:
                path = inside(self.workspace.output, parse_qs(target.query).get("file", [""])[0])
                extension = ".mp3" if target.path == "/mp3" else ".wav"
                if path.suffix.lower() != extension or not path.is_file():
                    raise ValueError
            except (ValueError, OSError):
                self.send_error(404)
                return
            try:
                self.send_media(path, "audio/mpeg" if path.suffix == ".mp3" else "audio/wav")
            except (BrokenPipeError, ConnectionResetError):
                return
        else:
            self.send_error(404)

    def open_book(self, data):
        from .books import extract
        return extract(data)

    def do_POST(self):
        if (self.headers.get("Host") != self.host
                or self.headers.get("Origin") != f"http://{self.host}"):
            self.send_error(403)
            return
        target = urlsplit(self.path)
        if target.path == "/api/dub/project":
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 20_000_000:
                    raise ValueError("Project update is empty or too large.")
                payload = json.loads(self.rfile.read(size))
                from .dub_projects import save_project
                self.json(save_project(self.workspace, payload))
            except (ValueError, OSError, json.JSONDecodeError) as exc:
                self.json({"error": str(exc)}, 400)
            return
        if target.path == "/api/dub/take":
            from .dub_projects import save_take
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 115_200_044:
                    raise ValueError("Choose a recording up to five minutes long.")
                project = parse_qs(target.query).get("id", [""])[0]
                take = save_take(self.workspace, project, self.rfile.read(size))
                self.json({"take": take}, 201)
            except (ValueError, OSError) as exc:
                self.json({"error": str(exc)}, 400)
            return
        if target.path == "/api/dub/upload":
            if self.headers.get_content_type() != "application/octet-stream":
                self.json({"error": "Send one video file per upload."}, 415)
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= MAX_UPLOAD_BYTES:
                    raise ValueError("Choose a video up to 512 MiB.")
                filename = parse_qs(target.query).get("filename", [""])[0]
                ext = Path(recording_name(filename, "video")).suffix.lower()
                if ext not in {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}:
                    raise ValueError("Choose an MP4, MOV, WebM, MKV, M4V or AVI video.")
                dub_id = uuid4().hex
                folder = inside(self.workspace.output, f"dubs/{dub_id}")
                folder.mkdir(parents=True, exist_ok=False)
                video = folder / ("source" + ext)
                remaining = size
                with video.open("wb") as destination:
                    while remaining:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk: raise ValueError("Video upload ended early.")
                        destination.write(chunk)
                        remaining -= len(chunk)
                (folder / "original_filename.txt").write_text(filename, encoding="utf-8")
                self.workspace.dub_files[dub_id] = video
                self.json({"id": dub_id}, 201)
            except (ValueError, OSError) as exc:
                self.json({"error": str(exc)}, 400)
            return
        if target.path == "/api/book":
            from .books import MAX_BOOK

            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= MAX_BOOK:
                    raise ValueError("Choose a book up to 100 MB.")
                sections = self.open_book(self.rfile.read(size))
            except ValueError as exc:
                self.json({"error": str(exc)}, 400)
            except Exception:
                self.json({"error": "Cannot read this file. Choose a valid, unprotected PDF or EPUB."}, 400)
            else:
                self.json(sections)
            return
        if target.path in {"/api/recordings", "/api/reference-upload"}:
            if self.headers.get_content_type() != "application/octet-stream":
                self.json({"error": "Send one audio file per upload."}, 415)
                return
            query = parse_qs(target.query)
            try:
                size = int(self.headers.get("Content-Length", 0))
                name = query.get("name", [""])[0]
                if target.path == "/api/reference-upload":
                    saved = self.workspace.save_upload(self.workspace.reference_uploads, name, self.rfile, size)
                    self.workspace.start({"action": "transcribe-reference", "upload": saved})
                    result = self.workspace.status()
                else:
                    result = self.workspace.upload_recording(query.get("folder", [""])[0], name, self.rfile, size)
            except (ValueError, OSError) as exc:
                self.json({"error": str(exc)}, 400)
                return
            self.json(result, 201)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(403)
            return
        if self.path == "/api/stop":
            self.workspace.stop(self.headers.get("If-Match"))
            self.json(self.workspace.status())
            return
        if self.path != "/api/jobs":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 20_000_000:
                raise ValueError("Request is empty or too large.")
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict):
                raise ValueError("Expected a job request.")
            self.workspace.start(request)
        except (ValueError, OSError) as exc:
            self.json({"error": str(exc)}, 400)
            return
        self.json(self.workspace.status(), 202)

    def log_message(self, format, *args):
        if args and isinstance(args[0], str) and args[0].startswith(("GET /api/job ", "GET /api/inventory ")):
            return
        super().log_message(format, *args)


def main():
    parser = argparse.ArgumentParser(description="Start the local voiceu web UI.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    workspace = Workspace(args.workspace.expanduser().resolve())
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, workspace)) as server:
        print(f"voiceu is available at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            workspace.stop()
            with workspace.lock:
                process = workspace.process
            if process is not None:
                process.wait()


if __name__ == "__main__":
    main()
