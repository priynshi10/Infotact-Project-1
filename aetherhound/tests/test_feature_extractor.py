import numpy as np
from scipy import signal

from aetherhound.dsp.feature_extractor import (
    extract_signal_envelope,
    _get_lowpass_filter_coefficients,
)


def test_envelope_matches_uncached_filter():
    rng = np.random.default_rng(2026)
    audio = rng.normal(0, 0.1, 8192).astype(np.float32)

    sample_rate = 44100
    cutoff = 30.0
    normalized_cutoff = min(
        0.45,
        max(0.001, cutoff / (0.5 * sample_rate)),
    )

    b, a = signal.butter(2, normalized_cutoff, btype="low")
    expected = np.maximum(
        signal.filtfilt(b, a, np.abs(audio)),
        0.0,
    ).astype(np.float32)

    actual = extract_signal_envelope(audio, sample_rate, cutoff)

    np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-7)


def test_filter_coefficients_are_cached():
    _get_lowpass_filter_coefficients.cache_clear()

    first = _get_lowpass_filter_coefficients(0.001)
    second = _get_lowpass_filter_coefficients(0.001)

    assert first is second
    assert _get_lowpass_filter_coefficients.cache_info().hits == 1
