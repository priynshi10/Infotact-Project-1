"""
Integration tests for Unified Multi-Modal Threat Fusion & STIX 2.1 Correlation.
"""

import numpy as np
from aetherhound.engine.threat_fusion import MultiModalThreatFusion
from aetherhound.malware.powerhammer import PowerHammerMockMalware


def _build_manchester_optical(bits: str = "1010", sample_rate: int = 50000, bit_rate: float = 1000.0) -> np.ndarray:
    spb = int(sample_rate / bit_rate)
    pulses = []
    for b in bits:
        if b == "1":
            pulses.extend([20.0] * (spb // 2) + [-20.0] * (spb // 2))
        else:
            pulses.extend([-20.0] * (spb // 2) + [20.0] * (spb // 2))
    return np.array(pulses, dtype=np.float32)


def test_clean_baseline_no_escalation():
    fusion = MultiModalThreatFusion()
    t = np.linspace(0, 0.5, 5000, endpoint=False)
    clean_mains = (10.0 * np.sin(2.0 * np.pi * 50.0 * t)).astype(np.float32)

    result = fusion.assess_signals(
        rack_id="Rack-Alpha",
        acoustic_snr_db=2.5,
        powerline_waveform=clean_mains,
    )
    assert result["severity"] == "NORMAL"
    assert result["threat_score"] == 0.0
    assert result["active_vectors"] == []
    assert result["stix_bundle"] is None


def test_single_vector_high_alert_and_stix():
    fusion = MultiModalThreatFusion()
    pwr_malware = PowerHammerMockMalware(mains_freq_hz=50.0, sample_rate_hz=10000)
    burst_waveform = pwr_malware.synthesize_powerline_signal("1111", burst_rate_bps=20.0, modulation_depth_amps=1.2)

    result = fusion.assess_signals(
        rack_id="Rack-Delta",
        acoustic_snr_db=1.0,
        powerline_waveform=burst_waveform,
    )
    assert result["severity"] == "HIGH"
    assert result["active_vectors"] == ["POWERHAMMER"]
    assert result["stix_bundle"] is not None
    assert result["stix_bundle"]["spec_version"] == "2.1"


def test_multimodal_correlation_critical_escalation():
    fusion = MultiModalThreatFusion()
    pwr_malware = PowerHammerMockMalware(mains_freq_hz=50.0, sample_rate_hz=10000)
    burst_waveform = pwr_malware.synthesize_powerline_signal("1111", burst_rate_bps=20.0, modulation_depth_amps=1.2)
    optical_wave = _build_manchester_optical("10101010")

    result = fusion.assess_signals(
        rack_id="Rack-Delta",
        acoustic_snr_db=24.5,
        optical_signal=optical_wave,
        powerline_waveform=burst_waveform,
    )
    assert result["severity"] == "CRITICAL"
    assert result["threat_score"] == 100.0
    assert set(result["active_vectors"]) == {"FANSITTER", "OPTICAL_LED", "POWERHAMMER"}
    assert result["stix_bundle"] is not None
