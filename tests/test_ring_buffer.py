"""
Unit tests for Lock-Free Circular IQ Ring Buffer.
"""

import numpy as np
import pytest
from aetherhound.dsp.ring_buffer import CircularIQBuffer


def test_circular_buffer_write_and_read():
    buf = CircularIQBuffer(capacity=1024)
    samples = (np.arange(256) + 1j * np.arange(256)).astype(np.complex64)
    buf.write(samples)

    latest = buf.read_latest(128)
    assert len(latest) == 128
    assert np.allclose(latest, samples[-128:])


def test_circular_buffer_wrap_around():
    buf = CircularIQBuffer(capacity=512)
    chunk1 = np.ones(400, dtype=np.complex64) * (2.0 + 3.0j)
    chunk2 = np.ones(300, dtype=np.complex64) * (5.0 + 7.0j)

    buf.write(chunk1)
    buf.write(chunk2)

    latest = buf.read_latest(200)
    assert len(latest) == 200
    assert np.allclose(latest, 5.0 + 7.0j)
    assert buf.get_stats()["total_written"] == 700
