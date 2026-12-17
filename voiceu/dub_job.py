"""Validation and execution helpers for local video dubbing jobs."""

import json
import math
from pathlib import Path
import subprocess

from .web import inside

MAX_DUB_SEGMENTS = 20_000


def duration(video: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
        check=True, capture_output=True, text=True,
    )
    value = float(json.loads(result.stdout)["format"]["duration"])
    if value <= 0:
        raise ValueError("Video duration is unavailable.")
    return value


def validate_render(request, video: Path, runs: Path):
    segments = request.get("segments")
    voices = request.get("voices")
    if not isinstance(segments, list) or not segments or len(segments) > MAX_DUB_SEGMENTS:
        raise ValueError("Add transcript segments before rendering.")
    if not isinstance(voices, dict):
        raise ValueError("Assign a saved voice to every speaker.")
    limit = duration(video)
    clean = []
    speakers = set()
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("Invalid transcript segment.")
        start, end = segment.get("start"), segment.get("end")
        text, speaker = segment.get("text"), segment.get("speaker")
        if (isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start)
                or isinstance(end, bool) or not isinstance(end, (int, float))
                or not math.isfinite(end) or start < 0 or end <= start or end > limit):
            raise ValueError("Transcript timestamps must be positive, ordered, and within the uploaded video duration.")
        manual_timing = segment.get("manualTiming", False)
        if not isinstance(manual_timing, bool):
            raise ValueError("Manual timing must be true or false.")
        if not isinstance(segment.get("useTake", True), bool):
            raise ValueError("Invalid recording selection.")
        recorded = "take" in segment and segment.get("useTake", True)
        if not isinstance(text, str) or (not recorded and not text.strip()) or len(text) > 5000:
            raise ValueError("Each transcript segment needs text up to 5,000 characters.")
        if not isinstance(speaker, str) or not speaker.strip() or len(speaker) > 80:
            raise ValueError("Each transcript segment needs a speaker.")
        speaker = speaker.strip()
        row = {"start": float(start), "end": float(end), "text": text.strip(), "speaker": speaker,
               "manualTiming": manual_timing}
        if recorded:
            from .dub_projects import take_path
            take_path(video.parent, segment["take"])
            row["take"] = segment["take"]
        else:
            speakers.add(speaker)
        clean.append(row)
    clean.sort(key=lambda segment: segment["start"])
    for previous, current in zip(clean, clean[1:]):
        if current["start"] < previous["end"]:
            raise ValueError("Transcript lines cannot overlap. Adjust their start or end times.")
    if set(voices) != speakers:
        raise ValueError("Choose exactly one saved voice for every transcript speaker.")
    resolved = {}
    for speaker, path in voices.items():
        if not isinstance(path, str):
            raise ValueError("Choose a saved voice model for every speaker.")
        runs = runs.resolve()
        candidate = Path(path)
        model = candidate.resolve() if candidate.is_absolute() else inside(runs, path)
        if not model.is_relative_to(runs.resolve()) or not (model / "adapters.safetensors").is_file():
            raise ValueError("Voice models must be saved adapters in the workspace.")
        config = model / "adapter_config.json"
        if not config.is_file():
            raise ValueError("Voice models must be saved adapters in the workspace.")
        from .models import adapter_family
        from .web import saved_voice_files
        if not saved_voice_files(model, adapter_family(model)):
            raise ValueError("Choose an adapter with a saved voice model.")
        resolved[speaker] = str(model)
    return clean, resolved


def prepare(workspace, request):
    """Validate a dubbing request and return subprocess arguments and job metadata."""
    action = request.get("action")
    dub_id = request.get("id")
    if not isinstance(dub_id, str) or len(dub_id) != 32 or any(c not in "0123456789abcdef" for c in dub_id):
        raise ValueError("Invalid video upload id.")
    try:
        uploaded_video = workspace.dub_files[dub_id]
    except KeyError as exc:
        raise ValueError("Upload this video before starting a dubbing job.") from exc
    folder = inside(workspace.output.resolve(), "dubs/" + dub_id)
    video = inside(folder, "source" + uploaded_video.suffix)
    payload = folder / "job.json"
    if action == "dub-render":
        segments, voices = validate_render(request, video, workspace.runs)
        payload.write_text(json.dumps({"segments": segments, "voices": voices}), encoding="utf-8")
    else:
        speaker_count = request.get("speakerCount")
        if speaker_count is not None and (isinstance(speaker_count, bool)
                                          or not isinstance(speaker_count, int)
                                          or not 1 <= speaker_count <= 12):
            raise ValueError("Speaker count must be Auto or between 1 and 12.")
        hint = request.get("transcriptionHint", "")
        if not isinstance(hint, str) or len(hint) > 500:
            raise ValueError("Transcription hint must be up to 500 characters.")
        payload.write_text(json.dumps({"speakerCount": speaker_count,
                                       "transcriptionHint": hint.strip()}), encoding="utf-8")
    return ["-m", "voiceu.dub_job", action, str(video), str(folder), str(payload)], None, dub_id


def main():
    import sys
    action, video, folder, payload = sys.argv[1:]
    video, folder, payload = Path(video), Path(folder), Path(payload)
    if action == "dub-analyze":
        from .dub_analysis import analyze
        request = json.loads(payload.read_text(encoding="utf-8")) if payload.is_file() else {}
        result = analyze(video, speaker_count=request.get("speakerCount"),
                         initial_prompt=request.get("transcriptionHint") or None)
        if not isinstance(result, list):
            raise ValueError("Transcript analysis returned invalid data.")
        (folder / "transcript.json").write_text(
            json.dumps({"segments": result, "duration": duration(video)}), encoding="utf-8")
    else:
        from .dub_render import render
        request = json.loads(payload.read_text(encoding="utf-8"))
        render(video, request["segments"], request["voices"], folder / "dubbed.mp4")
    print("Dub job complete.", flush=True)


if __name__ == "__main__":
    main()
