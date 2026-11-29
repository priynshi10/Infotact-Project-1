"""
Unit tests for STIX 2.1 Threat Intelligence Bundle Generation.
"""

import pytest
from aetherhound.engine.stix_exporter import STIX2Exporter


def test_stix_bundle_structure():
    bundle = STIX2Exporter.generate_stix_bundle(
        incident_id="INC-AIRGAP-099",
        modality="AIRHOPPER",
        snr_db=18.4,
        carrier_freq_hz=98.5e6,
        demod_message="SECRET_EXFIL_TOKEN",
        source_rack="RACK-04"
    )

    assert bundle["type"] == "bundle"
    assert bundle["spec_version"] == "2.1"
    assert len(bundle["objects"]) == 4

    types = {obj["type"] for obj in bundle["objects"]}
    assert "identity" in types
    assert "attack-pattern" in types
    assert "indicator" in types
    assert "relationship" in types

    attack_obj = next(obj for obj in bundle["objects"] if obj["type"] == "attack-pattern")
    assert attack_obj["external_references"][0]["external_id"] == "T1052.001"
