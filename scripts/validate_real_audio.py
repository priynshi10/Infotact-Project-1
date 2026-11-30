import argparse
import csv
import json
import sys
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from math import gcd

from aetherhound.detection.anomaly_detector import (
    PyTorchAutoencoderDetector,
    extract_numeric_features,
)

ROOT = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser(
    description="Score WAV recordings with a selected AetherHound autoencoder model."
)
parser.add_argument(
    "--model-dir",
    default=str(ROOT / "data" / "models" / "real_audio_candidate"),
    help="Directory containing the trained candidate PyTorch model.",
)
parser.add_argument(
    "--input-dir",
    action="append",
    default=None,
    help="WAV input directory. Repeat this argument to include multiple directories.",
)
parser.add_argument(
    "--label-dir",
    action="append",
    default=[],
    metavar="LABEL=PATH",
    help="Explicit ground-truth label for all WAVs under a directory. Use NORMAL=path or ANOMALY=path. Repeat as needed.",
)
args = parser.parse_args()

LABEL_DIRS = []
for item in args.label_dir:
    if "=" not in item:
        parser.error("--label-dir must use LABEL=PATH format")
    label, directory = item.split("=", 1)
    label = label.strip().upper()
    if label not in {"NORMAL", "ANOMALY"}:
        parser.error("--label-dir label must be NORMAL or ANOMALY")
    label_path = Path(directory).resolve()
    if not label_path.is_dir():
        parser.error(f"Label directory does not exist: {label_path}")
    LABEL_DIRS.append((label, label_path))

MODEL_DIR = Path(args.model_dir).resolve()
INPUT_DIRS = (
    [Path(item).resolve() for item in args.input_dir]
    if args.input_dir
    else [
        ROOT / "data" / "acoustic" / "normal_baseline",
        ROOT / "data" / "acoustic" / "normal_baseline_test",
        ROOT / "data" / "acoustic" / "neckband_test",
    ]
)

CHUNK_SIZE = 2048
TARGET_RATE = 44100

OUTPUT_DIR = ROOT / "reports" / "real_audio_validation"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
csv_path = OUTPUT_DIR / f"chunk_scores_{run_id}.csv"
json_path = OUTPUT_DIR / f"summary_{run_id}.json"

print("Loading existing PyTorch autoencoder...")
detector = PyTorchAutoencoderDetector.load(str(MODEL_DIR))
print(f"Model loaded. Threshold: {detector.threshold:.8f}")

wav_files = []
for folder in INPUT_DIRS:
    if folder.exists():
        wav_files.extend(sorted(folder.rglob("*.wav")))

if not wav_files:
    print("ERROR: No WAV recordings found in configured folders.")
    sys.exit(1)

file_summaries = []
confusion = {"TP": 0, "TN": 0, "FP": 0, "FN": 0}
labelled_chunks = 0

def ground_truth_for_file(wav_path):
    matches = []
    for label, directory in LABEL_DIRS:
        try:
            wav_path.relative_to(directory)
            matches.append(label)
        except ValueError:
            continue
    if len(set(matches)) > 1:
        raise ValueError(f"Conflicting ground-truth labels for {wav_path}")
    return matches[0] if matches else None

with csv_path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=[
        "file", "chunk_index", "start_seconds", "sample_rate_hz",
        "score", "threshold", "status", "ground_truth_label"
    ])
    writer.writeheader()

    for wav_path in wav_files:
        print(f"\nEvaluating: {wav_path.name}")

        audio, sample_rate = sf.read(
            str(wav_path), dtype="float32", always_2d=False
        )

        if audio.ndim == 2:
            audio = np.mean(audio, axis=1, dtype=np.float32)

        audio = np.asarray(audio, dtype=np.float32)

        if audio.size == 0:
            print("  SKIPPED: Empty audio")
            continue

        if not np.all(np.isfinite(audio)):
            print("  SKIPPED: Audio contains NaN or Inf")
            continue

        counts = Counter()
        scores = []
        ground_truth = ground_truth_for_file(wav_path)
        total_chunks = len(audio) // CHUNK_SIZE

        for index in range(total_chunks):
            start = index * CHUNK_SIZE
            chunk = audio[start:start + CHUNK_SIZE]

            if sample_rate != TARGET_RATE:
                divisor = gcd(int(sample_rate), TARGET_RATE)
                chunk = resample_poly(
                    chunk,
                    TARGET_RATE // divisor,
                    int(sample_rate) // divisor
                ).astype(np.float32)

            features = extract_numeric_features(chunk, TARGET_RATE)
            prediction = detector.predict(
                features,
                source_id=wav_path.stem,
                timestamp=datetime.now(timezone.utc).isoformat(),
                signal_type="ACOUSTIC",
                input_mode="offline_wav_validation",
            )

            score = float(prediction["anomaly_score"])
            status = prediction["status"]

            counts[status] += 1
            scores.append(score)

            if ground_truth is not None:
                labelled_chunks += 1
                if ground_truth == "ANOMALY" and status == "ANOMALY":
                    confusion["TP"] += 1
                elif ground_truth == "NORMAL" and status == "NORMAL":
                    confusion["TN"] += 1
                elif ground_truth == "NORMAL" and status == "ANOMALY":
                    confusion["FP"] += 1
                elif ground_truth == "ANOMALY" and status == "NORMAL":
                    confusion["FN"] += 1

            writer.writerow({
                "file": str(wav_path.relative_to(ROOT)),
                "chunk_index": index,
                "start_seconds": round(start / sample_rate, 4),
                "sample_rate_hz": sample_rate,
                "score": score,
                "threshold": float(detector.threshold),
                "status": status,
                "ground_truth_label": ground_truth or "",
            })

        if not scores:
            print("  SKIPPED: Recording shorter than one complete chunk")
            continue

        summary = {
            "file": str(wav_path.relative_to(ROOT)),
            "sample_rate_hz": int(sample_rate),
            "duration_seconds": round(len(audio) / sample_rate, 3),
            "chunks_scored": len(scores),
            "normal_chunks": counts["NORMAL"],
            "anomaly_chunks": counts["ANOMALY"],
            "anomaly_percentage": round(
                100 * counts["ANOMALY"] / len(scores), 3
            ),
            "score_min": float(np.min(scores)),
            "score_median": float(np.median(scores)),
            "score_max": float(np.max(scores)),
            "threshold": float(detector.threshold),
        }

        file_summaries.append(summary)

        print(
            f"  Chunks: {len(scores)} | "
            f"NORMAL: {counts['NORMAL']} | "
            f"ANOMALY: {counts['ANOMALY']} | "
            f"Anomaly: {summary['anomaly_percentage']}%"
        )

if labelled_chunks:
    tp, tn, fp, fn = (
        confusion["TP"], confusion["TN"],
        confusion["FP"], confusion["FN"]
    )
    accuracy = (tp + tn) / labelled_chunks
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if (precision + recall) else 0.0
    )
    labelled_metrics = {
        "status": "calculated_from_explicit_ground_truth",
        "labelled_chunks": labelled_chunks,
        "confusion_matrix": {
            "true_positive": tp,
            "true_negative": tn,
            "false_positive": fp,
            "false_negative": fn,
        },
        "accuracy": round(accuracy, 6),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1_score": round(f1, 6),
    }
else:
    labelled_metrics = {
        "status": "not_available_no_ground_truth",
        "labelled_chunks": 0,
        "confusion_matrix": None,
        "accuracy": None,
        "precision": None,
        "recall": None,
        "f1_score": None,
    }

report = {
    "validation_type": "Offline real acoustic WAV scoring",
    "ground_truth_metrics": labelled_metrics,
    "run_timestamp_utc": run_id,
    "detector": "PyTorchAutoencoderDetector",
    "model_directory": str(MODEL_DIR),
    "model_threshold": float(detector.threshold),
    "model_version": getattr(detector, "kind", "unknown"),
    "chunk_size": CHUNK_SIZE,
    "target_sample_rate_hz": TARGET_RATE,
    "feature_contract": [
        "rms", "peak", "crest_factor", "dominant_frequency",
        "spectral_centroid", "spectral_bandwidth", "spectral_flatness"
    ],
    "files": file_summaries,
    "limitations": [
        "Ground-truth metrics are calculated only for files explicitly assigned with --label-dir.",
        "Predictions for unlabelled files are not included in classification metrics.",
        "Predictions are model outputs, not verified ground-truth labels.",
        "No real-world accuracy or detection rate is established.",
        "Incomplete trailing chunks are excluded.",
        "Recordings from different microphones should be interpreted separately."
    ]
}

json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

print("\n========== VALIDATION COMPLETE ==========")
print(f"Files evaluated: {len(file_summaries)}")
print(f"CSV report: {csv_path}")
print(f"JSON summary: {json_path}")
if labelled_chunks:
    print("\n========== GROUND-TRUTH METRICS ==========")
    print(f"Labelled chunks: {labelled_chunks}")
    print(f"Confusion matrix: {confusion}")
    print(f"Accuracy:  {labelled_metrics['accuracy']:.4f}")
    print(f"Precision: {labelled_metrics['precision']:.4f}")
    print(f"Recall:    {labelled_metrics['recall']:.4f}")
    print(f"F1-score:  {labelled_metrics['f1_score']:.4f}")
else:
    print("Ground-truth metrics: unavailable (no --label-dir supplied)")
print("Original recordings and trained model were not modified.")
