"""
STIX 2.1 Threat Intelligence Exporter for Physical Air-Gap Incidents.
Maps acoustic, RF, optical, and conducted covert channel detections to
MITRE ATT&CK for Air-Gapped Networks in RFC STIX 2.1 JSON.
"""

import json
import uuid
from datetime import datetime, timezone
from typing import Dict, Any


class STIX2Exporter:
    """Converts physical signal security incidents into structured STIX 2.1 JSON bundles."""

    MITRE_MAPPING = {
        "RAMBO-RF": {"technique_id": "T1052.001", "name": "Exfiltration over Physical Medium: RF"},
        "FANSITTER": {"technique_id": "T1052.002", "name": "Exfiltration over Physical Medium: Acoustic"},
        "AIRHOPPER": {"technique_id": "T1052.001", "name": "Exfiltration over Display Cable FM Emission"},
        "OPTICAL_LED": {"technique_id": "T1052.003", "name": "Exfiltration over Optical LED Modulation"},
        "POWERHAMMER": {"technique_id": "T1052.004", "name": "Exfiltration over Powerline Conducted Emission"},
    }

    @classmethod
    def generate_stix_bundle(
        cls,
        incident_id: str,
        modality: str,
        snr_db: float,
        carrier_freq_hz: float,
        demod_message: str,
        source_rack: str = "RACK-01"
    ) -> Dict[str, Any]:
        """Produce standard RFC-compliant STIX 2.1 bundle dictionary."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        bundle_id = f"bundle--{uuid.uuid4()}"
        identity_id = f"identity--{uuid.uuid4()}"
        indicator_id = f"indicator--{uuid.uuid4()}"
        attack_pattern_id = f"attack-pattern--{uuid.uuid4()}"

        mapping = cls.MITRE_MAPPING.get(modality.upper(), {
            "technique_id": "T1052",
            "name": "Exfiltration Over Physical Medium"
        })

        objects = [
            {
                "type": "identity",
                "spec_version": "2.1",
                "id": identity_id,
                "created": now_iso,
                "modified": now_iso,
                "name": "AetherHound Autonomous SIGINT Platform",
                "identity_class": "system"
            },
            {
                "type": "attack-pattern",
                "spec_version": "2.1",
                "id": attack_pattern_id,
                "created": now_iso,
                "modified": now_iso,
                "name": mapping["name"],
                "external_references": [
                    {
                        "source_name": "mitre-attack",
                        "external_id": mapping["technique_id"]
                    }
                ]
            },
            {
                "type": "indicator",
                "spec_version": "2.1",
                "id": indicator_id,
                "created": now_iso,
                "modified": now_iso,
                "name": f"Covert {modality} Signal at {source_rack}",
                "description": f"Covert channel detected with SNR={snr_db}dB at {carrier_freq_hz}Hz. Recovered payload: '{demod_message}'",
                "indicator_types": ["malicious-activity"],
                "pattern_type": "stix",
                "pattern": f"[{modality.lower()}-emission:carrier_hz = {carrier_freq_hz}]",
                "valid_from": now_iso
            },
            {
                "type": "relationship",
                "spec_version": "2.1",
                "id": f"relationship--{uuid.uuid4()}",
                "created": now_iso,
                "modified": now_iso,
                "relationship_type": "indicates",
                "source_ref": indicator_id,
                "target_ref": attack_pattern_id
            }
        ]

        return {
            "type": "bundle",
            "id": bundle_id,
            "spec_version": "2.1",
            "objects": objects
        }
