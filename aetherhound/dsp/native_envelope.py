"""Python interface for the native AetherHound envelope processor."""

import ctypes
from pathlib import Path

import numpy as np


_DLL_PATH = (
    Path(__file__).resolve().parents[2]
    / "build"
    / "native"
    / "aetherhound_envelope.dll"
)


def _load_native_library():
    if not _DLL_PATH.is_file():
        return None

    try:
        library = ctypes.CDLL(str(_DLL_PATH))
        function = library.aetherhound_process_envelope

        double_pointer = ctypes.POINTER(ctypes.c_double)

        function.argtypes = [
            double_pointer,
            double_pointer,
            ctypes.c_size_t,
            ctypes.c_double,
            ctypes.c_double,
            double_pointer,
        ]
        function.restype = ctypes.c_int

        return function
    except (OSError, AttributeError):
        return None


_NATIVE_FUNCTION = _load_native_library()


class NativeEnvelopeFollower:
    """Stateful C++ envelope follower with Python fallback."""

    def __init__(self, sample_rate_hz, attack_time_sec=0.015,
                 release_time_sec=0.040):
        self.sample_rate_hz = sample_rate_hz
        self.attack_coeff = float(np.exp(
            -1.0 / max(1.0, sample_rate_hz * attack_time_sec)
        ))
        self.release_coeff = float(np.exp(
            -1.0 / max(1.0, sample_rate_hz * release_time_sec)
        ))
        self.current_env = 0.0
        self.native_available = _NATIVE_FUNCTION is not None

    def process(self, audio):
        values = np.asarray(audio)
        if values.ndim != 1:
            raise ValueError("Audio must be one-dimensional")

        if values.size == 0:
            return np.zeros(0, dtype=np.float32)

        if self.native_available:
            source = np.ascontiguousarray(values, dtype=np.float64)
            output = np.empty(source.size, dtype=np.float64)
            state = ctypes.c_double(self.current_env)

            status = _NATIVE_FUNCTION(
                source.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                output.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                source.size,
                self.attack_coeff,
                self.release_coeff,
                ctypes.byref(state),
            )

            if status == 0:
                self.current_env = state.value
                return output.astype(np.float32)

            raise RuntimeError(
                f"Native envelope processing failed: status {status}"
            )

        # Existing Python algorithm as a fallback.
        rect = np.abs(values)
        if self.current_env == 0.0:
            self.current_env = float(np.mean(rect[:min(len(rect), 64)]))

        env = np.zeros(len(rect), dtype=np.float32)
        curr = self.current_env

        for i, value in enumerate(rect):
            if value > curr:
                curr = (
                    self.attack_coeff * curr
                    + (1.0 - self.attack_coeff) * value
                )
            else:
                curr = (
                    self.release_coeff * curr
                    + (1.0 - self.release_coeff) * value
                )
            env[i] = curr

        self.current_env = curr
        return env
