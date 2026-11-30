import json
import time
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import pyaudio
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data/acoustic/normal_baseline_live"
OUTPUT.mkdir(parents=True, exist_ok=True)

HOURS = 2
CHUNK = 2048

pa = pyaudio.PyAudio()
stream = None
metadata = {}
wav_path = None
meta_path = None

try:
    device = pa.get_default_input_device_info()
    index = int(device["index"])
    name = str(device["name"])
    rate = int(device["defaultSampleRate"])

    if not pa.is_format_supported(
        rate,
        input_device=index,
        input_channels=1,
        input_format=pyaudio.paInt16,
    ):
        raise RuntimeError("Microphone does not support mono PCM16")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    wav_path = OUTPUT / f"MIC-LIVE-{stamp}.wav"
    meta_path = OUTPUT / f"MIC-LIVE-{stamp}.json"

    metadata = {
        "source_type": "LIVE_MICROPHONE",
        "device_name": name,
        "device_index": index,
        "sample_rate_hz": rate,
        "channels": 1,
        "format": "PCM_16",
        "requested_duration_hours": HOURS,
        "recording_status": "RUNNING",
        "hardware_provenance_attested": False,
        "label": "candidate_normal_ambient_baseline",
        "started_utc": datetime.now(timezone.utc).isoformat(),
    }

    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    print("\n========== FOREGROUND RECORDING ==========")
    print("Microphone:", name)
    print("Duration:", HOURS, "hours")
    print("Output:", wav_path)
    print("Keep this PowerShell window open.")
    print("Press Ctrl+C only if you need to stop recording.")

    stream = pa.open(
        format=pyaudio.paInt16,
        channels=1,
        rate=rate,
        input=True,
        input_device_index=index,
        frames_per_buffer=CHUNK,
    )

    started = time.monotonic()
    last_report = -1
    frames = 0

    with sf.SoundFile(
        str(wav_path),
        mode="w",
        samplerate=rate,
        channels=1,
        subtype="PCM_16",
    ) as output:

        while time.monotonic() - started < HOURS * 3600:
            raw = stream.read(CHUNK, exception_on_overflow=False)
            samples = np.frombuffer(raw, dtype=np.int16)
            output.write(samples)
            frames += len(samples)

            minute = int((time.monotonic() - started) // 60)
            if minute > last_report:
                last_report = minute
                elapsed = time.monotonic() - started
                print(
                    f"Progress: {elapsed/3600:.3f}/{HOURS} hours | "
                    f"Samples: {frames}",
                    flush=True,
                )

    metadata["recording_status"] = "COMPLETE"

except KeyboardInterrupt:
    metadata["recording_status"] = "INTERRUPTED"
    print("\nRecording interrupted by user.")

except Exception as exc:
    metadata["recording_status"] = "FAILED"
    metadata["error"] = repr(exc)
    raise

finally:
    if stream is not None:
        stream.stop_stream()
        stream.close()

    pa.terminate()

    if metadata and meta_path:
        metadata["sample_count"] = frames if "frames" in locals() else 0
        metadata["duration_seconds"] = (
            frames / rate if "frames" in locals() else 0
        )
        metadata["completed_utc"] = datetime.now(timezone.utc).isoformat()
        meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    print("\nRecording status:", metadata.get("recording_status", "FAILED"))
    if wav_path:
        print("WAV:", wav_path)
    if meta_path:
        print("Metadata:", meta_path)
