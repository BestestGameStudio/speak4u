"""Align whole spoken lines to the notes and rhythm of a melody."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .weight_features import InvalidAudio, words


@dataclass(frozen=True)
class MelodyLine:
    lyric: str
    syllables: tuple[int, ...]
    pitches: tuple[int, ...]
    beats: tuple[float, ...]
    seed: int


def read_melody(score, transpose=None):
    if "notes" in score or "phrases" in score:
        raise ValueError("Provide a melody without a separate notes or phrases field.")
    tempo = score.get("tempo")
    if type(tempo) is not int or not 40 <= tempo <= 240:
        raise ValueError("Use a tempo between 40 and 240 BPM.")
    transpose = score.get("transpose", 0) if transpose is None else transpose
    if type(transpose) is not int or not -12 <= transpose <= 12:
        raise ValueError("Use a transposition between -12 and 12 semitones.")
    melody = score.get("melody")
    if not isinstance(melody, list) or not 1 <= len(melody) <= 8:
        raise ValueError("Enter between 1 and 8 melody lines.")
    lines = []
    for row in melody:
        if not isinstance(row, dict):
            raise ValueError("Each melody line needs lyrics, syllable counts, and notes.")
        lyric, counts, notes = row.get("lyric"), row.get("syllables"), row.get("notes")
        seed = row.get("seed", 42)
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("Use a 32-bit unsigned seed when choosing an alternate lyric render.")
        if not isinstance(lyric, str) or not 1 <= len(lyric.strip()) <= 120:
            raise ValueError("Enter a lyric line of up to 120 characters.")
        if (not isinstance(counts, list) or not counts or len(counts) != len(words(lyric))
                or any(type(count) is not int or not 1 <= count <= 4 for count in counts)):
            raise ValueError("Give each word its syllable count, between 1 and 4.")
        if not isinstance(notes, list) or not 1 <= len(notes) == sum(counts) <= 24:
            raise ValueError("Enter one note per syllable, up to 24 notes per line.")
        pitches, beats = [], []
        for event in notes:
            if not isinstance(event, dict):
                raise ValueError("Each note needs a MIDI pitch and a beat length.")
            pitch, length = event.get("pitch"), event.get("beats")
            if type(pitch) is not int or not 43 <= pitch + transpose <= 76:
                raise ValueError("Use transposed notes between G2 and E5.")
            if type(length) not in (int, float) or length not in (0.25, 0.5, 1, 2, 4):
                raise ValueError("Use note lengths of a quarter, half, one, two, or four beats.")
            pitches.append(pitch + transpose)
            beats.append(length)
        lines.append(MelodyLine(" ".join(lyric.split()), tuple(counts), tuple(pitches), tuple(beats), seed))
    return tempo, lines


def fit_melody_line(wave, rate, source_edges, target_edges, pitches):
    """Retune a connected line with short transitions and some of its natural inflection."""
    from scipy.ndimage import gaussian_filter1d, median_filter

    from .singing import fade_edges, pitch_grains, pitch_marks, voiced_regions

    wave, regions, _, _ = voiced_regions(wave, rate)
    voiced = np.zeros(len(wave), dtype=bool)
    margin = round(rate * 0.005)
    intervals = [(int(centers[0]) - margin, int(centers[-1]) + margin) for centers, _ in regions]
    for start, stop in intervals:
        voiced[start:stop] = True

    # Spend added time on vowels. Keep consonants and brief pauses as close to
    # their original durations as the note lengths permit.
    timing = np.empty(len(wave) + 1)
    for start, stop, a, b in zip(source_edges, source_edges[1:], target_edges, target_edges[1:]):
        is_voiced = voiced[start:stop]
        v = int(is_voiced.sum())
        u = stop - start - v
        size = b - a
        if v and u:
            keep = min(float(u), size * 0.50)
            speed = np.where(is_voiced, (size - keep) / v, keep / u)
        else:
            speed = np.full(stop - start, size / (stop - start))
        timing[start:stop] = a + np.r_[0, np.cumsum(speed[:-1])]
    timing[-1] = target_edges[-1]

    positions = np.arange(target_edges[-1])
    source = np.interp(positions, timing, np.arange(len(timing)))
    original = np.arange(len(wave))
    result = np.interp(source, original, wave)
    note = np.repeat(pitches, np.diff(target_edges)).astype(float)
    note = gaussian_filter1d(note, sigma=max(1, rate * 0.010), mode="nearest")
    typical = np.median(np.log2(np.concatenate([periods for _, periods in regions])))
    for (start, stop), (centers, periods) in zip(intervals, regions):
        # Prevent octave errors in the speech tracker from switching grain phase mid-vowel.
        octaves = np.log2(periods) - typical
        periods = 2 ** (typical + median_filter(octaves - np.rint(octaves), size=3, mode="nearest"))
        a, b = round(timing[start]), round(timing[stop])
        if b - a < 2:
            continue
        marks = pitch_marks(wave, centers, periods)
        inferred = np.interp(source[a:b], centers, periods)
        inflection = np.clip(12 * np.log2(np.median(periods) / inferred), -0.5, 0.5)
        contour = note[a:b] + 0.55 * inflection
        frequencies = 440 * 2 ** ((contour - 69) / 12)
        phase = np.r_[0, np.cumsum(frequencies[:-1] / rate)]
        pulses = np.interp(np.arange(0, phase[-1] + 1e-12), phase, np.arange(b - a))
        target_periods = rate / frequencies[np.rint(pulses).astype(int)]
        source_positions = np.interp(a + pulses, positions, source)
        rendered, normalization = pitch_grains(
            wave, marks, centers, periods, b - a, pulses, source_positions, target_periods,
        )
        blend = min(round(rate * 0.016), (b - a) // 3)
        tuned = rendered / np.maximum(normalization, 1e-5)
        dry = result[a:b]
        mixing = np.clip(normalization / 0.2, 0, 1)
        if blend:
            ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, blend))
            mixing[:blend] *= ramp
            mixing[-blend:] *= ramp[::-1]
        result[a:b] = dry * (1 - mixing) + tuned * mixing
    if not np.isfinite(result).all():
        raise InvalidAudio("The melodic retune produced unusable audio.")
    return fade_edges(result, rate)


def finish_melody(wave, rate):
    """Tame sibilants and fast peaks while retaining headroom between samples."""
    from scipy.ndimage import gaussian_filter1d, maximum_filter1d, uniform_filter1d
    from scipy.signal import butter, resample_poly, sosfiltfilt

    def envelope(signal, seconds):
        return np.sqrt(np.maximum(uniform_filter1d(signal**2, max(1, round(rate * seconds))), 0))

    # Attenuate sharp bursts in the sibilant band without lowering the vowels with them.
    highpass = butter(2, 3500, btype="highpass", output="sos", fs=rate)
    high = sosfiltfilt(highpass, wave)
    excess = np.maximum(1, envelope(high, 0.008) / 0.022)
    deess = gaussian_filter1d(excess ** -0.55, rate * 0.006)
    voice = wave + high * (deess - 1)
    detector = maximum_filter1d(envelope(voice, 0.016), size=round(rate * 0.027))
    compression = gaussian_filter1d(np.maximum(1, detector / 0.12) ** (-2 / 3), rate * 0.013)
    voice *= compression

    ceiling = 10 ** (-4 / 20)
    true_peak = np.max(np.abs(resample_poly(voice, 4, 1)))
    return voice * min(1, ceiling / max(true_peak, 1e-8))
