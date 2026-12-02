"""
AetherHound Unified Multi-Modal Threat Fusion & Correlation Engine.
Correlates detections across Acoustic, FM RF (AirHopper), Optical LED, and
Conducted Powerline (PowerHammer) sensors, escalating multi-vector threats
and generating RFC-compliant STIX 2.1 threat intelligence bundles.
"""

from typing import Any, Dict, List, Optional
import numpy as np

from aetherhound.dsp.fm_scanner import AirHopperDetector
from aetherhound.dsp.optical_demod import ManchesterOpticalDemodulator
from aetherhound.dsp.powerline_filter import PowerlineSidebandFilter
from aetherhound.engine.stix_exporter import STIX2Exporter


class MultiModalThreatFusion:
    """Fuses multi-sensor physical-layer telemetry into unified threat assessments."""

    MODALITY_CONFIG = {
        "FANSITTER": {"weight": 45.0, "default_freq_hz": 1950.0},
        "AIRHOPPER": {"weight": 45.0, "default_freq_hz": 98.5e6},
        "OPTICAL_LED": {"weight": 40.0, "default_freq_hz": 1000.0},
        "POWERHAMMER": {"weight": 45.0, "default_freq_hz": 350.0},
    }

    def __init__(
        self,
        rf_sample_rate: int = 240000,
        optical_sample_rate: int = 50000,
        power_sample_rate: int = 10000,
    ):
        self.fm_detector = AirHopperDetector(sample_rate=rf_sample_rate)
        self.optical_demod = ManchesterOpticalDemodulator(
            sample_rate_hz=optical_sample_rate, bit_rate_bps=1000.0
        )
        self.powerline_filter = PowerlineSidebandFilter(sample_rate_hz=power_sample_rate)
        self._incident_seq = 0

    def assess_signals(
        self,
        rack_id: str,
        acoustic_snr_db: float = 0.0,
        rf_iq: Optional[np.ndarray] = None,
        optical_signal: Optional[np.ndarray] = None,
        powerline_waveform: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """Evaluate available sensor feeds and correlate active covert channels."""
        active_vectors: List[str] = []
        channel_details: Dict[str, Any] = {}
        demod_payload = ""

        if acoustic_snr_db > 10.0:
            active_vectors.append("FANSITTER")
            channel_details["FANSITTER"] = {"snr_db": round(float(acoustic_snr_db), 2)}

        if rf_iq is not None:
            fm_res = self.fm_detector.detect_fm_covert_channel(rf_iq)
            channel_details["AIRHOPPER"] = fm_res
            if fm_res["is_detected"]:
                active_vectors.append("AIRHOPPER")

        if optical_signal is not None:
            filtered_opt = self.optical_demod.filter_ambient_noise(optical_signal)
            opt_res = self.optical_demod.demodulate(filtered_opt)
            channel_details["OPTICAL_LED"] = opt_res
            if opt_res["is_detected"]:
                active_vectors.append("OPTICAL_LED")
                demod_payload = opt_res["recovered_bits"]

        if powerline_waveform is not None:
            pwr_res = self.powerline_filter.detect_conducted_bursts(
                powerline_waveform, threshold_rms=0.2
            )
            channel_details["POWERHAMMER"] = pwr_res
            if pwr_res["is_detected"]:
                active_vectors.append("POWERHAMMER")

        base_score = sum(self.MODALITY_CONFIG[v]["weight"] for v in active_vectors)
        correlation_bonus = 20.0 if len(active_vectors) >= 2 else 0.0
        threat_score = min(100.0, round(base_score + correlation_bonus, 2))

        if len(active_vectors) >= 2:
            severity = "CRITICAL"
        elif len(active_vectors) == 1:
            severity = "HIGH"
        else:
            severity = "NORMAL"

        stix_bundle = None
        if active_vectors:
            self._incident_seq += 1
            primary = active_vectors[0]
            stix_bundle = STIX2Exporter.generate_stix_bundle(
                incident_id=f"INC-FUSION-{self._incident_seq:04d}",
                modality=primary,
                snr_db=round(float(acoustic_snr_db), 2) if acoustic_snr_db > 0 else 15.0,
                carrier_freq_hz=self.MODALITY_CONFIG[primary]["default_freq_hz"],
                demod_message=demod_payload or f"CORRELATED:{','.join(active_vectors)}",
                source_rack=rack_id,
            )

        return {
            "rack_id": rack_id,
            "severity": severity,
            "threat_score": threat_score,
            "active_vectors": active_vectors,
            "channel_details": channel_details,
            "stix_bundle": stix_bundle,
        }
