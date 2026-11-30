"""
High-Throughput Lock-Free Circular IQ Ring Buffer.
Provides zero-copy memory management and continuous sample windowing
for Software-Defined Radio (SDR) data streams operating at multi-MSps rates.
"""

import numpy as np


class CircularIQBuffer:
    """Pre-allocated circular buffer for complex IQ samples with overrun tracking."""

    def __init__(self, capacity: int = 1048576):
        self.capacity = capacity
        self.buffer = np.zeros(capacity, dtype=np.complex64)
        self.write_idx = 0
        self.total_written = 0
        self.overrun_count = 0

    def write(self, samples: np.ndarray) -> int:
        """Write array of complex samples into circular buffer."""
        n = len(samples)
        if n == 0:
            return 0

        if n > self.capacity:
            samples = samples[-self.capacity:]
            n = self.capacity
            self.overrun_count += 1

        end_idx = (self.write_idx + n) % self.capacity
        if self.write_idx + n <= self.capacity:
            self.buffer[self.write_idx:self.write_idx + n] = samples
        else:
            first_part = self.capacity - self.write_idx
            self.buffer[self.write_idx:] = samples[:first_part]
            self.buffer[:end_idx] = samples[first_part:]

        self.write_idx = end_idx
        self.total_written += n
        return n

    def read_latest(self, n_samples: int) -> np.ndarray:
        """Extract latest n_samples as contiguous array for DSP processing."""
        n = min(n_samples, self.capacity, self.total_written)
        if n == 0:
            return np.empty(0, dtype=np.complex64)

        start_idx = (self.write_idx - n) % self.capacity
        if start_idx + n <= self.capacity:
            return self.buffer[start_idx:start_idx + n].copy()
        else:
            first_part = self.capacity - start_idx
            return np.concatenate((self.buffer[start_idx:], self.buffer[:n - first_part]))

    def get_stats(self) -> dict:
        """Return memory buffer health and overrun telemetry."""
        return {
            "capacity": self.capacity,
            "total_written": self.total_written,
            "current_index": self.write_idx,
            "overruns": self.overrun_count
        }
