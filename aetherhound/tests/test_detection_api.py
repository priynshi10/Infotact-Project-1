import json
import threading
from types import SimpleNamespace
from urllib.request import urlopen

from aetherhound.api import DetectionService, create_server, map_detector_event
from aetherhound.core.evidence_metadata import (
    SOURCE_TYPE_LIVE_HARDWARE,
    SOURCE_TYPE_RECORDED_HARDWARE,
    SOURCE_TYPE_SYNTHETIC_SIMULATION,
)
from aetherhound.core.realtime_engine import RealtimeEngine
from aetherhound.detection.rf_detector import RFAlertEvent


def test_rf_detection_mapping_preserves_synthetic_source_and_metrics():
    record = map_detector_event(
        "RF_ALERT",
        {
            "event_type": "Unusual RF Spectral Activity",
            "sensor_id": "SDR-01",
            "detected_freq_hz": 434_070_000.0,
            "signal_power_db": -2.5,
            "noise_floor_db": -57.9,
            "deviation_db": 55.4,
            "sigma_deviation": 11.3,
            "persistence_windows": 3,
            "timestamp": 1794469280.4,
            "is_synthetic": True,
            "evidence": {"peak_bin": 1174},
        },
    )

    assert record is not None
    assert record.modality == "RF"
    assert record.source_type == SOURCE_TYPE_SYNTHETIC_SIMULATION
    assert record.capture_id is None
    assert record.confidence_score is None
    assert record.metrics["detected_freq_hz"] == 434_070_000.0
    assert record.metrics["sigma_deviation"] == 11.3
    assert record.timestamp == "2026-11-12T07:41:20.400Z"


def test_acoustic_and_morse_detection_mapping_uses_real_confidence_only():
    acoustic = map_detector_event(
        "ACOUSTIC_ALERT",
        {
            "event_type": "Structured Acoustic Repetitive Pulses",
            "sensor_id": "MIC-01",
            "dominant_frequency_hz": 1820.5,
            "rms_energy": 0.1482,
            "pulse_count": 9,
            "pattern_duration_sec": 6.2,
            "timestamp": 1794469130.1,
            "is_synthetic": False,
            "source_type": SOURCE_TYPE_LIVE_HARDWARE,
        },
    )
    morse = map_detector_event(
        "MORSE_ALERT",
        {
            "event_type": "Covert Acoustic Morse Channel Detected",
            "sensor_id": "MIC-01",
            "target_pattern": "SOS",
            "decoded_morse": "... --- ...",
            "match_score": 0.89,
            "timestamp": 1794469136.214,
            "source": "SYNTHETIC TEST",
        },
    )

    assert acoustic is not None
    assert acoustic.modality == "ACOUSTIC"
    assert acoustic.source_type == SOURCE_TYPE_LIVE_HARDWARE
    assert acoustic.confidence_score is None
    assert acoustic.metrics["dominant_frequency_hz"] == 1820.5
    assert morse is not None
    assert morse.source_type == SOURCE_TYPE_SYNTHETIC_SIMULATION
    assert morse.confidence_score == 0.89
    assert morse.metrics["decoded_morse"] == "... --- ..."


def test_mapping_does_not_invent_missing_metadata_and_sanitizes_evidence_ref():
    record = map_detector_event(
        "RF_ALERT",
        {
            "event_type": "Unusual RF Spectral Activity",
            "timestamp": 1794469280.4,
            "raw_iq_binding": r"C:\private\captures\capture.npy",
        },
    )

    assert record is not None
    assert record.source_type is None
    assert record.capture_id is None
    assert record.sensor_id is None
    assert record.evidence_ref == "capture.npy"
    assert record.verification_status is None
    assert record.confidence_score is None

    recorded = map_detector_event(
        "RF_ALERT",
        {
            "event_type": "Recorded RF event",
            "source_type": SOURCE_TYPE_RECORDED_HARDWARE,
            "timestamp": 1794469280.4,
        },
    )
    assert recorded is not None
    assert recorded.source_type == SOURCE_TYPE_RECORDED_HARDWARE

    invalid_source = map_detector_event(
        "RF_ALERT",
        {
            "event_type": "Unknown source",
            "source_type": "UNKNOWN",
            "is_synthetic": False,
            "timestamp": 1794469280.4,
        },
    )
    assert invalid_source is not None
    assert invalid_source.source_type is None


def test_conflicting_historical_source_metadata_is_unknown():
    record = map_detector_event(
        "MORSE_ALERT",
        {
            "event_type": "Covert Acoustic Morse Channel Detected",
            "source_type": SOURCE_TYPE_LIVE_HARDWARE,
            "source": "SYNTHETIC TEST",
            "is_synthetic": True,
            "timestamp": 1794469280.4,
        },
    )
    assert record is not None
    assert record.source_type is None


def test_source_classification_requires_explicit_hardware_provenance():
    cases = (
        ({"source_type": SOURCE_TYPE_LIVE_HARDWARE, "is_synthetic": False}, SOURCE_TYPE_LIVE_HARDWARE),
        ({"source_type": SOURCE_TYPE_RECORDED_HARDWARE, "is_synthetic": False}, SOURCE_TYPE_RECORDED_HARDWARE),
        (
            {"source_type": SOURCE_TYPE_SYNTHETIC_SIMULATION, "is_synthetic": False},
            SOURCE_TYPE_SYNTHETIC_SIMULATION,
        ),
        (
            {
                "source_type": SOURCE_TYPE_LIVE_HARDWARE,
                "data_source": "LIVE HARDWARE",
                "is_synthetic": False,
            },
            SOURCE_TYPE_LIVE_HARDWARE,
        ),
        (
            {
                "source_type": SOURCE_TYPE_RECORDED_HARDWARE,
                "data_source": "RECORDED HARDWARE",
                "is_synthetic": False,
            },
            SOURCE_TYPE_RECORDED_HARDWARE,
        ),
        ({"source_type": SOURCE_TYPE_LIVE_HARDWARE, "is_synthetic": True}, None),
        ({"source_type": SOURCE_TYPE_RECORDED_HARDWARE, "is_synthetic": True}, None),
        (
            {"source_type": SOURCE_TYPE_SYNTHETIC_SIMULATION, "is_synthetic": True},
            SOURCE_TYPE_SYNTHETIC_SIMULATION,
        ),
        ({"source_type": SOURCE_TYPE_RECORDED_HARDWARE, "data_source": "LIVE HARDWARE"}, None),
        ({"is_synthetic": True}, SOURCE_TYPE_SYNTHETIC_SIMULATION),
        ({"is_synthetic": False}, None),
        ({}, None),
        ({"data_source": "RECORDED HARDWARE"}, SOURCE_TYPE_RECORDED_HARDWARE),
        ({"data_source": "LIVE HARDWARE", "is_synthetic": True}, None),
        ({"data_source": "UNKNOWN", "is_synthetic": True}, None),
        ({"data_source": "LIVE HARDWARE", "is_synthetic": "false"}, None),
        ({"source_type": "UNKNOWN", "is_synthetic": True}, None),
    )

    for provenance, expected_source in cases:
        record = map_detector_event("RF_ALERT", {"event_type": "RF event", **provenance})
        assert record is not None
        assert record.source_type == expected_source


def test_sample_source_classification_does_not_treat_non_synthetic_as_live():
    assert DetectionService._sample_source_type(SimpleNamespace(is_synthetic=True)) == SOURCE_TYPE_SYNTHETIC_SIMULATION
    assert DetectionService._sample_source_type(SimpleNamespace(is_synthetic=False)) is None
    assert DetectionService._sample_source_type(SimpleNamespace(source_type=SOURCE_TYPE_RECORDED_HARDWARE)) == (
        SOURCE_TYPE_RECORDED_HARDWARE
    )
    assert DetectionService._sample_source_type(
        SimpleNamespace(data_source="LIVE HARDWARE", is_synthetic=True)
    ) is None
    assert DetectionService._sample_source_type(
        SimpleNamespace(source_type=SOURCE_TYPE_LIVE_HARDWARE, is_synthetic=False)
    ) == SOURCE_TYPE_LIVE_HARDWARE


def test_empty_backend_snapshot_reports_unavailable_sensors_without_fake_metrics(tmp_path):
    engine = RealtimeEngine(data_dir=str(tmp_path / "data"))
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    snapshot = service.snapshot()

    assert snapshot["server_status"] == "AVAILABLE"
    assert snapshot["monitoring"]["status"] == "STOPPED"
    assert snapshot["rf"]["status"] == "STOPPED"
    assert snapshot["acoustic"]["status"] == "STOPPED"
    assert snapshot["rf"]["source_type"] is None
    assert snapshot["rf"]["metrics"]["peak_freq_hz"] is None
    assert snapshot["acoustic"]["metrics"]["rms_energy"] is None
    assert snapshot["summary"] == {
        "total_detections": 0,
        "active_alerts": 0,
        "latest_detection_timestamp": None,
    }
    assert snapshot["detections"] == []


def test_synthetic_engine_snapshot_never_claims_physical_connection(tmp_path):
    from aetherhound.core.evidence_metadata import SOURCE_TYPE_SYNTHETIC_SIMULATION

    engine = RealtimeEngine(
        synthetic_rf=True,
        synthetic_audio=True,
        data_dir=str(tmp_path / "data"),
    )
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    engine.start()
    try:
        import time

        time.sleep(0.35)
        snapshot = service.snapshot()
        assert snapshot["rf"]["connected"] is False
        assert snapshot["acoustic"]["connected"] is False
        assert snapshot["rf"]["source_type"] == SOURCE_TYPE_SYNTHETIC_SIMULATION
        assert snapshot["acoustic"]["source_type"] == SOURCE_TYPE_SYNTHETIC_SIMULATION
        assert snapshot["rf"]["processed_count"] > 0
        assert snapshot["acoustic"]["processed_count"] > 0
    finally:
        engine.stop()


def test_engine_event_prints_terminal_detection_line(tmp_path, capsys):
    engine = RealtimeEngine(data_dir=str(tmp_path / "data"))
    alert = RFAlertEvent(
        timestamp=1794469280.4,
        sensor_id="SDR-01",
        event_type="Unusual RF Spectral Activity",
        detected_freq_hz=434_070_000.0,
        signal_power_db=-42.5,
        noise_floor_db=-50.7,
        deviation_db=8.2,
        sigma_deviation=4.1,
        persistence_windows=3,
    )

    engine._handle_rf_alert(alert)

    terminal_output = capsys.readouterr().out
    assert "[DETECTION] RF | Unusual RF Spectral Activity" in terminal_output
    assert "sensor=SDR-01" in terminal_output


def test_history_deduplicates_persisted_and_polled_events(tmp_path):
    data_dir = tmp_path / "data"
    events_dir = data_dir / "events"
    events_dir.mkdir(parents=True)
    payload = {
        "event_type": "Unusual RF Spectral Activity",
        "sensor_id": "SDR-01",
        "detected_freq_hz": 434_070_000.0,
        "timestamp": 1794469280.4,
        "is_synthetic": True,
    }
    event_line = json.dumps(payload)
    (events_dir / "rf_events.jsonl").write_text(f"{event_line}\n{event_line}\n", encoding="utf-8")

    engine = RealtimeEngine(data_dir=str(data_dir))
    service = DetectionService(data_dir=str(data_dir), engine=engine)
    service._on_engine_event("RF_ALERT", payload)
    service._on_engine_event("RF_ALERT", payload)
    snapshot = service.snapshot()

    assert snapshot["summary"]["total_detections"] == 1
    assert len(snapshot["detections"]) == 1


def test_http_monitoring_endpoint_returns_empty_snapshot(tmp_path):
    engine = RealtimeEngine(data_dir=str(tmp_path / "data"))
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    server = create_server(service, port=0)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_port}/api/monitoring", timeout=2) as response:
            snapshot = json.loads(response.read().decode("utf-8"))
        assert snapshot["server_status"] == "AVAILABLE"
        assert snapshot["detections"] == []
        assert snapshot["rf"]["status"] == "STOPPED"
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def test_empty_signal_and_waterfall_endpoints_are_safe(tmp_path):
    engine = RealtimeEngine(data_dir=str(tmp_path / "data"))
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    server = create_server(service, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for route in (
            "/api/signals/rf",
            "/api/signals/acoustic",
            "/api/waterfall/rf",
            "/api/waterfall/acoustic",
        ):
            with urlopen(f"http://127.0.0.1:{server.server_port}{route}", timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            assert payload["available"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_synthetic_signal_endpoints_return_bounded_finite_arrays(tmp_path):
    engine = RealtimeEngine(
        synthetic_rf=True,
        synthetic_audio=True,
        data_dir=str(tmp_path / "data"),
    )
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    engine.start()
    try:
        import time
        time.sleep(0.35)
        rf = service.rf_signals()
        acoustic = service.acoustic_signals()
        rf_waterfall = service.waterfall_signals("rf")
        acoustic_waterfall = service.waterfall_signals("acoustic")

        assert rf["available"] is True
        assert rf["source_type"] == SOURCE_TYPE_SYNTHETIC_SIMULATION
        assert len(rf["frequencies_hz"]) <= 1024
        assert len(rf["spectrum_db"]) <= 1024
        assert all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in rf["frequencies_hz"] + rf["spectrum_db"]
        )

        assert acoustic["available"] is True
        assert acoustic["source_type"] == SOURCE_TYPE_SYNTHETIC_SIMULATION
        assert len(acoustic["waveform"]) <= 2048
        assert len(acoustic["envelope"]) <= 2048

        assert rf_waterfall["available"] is True
        assert acoustic_waterfall["available"] is True
        assert len(rf_waterfall["rows"]) <= 64
        assert len(acoustic_waterfall["rows"]) <= 64
    finally:
        engine.stop()

def test_monitoring_post_origin_validation(tmp_path):
    class StubService:
        def __init__(self):
            self.actions = []

        def control(self, action):
            self.actions.append(action)

        def snapshot(self):
            return {"status": "OK"}

    service = StubService()
    server = create_server(service, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        base_url = f"http://127.0.0.1:{server.server_port}"

        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            request = __import__("urllib.request", fromlist=["Request"]).Request(
                f"{base_url}/api/monitoring/start",
                headers={"Origin": origin},
                method="POST",
            )
            with urlopen(request, timeout=2) as response:
                assert response.status == 200

        assert service.actions == ["start", "start"]

        request = __import__("urllib.request", fromlist=["Request"]).Request(
            f"{base_url}/api/monitoring/stop",
            headers={"Origin": "http://evil.example"},
            method="POST",
        )
        try:
            urlopen(request, timeout=2)
            assert False, "Unapproved Origin should be rejected"
        except __import__("urllib.error", fromlist=["HTTPError"]).HTTPError as error:
            assert error.code == 403

        assert service.actions == ["start", "start"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_snapshot_contains_session_and_processing_states(tmp_path):
    engine = RealtimeEngine(data_dir=str(tmp_path / "data"))
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    snapshot = service.snapshot()
    assert snapshot["session_id"]
    assert snapshot["session_started_at"]
    assert snapshot["current_session_event_count"] == 0
    assert snapshot["acquisition_state"] == "STOPPED"
    assert snapshot["dsp_state"] == "STOPPED"
    assert snapshot["detection_state"] == "STOPPED"
    assert snapshot["latest_rf_processed_at"] is None
    assert snapshot["latest_acoustic_processed_at"] is None


def test_synthetic_demo_processes_real_detectors(tmp_path):
    engine = RealtimeEngine(
        synthetic_rf=True,
        synthetic_audio=True,
        data_dir=str(tmp_path / "data"),
    )
    service = DetectionService(data_dir=str(tmp_path / "data"), engine=engine)
    result = service.run_synthetic_demo()
    assert result["mode"] == SOURCE_TYPE_SYNTHETIC_SIMULATION
    assert result["rf_burst_windows"] == 5
    assert result["rf_detected"] is True
    assert result["acoustic_pulse_chunks"] == 15
    assert isinstance(result["morse_detected"], bool)
    assert result["evidence"]["rf_iq"].endswith(".npy")
    assert result["evidence"]["acoustic_wav"].endswith(".wav")
    assert len(result["evidence"]["rf_iq_sha256"]) == 64
    assert len(result["evidence"]["acoustic_wav_sha256"]) == 64


def test_autoencoder_alert_lifecycle_and_api_integration(tmp_path):
    import numpy as np

    class SequenceDetector:
        def __init__(self):
            self.statuses = iter(["ANOMALY", "ANOMALY", "NORMAL", "ANOMALY"])

        def predict(self, features, **kwargs):
            status = next(self.statuses)
            return {
                "status": status,
                "anomaly_score": 5.0 if status == "ANOMALY" else 0.1,
                "threshold": 1.0,
                "detector_type": "pytorch_autoencoder",
            }

    data_dir = tmp_path / "data"
    engine = RealtimeEngine(data_dir=str(data_dir))
    service = DetectionService(data_dir=str(data_dir), engine=engine)

    engine.autoencoder_detector = SequenceDetector()


    samples = np.sin(
        np.linspace(0, 2 * np.pi * 8, 2048, dtype=np.float32)
    )
    chunk = SimpleNamespace(
        raw_samples=samples,
        sample_rate_hz=44100,
    )

    first = engine._score_acoustic_autoencoder(chunk, input_mode="synthetic")
    repeated = engine._score_acoustic_autoencoder(chunk, input_mode="synthetic")
    normal = engine._score_acoustic_autoencoder(chunk, input_mode="synthetic")
    recovered = engine._score_acoustic_autoencoder(chunk, input_mode="synthetic")

    assert first["status"] == "ANOMALY"
    assert repeated["status"] == "ANOMALY"
    assert normal["status"] == "NORMAL"
    assert recovered["status"] == "ANOMALY"

    event_log = data_dir / "events" / "anomaly_events.jsonl"
    assert event_log.is_file()

    events = [
        json.loads(line)
        for line in event_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    # One event for the first anomaly and another after NORMAL recovery.
    assert len(events) == 2
    assert all(event["event_type"] == "Autoencoder Acoustic Anomaly" for event in events)
    assert all(event["status"] == "ANOMALY" for event in events)
    assert all(event["source_type"] == SOURCE_TYPE_SYNTHETIC_SIMULATION for event in events)

    snapshot = service.snapshot()
    autoencoder_records = [
        item for item in snapshot["detections"]
        if item.get("modality") == "ACOUSTIC"
        and item.get("detection_type") == "Autoencoder Acoustic Anomaly"
    ]

    assert len(autoencoder_records) == 2

def test_autoencoder_quiet_audio_skips_ml_scoring(tmp_path):
    import numpy as np
    from types import SimpleNamespace

    class NeverCalledDetector:
        kind = "pytorch_autoencoder"
        threshold = 2.0

        def predict(self, *args, **kwargs):
            raise AssertionError("Quiet audio must not reach ML scoring")

    engine = RealtimeEngine(data_dir=str(tmp_path))
    engine.autoencoder_detector = NeverCalledDetector()

    quiet_samples = np.zeros(2048, dtype=np.float32)
    chunk = SimpleNamespace(
        raw_samples=quiet_samples,
        sample_rate_hz=44100,
    )

    result = engine._score_acoustic_autoencoder(
        chunk,
        input_mode="hardware",
    )

    assert result["status"] == "QUIET"
    assert result["anomaly_score"] is None
    assert result["rms"] == 0.0
    assert engine._telemetry.anomaly_status == "QUIET"
    assert engine._autoencoder_last_status == "QUIET"

    event_log = tmp_path / "events" / "anomaly_events.jsonl"
    assert not event_log.exists()