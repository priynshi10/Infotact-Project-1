# AetherHound Real Detection Validation Audit

Audit date: 2026-11-26.

## Overall result

The software DSP, detector, event, API and synthetic demo pipeline is functional and tested. Physical SDR acquisition is not verified. No HackRF or RTL-SDR library/device was available for a real IQ capture.

## Pipeline status

| Stage | Status | Evidence |
|---|---|---|
| Synthetic RF acquisition | Fully functional | Controlled IQ windows processed by `RFProcessor` |
| Synthetic acoustic acquisition | Fully functional | Repeated pulse and synthetic SOS fixtures processed |
| RF FFT/PSD/spectrogram | Fully functional | Existing DSP tests and live signal endpoints |
| Acoustic DSP/filter/envelope | Fully functional | Existing processor and detector tests |
| RF persistence detector | Tested positive and negative | `test_rf_detector.py` |
| Acoustic pulse detector | Tested positive and negative | `test_acoustic_detector.py` |
| Morse SOS detector | Positive/negative fixtures | `test_morse_detector.py` |
| Event generation | Functional | Detector callbacks write structured JSONL events |
| API signal endpoints | Functional | 12 API tests plus live HTTP verification |
| React live charts | Functional | TypeScript check and production build pass |
| Recorded evidence | Partially functional | Existing metadata/SHA-256 verifier remains |
| Physical SDR | Not implemented/verified | HackRF and SDR/Soapy libs unavailable |
| Physical microphone capture | Partially functional | PyAudio/device enumeration exists; no new physical capture claim |

## Detection verification

The full suite passed 106 tests.

The HTTP synthetic demo returned:

- Mode: `SYNTHETIC_SIMULATION`
- RF burst windows: 5
- RF alerts: 2
- Acoustic pulse alerts: 2
- Morse alerts: 1
- RF IQ SHA-256 and synthetic WAV SHA-256 included in the demo result

Positive and negative cases are also covered by dedicated tests:

- RF carrier persistence: positive
- RF normal noise: negative
- Acoustic repeated pulses: positive
- Acoustic normal/incorrect sequence: negative
- Morse SOS: positive
- Morse EEE/arbitrary sequence: negative

## Provenance findings

The historical JSONL contains older events carrying `LIVE_HARDWARE` even though the historical/current environment may have been synthetic. Detection API mapping now treats conflicting explicit and synthetic source fields as unknown instead of mislabeling synthetic activity as live hardware.

Historical evidence remains separate from current monitoring. It is loaded for history but not used to infer current sensor connection or current acquisition state.

## Hardware audit

Actual installed/runtime checks found:

- HackRF Python library/API: unavailable
- SoapySDR: unavailable
- RTL-SDR wrapper: importable, but librtlsdr native library unavailable
- GNU Radio: unavailable
- PyAudio: available
- Windows microphone device enumeration: available

No physical IQ capture or microphone recording was claimed or measured.

## Evidence and timestamps

Existing evidence artifacts from November 13 may remain in the evidence dashboard because they are historical disk artifacts. They are not live session evidence. The dashboard audit still validates hashes and metadata, but it must not display historical evidence as current monitoring.

## Remaining limitations

- Physical HackRF receive support must be implemented on a compatible host.
- Native GNU Radio flowgraph execution remains environment-pending.
- Physical microphone capture must be performed and verified on the target host.
- Real-world covert-channel accuracy cannot be claimed from synthetic controlled tests.
