"""Render monophonic note sequences using a Spark voice adapter."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from .weight_features import InvalidAudio, measure, pitch_periods


@dataclass(frozen=True)
class VoiceEvent:
    pitch: int | None
    beats: float
    lyric: str


def read_score(score):
    if not isinstance(score, dict):
        raise ValueError("Provide a score with a tempo and notes.")
    phrases = "phrases" in score
    if phrases and "notes" in score:
        raise ValueError("Choose phrases or individual notes for this score.")
    tempo, notes = score.get("tempo"), score.get("phrases" if phrases else "notes")
    if type(tempo) is not int or not 40 <= tempo <= 240:
        raise ValueError("Use a tempo between 40 and 240 BPM.")
    if not isinstance(notes, list) or not 1 <= len(notes) <= (8 if phrases else 32):
        raise ValueError("Enter between 1 and 8 phrases." if phrases else "Enter between 1 and 32 notes or rests.")
    result = []
    for row in notes:
        if not isinstance(row, dict):
            raise ValueError("Each score row needs a note or rest and a length.")
        pitch, beats, lyric = row.get("pitch"), row.get("beats"), row.get("lyric", "")
        durations = (2, 4, 8, 16) if phrases else (0.25, 0.5, 1, 2, 4)
        if type(beats) not in (int, float) or beats not in durations:
            raise ValueError("Choose a phrase length of 2, 4, 8, or 16 beats." if phrases
                             else "Choose a note length between a quarter beat and four beats.")
        if (phrases or pitch is not None) and (type(pitch) is not int or not 48 <= pitch <= 71):
            raise ValueError("Choose notes from C3 through B4.")
        if not isinstance(lyric, str):
            raise ValueError("Enter lyrics as text.")
        lyric = " ".join(lyric.split())
        if phrases:
            if not 1 <= len(lyric) <= 120:
                raise ValueError("Enter a lyric line of up to 120 characters per phrase.")
        elif pitch is not None and (not 1 <= len(lyric) <= 32 or " " in lyric):
            raise ValueError("Enter one short sung syllable per note, such as la.")
        result.append(VoiceEvent(pitch, beats, lyric))
    if all(note.pitch is None for note in result):
        raise ValueError("Add at least one sung note.")
    return tempo, result


def voiced_regions(wave, rate, *, gap=2, min_frames=3):
    wave = np.asarray(wave, dtype=np.float64).reshape(-1)
    step, width = round(rate * 0.01), round(rate * 0.04)
    if len(wave) < width or not np.isfinite(wave).all():
        raise InvalidAudio("Spark produced no usable audio.")
    wave = wave - wave.mean()
    frames = np.lib.stride_tricks.sliding_window_view(wave, width)[::step].copy()
    rms = np.sqrt(np.mean(frames**2, axis=1))
    frames -= frames.mean(axis=1, keepdims=True)
    periods, _ = pitch_periods(frames, rate)
    active = rms >= max(rms.max() * 0.06, 1e-4)
    voiced = np.flatnonzero(np.isfinite(periods) & active)
    groups = np.split(voiced, np.flatnonzero(np.diff(voiced) > gap) + 1)
    regions = [(group * step + width // 2, periods[group]) for group in groups if len(group) >= min_frames]
    if not regions:
        raise InvalidAudio("No sustained vowels were detected.")
    limits = np.flatnonzero(active)
    return wave, regions, int(limits[0] * step), int(limits[-1] * step + width)


def pitch_marks(wave, centers, source_periods):
    first = centers[0]
    period = source_periods[0]
    left_edge = max(0, first - round(period / 2))
    right_edge = min(len(wave), first + round(period / 2) + 1)
    mark = left_edge + np.argmax(wave[left_edge:right_edge])
    marks = [mark]
    while mark < centers[-1]:
        period = np.interp(mark, centers, source_periods)
        next_mark = mark + period
        left_edge = round(next_mark - 0.2 * period)
        right_edge = min(len(wave), round(next_mark + 0.2 * period) + 1)
        if left_edge >= right_edge:
            break
        mark = left_edge + np.argmax(wave[left_edge:right_edge])
        marks.append(mark)

    return np.array(marks)


def overlap_add(wave, marks, centers, source_periods, target_period, size):
    pulses = np.arange(0, size, target_period)
    positions = marks[0] + (marks[-1] - marks[0]) * pulses / size
    periods = np.full(len(pulses), target_period)
    sustain, normalization = pitch_grains(wave, marks, centers, source_periods, size, pulses, positions, periods)
    return sustain / np.maximum(normalization, 1e-6)


def pitch_grains(wave, marks, centers, source_periods, size, pulses, positions, target_periods):
    sustain = np.zeros(size)
    normalization = np.zeros(size)
    source_indices = np.arange(len(wave))
    for pulse, position, target_period in zip(pulses, positions, target_periods):
        upper = min(np.searchsorted(marks, position), len(marks) - 1)
        lower = max(0, upper - 1)
        left, right = marks[lower], marks[upper]
        fraction = np.clip((position - left) / max(1, right - left), 0, 1)
        radius = max(target_period, np.interp(position, centers, source_periods))
        indices = np.arange(max(0, round(pulse - radius)), min(size, round(pulse + radius) + 1))
        offsets = indices - pulse
        window = 0.5 + 0.5 * np.cos(np.pi * np.clip(offsets / radius, -1, 1))
        first = np.interp(left + offsets, source_indices, wave)
        second = np.interp(right + offsets, source_indices, wave)
        sustain[indices] += (first + fraction * (second - first)) * window
        normalization[indices] += window
    return sustain, normalization


def fade_edges(output, rate):
    fade = min(round(rate * 0.008), len(output) // 4)
    if fade:
        output[:fade] *= np.linspace(0, 1, fade)
        output[-fade:] *= np.linspace(1, 0, fade)
    return output


def fit_syllable(wave, rate, frequency, size):
    """Stretch the longest vowel for the individual-note editor."""
    from scipy.signal import resample

    wave, regions, start, end = voiced_regions(wave, rate, gap=3, min_frames=4)
    centers, periods = max(regions, key=lambda region: len(region[0]))
    marks = pitch_marks(wave, centers, periods)
    attack = wave[max(start, marks[0] - round(0.11 * rate)):marks[0]]
    release = wave[marks[-1]:min(end, marks[-1] + round(0.08 * rate))]
    if len(attack) > size // 5:
        attack = resample(attack, size // 5)
    if len(release) > size // 5:
        release = resample(release, size // 5)
    sustain = overlap_add(wave, marks, centers, periods, rate / frequency, size - len(attack) - len(release))
    return fade_edges(np.concatenate((attack, sustain, release)), rate)


def fit_phrase(wave, rate, frequency, size):
    """Place every voiced region on one pitch and preserve the consonants between them."""
    wave, regions, start, end = voiced_regions(wave, rate)
    margin = round(rate * 0.005)
    intervals = [(int(centers[0]) - margin, int(centers[-1]) + margin) for centers, _ in regions]
    voiced = sum(stop - begin for begin, stop in intervals)
    unvoiced = end - start - voiced
    if size - unvoiced < max(round(voiced * 0.55), 2 * len(regions)):
        raise InvalidAudio("This phrase is too long for its beat count. Give it more beats.")
    scale = (size - unvoiced) / voiced
    segments = []
    cursor = start
    elapsed = 0
    for (begin, stop), (centers, periods) in zip(intervals, regions):
        segments.append(wave[cursor:begin])
        until = elapsed + (stop - begin) * scale
        length = round(until) - round(elapsed)
        marks = pitch_marks(wave, centers, periods)
        sung = overlap_add(wave, marks, centers, periods, rate / frequency, length)
        # Blend only at voiced/unvoiced joins. Consonants retain their original samples.
        blend = min(round(rate * 0.006), length // 3, (stop - begin) // 3)
        if blend:
            ramp = np.linspace(0, 1, blend)
            sung[:blend] = wave[begin:begin + blend] * (1 - ramp) + sung[:blend] * ramp
            sung[-blend:] = wave[stop - blend:stop] * ramp + sung[-blend:] * (1 - ramp)
        segments.append(sung)
        elapsed = until
        cursor = stop
    segments.append(wave[cursor:end])
    return fade_edges(np.concatenate(segments), rate)


def add_command(subcommands):
    parser = subcommands.add_parser("sing", help="Fit a Spark adapter's lyrics to musical notes")
    parser.add_argument("output", type=Path)
    parser.add_argument("--adapter", required=True, type=Path)
    parser.add_argument("--reference", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--score-json", help="JSON containing a score")
    source.add_argument("--score-file", type=Path, help="Read a JSON score from this file")
    parser.add_argument("--transpose", type=int, help="Transpose a whole-line melody by this many semitones")
    parser.set_defaults(func=sing)


def sing(args):
    import mlx.core as mx

    from .cli import (
        SPEAKER_TOKEN_FILE, WHISPER_FILES, WHISPER_MODEL_ID, _encode_speaker, _generate_segment,
        _load_for_inference, _model_path, _validate_speaker_tokens,
    )
    from .melody import finish_melody, fit_melody_line, read_melody
    from .models import adapter_family

    if adapter_family(args.adapter) != "spark":
        raise SystemExit("Singing currently uses Spark-TTS adapters.")

    score = json.loads(args.score_json if args.score_json is not None else args.score_file.read_text(encoding="utf-8"))
    melody_mode = isinstance(score, dict) and "melody" in score
    tempo, notes = read_melody(score, args.transpose) if melody_mode else read_score(score)
    if args.transpose is not None and not melody_mode:
        raise SystemExit("--transpose requires a whole-line melody score.")
    phrase_mode = "phrases" in score
    label, fitter = ("phrase", fit_phrase) if phrase_mode else ("note", fit_syllable)
    model = json.loads((args.adapter / "adapter_config.json").read_text(encoding="utf-8"))["model_name"]
    spark = _load_for_inference(argparse.Namespace(model=model, max_seq_length=1024), str(args.adapter))
    if args.reference:
        tokens = _encode_speaker(spark, args.reference)
    else:
        file = args.adapter / SPEAKER_TOKEN_FILE
        if not file.is_file():
            raise SystemExit("Select a reference WAV for this adapter.")
        tokens = _validate_speaker_tokens(json.loads(file.read_text(encoding="utf-8")))
    rate = spark.sample_rate
    waves, syllables = [], {}
    if melody_mode:
        from .lyric_alignment import align_syllables

        for index, line in enumerate(notes, 1):
            key = (line.lyric, line.seed)
            if key not in syllables:
                print(f"Generating lyric line {index}/{len(notes)}", flush=True)
                mx.random.seed(line.seed)
                audio, _ = _generate_segment(spark, line.lyric, None, 600, tokens)
                wave = np.asarray(audio, dtype=np.float32).reshape(-1)
                _, _, syllables[key] = measure(wave, rate, line.lyric, pitch_only=True)
        del spark
        mx.clear_cache()
        whisper = str(_model_path(WHISPER_MODEL_ID, WHISPER_FILES))
        aligned = {}
        elapsed = 0.0
        for index, line in enumerate(notes, 1):
            print(f"Singing phrase {index}/{len(notes)}", flush=True)
            wave = syllables[line.lyric, line.seed]
            key = (line.lyric, line.seed, line.syllables)
            if key not in aligned:
                try:
                    aligned[key] = align_syllables(wave, rate, line.lyric, line.syllables, whisper)
                except InvalidAudio as exc:
                    raise SystemExit(f"Phrase {index} ({line.lyric}): {exc}") from exc
            ends = elapsed + np.r_[0, np.cumsum(line.beats)] * (rate * 60 / tempo)
            times = np.rint(ends).astype(int) - round(elapsed)
            elapsed = ends[-1]
            waves.append(fit_melody_line(wave, rate, aligned[key], times, line.pitches))
    else:
        waves = render_notes(notes, spark, tokens, tempo, phrase_mode, fitter, label)
    song = np.concatenate(waves)
    write_song(args.output, finish_melody(song, rate) if melody_mode else song, rate)


def render_notes(notes, spark, tokens, tempo, phrase_mode, fitter, label):
    import mlx.core as mx

    from .cli import _generate_segment

    rate = spark.sample_rate
    waves, syllables = [], {}
    elapsed = 0.0
    for index, note in enumerate(notes, 1):
        print(f"Singing {label} {index}/{len(notes)}", flush=True)
        end = elapsed + rate * 60 / tempo * note.beats
        count = round(end) - round(elapsed)
        elapsed = end
        if note.pitch is None:
            waves.append(np.zeros(count))
            continue
        lyric = note.lyric
        if lyric not in syllables:
            mx.random.seed(42 if phrase_mode else 123)
            limit = 600 if phrase_mode else 200
            audio, _ = _generate_segment(spark, lyric, None, limit, tokens)
            syllables[lyric] = np.asarray(audio)
        frequency = 440 * 2 ** ((note.pitch - 69) / 12)
        try:
            waves.append(fitter(syllables[lyric], rate, frequency, count))
        except InvalidAudio as exc:
            raise SystemExit(f"{label.capitalize()} {index} ({lyric}): {exc}") from exc
    return waves


def write_song(output, song, rate):
    song *= min(1, 0.98 / max(np.max(np.abs(song)), 1e-6))
    draft = output.with_suffix(".wav.part")
    try:
        sf.write(draft, song, rate, format="WAV")
        draft.replace(output)
    finally:
        draft.unlink(missing_ok=True)
    print(f"Wrote {output}")
