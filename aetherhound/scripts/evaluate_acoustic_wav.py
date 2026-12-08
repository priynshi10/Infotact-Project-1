"""Memory-bounded streaming evaluation of acoustic WAV recordings."""

import argparse
from pathlib import Path

import numpy as np
import soundfile as sf

from aetherhound.detection.anomaly_detector import (
    PyTorchAutoencoderDetector,
    extract_numeric_features,
)

QUIET_RMS_THRESHOLD = 0.001
CHUNK_SIZE = 2048
READ_BLOCK_FRAMES = 262144
TARGET_SAMPLE_RATE = 44100


def evaluate(audio_path: Path, model_dir: Path) -> None:
    detector = PyTorchAutoencoderDetector.load(str(model_dir))

    total = quiet = active = anomalies = 0
    scores = []
    flagged = []
    pending = np.empty(0, dtype=np.float32)
    processed_samples = 0

    with sf.SoundFile(str(audio_path), mode="r") as wav:
        sample_rate = int(wav.samplerate)
        if sample_rate != TARGET_SAMPLE_RATE:
            raise ValueError(
                f"Streaming evaluator currently requires {TARGET_SAMPLE_RATE} Hz "
                f"audio; received {sample_rate} Hz. Resample the WAV beforehand."
            )

        duration = len(wav) / sample_rate

        for block in wav.blocks(
            blocksize=READ_BLOCK_FRAMES,
            dtype="float32",
            always_2d=True,
        ):
            mono = block.mean(axis=1, dtype=np.float32)
            pending = np.concatenate((pending, mono))

            complete = (len(pending) // CHUNK_SIZE) * CHUNK_SIZE
            if not complete:
                continue

            ready = pending[:complete]
            pending = pending[complete:]

            for offset in range(0, complete, CHUNK_SIZE):
                chunk = ready[offset:offset + CHUNK_SIZE]
                rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64))))
                timestamp = processed_samples / sample_rate
                processed_samples += CHUNK_SIZE
                total += 1

                if rms < QUIET_RMS_THRESHOLD:
                    quiet += 1
                    continue

                active += 1
                features = extract_numeric_features(chunk, sample_rate)
                prediction = detector.predict(
                    features,
                    source_id=audio_path.stem,
                    signal_type="ACOUSTIC",
                    input_mode="wav_evaluation",
                )

                score = float(prediction["anomaly_score"])
                scores.append(score)

                if prediction["status"] == "ANOMALY":
                    anomalies += 1
                    flagged.append((timestamp, rms, score))

    print("\\n========== ACOUSTIC WAV STREAMING EVALUATION ==========")
    print(f"File: {audio_path}")
    print(f"Duration: {duration:.2f} seconds")
    print(f"Sample rate: {TARGET_SAMPLE_RATE} Hz")
    print(f"Model: {model_dir}")
    print(f"Model threshold: {detector.threshold:.6f}")
    print(f"Total complete windows: {total}")
    print(f"Quiet windows skipped: {quiet}")
    print(f"Active windows evaluated: {active}")
    print(f"Anomaly windows: {anomalies}")
    print(
        f"Anomaly rate among active windows: {100 * anomalies / active:.2f}%"
        if active else "Anomaly rate: N/A"
    )

    if scores:
        print(f"Score median: {np.percentile(scores, 50):.6f}")
        print(f"Score P95: {np.percentile(scores, 95):.6f}")
        print(f"Score maximum: {max(scores):.6f}")

    print("\\nFlagged windows:")
    for timestamp, rms, score in flagged:
        print(f"time={timestamp:.3f}s RMS={rms:.6f} score={score:.6f}")

    print("\\nEvaluation complete. Original WAV and model were not modified.")


def main():
    parser = argparse.ArgumentParser(
        description="Stream-evaluate an acoustic autoencoder on a WAV recording."
    )
    parser.add_argument("--wav", required=True, type=Path)
    parser.add_argument(
        "--model-dir",
        default=Path("data/models/room_noise_candidate"),
        type=Path,
    )
    args = parser.parse_args()

    if not args.wav.is_file():
        parser.error(f"WAV file not found: {args.wav}")
    if not args.model_dir.is_dir():
        parser.error(f"Model directory not found: {args.model_dir}")

    evaluate(args.wav, args.model_dir)


if __name__ == "__main__":
    main()
