"""Audio checks and a small spectral voice profile for the local POC.

This is deliberately simple. It is NOT a trained speaker recognition model.
It builds a compact profile from the long-term spectrum, average spectrum
shape, and pitch, then measures a weighted distance. It exists to show the
architecture flow (quality gate -> liveness -> embedding -> match -> policy),
not to provide production accuracy.
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

TARGET_SR = 16000
MODEL_VERSION = "spectral-poc-v1"
PIPELINE_VERSION = "poc-1"
EMBEDDING_DIM = 87

FRAME_SECONDS = 0.025
HOP_SECONDS = 0.010
FRAME_SAMPLES = int(TARGET_SR * FRAME_SECONDS)
HOP_SAMPLES = int(TARGET_SR * HOP_SECONDS)

MAX_AUDIO_SECONDS = 12.0
MIN_AUDIO_SECONDS = 1.0
# The architecture uses 2.0 s as a production starting gate. The POC relaxes it
# to 1.2 s so a short browser recording is comfortable for a quick demo.
MIN_SPEECH_SECONDS = 1.2
MIN_SNR_DB = 15.0
MAX_CLIPPING_FRACTION = 0.01

# Calibrated on a small local set of synthetic Windows voices (see README).
# Lower distance means closer. This is not a universal threshold.
DEFAULT_MATCH_THRESHOLD = 0.40
DISTANCE_WEIGHTS = {"ltas": 0.55, "mfcc_mean": 0.35, "pitch": 0.10}

LTAS_SLICE = slice(72, 84)
MFCC_MEAN_SLICE = slice(0, 12)
PITCH_SLICE = slice(84, 87)


class InvalidAudio(ValueError):
    """The uploaded bytes are not a supported WAV recording."""


class FeatureError(ValueError):
    """The audio passed format checks but has too little speech to profile."""


@dataclass(frozen=True)
class QualityReport:
    passed: bool
    reason: str | None
    duration_seconds: float
    speech_seconds: float
    snr_db: float
    clipping_fraction: float

    def metrics(self) -> dict[str, float]:
        return {
            "duration_seconds": round(self.duration_seconds, 2),
            "speech_seconds": round(self.speech_seconds, 2),
            "snr_db": round(self.snr_db, 1),
            "clipping_fraction": round(self.clipping_fraction, 4),
        }


def _resample(x: np.ndarray, source_sr: int, target_sr: int = TARGET_SR) -> np.ndarray:
    if source_sr == target_sr or len(x) == 0:
        return x.astype(np.float64, copy=False)
    new_length = max(1, int(round(len(x) * target_sr / source_sr)))
    old_times = np.arange(len(x), dtype=np.float64) / source_sr
    new_times = np.arange(new_length, dtype=np.float64) / target_sr
    return np.interp(new_times, old_times, x)


def decode_wav(data: bytes) -> np.ndarray:
    """Read a mono 16-bit PCM WAV file and resample it to 16 kHz."""

    try:
        with wave.open(io.BytesIO(data), "rb") as reader:
            if reader.getcomptype() != "NONE":
                raise InvalidAudio("Send uncompressed PCM WAV audio.")
            if reader.getnchannels() != 1:
                raise InvalidAudio("Send one audio channel (mono).")
            if reader.getsampwidth() != 2:
                raise InvalidAudio("Send 16-bit PCM audio.")
            source_sr = reader.getframerate()
            if not 8000 <= source_sr <= 48000:
                raise InvalidAudio("Send audio with a sample rate from 8 to 48 kHz.")
            frames = reader.getnframes()
            duration = frames / source_sr if source_sr else 0.0
            if duration <= 0:
                raise InvalidAudio("The audio file is empty.")
            if duration > MAX_AUDIO_SECONDS:
                raise InvalidAudio(f"Keep the recording at {int(MAX_AUDIO_SECONDS)} seconds or less.")
            raw = reader.readframes(frames)
    except InvalidAudio:
        raise
    except (wave.Error, EOFError, OSError) as exc:
        raise InvalidAudio("The file could not be read as a WAV recording.") from exc

    if len(raw) != frames * 2:
        raise InvalidAudio("The audio data is incomplete.")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    return _resample(samples, source_sr)


def _frames(x: np.ndarray) -> np.ndarray:
    if len(x) < FRAME_SAMPLES:
        return np.empty((0, FRAME_SAMPLES), dtype=np.float64)
    count = 1 + (len(x) - FRAME_SAMPLES) // HOP_SAMPLES
    starts = np.arange(count)[:, None] * HOP_SAMPLES
    return x[starts + np.arange(FRAME_SAMPLES)[None, :]]


def _speech_activity(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return a speech mask and the peak-normalized raw frames."""

    x = x - np.mean(x)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    normalized = x / peak if peak > 1e-8 else x
    raw_frames = _frames(normalized)
    if len(raw_frames) == 0:
        return np.zeros(0, dtype=bool), raw_frames
    energy = np.sqrt(np.mean(raw_frames**2, axis=1) + 1e-12)
    loud = float(np.percentile(energy, 95))
    quiet = float(np.percentile(energy, 10))
    threshold = max(loud * 0.05, quiet * 1.8, 0.0025)
    return energy > threshold, raw_frames


def assess_quality(x: np.ndarray) -> QualityReport:
    """Apply the simple quality gate. x must already be at 16 kHz."""

    duration = len(x) / TARGET_SR
    speech_mask, _ = _speech_activity(x)
    speech_seconds = float(speech_mask.sum()) * HOP_SECONDS
    clipped = float(np.mean(np.abs(x) >= 0.985)) if len(x) else 0.0

    raw_frames = _frames(x)
    raw_energy = np.sqrt(np.mean(raw_frames**2, axis=1) + 1e-12) if len(raw_frames) else np.array([])
    if len(raw_energy) and speech_mask.any():
        speech_energy = raw_energy[speech_mask]
        quiet_energy = raw_energy[~speech_mask]
        if len(quiet_energy) < 3:
            quiet_energy = np.sort(raw_energy)[: max(1, len(raw_energy) // 10)]
        signal_rms = float(np.sqrt(np.mean(speech_energy**2)))
        noise_rms = float(np.sqrt(np.mean(quiet_energy**2))) + 1e-9
        snr_db = min(60.0, 20.0 * np.log10(max(signal_rms, 1e-9) / noise_rms))
    else:
        snr_db = 0.0

    reason: str | None = None
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if duration < MIN_AUDIO_SECONDS:
        reason = "too_short"
    elif speech_seconds < MIN_SPEECH_SECONDS or peak < 1e-4:
        reason = "not_enough_speech"
    elif clipped > MAX_CLIPPING_FRACTION:
        reason = "clipped"
    elif snr_db < MIN_SNR_DB:
        reason = "too_noisy"

    return QualityReport(
        passed=reason is None,
        reason=reason,
        duration_seconds=duration,
        speech_seconds=speech_seconds,
        snr_db=float(snr_db),
        clipping_fraction=clipped,
    )


@lru_cache(maxsize=1)
def _mel_filterbank() -> np.ndarray:
    n_fft = 512
    n_mels = 26
    fmin, fmax = 80.0, 4000.0

    def hz_to_mel(hz):
        return 2595.0 * np.log10(1.0 + hz / 700.0)

    def mel_to_hz(mel):
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    points = mel_to_hz(np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2))
    bins = np.floor((n_fft + 1) * points / TARGET_SR).astype(int)
    filters = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for i in range(n_mels):
        left, center, right = bins[i], bins[i + 1], bins[i + 2]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for j in range(left, center):
            filters[i, j] = (j - left) / (center - left)
        for j in range(center, right):
            filters[i, j] = (right - j) / (right - center)
    return filters


@lru_cache(maxsize=1)
def _dct_matrix() -> np.ndarray:
    n_in, n_out = 26, 13
    n = np.arange(n_in)[None, :]
    k = np.arange(n_out)[:, None]
    matrix = np.cos(np.pi / n_in * (n + 0.5) * k) * np.sqrt(2.0 / n_in)
    matrix[0, :] *= 1.0 / np.sqrt(2.0)
    return matrix


def _pitch_track(frames: np.ndarray) -> np.ndarray:
    """Simple autocorrelation pitch track in Hz for the speech frames."""

    values = []
    min_lag = int(TARGET_SR / 400)
    max_lag = int(TARGET_SR / 70)
    for frame in frames:
        centered = frame - np.mean(frame)
        corr = np.correlate(centered, centered, mode="full")[len(centered) - 1 :]
        if corr[0] <= 1e-9 or max_lag >= len(corr):
            continue
        corr = corr / corr[0]
        region = corr[min_lag:max_lag]
        best = int(np.argmax(region))
        if region[best] > 0.35:
            values.append(TARGET_SR / (min_lag + best))
    return np.asarray(values, dtype=np.float64)


def extract_embedding(x: np.ndarray) -> np.ndarray:
    """Return the 87-number voice profile for 16 kHz audio."""

    if len(x) < FRAME_SAMPLES:
        raise FeatureError("The recording has too little speech to profile.")

    x = np.asarray(x, dtype=np.float64)
    x = x - np.mean(x)
    peak = float(np.max(np.abs(x)))
    if peak <= 1e-8:
        raise FeatureError("The recording is silent.")
    x = x / peak

    speech_mask, raw_frames = _speech_activity(x)
    if int(speech_mask.sum()) < 60:
        raise FeatureError("The recording has too little speech to profile.")

    pre_emphasized = np.append(x[0], x[1:] - 0.97 * x[:-1])
    all_frames = _frames(pre_emphasized)
    if len(all_frames) != len(speech_mask):
        raise FeatureError("The recording is too short to profile.")

    window = np.hamming(FRAME_SAMPLES)
    n_fft = 512
    speech_frames = all_frames[speech_mask] * window
    spectrum = np.abs(np.fft.rfft(speech_frames, n=n_fft, axis=1)) ** 2

    # Subtract an estimate of steady background noise from the speech spectrum.
    # This keeps the profile steadier in a room that is not silent.
    quiet_frames = all_frames[~speech_mask] * window
    if len(quiet_frames) >= 3:
        quiet_spectrum = np.abs(np.fft.rfft(quiet_frames, n=n_fft, axis=1)) ** 2
        noise_spectrum = np.mean(quiet_spectrum, axis=0, keepdims=True)
        spectrum = np.maximum(spectrum - noise_spectrum, 0.10 * noise_spectrum + 1e-12)

    filters = _mel_filterbank()
    mel_log = np.log(spectrum @ filters.T + 1e-10)
    dct = _dct_matrix()
    mfcc = (mel_log @ dct.T)[:, 1:]  # 12 cepstral values; drop the energy term

    delta = np.gradient(mfcc, axis=0)
    delta2 = np.gradient(delta, axis=0)

    f0 = _pitch_track(raw_frames[speech_mask])
    log_f0 = np.log(f0) if len(f0) else np.array([np.log(120.0)])

    # Long-term average spectrum shape: subtract each frame's own mean first.
    mel_shape = np.mean(mel_log - np.mean(mel_log, axis=1, keepdims=True), axis=0)
    ltas = (mel_shape @ dct.T)[1:]  # 12 values

    profile = np.concatenate(
        [
            np.mean(mfcc, axis=0) / 10.0,
            np.std(mfcc, axis=0) / 5.0,
            np.mean(delta, axis=0),
            np.std(delta, axis=0),
            np.mean(delta2, axis=0) / 0.5,
            np.std(delta2, axis=0) / 0.5,
            ltas / 5.0,
            np.array([np.mean(log_f0) * 2.0, np.std(log_f0) * 2.0, len(f0) / len(speech_mask)]),
        ]
    )
    if profile.shape != (EMBEDDING_DIM,) or not np.all(np.isfinite(profile)):
        raise FeatureError("The voice profile could not be built from this audio.")
    return profile.astype(np.float32)


def distance(a: np.ndarray, b: np.ndarray) -> float:
    """Weighted spectral and pitch distance. Lower means more similar."""

    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    d_ltas = float(np.linalg.norm(a[LTAS_SLICE] - b[LTAS_SLICE]))
    d_mfcc = float(np.linalg.norm(a[MFCC_MEAN_SLICE] - b[MFCC_MEAN_SLICE]))
    d_pitch = float(np.linalg.norm(a[PITCH_SLICE] - b[PITCH_SLICE]))
    return float(
        DISTANCE_WEIGHTS["ltas"] * d_ltas
        + DISTANCE_WEIGHTS["mfcc_mean"] * d_mfcc
        + DISTANCE_WEIGHTS["pitch"] * d_pitch
    )


def template_distance(query: np.ndarray, enrollments: list[np.ndarray]) -> float:
    """Mean distance from the query to each accepted enrollment sample."""

    if not enrollments:
        raise ValueError("The voice template has no enrollment samples.")
    return float(np.mean([distance(query, sample) for sample in enrollments]))
