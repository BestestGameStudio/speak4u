"""Render timestamped dialogue over a video using saved VoiceU models."""

from pathlib import Path
from copy import copy
from contextlib import contextmanager
from types import SimpleNamespace
import shutil
import subprocess
import tempfile
import gc
import re
from difflib import SequenceMatcher

import numpy as np
import soundfile as sf


def _run(command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Media rendering failed.")
    return result.stdout.strip()


_active_adapter = None
_active_model = None


def _synthesize(adapter, text, destination):
    global _active_adapter, _active_model
    from .cli import _load_for_inference, _selected_base, synthesize

    family = _selected_base(None, adapter)[1]
    short_spark = family != "qwen3_tts" and len(re.findall(r"[\w']+", text)) < 10

    args = SimpleNamespace(
        model=None, adapter=str(adapter), reference=None, reference_text=None,
        pronunciation=[], longer_phrases=True, speaker=None, max_tokens=400 if short_spark else 1250,
        max_seq_length=1024, text=text, output=str(destination),
    )
    key = str(adapter.resolve())
    if key != _active_adapter:
        _active_model = None
        gc.collect()
        _active_model = _load_for_inference(args, args.adapter)
        _active_adapter = key
    _synthesize_recover(args, _active_model, synthesize, Path(destination))
    try:
        words = _word_times(Path(destination), text)
        score = _match_score(text, words)
    except Exception:
        return []
    if (family == "qwen3_tts" or score is None
            or len(re.findall(r"[\w']+", text)) < 5 or score >= 0.5):
        return words
    with tempfile.TemporaryDirectory(prefix="voiceu-dub-retry-") as temporary:
        retry = Path(temporary) / "retry.wav"
        try:
            with _reduced_lora_strength(_active_model):
                _synthesize_split(args, _active_model, synthesize, text, retry, 0)
            retry_words = _word_times(retry, text)
            retry_score = _match_score(text, retry_words)
            if retry_score is not None and retry_score > score:
                shutil.copyfile(retry, destination)
        except Exception as exc:
            from .cli import SparkTokenLimitError
            if not isinstance(exc, SparkTokenLimitError):
                raise
            return words
        return retry_words if retry_score is not None and retry_score > score else words
    return words


def _split_text(text):
    words = text.split()
    if len(words) < 3:
        return None
    midpoint = len(words) // 2
    left, right = " ".join(words[:midpoint]), " ".join(words[midpoint:])
    if not re.search(r"[.!?,;:]$", left):
        left += ","
    return left, right


@contextmanager
def _reduced_lora_strength(model, factor=0.55):
    """Temporarily lower active adapter scales for a Spark recovery attempt."""
    root = getattr(model, "model", None)
    named_modules = getattr(root, "named_modules", None)
    modules = []
    if named_modules:
        modules = [module for _, module in named_modules()
                   if hasattr(module, "lora_a") and hasattr(module, "scale")]
    original = [(module, module.scale) for module in modules]
    try:
        for module, scale in original:
            module.scale = scale * factor
        yield
    finally:
        for module, scale in original:
            module.scale = scale


def _synthesize_split(args, model, synthesize, text, output, depth):
    from .cli import SparkTokenLimitError

    task = copy(args)
    task.text, task.output = text, str(output)
    try:
        synthesize(task, model)
        return
    except SparkTokenLimitError:
        if depth >= 2 or len(text.split()) < 3:
            raise SparkTokenLimitError(
                f"Spark-TTS could not fit {text!r} within the token limit after bounded phrase splitting. "
                "Shorten this line or increase the Spark token limit."
            )
    parts = _split_text(text)
    if not parts:
        raise SystemExit(f"Spark-TTS could not fit {text!r} within the token limit.")
    with tempfile.TemporaryDirectory(prefix="voiceu-dub-parts-") as temporary:
        paths = [Path(temporary) / f"part-{index}.wav" for index in range(2)]
        for part, path in zip(parts, paths):
            _synthesize_split(args, model, synthesize, part, path, depth + 1)
        from .cli import _join_speech
        chunks, sample_rate = [], None
        for path in paths:
            audio, current_rate = sf.read(path, dtype="float32")
            if audio.ndim > 1:
                audio = audio.mean(axis=1)
            if sample_rate is not None and sample_rate != current_rate:
                raise RuntimeError("Spark-TTS changed sample rate between recovered phrases.")
            sample_rate = current_rate
            chunks.append((audio, 0.08))
        sf.write(output, _join_speech(chunks, sample_rate), sample_rate)


def _synthesize_recover(args, model, synthesize, output):
    from .cli import SparkTokenLimitError

    task = copy(args)
    task.output = str(output)
    try:
        synthesize(task, model)
        return
    except SparkTokenLimitError:
        pass
    original = args.text
    with _reduced_lora_strength(model):
        # One punctuation retry gives Spark an alternate tokenization before splitting.
        punctuated = re.sub(r"[.!?]+$", ",", original.strip())
        if punctuated == original.strip():
            punctuated += "."
        with tempfile.TemporaryDirectory(prefix="voiceu-dub-punct-") as temporary:
            alternate = Path(temporary) / "alternate.wav"
            retry_args = copy(args)
            retry_args.text, retry_args.output = punctuated, str(alternate)
            try:
                synthesize(retry_args, model)
                shutil.copyfile(alternate, output)
                return
            except SparkTokenLimitError:
                pass
        try:
            _synthesize_split(args, model, synthesize, original, output, 0)
        except SparkTokenLimitError as exc:
            raise SparkTokenLimitError(
                f"Could not synthesize dialogue line {original!r} after punctuation retry and bounded phrase splitting. "
                "Shorten the line or increase the Spark token limit."
            ) from exc


def _match_score(expected, words):
    wanted = re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", expected.lower())
    observed = [token for item in words for token in
                re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", item.get("word", "").lower())]
    if not wanted or not observed:
        return None
    matcher = SequenceMatcher(a=wanted, b=observed, autojunk=False)
    return sum(block.size for block in matcher.get_matching_blocks()) / len(wanted)


def _atempo_filter(speed):
    """Build legal ffmpeg atempo stages for an arbitrary positive speed."""
    if speed <= 0:
        raise ValueError("Dialogue duration must be positive.")
    stages = []
    while speed > 2:
        stages.append("atempo=2")
        speed /= 2
    while speed < 0.5:
        stages.append("atempo=0.5")
        speed /= 0.5
    stages.append(f"atempo={speed:.8f}")
    return ",".join(stages)


def _word_times(path, expected):
    """Whisper word timings for a generated clip, used to remove model add-ons."""
    from .cli import WHISPER_FILES, _model_path
    from .dub_analysis import WHISPER_MODEL
    import mlx_whisper

    model = str(_model_path(WHISPER_MODEL, WHISPER_FILES))
    language = "en" if re.search(r"[A-Za-z]", expected) else None
    result = mlx_whisper.transcribe(str(path), path_or_hf_repo=model, word_timestamps=True,
                                    language=language,
                                    condition_on_previous_text=False, verbose=None)
    return [word for segment in result.get("segments", []) for word in segment.get("words", [])]


def _trim_words(audio, rate, expected, words):
    """Keep the matched spoken span, dropping leading/trailing TTS hallucinations."""
    tokens = lambda text: re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower())
    wanted = tokens(expected)
    observed = [tokens(item.get("word", "")) for item in words]
    observed_flat = [token for group in observed for token in group]
    if not wanted or not observed_flat:
        return audio
    matcher = SequenceMatcher(a=wanted, b=observed_flat, autojunk=False)
    blocks = [block for block in matcher.get_matching_blocks() if block.size]
    matched = sum(block.size for block in blocks)
    if matched < max(2, int(len(wanted) * 0.55)):
        return audio
    first = min(block.b for block in blocks)
    last = max(block.b + block.size for block in blocks)
    first_expected = min(block.a for block in blocks)
    last_expected = max(block.a + block.size for block in blocks)
    first = max(0, first - first_expected)
    last = min(len(observed_flat), last + len(wanted) - last_expected)
    flattened = []
    for entry in words:
        word_tokens = tokens(entry.get("word", ""))
        for token in word_tokens:
            flattened.append((token, float(entry.get("start", 0)), float(entry.get("end", 0))))
    if len(flattened) != len(observed_flat):
        return audio
    start = max(0, round((flattened[first][1] - 0.045) * rate))
    stop = min(len(audio), round((flattened[last - 1][2] + 0.10) * rate))
    return audio[start:stop] if stop > start else audio


def _normalize(audio):
    rms = float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0
    if rms < 1e-5:
        return audio
    return audio * min(4.0, 0.12 / rms, 0.90 / float(np.max(np.abs(audio))))


def _trim_silence(audio, rate):
    if not len(audio):
        return audio
    frame = max(1, rate // 100)
    padded = np.pad(audio, (0, (-len(audio)) % frame))
    rms = np.sqrt(np.mean(padded.reshape(-1, frame) ** 2, axis=1))
    active = np.flatnonzero(rms > max(0.0004, float(rms.max()) * 0.025))
    if not len(active):
        return audio
    left = max(0, int(active[0]) * frame - round(rate * 0.05))
    right = min(len(audio), (int(active[-1]) + 1) * frame + round(rate * 0.12))
    return audio[left:right]


def _compact_pauses(audio, rate, threshold=0.25, keep=0.13):
    """Shorten only long internal low energy gaps, preserving spoken samples."""
    frame = max(1, round(rate * 0.02))
    count = len(audio) // frame
    if count < 2:
        return audio
    blocks = audio[:count * frame].reshape(count, frame)
    rms = np.sqrt(np.mean(blocks ** 2, axis=1))
    quiet = rms < max(0.0005, float(rms.max()) * 0.035)
    edges = np.diff(np.r_[False, quiet, False].astype(np.int8))
    spans = list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))
    output, cursor = [], 0
    minimum = round(threshold * rate / frame)
    keep_frames = max(1, round(keep * rate / frame))
    for left, right in spans:
        if left == 0 or right == count or right - left <= minimum:
            continue
        cut = right - left - keep_frames
        output.append(audio[cursor:left * frame])
        cursor = (left + cut) * frame
    if not output:
        return audio
    output.append(audio[cursor:])
    return np.concatenate(output)


def _render(video, segments, voices, output, synthesize):
    video, output = Path(video), Path(output)
    if not video.is_file():
        raise FileNotFoundError(video)
    if not segments:
        raise ValueError("At least one dialogue segment is required.")
    normalized = []
    for index, segment in enumerate(segments):
        try:
            start, end = float(segment["start"]), float(segment["end"])
            text, speaker = segment["text"], segment["speaker"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid dialogue segment {index}.") from exc
        take = segment.get("take") if segment.get("useTake", True) else None
        if start < 0 or end <= start or not isinstance(text, str) or (not take and not text.strip()):
            raise ValueError(f"Invalid dialogue segment {index}.")
        manual_timing = segment.get("manualTiming", False)
        if not isinstance(manual_timing, bool):
            raise ValueError(f"Dialogue segment {index} has invalid manual timing.")
        if not take and speaker not in voices:
            raise ValueError(f"No saved voice model for speaker {speaker!r}.")
        normalized.append((start, end, text.strip(), speaker, manual_timing, take))
    normalized.sort(key=lambda item: item[0])
    for index, (previous, current) in enumerate(zip(normalized, normalized[1:])):
        if current[0] < previous[1]:
            raise ValueError(f"Dialogue lines {index + 1} and {index + 2} overlap. Adjust their timestamps.")
    next_start = {index: normalized[index + 1][0] for index in range(len(normalized) - 1)}
    output.parent.mkdir(parents=True, exist_ok=True)
    duration = float(_run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                           "-of", "default=noprint_wrappers=1:nokey=1", str(video)]))
    if any(segment[1] > duration for segment in normalized):
        raise ValueError("Dialogue timestamps must stay within the video duration.")
    rate = 48000
    with tempfile.TemporaryDirectory(prefix="voiceu-dub-") as temporary:
        root = Path(temporary)
        timeline = np.zeros(int(np.ceil(duration * rate)), dtype=np.float32)
        groups = {}
        completed = 0
        for index, row in enumerate(normalized):
            start, end, _, speaker, _, take = row
            if take:
                from .dub_projects import take_path
                recording = take_path(video.parent, take)
                # Keep the actor's pauses and speed. A shorter take leaves silence.
                audio, source_rate = sf.read(recording, dtype="float32")
                if source_rate != rate:
                    from scipy.signal import resample_poly
                    audio = resample_poly(audio, rate, source_rate)
                begin = round(start * rate)
                stop = min(round(end * rate), begin + len(audio))
                timeline[begin:stop] += audio[:stop - begin]
                completed += 1
                print(f"Dubbing line {completed}/{len(normalized)}", flush=True)
                continue
            adapter = str(Path(voices[speaker]))
            groups.setdefault(adapter, []).append((index, row))
        for adapter, rows in groups.items():
            for index, (start, end, text, speaker, manual_timing, _) in rows:
                generated = root / f"{index}.wav"
                recognized_words = synthesize(Path(adapter), text, generated)
                audio, source_rate = sf.read(generated, dtype="float32")
                if audio.ndim > 1:
                    audio = audio.mean(axis=1)
                if not len(audio) or float(np.max(np.abs(audio))) < 1e-5:
                    raise ValueError(f"Voice model produced unusable audio for segment {index}.")
                # Whisper timings strip leading junk and trailing model fillers
                # (for example, an unsolicited "um" after a complete line).
                try:
                    if recognized_words is None:
                        recognized_words = _word_times(generated, text)
                    audio = _trim_words(audio, source_rate, text, recognized_words)
                except Exception:
                    pass
                audio = _normalize(_compact_pauses(_trim_silence(audio, source_rate), source_rate))
                cleaned = root / f"clean-{index}.wav"
                sf.write(cleaned, audio, source_rate)
                clip = root / f"fit-{index}.wav"
                target_duration = end - start
                natural_duration = len(audio) / source_rate
                # Use the line plus its available gap, capped at 400 ms borrowed
                # beyond its transcript end. Leave a small guard before the next line.
                if manual_timing:
                    available = target_duration
                elif index in next_start:
                    available = max(0.001, min(next_start[index] - start - 0.04,
                                               target_duration + 0.4))
                else:
                    available = max(0.001, min(duration - start, target_duration + 0.4))
                speed = max(1.0, natural_duration / available)
                _run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(cleaned),
                      "-af", _atempo_filter(speed),
                      "-ar", str(rate), "-ac", "1", str(clip)])
                fitted, _ = sf.read(clip, dtype="float32")
                if manual_timing:
                    fitted = fitted[:max(1, round(target_duration * rate))]
                fade = min(round(rate * 0.01), len(fitted) // 2)
                if fade:
                    fitted[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
                    fitted[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
                begin = round(start * rate)
                stop = begin + len(fitted)
                if stop > len(timeline):
                    timeline = np.pad(timeline, (0, stop - len(timeline)))
                timeline[begin:stop] += fitted
                completed += 1
                print(f"Dubbing line {completed}/{len(normalized)}", flush=True)
        dubbed = root / "dialogue.wav"
        sf.write(dubbed, np.clip(timeline, -1, 1), rate)
        draft = output.with_name(output.stem + ".partial.mp4")
        try:
            codec = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name", "-of", "default=noprint_wrappers=1:nokey=1", str(video)])
            command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(video), "-i", str(dubbed),
                       "-map", "0:v:0", "-map", "1:a:0"]
            if codec == "h264" and len(timeline) / rate <= duration + 1 / rate:
                command += ["-c:v", "copy"]
            else:
                command += ["-vf", f"tpad=stop_mode=clone:stop_duration={max(0, len(timeline) / rate - duration):.3f}",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium"]
            command += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(draft)]
            _run(command)
            draft.replace(output)
        finally:
            draft.unlink(missing_ok=True)
    return output


def render(video: Path, segments: list[dict], voices: dict, output: Path):
    """Dub dialogue into ``video`` and write an H.264-compatible MP4 audio track.

    ``voices`` maps each segment speaker to a saved VoiceU adapter directory.
    Recorded takes play at their original speed within the line interval.
    """
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("Install ffmpeg and ffprobe to render dubbed video.")
    return _render(video, segments, voices, output, _synthesize)
