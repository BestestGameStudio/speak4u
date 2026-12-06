"""Map full-line Spark recordings to the syllables in a musical score."""
from __future__ import annotations

from functools import lru_cache
from math import gcd

import numpy as np

from .weight_features import InvalidAudio, words


def align_syllables(wave, rate, lyric, counts, whisper_model):
    """Return the source sample boundaries for the written syllables."""
    from scipy.signal import resample_poly

    expected_words = words(lyric)
    if (not expected_words or len(expected_words) != len(counts)
            or not all(type(count) is int and count > 0 for count in counts)):
        raise ValueError("Give one syllable count for each word in the lyric line.")

    audio = np.asarray(wave, dtype=np.float32)
    if audio.ndim != 1 or not audio.size or not np.isfinite(audio).all():
        raise InvalidAudio("Word alignment needs a usable mono recording.")
    factor = gcd(rate, 16000)
    audio_16k = audio if rate == 16000 else resample_poly(audio, 16000 // factor, rate // factor)
    aligned = []
    for item in lyric_word_timings(audio_16k, lyric, whisper_model):
        written_words = words(item.word)
        times = np.linspace(item.start, item.end, len(written_words) + 1)
        aligned.extend(zip(written_words, times, times[1:]))
    if [word for word, _, _ in aligned] != expected_words:
        raise InvalidAudio("The aligner did not return timings for all the written lyrics.")

    timestamps = np.asarray([(start, stop) for _, start, stop in aligned]) * rate
    if (not np.isfinite(timestamps).all() or (timestamps < 0).any()
            or (timestamps[:, 0] > timestamps[:, 1]).any()):
        raise InvalidAudio("The written lyrics did not produce usable word timings.")
    return syllable_boundaries(audio, rate, counts, timestamps)


@lru_cache(maxsize=1)
def load_alignment_model(path):
    import mlx.core as mx
    from mlx_whisper.load_models import load_model

    return load_model(str(path), dtype=mx.float16)


def lyric_word_timings(audio_16k, lyric, whisper_model):
    import mlx.core as mx
    from mlx_whisper.audio import N_FRAMES, N_SAMPLES, log_mel_spectrogram, pad_or_trim
    from mlx_whisper.timing import find_alignment
    from mlx_whisper.tokenizer import get_tokenizer

    if len(audio_16k) > N_SAMPLES:
        raise InvalidAudio("Align lyric lines shorter than 30 seconds.")
    model = load_alignment_model(whisper_model)
    tokenizer = get_tokenizer(model.is_multilingual, num_languages=model.num_languages, language="en")
    tokens = tokenizer.encode(" " + lyric.strip())
    mel = log_mel_spectrogram(audio_16k, n_mels=model.dims.n_mels, padding=N_SAMPLES)
    frames = mel.shape[-2] - N_FRAMES
    if frames < 16:
        raise InvalidAudio("The audio is too short to align the written lyrics.")
    segment = pad_or_trim(mel[:frames], N_FRAMES, axis=-2).astype(mx.float16)
    return find_alignment(model, tokenizer, tokens, segment, frames)


def syllable_boundaries(wave, rate, counts, timestamps):
    """Refine Whisper's boundaries against the waveform before splitting multisyllable words."""
    from scipy.ndimage import uniform_filter1d

    energy = uniform_filter1d(np.asarray(wave, dtype=float) ** 2, max(1, round(rate * 0.015)))
    end = len(wave)
    expected = np.rint((timestamps[:-1, 1] + timestamps[1:, 0]) / 2).astype(int)
    if np.any(np.diff(expected) <= 0) or (len(expected) and not 0 < expected[0] <= expected[-1] < end):
        raise InvalidAudio("Word timestamps did not provide usable gaps for this line.")

    minimum = max(1, round(rate * 0.035))
    raw_word_edges = [0, *expected, end]
    offsets = []
    for index, mid in enumerate(expected, 1):
        radius = min(round(rate * 0.025), (mid - raw_word_edges[index - 1]) // 3,
                     (raw_word_edges[index + 1] - mid) // 3)
        offsets.append(energy_valley(energy, mid, radius, rate))

    word_edges = [0, *offsets, end]
    boundaries = [0]
    for index, count in enumerate(counts):
        left, right = word_edges[index:index + 2]
        # Use the timed word body so pauses outside the word do not attract a syllable cut.
        timed_left, timed_right = np.rint(timestamps[index]).astype(int)
        body_left, body_right = max(left, timed_left), min(right, timed_right)
        if body_right - body_left < minimum * count:
            body_left, body_right = left, right
        if body_right - body_left < minimum * count:
            raise InvalidAudio("At least one lyric word is too short to align its syllables.")
        width = (body_right - body_left) / count
        radius = round(width * 0.34)
        for syllable in range(1, count):
            mid = round(body_left + width * syllable)
            boundaries.append(energy_valley(energy, mid, radius, rate))
        boundaries.append(right)
    return np.array(boundaries, dtype=int)


def energy_valley(energy, center, radius, rate):
    increment = max(1, round(rate * 0.0025))
    left, right = max(0, center - radius), min(len(energy) - 1, center + radius)
    candidates = np.unique(np.r_[np.arange(left, right + 1, increment), center])
    level = np.log(energy[candidates] + 1e-7)
    # Prefer cuts near the timestamp unless another point is appreciably quieter.
    score = level + 1.4 * (np.abs(candidates - center) / max(radius, 1)) ** 2
    return int(candidates[np.argmin(score)])
