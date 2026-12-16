"""Local transcription and speaker grouping for video dubbing."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


def analyze(video: Path, speaker_count: int | None = None,
            initial_prompt: str | None = None) -> list[dict]:
    """Return timestamped transcript turns with locally clustered speakers.

    Transcription uses MLX Whisper. Speaker grouping globally centers and clusters
    normalized local voice features, adapting the speaker count when unspecified.
    """
    video = Path(video)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
        check=True, capture_output=True, text=True,
    )
    video_duration = float(probe.stdout.strip())
    with tempfile.TemporaryDirectory(prefix="voiceu-dub-") as directory:
        wav = Path(directory) / "audio.wav"
        _extract_audio(video, wav)
        audio, rate = sf.read(wav, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        duration = len(audio) / rate
        import mlx_whisper

        segments = _transcribe_chunks(audio, rate, mlx_whisper,
                                      initial_prompt=initial_prompt)
        segments = _turn_segments(segments)
        segments = _refine_turn_boundaries(audio, rate, segments)
        rows = []
        for segment in segments:
            start = max(0.0, float(segment["start"]))
            end = min(duration, video_duration, float(segment["end"]))
            if end <= start:
                continue
            left, right = round(start * rate), round(end * rate)
            chunk = audio[left:right]
            rows.append({"start": start, "end": end, "text": str(segment["text"]).strip(),
                         "_group": segment.get("_source_segment"),
                         "_embedding": _voice_feature(chunk, rate)})
        rows = _round_nonoverlapping(rows, duration)
    rows = [row for row in rows if row["_embedding"] is not None]
    labels = _cluster([row.pop("_embedding") for row in rows], speaker_count=speaker_count)
    groups = {}
    for row, label in zip(rows, labels):
        if row.get("_group") is not None:
            groups.setdefault(row["_group"], []).append(label)
    groups = {group: max(set(values), key=values.count) for group, values in groups.items()}
    for row, label in zip(rows, labels):
        label = groups.get(row.pop("_group", None), label)
        row["speaker"] = f"Speaker {label}"
    return rows


def _transcribe_chunks(audio: np.ndarray, rate: int, whisper, *,
                       initial_prompt: str | None = None,
                       max_chunk_seconds: float = 22.0) -> list[dict]:
    """Transcribe independently at nearby silences to prevent long-form drift."""
    cuts = _silence_chunk_boundaries(audio, rate, max_chunk_seconds)
    output = []
    options = {"path_or_hf_repo": WHISPER_MODEL, "word_timestamps": True,
               "temperature": 0.0, "verbose": False}
    if initial_prompt and initial_prompt.strip():
        options["initial_prompt"] = initial_prompt.strip()
    for left, right in zip(cuts, cuts[1:]):
        result = whisper.transcribe(audio[left:right], **options)
        offset = left / rate
        for segment in result.get("segments", []):
            adjusted = dict(segment)
            adjusted["start"] = float(segment.get("start", 0)) + offset
            adjusted["end"] = float(segment.get("end", 0)) + offset
            if "words" in segment:
                adjusted["words"] = [dict(word, start=float(word["start"]) + offset,
                                           end=float(word["end"]) + offset)
                                     for word in segment["words"]]
            output.append(adjusted)
    return output


def _silence_chunk_boundaries(audio: np.ndarray, rate: int,
                              max_chunk_seconds: float) -> list[int]:
    """Find long low-energy windows near chunk limits, falling back to hard cuts."""
    wave = np.asarray(audio, dtype=np.float32).reshape(-1)
    total = len(wave)
    if total == 0:
        return [0, 0]
    frame = max(1, round(rate * 0.02))
    count = int(np.ceil(total / frame))
    padded = np.pad(wave, (0, count * frame - total)).reshape(count, frame)
    energy = np.sqrt(np.mean(padded * padded, axis=1))
    threshold = max(0.002, float(np.percentile(energy, 90)) * 0.035)
    silent = energy <= threshold
    runs = []
    starts = np.flatnonzero(silent & np.r_[True, ~silent[:-1]])
    ends = np.flatnonzero(silent & np.r_[~silent[1:], True]) + 1
    for start, end in zip(starts, ends):
        if (end - start) * frame / rate >= 0.22:
            runs.append((int(start * frame), min(total, int(end * frame))))
    cuts = [0]
    current = 0
    max_samples = round(max_chunk_seconds * rate)
    while total - current > max_samples:
        min_chunk = min(round(8 * rate), max_samples // 3)
        low = current + min_chunk
        high = min(total - min_chunk, current + max_samples)
        options = [run for run in runs if low <= (run[0] + run[1]) // 2 <= high]
        if options:
            left, right = max(options, key=lambda run: (run[1] - run[0], -abs((run[0] + run[1]) // 2 - high)))
            cut = (left + right) // 2
        else:
            cut = high
        if cut <= current:
            break
        cuts.append(cut)
        current = cut
    if cuts[-1] != total:
        cuts.append(total)
    return cuts


def _turn_segments(segments: list[dict], pause: float = 0.65) -> list[dict]:
    """Split at substantial word gaps and remove near-empty or silent fragments."""
    turns = []
    for source_index, segment in enumerate(segments):
        words = segment.get("words", [])
        if not words:
            groups = [segment]
        else:
            word_groups = []
            current = [words[0]]
            for word in words[1:]:
                if float(word["start"]) - float(current[-1]["end"]) >= pause:
                    word_groups.append(current)
                    current = []
                current.append(word)
            word_groups.append(current)
            groups = ([segment] if len(word_groups) == 1 else
                      [_words_segment(group) for group in word_groups])
        for turn in groups:
            start = float(turn.get("start", 0))
            end = float(turn.get("end", 0))
            text = str(turn.get("text", "")).strip()
            duration = end - start
            if (text and duration >= 0.12
                    and float(segment.get("no_speech_prob", 0)) < 0.8):
                turn["_source_segment"] = source_index
                turns.append(turn)
    return turns


def _words_segment(words: list[dict]) -> dict:
    return {"start": float(words[0]["start"]), "end": float(words[-1]["end"]),
            "text": "".join(str(word.get("word", "")) for word in words).strip()}


def _refine_turn_boundaries(audio: np.ndarray, rate: int, segments: list[dict],
                            window: float = 0.5) -> list[dict]:
    """Trim leading silence to speech energy with a small onset safety margin."""
    wave = np.asarray(audio, dtype=np.float32).reshape(-1)
    frame = max(1, round(rate * 0.01))
    hop = max(1, round(rate * 0.005))
    envelope = np.asarray([
        np.sqrt(np.mean(wave[start:min(start + frame, len(wave))] ** 2))
        for start in range(0, len(wave), hop)
    ])
    if not envelope.size:
        return segments
    refined = []
    frame_step = hop / rate
    for index, segment in enumerate(segments):
        row = dict(segment)
        start, end = float(row["start"]), float(row["end"])
        prior_end = float(segments[index - 1]["end"]) if index else 0.0
        next_start = float(segments[index + 1]["start"]) if index + 1 < len(segments) else len(wave) / rate
        left_time = max(prior_end + 0.12, start - window)
        right_time = min(start + window, end, next_start - 0.025)
        left = max(0, int(left_time / frame_step))
        right = min(len(envelope), int(right_time / frame_step) + 1)
        local = envelope[left:right]
        if local.size:
            floor = float(np.percentile(local, 20))
            threshold = max(0.003, floor * 3.0, float(local.max()) * 0.25)
            active = np.flatnonzero(local >= threshold) + left
            onset = next((frame_index for frame_index in active
                          if frame_index + 1 in active), None)
            if onset is not None:
                start = max(start, float(onset * frame_step - 0.025))
        # Keep the Whisper end unless waveform energy shows a nearby speech tail.
        tail_left = max(0, int((end - 0.05) / frame_step))
        tail_right = min(len(envelope), int((min(end + 0.12, next_start - 0.025)) / frame_step) + 1)
        tail = envelope[tail_left:tail_right]
        if tail.size:
            floor = float(np.percentile(tail, 20))
            threshold = max(0.002, floor * 2.5, float(tail.max()) * 0.12)
            active_tail = np.flatnonzero(tail >= threshold)
            if active_tail.size:
                end = min(end + 0.12, next_start - 0.025,
                          (tail_left + int(active_tail[-1])) * frame_step + frame / rate)
        row["start"] = max(0.0, start)
        row["end"] = min(len(wave) / rate, end)
        refined.append(row)
    for index in range(len(refined) - 1):
        if refined[index]["end"] > refined[index + 1]["start"]:
            boundary = (refined[index]["end"] + refined[index + 1]["start"]) / 2
            refined[index]["end"] = boundary
            refined[index + 1]["start"] = boundary
    return refined


def _round_nonoverlapping(rows: list[dict], duration: float) -> list[dict]:
    """Round final timestamps and enforce ordered, nonoverlapping turns."""
    for row in rows:
        row["start"] = round(max(0.0, min(duration, float(row["start"]))), 3)
        row["end"] = round(max(row["start"], min(duration, float(row["end"]))), 3)
    for index in range(len(rows) - 1):
        if rows[index]["end"] > rows[index + 1]["start"]:
            boundary = round((rows[index]["end"] + rows[index + 1]["start"]) / 2, 3)
            rows[index]["end"] = boundary
            rows[index + 1]["start"] = boundary
    return rows


def _extract_audio(video: Path, destination: Path) -> None:
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video),
                        "-vn", "-ac", "1", "-ar", "16000", str(destination)],
                       check=True, capture_output=True)
    except FileNotFoundError as exc:
        raise RuntimeError("Install ffmpeg to analyze video audio.") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"Could not extract audio from {video}: {detail}") from exc


def _voice_feature(audio: np.ndarray, rate: int) -> np.ndarray:
    """Compact timbre feature from MFCC mean and variation."""
    x = np.asarray(audio, dtype=np.float32)
    if not x.size or not np.isfinite(x).all() or float(np.sqrt(np.mean(x * x))) < 1e-4:
        return None
    from scipy.fft import dct
    from scipy.signal import resample_poly
    from math import gcd
    if rate != 16000 and x.size:
        divisor = gcd(rate, 16000)
        x = resample_poly(x, 16000 // divisor, rate // divisor).astype(np.float32)
    # Short turns have little speaker information; pad to one analysis frame.
    if x.size < 400:
        x = np.pad(x, (0, 400 - x.size))
    frame, hop = 400, 160
    frames = np.stack([x[i:i + frame] for i in range(0, max(1, len(x) - frame + 1), hop)])
    if frames.shape[1] != frame:
        frames = np.pad(frames, ((0, 0), (0, frame - frames.shape[1])))
    spectrum = np.abs(np.fft.rfft(frames * np.hanning(frame), n=512)) ** 2
    # Equal-width frequency bands provide a compact mel-like spectrum.
    bands = np.array_split(spectrum[:, 1:129], 24, axis=1)
    log_bands = np.log(np.maximum(np.stack([b.mean(axis=1) for b in bands], axis=1), 1e-8))
    coefficients = dct(log_bands, type=2, norm="ortho", axis=1)[:, 1:13]
    feature = np.concatenate((coefficients.mean(axis=0), coefficients.std(axis=0)))
    return feature / max(float(np.linalg.norm(feature)), 1e-12)


def _cluster(features: list[np.ndarray], threshold: float = 0.91,
             speaker_count: int | None = None) -> list[int]:
    """Globally center speaker vectors, then cluster with cosine k-means."""
    valid = [np.asarray(f, dtype=float) for f in features
             if f is not None and np.isfinite(f).all()]
    if not valid:
        return []
    matrix = np.stack(valid)
    raw_norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    raw_unit = matrix / np.maximum(raw_norms, 1e-12)
    if speaker_count is None and len(matrix) >= 2:
        pairwise = raw_unit @ raw_unit.T
        average_similarity = float((pairwise.sum() - len(matrix)) / (len(matrix) * (len(matrix) - 1)))
        if average_similarity > 0.985:
            return [1] * len(matrix)
    # Shared recording conditions create a strong common direction in these features.
    matrix -= matrix.mean(axis=0, keepdims=True)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix /= np.maximum(norms, 1e-12)
    n = len(matrix)
    if n == 1:
        return [1]
    if speaker_count is None:
        k = _infer_speaker_count(matrix)
    else:
        k = max(1, min(int(speaker_count), n))
    labels = _cosine_kmeans(matrix, k)
    # Number speakers by first appearance for stable public labels.
    remap = {}
    output = []
    for label in labels:
        remap.setdefault(int(label), len(remap) + 1)
        output.append(remap[int(label)])
    return output


def _infer_speaker_count(matrix: np.ndarray) -> int:
    """Choose the cluster count with the best cosine silhouette score."""
    from scipy.spatial.distance import cdist

    if len(matrix) == 2:
        return 2 if float(matrix[0] @ matrix[1]) < 0.08 else 1
    maximum = min(6, max(2, len(matrix) // 3), len(matrix))
    if maximum == 1:
        return 1
    distances = cdist(matrix, matrix, metric="cosine")
    best_count, best_score = 1, 0.0
    for count in range(2, maximum + 1):
        labels = _cosine_kmeans(matrix, count)
        score = 0.0
        for index, label in enumerate(labels):
            own = np.flatnonzero(labels == label)
            own = own[own != index]
            if not own.size:
                continue
            within = float(distances[index, own].mean())
            between = min(float(distances[index, labels == other].mean())
                          for other in range(count) if other != label and np.any(labels == other))
            score += (between - within) / max(within, between, 1e-12)
        score /= len(matrix)
        if score > best_score + 0.03:
            best_count, best_score = count, score
    return best_count


def _cosine_kmeans(matrix: np.ndarray, k: int) -> np.ndarray:
    """Deterministic spherical k-means initialized from farthest vectors."""
    if k == 1:
        return np.zeros(len(matrix), dtype=int)
    rng = np.random.default_rng(17)
    starts = [rng.choice(len(matrix), size=k, replace=False) for _ in range(48)]
    similarities = matrix @ matrix.T
    first, second = np.unravel_index(np.argmin(similarities), similarities.shape)
    farthest_start = [first, second]
    while len(farthest_start) < k:
        nearest = np.max(matrix @ matrix[farthest_start].T, axis=1)
        farthest_start.append(int(np.argmin(nearest)))
    starts.append(farthest_start)
    best_labels, best_cost = None, float("inf")
    for indices in starts:
        centers = matrix[np.asarray(indices)].copy()
        labels = np.full(len(matrix), -1, dtype=int)
        for _ in range(100):
            updated = np.argmax(matrix @ centers.T, axis=1)
            if np.array_equal(updated, labels):
                break
            labels = updated
            for index in range(k):
                members = matrix[labels == index]
                if len(members):
                    center = members.mean(axis=0)
                    centers[index] = center / max(np.linalg.norm(center), 1e-12)
        cost = float(np.sum(1 - np.max(matrix @ centers.T, axis=1)))
        if cost < best_cost:
            best_labels, best_cost = labels.copy(), cost
    return best_labels
