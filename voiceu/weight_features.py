"""Acoustic measurements for the weight-space pilot."""
from __future__ import annotations

import re

import numpy as np

# Pilot scoring scales fix the relative weight of each metric in the collateral penalty.
SCALES = {
    "pitch_st": 1.0,
    "rate_wpm": 15.0,
    "energy_db": 2.0,
    "centroid_hz": 200.0,
    "spectral_tilt_db": 3.0,
    "breathiness_proxy_db": 2.0,
    "speaker_cosine": 0.02,
    "expression_pitch_st": 1.0,
    "expression_energy_db": 2.0,
}


class InvalidAudio(ValueError):
    """A render has no samples suitable for acoustic measurement."""


def words(text):
    return re.findall(r"\b\w+(?:['’]\w+)*\b", text.lower().replace("’", "'"))


def pitch_periods(frames, rate):
    from scipy.fft import irfft, next_fast_len, rfft
    from scipy.signal import find_peaks

    width = frames.shape[1]
    # Normalized autocorrelation over the actual overlap at each lag.
    min_lag, max_lag = round(rate / 500), round(rate / 65)
    lags = np.arange(min_lag, max_lag + 1)
    nfft = next_fast_len(2 * width - 1)
    corr = irfft(np.abs(rfft(frames, nfft, axis=1)) ** 2, nfft, axis=1)[:, lags]
    cumulative = np.pad(np.cumsum(frames**2, axis=1), ((0, 0), (1, 0)))
    norm = np.sqrt(cumulative[:, width - lags] * (cumulative[:, -1:] - cumulative[:, lags]))
    corr /= np.maximum(norm, 1e-12)
    periods = np.full(len(frames), np.nan)
    noise = np.full(len(frames), np.nan)
    for index, row in enumerate(corr):
        peaks = find_peaks(row)[0]
        if len(peaks):
            highest = row[peaks].max()
            if highest >= 0.6:
                peak = peaks[np.flatnonzero(row[peaks] >= 0.90 * highest)[0]]
                periods[index] = lags[peak]
                periodicity = np.clip(row[peak], 0.01, 0.999)
                noise[index] = 10 * np.log10((1 - periodicity) / periodicity)

    return periods, noise


def measure(wave, rate, text, *, pitch_only=False):
    from scipy.fft import rfft

    step, width = round(rate * 0.01), round(rate * 0.04)
    if wave.size < width or not np.isfinite(wave).all():
        raise InvalidAudio("Audio is too short or contains non-finite samples")
    frames = np.lib.stride_tricks.sliding_window_view(wave, width)[::step].astype(float)
    frames -= frames.mean(axis=1, keepdims=True)
    rms = np.sqrt((frames**2).mean(axis=1))
    active = np.flatnonzero(rms > max(rms.max() * 0.035, 1e-4))
    if not len(active):
        raise InvalidAudio("Audio contains no measurable speech")
    start, end = active[0] * step, active[-1] * step + width
    frames = frames[active]
    periods, noise = pitch_periods(frames, rate)
    voiced = np.isfinite(periods)
    pitch = 12 * np.log2(rate / periods[voiced] / 100)
    noise = noise[voiced]
    duration = float((end - start) / rate)
    features = {"pitch_st": float(np.median(pitch)) if len(pitch) >= 8 else None}
    quality = {
        "speech_seconds": duration,
        "voiced_frames": len(pitch),
        "active_frames": len(active),
        "clipped_fraction": float(np.mean(np.abs(wave) >= 1)),
    }
    if pitch_only:
        return features, quality, wave[start:end]

    db = 20 * np.log10(rms[active])
    spectrum = np.abs(rfft(frames * np.hanning(width), axis=1)) ** 2
    hz = np.fft.rfftfreq(width, 1 / rate)
    power = spectrum.sum(axis=1)
    centroid = (spectrum @ hz) / power
    high = spectrum[:, hz >= 2000].sum(axis=1)
    low = spectrum[:, (hz >= 100) & (hz < 2000)].sum(axis=1)

    features.update({
        "rate_wpm": 60 * len(words(text)) / duration,
        "energy_db": float(db.mean()),
        "centroid_hz": float(np.median(centroid)),
        "spectral_tilt_db": float(np.median(10 * np.log10((high + 1e-12) / (low + 1e-12)))),
        "breathiness_proxy_db": float(np.median(noise)) if len(noise) >= 8 else None,
        "expression_pitch_st": float(np.percentile(pitch, 90) - np.percentile(pitch, 10))
        if len(pitch) >= 8 else None,
        "expression_energy_db": float(np.percentile(db, 90) - np.percentile(db, 10)),
    })
    return features, quality, wave[start:end]
