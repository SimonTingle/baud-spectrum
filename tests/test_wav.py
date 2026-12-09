from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from baudspectrum.io import wav

PCM16_STEP = 1.0 / 32768.0


def _tone(freq: float, sr: int, seconds: float, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(sr * seconds)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_write_read_round_trip(tmp_path: Path) -> None:
    x = _tone(1000.0, 44100, 0.25)
    path = tmp_path / "rt.wav"
    wav.write(path, x)
    y, sr = wav.read(path)
    assert sr == 44100
    assert y.dtype == np.float32
    assert y.ndim == 1
    assert y.shape == x.shape
    assert np.max(np.abs(y - x)) <= PCM16_STEP


def test_write_clips_out_of_range(tmp_path: Path) -> None:
    path = tmp_path / "clip.wav"
    wav.write(path, np.array([2.0, -2.0, 0.0], dtype=np.float32))
    y, _ = wav.read(path)
    assert y[0] == pytest.approx(1.0, abs=PCM16_STEP)
    assert y[1] == pytest.approx(-1.0, abs=PCM16_STEP)
    assert y[2] == 0.0


def test_read_stereo_downmixes_to_mono(tmp_path: Path) -> None:
    path = tmp_path / "stereo.wav"
    left = _tone(440.0, 44100, 0.1, amp=0.8)
    right = np.zeros_like(left)
    sf.write(str(path), np.stack([left, right], axis=1), 44100, subtype="FLOAT")
    y, sr = wav.read(path)
    assert sr == 44100
    assert y.ndim == 1
    np.testing.assert_allclose(y, left / 2, atol=1e-6)


def test_read_resamples_48k_to_44100(tmp_path: Path) -> None:
    path = tmp_path / "48k.wav"
    x48 = _tone(1000.0, 48000, 0.5)
    sf.write(str(path), x48, 48000, subtype="FLOAT")
    y, sr = wav.read(path)
    assert sr == 44100
    assert abs(len(y) - int(round(len(x48) * 44100 / 48000))) <= 2
    # Tone survives resampling: compare the steady middle section against a 44.1k tone.
    mid = slice(len(y) // 4, 3 * len(y) // 4)
    ref = _tone(1000.0, 44100, len(y) / 44100)
    assert np.max(np.abs(y[mid] - ref[mid])) < 0.02


def test_resample_lengths_and_identity() -> None:
    x = _tone(300.0, 22050, 0.2)
    up = wav.resample(x, 22050, 44100)
    assert len(up) == 2 * len(x)
    assert up.dtype == np.float32
    same = wav.resample(x, 22050, 22050)
    np.testing.assert_array_equal(same, x)


def test_resample_preserves_amplitude_of_tone() -> None:
    x = _tone(500.0, 8000, 0.5, amp=0.6)
    y = wav.resample(x, 8000, 44100)
    mid = y[len(y) // 4 : 3 * len(y) // 4]
    assert np.max(np.abs(mid)) == pytest.approx(0.6, abs=0.02)
