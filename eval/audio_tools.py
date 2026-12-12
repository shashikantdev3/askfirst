"""Audio helpers for the noise evaluation: 16 kHz mono 16-bit WAV in and out, noise synthesis,
and mixing at a target signal-to-noise ratio. Only noise we generate ourselves (no licence
questions): pink noise for road and hum, and cafe babble built from our own synthetic speech."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

RATE = 16_000


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2, path
        assert w.getframerate() == RATE, f"{path}: {w.getframerate()} Hz"
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0


def write_wav(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def to_pcm_bytes(audio: np.ndarray) -> bytes:
    return (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()


def speech_end(x: np.ndarray, threshold: float = 0.02) -> float:
    """Seconds from the start of the clip to the last audible sample: where the user stops."""
    loud = np.flatnonzero(np.abs(x) > threshold)
    return float(loud[-1]) / RATE if len(loud) else len(x) / RATE


class ReplyClock:
    """Reply time: end of the user's speech to the first agent audio sent to the client."""

    def __init__(self) -> None:
        self.end: float | None = None
        self.ms: list[int] = []

    def user_stops_at(self, t: float) -> None:
        self.end = t

    def agent_audio(self, now: float) -> None:
        if self.end is not None and now > self.end:
            self.ms.append(round(1000 * (now - self.end)))
            self.end = None


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)) + 1e-12))


def pink_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    """1/f noise via spectral shaping."""
    spectrum = np.fft.rfft(rng.standard_normal(n))
    f = np.arange(spectrum.size)
    f[0] = 1
    spectrum /= np.sqrt(f)
    x = np.fft.irfft(spectrum, n)
    return x / (np.max(np.abs(x)) + 1e-9)


def babble(
    n: int, speech_clips: list[np.ndarray], rng: np.random.Generator, talkers: int = 6
) -> np.ndarray:
    """Cafe babble: several overlapping talkers from our own TTS clips, plus a little clatter."""
    out = np.zeros(n, dtype=np.float32)
    for _ in range(talkers):
        clip = speech_clips[rng.integers(len(speech_clips))]
        track = np.zeros(n, dtype=np.float32)
        pos = -int(rng.integers(0, len(clip)))
        while pos < n:
            start = max(pos, 0)
            seg = clip[start - pos : start - pos + (n - start)]
            track[start : start + len(seg)] += seg
            pos += len(clip) + int(rng.integers(0, RATE // 2))
        out += track * rng.uniform(0.5, 1.0)
    clatter = np.zeros(n, dtype=np.float32)
    for t in rng.integers(0, n, size=max(1, n // RATE)):
        burst = rng.standard_normal(400) * np.exp(-np.arange(400) / 60)
        clatter[t : t + 400] += burst[: n - t] * 0.3
    out += clatter
    return out / (np.max(np.abs(out)) + 1e-9)


def factory(n: int, rng: np.random.Generator) -> np.ndarray:
    """Shop floor, synthesised: mains-frequency machine hum with harmonics, a motor whine,
    broadband air noise, and regular metal impacts (a press or a riveter)."""
    t = np.arange(n) / RATE
    hum = sum(np.sin(2 * np.pi * 100 * k * t + rng.uniform(0, 6.3)) / k for k in range(1, 6))
    whine = 0.3 * np.sin(2 * np.pi * (1850 + 40 * np.sin(2 * np.pi * 0.2 * t)) * t)
    air = pink_noise(n, rng)
    impacts = np.zeros(n)
    period = int(RATE * rng.uniform(0.7, 0.9))
    for start in range(int(rng.integers(0, period)), n, period):
        k = min(1600, n - start)
        ring = np.sin(2 * np.pi * 2400 * np.arange(k) / RATE) + rng.standard_normal(k)
        impacts[start : start + k] += ring * np.exp(-np.arange(k) / 250)
    out = 0.5 * hum / 2.3 + whine + 0.6 * air + 0.8 * impacts
    return (out / (np.max(np.abs(out)) + 1e-9)).astype(np.float32)


def mix(speech: np.ndarray, noise: np.ndarray, snr_db: float | None) -> np.ndarray:
    """Mix noise under speech at snr_db (None = clean). Noise loops to the speech length."""
    if snr_db is None:
        return speech.copy()
    reps = int(np.ceil(len(speech) / len(noise)))
    noise = np.tile(noise, reps)[: len(speech)]
    active = speech[np.abs(speech) > 0.02]
    speech_rms = rms(active if active.size else speech)
    noise_scaled = noise * (speech_rms / (rms(noise) * 10 ** (snr_db / 20)))
    out = speech + noise_scaled
    peak = np.max(np.abs(out))
    return out / peak * 0.95 if peak > 0.99 else out


def pad(audio: np.ndarray, before_s: float = 0.3, after_s: float = 1.5) -> np.ndarray:
    return np.concatenate(
        [
            np.zeros(int(RATE * before_s), np.float32),
            audio,
            np.zeros(int(RATE * after_s), np.float32),
        ]
    )
