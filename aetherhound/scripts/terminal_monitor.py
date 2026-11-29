"""Plain terminal monitor that prints new AetherHound detections."""

import argparse
import json
import time
from urllib.request import urlopen


def fetch_json(url: str, timeout: float = 3.0) -> dict:
    with urlopen(url, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Monitoring API returned a non-object response")
    return payload


def format_detection(record: dict) -> str:
    timestamp = record.get("timestamp") or "NO-TIME"
    modality = record.get("modality") or "UNKNOWN"
    detection_type = record.get("detection_type") or "Detection"
    sensor = record.get("sensor_id") or "UNKNOWN"
    metrics = record.get("metrics") or {}
    metric_text = " ".join(f"{key}={value}" for key, value in metrics.items())
    return (
        f"[DETECTION] {timestamp} | {modality} | {detection_type} | "
        f"sensor={sensor} | {metric_text or 'no metrics'}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Print live AetherHound detections in the terminal")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()

    base_url = f"http://{args.host}:{args.port}"
    seen = set()
    status_interval = 5.0
    next_status = time.monotonic() + status_interval

    print(f"[AETHERHOUND] Terminal detection monitor | API={base_url}")
    print("[AETHERHOUND] Waiting for live detections...")

    initial = fetch_json(f"{base_url}/api/monitoring")
    initial_detections = initial.get("detections")
    if isinstance(initial_detections, list):
        seen.update(
            record.get("event_id")
            for record in initial_detections
            if isinstance(record, dict) and record.get("event_id")
        )

    try:
        while True:
            snapshot = fetch_json(f"{base_url}/api/monitoring")
            detections = snapshot.get("detections")
            if isinstance(detections, list):
                for record in reversed(detections):
                    if not isinstance(record, dict):
                        continue
                    event_id = record.get("event_id")
                    if event_id and event_id not in seen:
                        seen.add(event_id)
                        print(format_detection(record), flush=True)

            now = time.monotonic()
            if now >= next_status:
                monitoring = snapshot.get("monitoring") or {}
                summary = snapshot.get("summary") or {}
                print(
                    "[STATUS] "
                    f"mode={snapshot.get('acquisition_state') or 'UNKNOWN'} "
                    f"running={str(monitoring.get('running')).lower()} "
                    f"detections={summary.get('total_detections', 0)} "
                    f"latest={summary.get('latest_detection_timestamp') or 'N/A'}",
                    flush=True,
                )
                next_status = now + status_interval

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[AETHERHOUND] Terminal monitoring stopped.")
    except Exception as exc:
        raise SystemExit(f"[AETHERHOUND] Monitor error: {exc}") from exc


if __name__ == "__main__":
    main()
