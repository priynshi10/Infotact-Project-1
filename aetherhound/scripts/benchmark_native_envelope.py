import time
import statistics
import numpy as np

from aetherhound.dsp.feature_extractor import StreamingEnvelopeFollower
from aetherhound.dsp.native_envelope import NativeEnvelopeFollower

rng = np.random.default_rng(2026)
samples = rng.normal(0, 0.1, 8192).astype(np.float32)

def benchmark(factory, iterations=200, batches=5):
    results = []

    for _ in range(batches):
        follower = factory()

        start = time.perf_counter()
        for _ in range(iterations):
            follower.process(samples)
        elapsed = time.perf_counter() - start

        results.append(elapsed / iterations * 1000)

    return statistics.median(results)

python_ms = benchmark(lambda: StreamingEnvelopeFollower(44100))
native_ms = benchmark(lambda: NativeEnvelopeFollower(44100))

print("\n===== AETHERHOUND DSP BENCHMARK =====")
print(f"Samples per chunk: {len(samples)}")
print(f"Python median:     {python_ms:.4f} ms/chunk")
print(f"C++ median:        {native_ms:.4f} ms/chunk")

if native_ms > 0:
    speedup = python_ms / native_ms
    print(f"Speedup:           {speedup:.2f}x")

    if speedup > 1:
        print("Result: C++ is faster in this benchmark.")
    else:
        print("Result: C++ is not faster with current integration overhead.")
