import numpy as np

from aetherhound.dsp.feature_extractor import StreamingEnvelopeFollower
from aetherhound.dsp.native_envelope import NativeEnvelopeFollower


def test_native_matches_python_output():
    assert NativeEnvelopeFollower(44100).native_available

    rng = np.random.default_rng(42)
    samples = rng.normal(0, 0.1, 4096).astype(np.float32)

    python_follower = StreamingEnvelopeFollower(44100)
    native_follower = NativeEnvelopeFollower(44100)

    expected = python_follower.process(samples)
    actual = native_follower.process(samples)

    np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-7)
    assert actual.dtype == np.float32


def test_native_preserves_chunk_continuity():
    rng = np.random.default_rng(123)
    samples = rng.normal(0, 0.1, 4096).astype(np.float32)

    python_follower = StreamingEnvelopeFollower(44100)
    native_follower = NativeEnvelopeFollower(44100)

    expected = python_follower.process(samples)

    first = native_follower.process(samples[:2048])
    second = native_follower.process(samples[2048:])
    actual = np.concatenate([first, second])

    np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-7)


def test_native_handles_empty_input():
    follower = NativeEnvelopeFollower(44100)

    result = follower.process(np.array([], dtype=np.float32))

    assert result.size == 0
    assert result.dtype == np.float32
    assert follower.current_env == 0.0
