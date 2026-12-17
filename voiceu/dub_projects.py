"""Persistent editor drafts and safe lookup for local dubbing projects."""
from __future__ import annotations

import io
import json
import math
import os
import re
import tempfile
import wave
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .dub_job import duration as video_duration
from .web import inside


ID_PATTERN = re.compile(r"[0-9a-f]{32}\Z")


def project_folder(workspace, project_id: str) -> Path:
    if not isinstance(project_id, str) or not ID_PATTERN.fullmatch(project_id):
        raise ValueError("Invalid dubbing project id.")
    root = inside(workspace.output.resolve(), "dubs")
    folder = inside(workspace.output.resolve(), f"dubs/{project_id}")
    if (not folder.is_dir() or folder.is_symlink() or folder.parent != root.resolve()
            or folder.name != project_id):
        raise ValueError("Dubbing project not found.")
    return folder


def take_path(folder: Path, take: str) -> Path:
    if not isinstance(take, str) or not ID_PATTERN.fullmatch(take):
        raise ValueError("Invalid recording ID.")
    path = folder / f"take-{take}.wav"
    if path.is_symlink() or not path.is_file():
        raise ValueError("Recording missing. Record this line again.")
    return path


def save_take(workspace, project_id: str, data: bytes) -> str:
    folder = project_folder(workspace, project_id)
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            rate, count = wav.getframerate(), wav.getnframes()
            if (wav.getnchannels() != 1 or wav.getsampwidth() != 2 or not 8000 <= rate <= 192000
                    or not 0 < count <= 300 * rate or len(wav.readframes(count)) != count * 2):
                raise ValueError("Expected a mono PCM recording up to five minutes long.")
    except (wave.Error, EOFError) as exc:
        raise ValueError("Invalid WAV recording.") from exc
    take = uuid4().hex
    with (folder / f"take-{take}.wav").open("xb") as file:
        file.write(data)
    return take


def source_path(workspace, project_id: str) -> Path:
    folder = project_folder(workspace, project_id)
    matches = [path for path in folder.glob("source.*") if path.is_file() and not path.is_symlink()]
    if len(matches) != 1 or not matches[0].resolve().is_relative_to(folder.resolve()):
        raise ValueError("Original video not found.")
    workspace.dub_files[project_id] = matches[0]
    return matches[0]


def list_projects(workspace) -> list[dict]:
    projects = []
    root = inside(workspace.output.resolve(), "dubs")
    if not root.is_dir():
        return projects
    for folder in root.iterdir():
        try:
            path = source_path(workspace, folder.name)
            stamp = folder / "draft.json"
            transcript = folder / "transcript.json"
            job = folder / "job.json"
            if not stamp.is_file() and not transcript.is_file():
                continue
            updated = max(p.stat().st_mtime for p in (stamp, transcript, job, path) if p.is_file())
            original = folder / "original_filename.txt"
            name = original.read_text(encoding="utf-8").strip() if original.is_file() else ""
            if not name:
                name = path.stem if path.stem != "source" else ""
            if not name:
                recovered = _recover_legacy(workspace, folder)
                name = (recovered.get("segments") or [{}])[0].get("text", "Untitled dub")[:50]
            projects.append({"id": folder.name, "name": name,
                             "updated": datetime.fromtimestamp(updated, timezone.utc).isoformat(timespec="milliseconds")})
        except (OSError, ValueError, UnicodeError):
            continue
    return sorted(projects, key=lambda row: row["updated"], reverse=True)


def load_project(workspace, project_id: str) -> dict:
    source = source_path(workspace, project_id)
    folder = project_folder(workspace, project_id)
    draft = folder / "draft.json"
    if draft.is_file():
        data = json.loads(draft.read_text(encoding="utf-8"))
    else:
        data = _recover_legacy(workspace, folder)
    original = folder / "original_filename.txt"
    name = (original.read_text(encoding="utf-8").strip() if original.is_file() else source.name)
    return {"id": project_id, "name": name, "duration": video_duration(source),
            "segments": data.get("segments", []), "speakers": data.get("speakers", []),
            "voices": data.get("voices", {})}


def _recover_legacy(workspace, folder):
    job = _read_json(folder / "job.json") or {}
    transcript = _read_json(folder / "transcript.json") or {}
    segments = job.get("segments") or transcript.get("segments") or []
    speakers = sorted({s.get("speaker") for s in segments
                       if isinstance(s, dict) and isinstance(s.get("speaker"), str)})
    voices = {}
    for speaker, value in (job.get("voices") or {}).items():
        try:
            path = Path(value).resolve()
            if path.is_relative_to(workspace.runs.resolve()):
                voices[speaker] = path.relative_to(workspace.runs.resolve()).as_posix()
        except (TypeError, OSError, ValueError):
            continue
    return {"segments": segments, "speakers": speakers, "voices": voices}


def _read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def save_project(workspace, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Expected a project object.")
    project_id = payload.get("id")
    source = source_path(workspace, project_id)
    folder = project_folder(workspace, project_id)
    prior_path = folder / "draft.json"
    prior = _read_json(prior_path) or _recover_legacy(workspace, folder)
    current = dict(prior)
    if "segments" in payload:
        if not isinstance(payload["segments"], list) or len(payload["segments"]) > 20_000:
            raise ValueError("Segments must be a list of at most 20,000 items.")
        current["segments"] = [_clean_segment(s) for s in payload["segments"]]
        for segment in current["segments"]:
            if "take" in segment:
                take_path(folder, segment["take"])
    if "speakers" in payload:
        speakers = payload["speakers"]
        if (not isinstance(speakers, list) or len(speakers) > 100
                or not all(isinstance(s, str) and 0 < len(s.strip()) <= 80 for s in speakers)):
            raise ValueError("Invalid speaker list.")
        current["speakers"] = list(dict.fromkeys(s.strip() for s in speakers))
    if "voices" in payload:
        voices = payload["voices"]
        if not isinstance(voices, dict) or len(voices) > 100:
            raise ValueError("Invalid voice assignments.")
        merged = dict(current.get("voices", {}))
        for speaker, value in voices.items():
            if not isinstance(speaker, str) or not isinstance(value, str):
                raise ValueError("Invalid voice assignment.")
            if value:
                merged[speaker] = _relative_voice(workspace, value)
            else:
                merged.pop(speaker, None)
        current["voices"] = merged
    # Confirm source identity is still inside this project before touching its draft.
    if not source.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Invalid original video path.")
    fd, temp_name = tempfile.mkstemp(prefix=".draft-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(current, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, prior_path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return {"saved": True}


def _clean_segment(segment):
    if not isinstance(segment, dict):
        raise ValueError("Invalid transcript segment.")
    clean = {}
    for key in ("start", "end", "text", "speaker", "manualTiming", "take", "useTake"):
        if key not in segment:
            continue
        value = segment[key]
        if key in {"start", "end"}:
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value)):
                raise ValueError("Invalid segment timestamp.")
        elif key == "text":
            if not isinstance(value, str) or len(value) > 5000:
                raise ValueError("Invalid segment text.")
        elif key == "speaker":
            if not isinstance(value, str) or len(value) > 80:
                raise ValueError("Invalid segment speaker.")
        elif key in ("manualTiming", "useTake") and not isinstance(value, bool):
            raise ValueError(f"Invalid {key} flag.")
        clean[key] = value
    return clean


def _relative_voice(workspace, value):
    candidate = Path(value)
    runs = workspace.runs.resolve()
    path = candidate.resolve() if candidate.is_absolute() else inside(runs, value)
    if not path.is_relative_to(runs) or path == runs:
        raise ValueError("Voice paths must stay inside the adapters folder.")
    if path.is_symlink() or not (path / "adapters.safetensors").is_file():
        raise ValueError("Voice path is not a saved adapter.")
    return path.relative_to(runs).as_posix()
