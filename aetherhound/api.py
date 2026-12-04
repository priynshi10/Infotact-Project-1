"""Loopback HTTP API for the existing AetherHound real-time detection engine."""

from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import threading
import uuid
import time
from typing import Any, Deque, Dict, List, NotRequired, Optional, TypedDict
from urllib.parse import urlsplit

import numpy as np

from aetherhound.core.evidence_metadata import (
    SOURCE_TYPE_LIVE_HARDWARE,
    SOURCE_TYPE_RECORDED_HARDWARE,
    SOURCE_TYPE_SYNTHETIC_SIMULATION,
    SOURCE_TYPE_VIRTUAL_SDR,
    normalize_source_type,
    build_rf_metadata,
    build_acoustic_metadata,
    generate_capture_id,
    compute_file_sha256,
    save_metadata,
    validate_metadata,
)
from aetherhound.core.realtime_engine import RealtimeEngine


LOGGER = logging.getLogger("aetherhound.api")
MAX_HISTORY = 500
EVENT_LOGS = {
    "rf_events.jsonl": "RF_ALERT",
    "acoustic_events.jsonl": "ACOUSTIC_ALERT",
    "morse_events.jsonl": "MORSE_ALERT",
    "anomaly_events.jsonl": "AUTOENCODER_ALERT",
}
EVENT_MODALITIES = {
    "RF_ALERT": "RF",
    "ACOUSTIC_ALERT": "ACOUSTIC",
    "MORSE_ALERT": "ACOUSTIC",
    "AUTOENCODER_ALERT": "ACOUSTIC",
}
SOURCE_TYPES = {
    SOURCE_TYPE_LIVE_HARDWARE,
    SOURCE_TYPE_RECORDED_HARDWARE,
    SOURCE_TYPE_SYNTHETIC_SIMULATION,
    SOURCE_TYPE_VIRTUAL_SDR,
}

MAX_SIGNAL_POINTS = 1024
MAX_WAVEFORM_POINTS = 2048
MAX_WATERFALL_ROWS = 64


def _finite_array(values: Any, max_points: int) -> List[float]:
    array = np.asarray(values, dtype=np.float64).squeeze()
    if array.ndim != 1:
        array = array.reshape(-1)
    if array.size == 0:
        return []
    array = np.nan_to_num(array, nan=0.0, posinf=0.0, neginf=0.0)
    if array.size > max_points:
        indices = np.linspace(0, array.size - 1, max_points).astype(int)
        array = array[indices]
    return [float(value) for value in array]


def _iso_timestamp(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (OverflowError, OSError, ValueError):
        return None


class MonitoringState(TypedDict):
    status: str
    running: bool
    paused: bool
    uptime_sec: float


class SensorState(TypedDict):
    sensor_id: str
    connected: bool
    status: str
    source_type: Optional[str]
    processed_count: int
    metrics: Dict[str, Optional[float]]
    morse_status: NotRequired[Optional[str]]


class MonitoringSummary(TypedDict):
    total_detections: int
    active_alerts: int
    latest_detection_timestamp: Optional[str]


class MonitoringResponse(TypedDict):
    schema_version: int
    server_status: str
    updated_at: str
    monitoring: MonitoringState
    rf: SensorState
    acoustic: SensorState
    anomaly: Dict[str, Any]
    summary: MonitoringSummary
    detections: List[Dict[str, Any]]


@dataclass(frozen=True)
class DetectionRecord:
    """Sanitized detection event response matching fields available from detectors."""

    event_id: str
    capture_id: Optional[str]
    timestamp: Optional[str]
    timestamp_epoch: Optional[float]
    modality: str
    source_type: Optional[str]
    detection_type: Optional[str]
    detection_status: Optional[str]
    sensor_id: Optional[str]
    confidence_score: Optional[float]
    metrics: Dict[str, Any]
    evidence_ref: Optional[str]
    verification_status: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        normalized = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(normalized):
        return None
    return normalized


def _source_type(payload: Dict[str, Any]) -> Optional[str]:
    explicit_source = payload.get("source_type")
    candidates = set()
    if isinstance(explicit_source, str) and explicit_source in SOURCE_TYPES:
        candidates.add(explicit_source)
    if explicit_source is not None:
        if not candidates:
            return None

    synthetic = payload.get("is_synthetic")
    if synthetic is not None and not isinstance(synthetic, bool):
        return None

    for field in ("data_source", "source_mode", "source"):
        label = payload.get(field)
        if label is None or label == "":
            continue
        if not isinstance(label, str):
            return None
        source_type = normalize_source_type(label)
        if source_type is None and field == "source" and isinstance(label, str):
            source_type = {
                "LIVE MICROPHONE": SOURCE_TYPE_LIVE_HARDWARE,
                "SYNTHETIC TEST": SOURCE_TYPE_SYNTHETIC_SIMULATION,
            }.get(label.strip().upper())
        if source_type is None:
            return None
        candidates.add(source_type)

    if synthetic is True:
        candidates.add(SOURCE_TYPE_SYNTHETIC_SIMULATION)

    return candidates.pop() if len(candidates) == 1 else None


def _safe_evidence_ref(payload: Dict[str, Any]) -> Optional[str]:
    for key in ("evidence_ref", "raw_data_path", "data_file", "raw_iq_binding", "raw_capture_binding"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return Path(value.replace("\\", "/")).name or None
    return None


def _event_metrics(event_kind: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if event_kind == "RF_ALERT":
        keys = (
            "detected_freq_hz",
            "signal_power_db",
            "noise_floor_db",
            "deviation_db",
            "sigma_deviation",
            "persistence_windows",
        )
        evidence_keys = ("peak_bin", "noise_std_db", "total_peaks")
    elif event_kind == "ACOUSTIC_ALERT":
        keys = ("dominant_frequency_hz", "rms_energy", "pulse_count", "pattern_duration_sec")
        evidence_keys = ("energy_ratio", "mean_periodicity", "baseline_rms", "spectral_centroid_hz")
    elif event_kind == "AUTOENCODER_ALERT":
        keys = ("anomaly_score", "threshold")
        evidence_keys = ("detector_type", "input_mode", "signal_type")
    else:
        keys = ("target_pattern", "decoded_morse", "detection_method")
        evidence_keys = (
            "mean_timing_error_pct",
            "timing_accuracy",
            "symbol_count",
            "dot_ref_sec",
            "dash_ref_sec",
        )

    metrics: Dict[str, Any] = {}
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str):
            metrics[key] = value
        elif _finite_number(value) is not None:
            metrics[key] = value

    evidence = payload.get("evidence")
    if isinstance(evidence, dict):
        for key in evidence_keys:
            value = evidence.get(key)
            if isinstance(value, str):
                metrics[key] = value
            elif _finite_number(value) is not None:
                metrics[key] = value

    return metrics


def map_detector_event(event_kind: str, payload: Dict[str, Any]) -> Optional[DetectionRecord]:
    """Map one existing detector event to a safe, frontend-facing response record."""
    modality = EVENT_MODALITIES.get(event_kind)
    if modality is None or not isinstance(payload, dict):
        return None

    raw_timestamp = payload.get("timestamp")
    timestamp_epoch = _finite_number(raw_timestamp)
    timestamp = None
    if timestamp_epoch is not None:
        try:
            timestamp = datetime.fromtimestamp(timestamp_epoch, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            timestamp_epoch = None
    elif isinstance(raw_timestamp, str):
        try:
            parsed_timestamp = datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
            if parsed_timestamp.tzinfo is None:
                parsed_timestamp = parsed_timestamp.replace(tzinfo=timezone.utc)
            parsed_timestamp = parsed_timestamp.astimezone(timezone.utc)
            timestamp_epoch = parsed_timestamp.timestamp()
            timestamp = parsed_timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except (ValueError, OverflowError, OSError):
            timestamp_epoch = None

    confidence_score = _finite_number(payload.get("match_score")) if event_kind == "MORSE_ALERT" else None
    if confidence_score is not None and not 0.0 <= confidence_score <= 1.0:
        confidence_score = None

    detection_type = payload.get("event_type")
    if not isinstance(detection_type, str):
        detection_type = None

    detection_status = payload.get("status", payload.get("result"))
    if not isinstance(detection_status, str):
        detection_status = None

    sensor_id = payload.get("sensor_id")
    if not isinstance(sensor_id, str):
        sensor_id = None

    capture_id = payload.get("capture_id")
    if not isinstance(capture_id, str) or not capture_id.strip():
        capture_id = None

    verification_status = payload.get("verification_status")
    if not isinstance(verification_status, str):
        verification_status = None

    metrics = _event_metrics(event_kind, payload)
    event_identity = {
        "kind": event_kind,
        "timestamp": timestamp_epoch,
        "sensor_id": sensor_id,
        "detection_type": detection_type,
        "capture_id": capture_id,
        "source_type": _source_type(payload),
        "metrics": metrics,
    }
    supplied_event_id = payload.get("event_id")
    if isinstance(supplied_event_id, str) and supplied_event_id.strip():
        event_id = supplied_event_id.strip()
    else:
        event_id = hashlib.sha256(
            json.dumps(event_identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        ).hexdigest()

    return DetectionRecord(
        event_id=event_id,
        capture_id=capture_id,
        timestamp=timestamp,
        timestamp_epoch=timestamp_epoch,
        modality=modality,
        source_type=_source_type(payload),
        detection_type=detection_type,
        detection_status=detection_status,
        sensor_id=sensor_id,
        confidence_score=confidence_score,
        metrics=metrics,
        evidence_ref=_safe_evidence_ref(payload),
        verification_status=verification_status,
    )


class DetectionService:
    """Owns the real-time engine and returns bounded, deduplicated event history."""

    def __init__(
        self,
        data_dir: str = "data",
        engine: Optional[RealtimeEngine] = None,
        synthetic_mode: bool = False,
    ):
        self.data_dir = Path(data_dir)
        self.engine = engine or RealtimeEngine(
            synthetic_rf=synthetic_mode,
            synthetic_audio=synthetic_mode,
            data_dir=str(self.data_dir),
        )
        self._history: Deque[DetectionRecord] = deque(maxlen=MAX_HISTORY)
        self._event_ids = set()
        self._total_detections = 0
        self._history_lock = threading.Lock()
        self._session_id = uuid.uuid4().hex
        self._session_started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self._session_event_count = 0

        self._load_history()
        self.engine.register_event_callback(self._on_engine_event)

    def _add_record(self, record: DetectionRecord) -> bool:
        with self._history_lock:
            if record.event_id in self._event_ids:
                return False
            self._event_ids.add(record.event_id)
            self._history.append(record)
            self._total_detections += 1
            return True

    def _load_history(self) -> None:
        events_dir = self.data_dir / "events"
        for filename, event_kind in EVENT_LOGS.items():
            path = events_dir / filename
            try:
                source_file = path.open("r", encoding="utf-8")
            except FileNotFoundError:
                continue
            except OSError as exc:
                LOGGER.warning("Could not read event history file %s: %s", path.name, exc)
                continue

            with source_file:
                for line_number, line in enumerate(source_file, start=1):
                    if not line.strip():
                        continue
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError as exc:
                        LOGGER.warning("Skipping malformed event record in %s at line %d: %s", path.name, line_number, exc)
                        continue
                    if not isinstance(payload, dict):
                        LOGGER.warning("Skipping non-object event record in %s at line %d", path.name, line_number)
                        continue
                    record = map_detector_event(event_kind, payload)
                    if record is not None:
                        self._add_record(record)

    def _on_engine_event(self, event_kind: str, payload: Dict[str, Any]) -> None:
        record = map_detector_event(event_kind, payload)
        if record is not None:
            if self._add_record(record):
                with self._history_lock:
                    self._session_event_count += 1
                metric_text = " ".join(
                    f"{key}={value}"
                    for key, value in record.metrics.items()
                    if key in (
                        "detected_freq_hz",
                        "signal_power_db",
                        "dominant_frequency_hz",
                        "pulse_count",
                        "rms_energy",
                        "target_pattern",
                        "decoded_morse",
                        "detection_method",
                        "match_score",
                    )
                )

    def control(self, action: str) -> None:
        if action == "start":
            self.engine.start()
        elif action == "pause":
            if not self.engine.is_running:
                raise RuntimeError("Cannot pause monitoring before it is started")
            self.engine.pause()
        elif action == "resume":
            if not self.engine.is_running:
                raise RuntimeError("Cannot resume monitoring before it is started")
            self.engine.resume()
        elif action == "stop":
            self.engine.stop()
        else:
            raise ValueError(f"Unsupported monitoring action: {action}")

    def rf_signals(self) -> Dict[str, Any]:
        processed = self.engine.rf_processor.latest_processed
        if processed is None:
            return {
                "available": False,
                "timestamp": None,
                "source_type": None,
                "window_id": None,
                "center_freq_hz": None,
                "sample_rate_hz": None,
                "frequencies_hz": [],
                "spectrum_db": [],
                "noise_floor_db": None,
                "peaks": [],
                "max_peak_freq_hz": None,
                "max_peak_power_db": None,
                "max_deviation_db": None,
            }
        peaks = [
            {
                "frequency_hz": _finite_number(peak.frequency_hz),
                "power_db": _finite_number(peak.power_db),
                "deviation_above_noise_db": _finite_number(peak.deviation_above_noise_db),
                "bin_index": int(peak.bin_index),
            }
            for peak in processed.peaks[:32]
        ]
        return {
            "available": True,
            "timestamp": _iso_timestamp(processed.timestamp),
            "timestamp_epoch": float(processed.timestamp),
            "source_type": self._sample_source_type(processed),
            "window_id": int(processed.window_id),
            "center_freq_hz": _finite_number(processed.center_freq_hz),
            "sample_rate_hz": _finite_number(processed.sample_rate_hz),
            "frequencies_hz": _finite_array(processed.frequencies_hz, MAX_SIGNAL_POINTS),
            "spectrum_db": _finite_array(processed.spectrum_db, MAX_SIGNAL_POINTS),
            "noise_floor_db": _finite_number(processed.noise_floor_db),
            "peaks": peaks,
            "max_peak_freq_hz": _finite_number(processed.max_peak_freq_hz),
            "max_peak_power_db": _finite_number(processed.max_peak_power_db),
            "max_deviation_db": _finite_number(processed.max_deviation_db),
        }

    def run_synthetic_demo(self) -> Dict[str, Any]:
        """Run controlled synthetic signals and persist verifiable evidence."""
        import soundfile as sf
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        from aetherhound.hardware.acoustic_capture import (
            AudioChunk, inject_synthetic_audio_pulse,
        )
        from aetherhound.hardware.rf_capture import (
            IQSampleWindow, inject_synthetic_rf_carrier,
        )
        from aetherhound.mock_malware.audio_generator import SyntheticFanAudioGenerator
        from aetherhound.detection.morse_detector import RealtimeMorseDetector
        from aetherhound.hardware.config import MorseConfig, AcousticConfig
        from aetherhound.dsp.acoustic_processor import AcousticProcessor

        demo_started = time.time()
        rf_cfg = self.engine.config.rf
        original_threshold = rf_cfg.detection_threshold_sigma
        rf_cfg.detection_threshold_sigma = 3.5

        rng = np.random.default_rng(20261126)
        noise = (
            rng.normal(0, 0.05, 2048)
            + 1j * rng.normal(0, 0.05, 2048)
        ).astype(np.complex64)

        rf_capture = None
        rf_alert_count = 0
        rf_detected = False
        rf_burst_count = 0

        try:
            for index in range(15):
                timestamp = demo_started + index * 0.01
                window = IQSampleWindow(
                    samples=noise.copy(),
                    timestamp=timestamp,
                    center_freq_hz=rf_cfg.center_freq_hz,
                    sample_rate_hz=rf_cfg.sample_rate_hz,
                    is_synthetic=True,
                    window_id=index + 1,
                    source_type=SOURCE_TYPE_SYNTHETIC_SIMULATION,
                )
                if index >= 10:
                    window = inject_synthetic_rf_carrier(
                        window,
                        carrier_offset_hz=100_000.0,
                        amplitude=0.9,
                    )
                    rf_capture = np.asarray(window.samples).copy()
                    rf_burst_count += 1

                self.engine.process_external_rf_window(window)
                event = self.engine.rf_detector.last_event
                if event is not None and event.timestamp >= timestamp - 0.02:
                    rf_detected = True
                    rf_alert_count += 1
        finally:
            rf_cfg.detection_threshold_sigma = original_threshold

        acoustic_cfg = self.engine.config.acoustic
        rng_ac = np.random.default_rng(31337)
        ambient = rng_ac.normal(0, 0.005, 1024).astype(np.float32)
        acoustic_chunks = []
        acoustic_alert_count = 0
        acoustic_detected = False
        pulse_count = 0

        acoustic_started = time.time()
        for index in range(30):
            samples = ambient.copy()
            timestamp = acoustic_started + index * 0.02
            base = AudioChunk(
                samples=samples,
                timestamp=timestamp,
                sample_rate_hz=acoustic_cfg.sample_rate_hz,
                channels=1,
                is_synthetic=True,
                chunk_id=index + 1,
                source_type=SOURCE_TYPE_SYNTHETIC_SIMULATION,
            )
            if index % 2 == 0:
                chunk = inject_synthetic_audio_pulse(
                    base, carrier_freq_hz=1500.0, amplitude=0.4,
                )
                pulse_count += 1
            else:
                chunk = base

            acoustic_chunks.append(np.asarray(chunk.samples, dtype=np.float32).copy())
            self.engine.process_external_acoustic_chunk(chunk)
            event = self.engine.acoustic_detector.last_event
            if event is not None and event.timestamp >= timestamp - 0.03:
                acoustic_detected = True
                acoustic_alert_count += 1

        morse_cfg = MorseConfig(dot_duration_sec=0.10, dash_duration_sec=0.30)
        generator = SyntheticFanAudioGenerator(morse_cfg, sample_rate_hz=16000)
        result = generator.generate_synthetic_audio(
            message="SOS", lead_in_sec=0.2, lead_out_sec=0.2,
        )
        morse_detector = RealtimeMorseDetector(
            morse_cfg, sensor_id="MIC-01", target_message="SOS",
        )
        morse_detector.reset()
        morse_processor = AcousticProcessor(
            AcousticConfig(sample_rate_hz=16000, chunk_size=1024),
        )
        morse_event = None
        morse_alert_count = 0
        chunk_size = 1024

        morse_start_time = time.time()

        for index in range(len(result.audio) // chunk_size):
            start_index = index * chunk_size
            chunk = AudioChunk(
                samples=result.audio[start_index:start_index + chunk_size],
                timestamp=morse_start_time + (start_index / 16000),
                sample_rate_hz=16000,
                channels=1,
                is_synthetic=True,
                chunk_id=index + 1,
                source_type=SOURCE_TYPE_SYNTHETIC_SIMULATION,
            )
            processed = morse_processor.process_chunk(chunk)
            morse_event = morse_detector.process_chunk(processed)
            if morse_event is not None:
                morse_alert_count += 1
                self.engine._handle_morse_alert(morse_event)
                break

        demo_finished = time.time()

        # Persist the exact buffers that were submitted to the detectors.
        rf_capture = rf_capture if rf_capture is not None else noise.copy()
        acoustic_capture = np.concatenate(acoustic_chunks).astype(np.float32)
        morse_capture = np.asarray(result.audio, dtype=np.float32)

        rf_raw_dir = self.data_dir / "rf" / "raw"
        ac_raw_dir = self.data_dir / "acoustic" / "raw"
        rf_meta_dir = self.data_dir / "rf" / "metadata"
        ac_meta_dir = self.data_dir / "acoustic" / "metadata"
        rf_plot_dir = self.data_dir / "plots" / "rf_spectrum"
        ac_plot_dir = self.data_dir / "plots" / "acoustic_waveform"

        for folder in (
            rf_raw_dir, ac_raw_dir, rf_meta_dir, ac_meta_dir,
            rf_plot_dir, ac_plot_dir,
        ):
            folder.mkdir(parents=True, exist_ok=True)

        rf_id = generate_capture_id("RF")
        pulse_id = generate_capture_id("ACOUSTIC")
        morse_id = generate_capture_id("MORSE")

        rf_name = f"{rf_id}.npy"
        pulse_name = f"{pulse_id}.wav"
        morse_name = f"{morse_id}.wav"

        rf_file = rf_raw_dir / rf_name
        pulse_file = ac_raw_dir / pulse_name
        morse_file = ac_raw_dir / morse_name

        np.save(rf_file, rf_capture)
        sf.write(pulse_file, acoustic_capture, acoustic_cfg.sample_rate_hz)
        sf.write(morse_file, morse_capture, 16000)

        # Generate plots from the same saved capture buffers.
        rf_plot = rf_plot_dir / f"{rf_id}.png"
        fig, axis = plt.subplots(figsize=(10, 4))
        axis.plot(np.abs(rf_capture))
        axis.set_title("Synthetic RF injected burst - magnitude")
        axis.set_xlabel("Sample")
        axis.set_ylabel("Magnitude")
        fig.tight_layout()
        fig.savefig(rf_plot, dpi=120)
        plt.close(fig)

        pulse_plot = ac_plot_dir / f"{pulse_id}.png"
        fig, axis = plt.subplots(figsize=(10, 4))
        axis.plot(np.arange(len(acoustic_capture)) / acoustic_cfg.sample_rate_hz,
                  acoustic_capture)
        axis.set_title("Synthetic acoustic pulse capture")
        axis.set_xlabel("Time (seconds)")
        axis.set_ylabel("Amplitude")
        fig.tight_layout()
        fig.savefig(pulse_plot, dpi=120)
        plt.close(fig)

        morse_plot = ac_plot_dir / f"{morse_id}.png"
        fig, axis = plt.subplots(figsize=(10, 4))
        axis.plot(np.arange(len(morse_capture)) / 16000, morse_capture)
        axis.set_title("Synthetic SOS Morse audio")
        axis.set_xlabel("Time (seconds)")
        axis.set_ylabel("Amplitude")
        fig.tight_layout()
        fig.savefig(morse_plot, dpi=120)
        plt.close(fig)

        rf_meta = build_rf_metadata(
            sensor_id=self.engine.rf_detector.sensor_id,
            source_type=SOURCE_TYPE_SYNTHETIC_SIMULATION,
            center_freq_hz=float(rf_cfg.center_freq_hz),
            sample_rate_hz=float(rf_cfg.sample_rate_hz),
            rf_gain="synthetic",
            sample_count=int(rf_capture.size),
            fft_size=2048,
            data_file=rf_file.relative_to(self.data_dir.parent).as_posix(),
            acquisition_mode="Controlled synthetic RF carrier injection",
            data_sha256=compute_file_sha256(rf_file),
            plot_file=rf_plot.relative_to(self.data_dir.parent).as_posix(),
            capture_id=rf_id,
            timestamp_epoch=demo_started,
            detector_event_type="RF_ALERT",
            notes="Synthetic simulation buffer; not physical SDR capture.",
        )
        pulse_meta = build_acoustic_metadata(
            sensor_id=self.engine.acoustic_detector.sensor_id,
            source_type=SOURCE_TYPE_SYNTHETIC_SIMULATION,
            sample_rate_hz=int(acoustic_cfg.sample_rate_hz),
            channels=1,
            audio_format="WAV",
            sample_count=int(acoustic_capture.size),
            data_file=pulse_file.relative_to(self.data_dir.parent).as_posix(),
            acquisition_mode="Controlled synthetic acoustic pulse injection",
            data_sha256=compute_file_sha256(pulse_file),
            plot_file=pulse_plot.relative_to(self.data_dir.parent).as_posix(),
            capture_id=pulse_id,
            timestamp_epoch=acoustic_started,
            target_pattern="1500 Hz synthetic pulse train",
            detector_event_type="ACOUSTIC_ALERT",
            notes="Synthetic simulation buffer; not physical microphone capture.",
        )
        morse_meta = build_acoustic_metadata(
            sensor_id="MIC-01",
            source_type=SOURCE_TYPE_SYNTHETIC_SIMULATION,
            sample_rate_hz=16000,
            channels=1,
            audio_format="WAV",
            sample_count=int(morse_capture.size),
            data_file=morse_file.relative_to(self.data_dir.parent).as_posix(),
            acquisition_mode="Generated synthetic SOS Morse audio",
            data_sha256=compute_file_sha256(morse_file),
            plot_file=morse_plot.relative_to(self.data_dir.parent).as_posix(),
            capture_id=morse_id,
            timestamp_epoch=demo_finished,
            target_pattern="SOS",
            detector_event_type="MORSE_ALERT",
            notes="Generated synthetic SOS signal; not physical microphone capture.",
        )

        metadata_items = [
            (rf_meta, rf_meta_dir / f"{rf_id}.json"),
            (pulse_meta, ac_meta_dir / f"{pulse_id}.json"),
            (morse_meta, ac_meta_dir / f"{morse_id}.json"),
        ]
        validation = []
        for metadata, metadata_path in metadata_items:
            valid, errors = validate_metadata(metadata)
            if not valid:
                raise RuntimeError(
                    f"Evidence metadata validation failed for {metadata_path.name}: {errors}"
                )
            save_metadata(metadata, metadata_path)
            validation.append({
                "metadata": metadata_path.name,
                "valid": True,
            })

        # Attach capture references only to synthetic events from this run.
        evidence_by_kind = {
            "RF_ALERT": (rf_id, rf_name),
            "ACOUSTIC_ALERT": (pulse_id, pulse_name),
            "MORSE_ALERT": (morse_id, morse_name),
        }
        events_dir = self.data_dir / "events"
        updated_event_count = 0

        for filename, event_kind in EVENT_LOGS.items():
            event_path = events_dir / filename
            if not event_path.exists():
                continue
            if event_kind not in evidence_by_kind:
                continue
            capture_id, evidence_name = evidence_by_kind[event_kind]
            updated_lines = []
            changed = False
            for line in event_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    updated_lines.append(line)
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    updated_lines.append(line)
                    continue

                event_time = _finite_number(payload.get("timestamp"))
                event_source = _source_type(payload)
                if (
                    isinstance(payload, dict)
                    and event_source == SOURCE_TYPE_SYNTHETIC_SIMULATION
                    and event_time is not None
                    and demo_started - 1.0 <= event_time <= demo_finished + 2.0
                ):
                    payload["capture_id"] = capture_id
                    payload["evidence_ref"] = evidence_name
                    payload["verification_status"] = "VERIFIED"
                    changed = True
                    updated_event_count += 1

                updated_lines.append(json.dumps(payload, separators=(",", ":")))

            if changed:
                event_path.write_text(
                    "\n".join(updated_lines) + "\n", encoding="utf-8",
                )

        # Rebuild API history from the enriched logs, retaining all historical rows.
        session_count = self._session_event_count
        with self._history_lock:
            self._history.clear()
            self._event_ids.clear()
            self._total_detections = 0
        self._load_history()
        self._session_event_count = session_count

        evidence_items = []
        for metadata, metadata_path in metadata_items:
            raw_path = self.data_dir.parent / metadata["data_file"]
            actual_hash = compute_file_sha256(raw_path)
            evidence_items.append({
                "capture_id": metadata["capture_id"],
                "raw_file": metadata["data_file"],
                "metadata_file": metadata_path.relative_to(self.data_dir.parent).as_posix(),
                "plot_file": metadata["plot_file"],
                "sha256": actual_hash,
                "hash_matches": actual_hash == metadata["data_sha256"],
                "source_type": metadata["source_type"],
            })

        return {
            "mode": "SYNTHETIC_SIMULATION",
            "session_id": self._session_id,
            "rf_burst_windows": rf_burst_count,
            "rf_alert_events": rf_alert_count,
            "rf_detected": rf_detected,
            "acoustic_pulse_chunks": pulse_count,
            "acoustic_alert_events": acoustic_alert_count,
            "acoustic_detected": acoustic_detected,
            "morse_alert_events": morse_alert_count,
            "morse_detected": morse_event is not None,
            "linked_event_count": updated_event_count,
            "metadata_validation": validation,
            "evidence": {
                "rf_iq": rf_file.name,
                "acoustic_wav": morse_file.name,
                "rf_iq_sha256": compute_file_sha256(rf_file),
                "acoustic_wav_sha256": compute_file_sha256(morse_file),
                "captures": evidence_items,
            },
        }

    def acoustic_signals(self) -> Dict[str, Any]:
        processed = self.engine.acoustic_processor.latest_processed
        if processed is None:
            return {
                "available": False,
                "timestamp": None,
                "source_type": None,
                "chunk_id": None,
                "sample_rate_hz": None,
                "waveform": [],
                "waveform_times_sec": [],
                "envelope": [],
                "frequencies_hz": [],
                "spectrum_db": [],
                "features": None,
            }
        samples = np.asarray(processed.filtered_samples).reshape(-1)
        times = np.arange(samples.size, dtype=np.float64) / float(processed.sample_rate_hz)
        envelope = np.asarray(processed.envelope).reshape(-1)
        if samples.size:
            window = np.hanning(samples.size) if samples.size > 1 else np.ones(samples.size)
            fft_values = np.abs(np.fft.rfft(samples * window))
            freqs = np.fft.rfftfreq(samples.size, d=1.0 / float(processed.sample_rate_hz))
            spectrum_db = 20.0 * np.log10(np.maximum(fft_values, 1e-12))
        else:
            freqs = np.array([])
            spectrum_db = np.array([])
        features = asdict(processed.features)
        return {
            "available": True,
            "timestamp": _iso_timestamp(processed.timestamp),
            "timestamp_epoch": float(processed.timestamp),
            "source_type": self._sample_source_type(processed),
            "chunk_id": int(processed.chunk_id),
            "sample_rate_hz": int(processed.sample_rate_hz),
            "waveform": _finite_array(samples, MAX_WAVEFORM_POINTS),
            "waveform_times_sec": _finite_array(times, MAX_WAVEFORM_POINTS),
            "envelope": _finite_array(envelope, MAX_WAVEFORM_POINTS),
            "frequencies_hz": _finite_array(freqs, MAX_SIGNAL_POINTS),
            "spectrum_db": _finite_array(spectrum_db, MAX_SIGNAL_POINTS),
            "features": features,
        }

    def waterfall_signals(self, modality: str) -> Dict[str, Any]:
        if modality == "rf":
            waterfall = self.engine.rf_processor.waterfall
        elif modality == "acoustic":
            waterfall = self.engine.acoustic_processor.spectrogram
        else:
            raise ValueError("Unsupported waterfall modality")
        matrix, frequencies, timestamps = waterfall.get_waterfall_matrix()
        if matrix.size:
            row_indices = np.linspace(0, matrix.shape[0] - 1, min(matrix.shape[0], MAX_WATERFALL_ROWS)).astype(int)
            bin_indices = np.linspace(0, matrix.shape[1] - 1, min(matrix.shape[1], MAX_SIGNAL_POINTS)).astype(int)
            matrix = matrix[np.ix_(row_indices, bin_indices)]
            frequencies = frequencies[bin_indices]
            matrix = np.nan_to_num(matrix, nan=0.0, posinf=0.0, neginf=0.0)
        available = bool(matrix.size > 0 and np.any(matrix))
        return {
            "available": available,
            "modality": modality.upper(),
            "timestamp": _iso_timestamp(float(timestamps[-1])) if timestamps.size else None,
            "frequencies_hz": _finite_array(frequencies, MAX_SIGNAL_POINTS),
            "timestamps_epoch": _finite_array(timestamps, MAX_WATERFALL_ROWS),
            "rows": matrix.tolist(),
        }

    def snapshot(self) -> MonitoringResponse:
        telemetry = self.engine.get_telemetry()
        running = self.engine.is_running
        paused = self.engine.is_paused

        rf_processed = telemetry.rf_windows_processed > 0
        acoustic_processed = telemetry.acoustic_chunks_processed > 0

        latest_rf = self.engine.rf_processor.latest_processed if rf_processed else None
        latest_acoustic = self.engine.acoustic_processor.latest_processed if acoustic_processed else None
        latest_rf_timestamp = _iso_timestamp(latest_rf.timestamp) if latest_rf is not None else None
        latest_acoustic_timestamp = _iso_timestamp(latest_acoustic.timestamp) if latest_acoustic is not None else None
        rf_source = self._sample_source_type(latest_rf)
        acoustic_source = self._sample_source_type(latest_acoustic)

        rf_status = self._sensor_status(
            running, paused, telemetry.rf_connected, rf_processed,
            telemetry.rf_status, rf_source
        )
        acoustic_status = self._sensor_status(
            running, paused, telemetry.mic_connected, acoustic_processed,
            telemetry.acoustic_status, acoustic_source
        )

        if not running:
            monitoring_status = "STOPPED"
        elif paused:
            monitoring_status = "PAUSED"
        elif rf_processed and acoustic_processed:
            if (
                rf_source == SOURCE_TYPE_SYNTHETIC_SIMULATION
                and acoustic_source == SOURCE_TYPE_SYNTHETIC_SIMULATION
            ):
                monitoring_status = "SIMULATION"
            else:
                monitoring_status = "ACTIVE"
        elif telemetry.rf_connected and telemetry.mic_connected:
            monitoring_status = "ACTIVE"
        elif (
            telemetry.rf_connected or telemetry.mic_connected
            or rf_processed or acoustic_processed
        ):
            monitoring_status = "DEGRADED"
        else:
            monitoring_status = "NO SENSORS"

        rf_metrics = {
            "center_freq_hz": telemetry.rf_center_freq_hz if rf_processed else None,
            "sample_rate_hz": telemetry.rf_sample_rate_hz if rf_processed else None,
            "noise_floor_db": telemetry.rf_noise_floor_db if rf_processed else None,
            "peak_power_db": telemetry.rf_peak_power_db if rf_processed else None,
            "peak_freq_hz": telemetry.rf_peak_freq_hz if rf_processed else None,
            "processing_latency_ms": telemetry.rf_processing_latency_ms if rf_processed else None,
        }
        acoustic_metrics = {
            "sample_rate_hz": telemetry.acoustic_sample_rate_hz if acoustic_processed else None,
            "rms_energy": telemetry.acoustic_rms_energy if acoustic_processed else None,
            "dominant_frequency_hz": telemetry.acoustic_dominant_freq_hz if acoustic_processed else None,
            "processing_latency_ms": telemetry.acoustic_processing_latency_ms if acoustic_processed else None,
            "chunk_size": len(latest_acoustic.raw_samples) if latest_acoustic is not None else None,
            "periodicity_score": latest_acoustic.features.periodicity_score if latest_acoustic is not None else None,
        }

        with self._history_lock:
            records = sorted(
                self._history,
                key=lambda record: record.timestamp_epoch if record.timestamp_epoch is not None else -1.0,
                reverse=True,
            )
            total_detections = self._total_detections
            detections = [record.to_dict() for record in records]

        latest_detection_timestamp = detections[0]["timestamp"] if detections else None
        active_alert_count = sum(status == "SUSPICIOUS" for status in (rf_status, acoustic_status))

        return {
            "schema_version": 1,
            "server_status": "AVAILABLE",
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "session_id": self._session_id,
            "session_started_at": self._session_started_at,
            "current_session_event_count": self._session_event_count,
            "acquisition_state": (
                "PAUSED" if paused else "RUNNING" if running else "STOPPED"
            ),
            "dsp_state": (
                "RUNNING" if running and not paused else "PAUSED" if paused else "STOPPED"
            ),
            "detection_state": "RUNNING" if running and not paused else "PAUSED" if paused else "STOPPED",
            "latest_rf_processed_at": latest_rf_timestamp,
            "latest_acoustic_processed_at": latest_acoustic_timestamp,
            "monitoring": {
                "status": monitoring_status,
                "running": running,
                "paused": paused,
                "uptime_sec": telemetry.uptime_sec if running else 0.0,
            },
            "rf": {
                "sensor_id": self.engine.rf_detector.sensor_id,
                "connected": telemetry.rf_connected,
                "status": rf_status,
                "source_type": rf_source,
                "processed_count": telemetry.rf_windows_processed,
                "metrics": rf_metrics,
            },
            "acoustic": {
                "sensor_id": self.engine.acoustic_detector.sensor_id,
                "connected": telemetry.mic_connected,
                "status": acoustic_status,
                "morse_status": telemetry.morse_status if acoustic_processed else None,
                "source_type": acoustic_source,
                "processed_count": telemetry.acoustic_chunks_processed,
                "metrics": acoustic_metrics,
            },
            "anomaly": {
                "model_status": telemetry.baseline_model_status,
                "score": telemetry.anomaly_score,
                "threshold": telemetry.anomaly_threshold,
                "status": telemetry.anomaly_status,
            },
            "summary": {
                "total_detections": total_detections,
                "active_alerts": active_alert_count,
                "latest_detection_timestamp": latest_detection_timestamp,
            },
            "detections": detections,
        }

    @staticmethod
    def _sample_source_type(processed: Any) -> Optional[str]:
        if processed is None:
            return None
        provenance = {
            field: value
            for field in ("source_type", "data_source", "source_mode", "source", "is_synthetic")
            if (value := getattr(processed, field, None)) is not None
        }
        return _source_type(provenance)

    @staticmethod
    def _sensor_status(
        running: bool,
        paused: bool,
        connected: bool,
        processed: bool,
        detector_status: str,
        source_type: Optional[str] = None,
    ) -> str:
        if not running:
            return "STOPPED"
        if paused:
            return "PAUSED"
        if processed and source_type == SOURCE_TYPE_SYNTHETIC_SIMULATION:
            return "SIMULATED"
        if not connected:
            return "DISCONNECTED"
        if not processed:
            return "AWAITING DATA"
        return "SUSPICIOUS" if detector_status == "SUSPICIOUS" else "NORMAL"


def create_server(
    service: DetectionService,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    class MonitoringRequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, data: Dict[str, Any]) -> None:
            body = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            route = urlsplit(self.path).path
            if route == "/api/health":
                self._send_json(200, {"status": "AVAILABLE"})
            elif route == "/api/monitoring":
                self._send_json(200, service.snapshot())
            elif route == "/api/signals":
                self._send_json(200, {
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "rf": service.rf_signals(),
                    "acoustic": service.acoustic_signals(),
                })
            elif route == "/api/signals/rf":
                self._send_json(200, service.rf_signals())
            elif route == "/api/signals/acoustic":
                self._send_json(200, service.acoustic_signals())
            elif route == "/api/waterfall/rf":
                self._send_json(200, service.waterfall_signals("rf"))
            elif route == "/api/waterfall/acoustic":
                self._send_json(200, service.waterfall_signals("acoustic"))
            else:
                self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            route = urlsplit(self.path).path
            if route == "/api/demo/synthetic":
                origin = self.headers.get("Origin")
                if origin is not None and origin not in {
                    "http://localhost:3000",
                    "http://127.0.0.1:3000",
                    "http://localhost:5173",
                    "http://127.0.0.1:5173",
                }:
                    self._send_json(403, {"error": "Synthetic demo accepts requests only from the local dashboard"})
                    return
                try:
                    result = service.run_synthetic_demo()
                except Exception as exc:
                    LOGGER.exception("Synthetic demo failed")
                    self._send_json(500, {"error": f"Synthetic demo failed: {exc}"})
                    return
                self._send_json(200, {"result": result, "snapshot": service.snapshot()})
                return
            action = route.removeprefix("/api/monitoring/")
            if not route.startswith("/api/monitoring/") or action not in {"start", "pause", "resume", "stop"}:
                self._send_json(404, {"error": "Not found"})
                return
            origin = self.headers.get("Origin")
            if origin is not None and origin not in {
                "http://localhost:3000",
                "http://127.0.0.1:3000",
                "http://localhost:5173",
                "http://127.0.0.1:5173",
            }:
                self._send_json(403, {"error": "Monitoring controls accept requests only from the local dashboard"})
                return
            try:
                service.control(action)
            except RuntimeError as exc:
                self._send_json(409, {"error": str(exc)})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, service.snapshot())

        def log_message(self, format_string: str, *args: Any) -> None:
            rendered = format_string % args
            if '"GET /api/' in rendered:
                return
            LOGGER.info("%s - %s", self.address_string(), rendered)

    return ThreadingHTTPServer((host, port), MonitoringRequestHandler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    project_data_dir = Path(__file__).resolve().parents[1] / "data"
    port = int(os.getenv("AETHERHOUND_API_PORT", "8765"))
    source_mode = os.getenv("AETHERHOUND_SOURCE_MODE", "hardware").strip().lower()
    if source_mode not in ("hardware", "synthetic"):
        raise ValueError(
            "AETHERHOUND_SOURCE_MODE must be 'hardware' or 'synthetic'"
        )
    service = DetectionService(
        data_dir=str(project_data_dir),
        synthetic_mode=(source_mode == "synthetic"),
    )
    server = create_server(service, port=port)
    LOGGER.info("AetherHound API listening on http://127.0.0.1:%d", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Stopping AetherHound API")
    finally:
        if service.engine.is_running:
            service.engine.stop()
        server.server_close()


if __name__ == "__main__":
    main()
