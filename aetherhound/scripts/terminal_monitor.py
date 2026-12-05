"""Plain terminal monitor for AetherHound RF and acoustic telemetry."""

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


def fmt_frequency(value):
    if value is None:
        return "N/A"
    value = float(value)
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.6f} MHz"
    if abs(value) >= 1_000:
        return f"{value / 1_000:.3f} kHz"
    return f"{value:.1f} Hz"


def fmt_number(value, suffix="", digits=2):
    return "N/A" if value is None else f"{float(value):.{digits}f}{suffix}"


def sensor_status(sensor):
    connected = sensor.get("connected", False)
    status = sensor.get("status", "UNKNOWN")
    source = sensor.get("source_type") or "UNKNOWN"
    return f"{status} | connected={connected} | source={source}"


def print_status(snapshot):
    monitoring = snapshot.get("monitoring") or {}
    summary = snapshot.get("summary") or {}
    rf = snapshot.get("rf") or {}
    acoustic = snapshot.get("acoustic") or {}
    rf_metrics = rf.get("metrics") or {}
    acoustic_metrics = acoustic.get("metrics") or {}
    anomaly = snapshot.get("anomaly") or {}

    print("\n" + "=" * 78)
    print(" AETHERHOUND | LIVE RF & ACOUSTIC MONITOR")
    print("=" * 78)
    print(
        f"Acquisition: {snapshot.get('acquisition_state', 'UNKNOWN')} | "
        f"DSP: {snapshot.get('dsp_state', 'UNKNOWN')} | "
        f"Monitoring: {monitoring.get('status', 'UNKNOWN')} | "
        f"Detections: {summary.get('total_detections', 0)}"
    )

    print("\n[RF CHANNEL]")
    print(f"  Sensor           : {rf.get('sensor_id', 'N/A')}")
    print(f"  Status           : {sensor_status(rf)}")
    print(f"  Processed windows: {rf.get('processed_count', 0)}")
    print(f"  Center frequency : {fmt_frequency(rf_metrics.get('center_freq_hz'))}")
    print(f"  Sample rate      : {fmt_frequency(rf_metrics.get('sample_rate_hz'))}")
    print(f"  Noise floor      : {fmt_number(rf_metrics.get('noise_floor_db'), ' dB')}")
    print(f"  Peak frequency   : {fmt_frequency(rf_metrics.get('peak_freq_hz'))}")
    print(f"  Peak power       : {fmt_number(rf_metrics.get('peak_power_db'), ' dB')}")
    print(f"  Processing       : {fmt_number(rf_metrics.get('processing_latency_ms'), ' ms')}")

    print("\n[ACOUSTIC CHANNEL]")
    print(f"  Sensor           : {acoustic.get('sensor_id', 'N/A')}")
    print(f"  Status           : {sensor_status(acoustic)}")
    print(f"  Processed chunks : {acoustic.get('processed_count', 0)}")
    print(f"  Sample rate      : {fmt_frequency(acoustic_metrics.get('sample_rate_hz'))}")
    print(f"  Dominant freq    : {fmt_frequency(acoustic_metrics.get('dominant_frequency_hz'))}")
    print(f"  RMS energy       : {fmt_number(acoustic_metrics.get('rms_energy'), digits=6)}")
    print(f"  Processing       : {fmt_number(acoustic_metrics.get('processing_latency_ms'), ' ms')}")

    print("\n[ML ANOMALY]")
    print(f"  Model status     : {anomaly.get('model_status', 'UNKNOWN')}")
    print(f"  Anomaly status   : {anomaly.get('status', 'UNKNOWN')}")
    print(f"  Score / threshold: {fmt_number(anomaly.get('score'))} / "
          f"{fmt_number(anomaly.get('threshold'))}")

    print("\n[EVENT SUMMARY]")
    print(f"  Active alerts    : {summary.get('active_alerts', 0)}")
    print(f"  Latest detection : {summary.get('latest_detection_timestamp') or 'NO-TIME'}")
    print(f"  RF processed at  : {snapshot.get('latest_rf_processed_at') or 'N/A'}")
    print(f"  Audio processed  : {snapshot.get('latest_acoustic_processed_at') or 'N/A'}")
    print("=" * 78)


def format_detection(record):
    timestamp = record.get("timestamp") or "NO-TIME"
    metrics = record.get("metrics") or {}
    metric_text = " ".join(
        f"{key}={fmt_frequency(value) if 'freq' in key.lower() else value}"
        for key, value in metrics.items()
    )
    return (
        f"[DETECTION] {timestamp} | {record.get('modality', 'UNKNOWN')} | "
        f"{record.get('detection_type') or record.get('detection_status', 'Detection')} | "
        f"sensor={record.get('sensor_id') or 'UNKNOWN'} | {metric_text}"
    )


def main():
    parser = argparse.ArgumentParser(description="AetherHound terminal monitor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--status-interval", type=float, default=5.0)
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}/api/monitoring"
    print(f"[AETHERHOUND] Terminal monitor | API={url}")
    print("[AETHERHOUND] Press Ctrl+C to stop.")

    seen = set()
    first_poll = True
    last_status = 0.0

    try:
        while True:
            try:
                snapshot = fetch_json(url)
                detections = snapshot.get("detections") or []

                for record in reversed(detections):
                    event_id = record.get("event_id")
                    if not event_id:
                        continue
                    if first_poll:
                        seen.add(event_id)
                    elif event_id not in seen:
                        seen.add(event_id)
                        print(format_detection(record))

                first_poll = False

                now = time.monotonic()
                if now - last_status >= args.status_interval:
                    print_status(snapshot)
                    last_status = now

            except Exception as exc:
                print(f"[API ERROR] {exc}")

            time.sleep(max(0.1, args.interval))

    except KeyboardInterrupt:
        print("\n[AETHERHOUND] Terminal monitor stopped.")


if __name__ == "__main__":
    main()


