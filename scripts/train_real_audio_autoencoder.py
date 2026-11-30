import json
from pathlib import Path
from math import gcd
from datetime import datetime, timezone

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from aetherhound.detection.anomaly_detector import (
    PyTorchAutoencoderDetector,
    extract_numeric_features,
)

ROOT = Path(__file__).resolve().parent.parent
INPUT = ROOT / "data/acoustic/normal_baseline_live"
OUTPUT = ROOT / "data/models/real_audio_candidate"
REPORTS = ROOT / "reports/real_audio_training"

TARGET_RATE = 44100
CHUNK_SIZE = 2048
MINIMUM_HOURS = 1.0

wav_files = sorted(INPUT.glob("*.wav"))

if not wav_files:
    raise SystemExit("No live baseline WAV recordings found.")

features = []
total_seconds = 0.0
device_names = set()
recordings = []

print("========== REAL AUDIO DATASET PREPARATION ==========")

for wav_path in wav_files:
    meta_path = wav_path.with_suffix(".json")
    if not meta_path.exists():
        raise SystemExit(f"Missing metadata: {meta_path}")

    metadata = json.loads(meta_path.read_text(encoding="utf-8"))

    if metadata.get("recording_status") != "COMPLETE":
        raise SystemExit(f"Recording is not complete: {wav_path.name}")

    device_names.add(metadata.get("device_name", "UNKNOWN"))

    audio, rate = sf.read(
        str(wav_path), dtype="float32", always_2d=False
    )

    if audio.ndim == 2:
        audio = audio.mean(axis=1, dtype=np.float32)

    if not np.all(np.isfinite(audio)):
        raise SystemExit(f"Invalid samples in {wav_path.name}")

    duration = len(audio) / rate
    total_seconds += duration
    file_count = 0

    for start in range(0, len(audio) - CHUNK_SIZE + 1, CHUNK_SIZE):
        chunk = audio[start:start + CHUNK_SIZE]

        if rate != TARGET_RATE:
            divisor = gcd(int(rate), TARGET_RATE)
            chunk = resample_poly(
                chunk,
                TARGET_RATE // divisor,
                int(rate) // divisor,
            ).astype(np.float32)

        vector = extract_numeric_features(chunk, TARGET_RATE)
        features.append(vector)
        file_count += 1

    recordings.append({
        "file": wav_path.name,
        "duration_seconds": round(duration, 2),
        "chunks": file_count,
        "device_name": metadata.get("device_name"),
    })

if len(device_names) != 1:
    raise SystemExit(
        "Multiple microphone devices detected. "
        "Train separate models for separate microphones."
    )

if total_seconds < MINIMUM_HOURS * 3600:
    raise SystemExit(
        f"Only {total_seconds/3600:.2f} hours available. "
        f"At least {MINIMUM_HOURS:.1f} hours required. "
        "Collect more actual microphone data before training."
    )

matrix = np.asarray(features, dtype=np.float32)

if matrix.ndim != 2 or matrix.shape[0] < 100:
    raise SystemExit("Insufficient valid feature rows.")

if not np.all(np.isfinite(matrix)):
    raise SystemExit("Feature matrix contains invalid values.")

# Reject recordings that are predominantly digital silence / near-silence.
MAX_QUIET_CHUNK_PERCENT = 50.0
quiet_percentage = 100.0 * float(np.mean(matrix[:, 0] < 0.001))

print("Quiet chunks:", round(quiet_percentage, 2), "%")

if quiet_percentage > MAX_QUIET_CHUNK_PERCENT:
    raise SystemExit(
        f"Unsafe baseline: {quiet_percentage:.2f}% chunks are near-silent. "
        "Do not train a server-hum model from this recording. "
        "Collect a suitable continuous operating-noise baseline first."
    )

print("Microphone:", next(iter(device_names)))
print("Duration hours:", round(total_seconds / 3600, 3))
print("Feature rows:", len(matrix))

# Keep the final chronological 20% completely separate for threshold calibration.
split_index = int(len(matrix) * 0.8)
if split_index < 20 or len(matrix) - split_index < 2:
    raise SystemExit("Not enough rows for a separate chronological validation split.")

train_matrix = matrix[:split_index]
validation_matrix = matrix[split_index:]

detector = PyTorchAutoencoderDetector(
    percentile=95.0,
    seed=2026,
    epochs=50,
).train(train_matrix, validation_features=validation_matrix)

OUTPUT.mkdir(parents=True, exist_ok=True)
model_path = detector.save(str(OUTPUT))

REPORTS.mkdir(parents=True, exist_ok=True)
report_path = REPORTS / (
    "training_" +
    datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") +
    ".json"
)

report = {
    "training_type": "real_microphone_normal_only_candidate",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "microphone": next(iter(device_names)),
    "total_duration_hours": total_seconds / 3600,
    "feature_rows": len(matrix),
    "training_rows": len(train_matrix),
    "validation_rows": len(validation_matrix),
    "chronological_validation": True,
    "quiet_chunk_percentage_rms_below_0_001": round(
        100.0 * float(np.mean(matrix[:, 0] < 0.001)), 3
    ),
    "feature_names": [
        "rms", "peak", "crest_factor", "dominant_frequency",
        "spectral_centroid", "spectral_bandwidth", "spectral_flatness"
    ],
    "threshold": float(detector.threshold),
    "model_directory": str(OUTPUT.relative_to(ROOT)),
    "recordings": recordings,
    "limitations": [
        "Normal-only training does not establish anomaly detection accuracy.",
        "Physical recording source must be verified.",
        "Controlled anomaly testing is still required.",
        "This candidate model is not automatically connected to live monitoring."
    ]
}

report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

print("Training completed.")
print("Model:", model_path)
print("Report:", report_path)
