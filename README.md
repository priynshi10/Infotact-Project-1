# AetherHound

**Autonomous Air-Gapped RF, Acoustic, Optical & Powerline Covert Channel Defense Platform**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PyTorch](https://img.shields.io/badge/PyTorch-2.0%2B-EE4C2C?logo=pytorch&logoColor=white)](https://pytorch.org/)
[![Precision](https://img.shields.io/badge/Precision-98.95%25-success)]()
[![ROC-AUC](https://img.shields.io/badge/ROC--AUC-0.8412-informational)]()
[![Air-Gapped](https://img.shields.io/badge/Deployment-100%25%20Air--Gapped-critical)]()

> **Infotact Solutions — Cybersecurity Engineering Internship**  
> **Author:** Bharanidharan D (`Security Admin Associate L1 Intern`, Ref: `ITS/CS/1193`)

---

## Overview

High-security environments—such as defense installations, SCADA control centers, and cryptographic HSM vaults—rely on **air-gapped isolation** to prevent network-based exfiltration. However, advanced persistent threats bridge air gaps through physical side channels by modulating host hardware to leak secrets without touching Ethernet, Wi-Fi, or Bluetooth.

**AetherHound** is a hyper-local, offline Signals Intelligence (SIGINT) defense appliance designed for edge deployment (Raspberry Pi 5 / Jetson) inside secure server rooms. Operating with **zero cloud dependencies or open web ports**, it continuously monitors physical emissions, detects unknown covert channels via unsupervised deep learning, pinpoints the transmitting server rack in 3D space, demodulates leaked payloads, and triggers active countermeasures.

---

## Covered Physical Threat Vectors

| Vector | Physical Medium | Exfiltration Mechanism | Detection Module |
| :--- | :--- | :--- | :--- |
| **Fansmitter** | Acoustic | CPU cooling fan PWM speed modulation (Morse / FSK) | `dsp/spectral.py`, `ml/autoencoder.py` |
| **RAMBO-RF** | Electromagnetic (HF/VHF) | Memory-bus clock bursts radiating RF energy (24–40 MHz) | `sensors/sdr_receiver.py`, `dsp/ring_buffer.py` |
| **DiskFiltration** | Acoustic | Storage actuator seek-head acoustic pulsing | `malware/diskfiltration.py`, `dsp/detector_dsp.py` |
| **AirHopper** | FM Radio (90–110 MHz) | Video memory patterns radiating FM signals from display cables | `dsp/fm_scanner.py` |
| **Optical LED** | Visible / NIR Light | High-frequency status LED blinking (Manchester encoded) | `sensors/optical_receiver.py`, `dsp/optical_demod.py` |
| **PowerHammer** | Conducted AC Grid | CPU workload bursts modulating 50/60 Hz mains current | `dsp/powerline_filter.py` |

---

## System Architecture

```text
+--------------------------------------------------------------------------------------------------+
|                                   AETHERHOUND DEFENSE PIPELINE                                   |
+--------------------------------------------------------------------------------------------------+
|                                                                                                  |
|  1. SENSOR INGESTION        ──►  4-Mic Array (48/96 kHz), HackRF/RTL-SDR (2.4 MSps IQ),          |
|     (aetherhound/sensors/)       Optical Photo-Diode, & Physics-Based Room Emulator              |
|                                                                                                  |
|  2. REAL-TIME DSP           ──►  Zero-Phase 4th-Order Butterworth Bandpass, 50/60 Hz IIR Notch,  |
|     (aetherhound/dsp/)           1024-pt Hann STFT Waterfall, MAD Noise Floor, Ring Buffer       |
|                                                                                                  |
|  3. UNSUPERVISED ML         ──►  PyTorch Conv2D Autoencoder (32-dim latent bottleneck) trained   |
|     (aetherhound/ml/)            only on clean server hum; dynamic threshold (μ + 2.5σ)          |
|                                                                                                  |
|  4. LOCALIZATION & FUSION   ──►  Indoor Log-Distance Path Loss 3D Rack Triangulation,            |
|     (aetherhound/engine/)        Morse/FSK Demodulator, & Multi-Modal STIX 2.1 Threat Fusion     |
|                                                                                                  |
|  5. DEFENSE & FORENSICS     ──►  Active Acoustic Noise Masking, Simplex Optical Data Diode (FEC),|
|     (engine/ & dsp/forensics)    CEF / RFC-5424 SIEM Export, & SHA-256 Chain-of-Custody Bundles  |
|                                                                                                  |
|  6. TACTICAL CONSOLE        ──►  30+ FPS Rich Dark-Mode Terminal UI & Headless Curses Dashboard  |
|     (aetherhound/cli/)           (Zero HTTP/WebSocket Ports)                                     |
|                                                                                                  |
+--------------------------------------------------------------------------------------------------+
```

---

## Repository Structure

```text
Infotact-Project-1/
├── aetherhound/
│   ├── config.py                  # Global dataclass configuration for sensors, DSP, ML, and layout
│   ├── sensors/                   # Multi-modal ingestion drivers & physics room emulator
│   │   ├── base.py                # Abstract SignalSource interface
│   │   ├── audio_receiver.py      # ALSA / PortAudio 4-channel acoustic receiver
│   │   ├── sdr_receiver.py        # HackRF / RTL-SDR complex IQ receiver
│   │   ├── optical_receiver.py    # High-speed photo-diode lux sensor driver
│   │   └── emulator.py            # Multi-blade acoustic & RF server room simulator
│   ├── dsp/                       # Digital Signal Processing & forensics
│   │   ├── filters.py             # Butterworth bandpass & mains notch filters
│   │   ├── spectral.py            # Windowed STFT & rolling 2D waterfall matrix
│   │   ├── detector_dsp.py        # Peak carrier tracker, SNR & spectral kurtosis
│   │   ├── accelerated_dsp.py     # C-contiguous vectorized DSP operations
│   │   ├── ring_buffer.py         # Lock-free circular IQ ring buffer
│   │   ├── fm_scanner.py          # AirHopper FM-band display cable anomaly scanner
│   │   ├── optical_demod.py       # Ambient flicker filter & Manchester decoder
│   │   ├── powerline_filter.py    # PowerHammer AC mains sideband filter
│   │   └── forensics.py           # Raw IQ/WAV/STFT snapshot archiver with SHA-256 manifest
│   ├── ml/                        # Unsupervised Deep Learning anomaly engine
│   │   ├── autoencoder.py         # PyTorch Conv2D-ConvTranspose2D spectral autoencoder
│   │   ├── dataset.py             # Spectrogram dataset synthesis & augmentation
│   │   ├── evaluator.py           # Reconstruction residual scoring & Welford baseline tracker
│   │   └── metrics.py             # ROC, PR, confusion matrix & evaluation figure generator
│   ├── engine/                    # Correlation, localization, countermeasures & response
│   │   ├── coordinator.py         # End-to-end master pipeline coordinator
│   │   ├── triangulator.py        # Log-distance path loss + wall attenuation rack locator
│   │   ├── demodulator.py         # Morse code & binary FSK payload decoder
│   │   ├── threat_fusion.py       # Multi-modal cross-channel correlation engine
│   │   ├── stix_exporter.py       # STIX 2.1 bundle generator with MITRE ATT&CK mapping
│   │   ├── data_diode.py          # Unidirectional simplex UDP transmitter with XOR FEC
│   │   ├── countermeasures.py     # Active acoustic masking & CEF/Syslog SIEM exporter
│   │   ├── alert_manager.py       # JSONL incident logger & edge GPIO buzzer hook
│   │   └── benchmark_runner.py    # Multi-channel latency & SLA profiler
│   ├── malware/                   # Benign offensive PoC simulators for defense testing
│   │   ├── fansmitter.py          # Benign CPU fan PWM Morse modulator
│   │   ├── rambo_rf.py            # Benign memory-bus RF FSK/OOK modulator
│   │   ├── diskfiltration.py      # Benign HDD seek acoustic simulator
│   │   ├── airhopper.py           # Benign VGA/HDMI FM emission simulator
│   │   ├── powerhammer.py         # Benign CPU workload AC current modulator
│   │   └── exfil_test_runner.py   # Mid-review capture validation audit script
│   └── cli/                       # Air-gapped terminal interfaces (30+ FPS)
│       ├── hacker_terminal.py     # Rich tactical dark-mode console
│       └── curses_ui.py           # Native headless Curses dashboard
├── tests/                         # 18 automated unit, integration, and stress test suites
├── docs/                          # Technical architecture, specs, checklists & sign-off docs
├── evaluation_results/            # Trained weights (`autoencoder_best.pt`) & benchmark plots
├── presentation/                  # Executive slide deck (`AetherHound_Presentation.pptx`)
├── PROJECT_REPORT.md / .pdf       # Formal technical project report
├── WORK_DISTRIBUTION.md           # 4-week milestone & task breakdown
├── run_demo.py                    # Interactive & headless demonstration runner
├── train_model.py                 # Autoencoder training & benchmark evaluation script
└── requirements.txt               # Python runtime dependencies
```

---

## Quick Start

### 1. Installation

```bash
git clone -b Bharani https://github.com/priynshi10/Infotact-Project-1.git
cd Infotact-Project-1
python -m pip install -r requirements.txt
```

### 2. Run the Interactive Tactical Console (30+ FPS)

```bash
python run_demo.py --interactive
```

Launches the full-screen terminal UI showing live baseline monitoring, automated Fansmitter malware injection at `Rack-Delta`, real-time waterfall spike isolation, Autoencoder anomaly alerting, 3D rack localization, and payload demodulation (`FLAG{AIR_GAP_1337}`).

### 3. Run Headless Audit Mode

```bash
python run_demo.py
```

Executes a non-interactive 20-frame diagnostic run and prints sampled telemetry alongside JSONL incident logs (`logs/aetherhound_incidents.jsonl`).

### 4. Run Automated Verification & Benchmarks

```bash
# Run all unit, integration, and stress test suites
python -m pytest tests/ -v

# Run Mid-Project Review capture validation
python -m aetherhound.malware.exfil_test_runner

# Retrain Autoencoder and regenerate evaluation plots
python train_model.py
```

---

## Experimental Benchmarks

Evaluated across **250 spectrogram test patches** (125 normal baseline, 125 covert-channel active) in [metrics_summary.json](evaluation_results/metrics_summary.json) and [OPERATIONAL_ACCEPTANCE.md](docs/OPERATIONAL_ACCEPTANCE.md):

| Metric | Measured Result | Target / SLA | Status |
| :--- | :--- | :--- | :--- |
| **Precision** | **98.95%** (94 TP / 1 FP) | > 90.00% | Met |
| **PR-AUC** | **0.9025** | > 0.8500 | Met |
| **ROC-AUC** | **0.8412** | Baseline | Validated |
| **Overall Accuracy** | **87.20%** | > 80.00% | Met |
| **Detection Recall** | **75.20%** (94 / 125) | > 70.00% | Met |
| **F1 Score** | **0.8545** | > 0.8000 | Met |
| **False Positive Rate** | **0.80%** (1 / 125) | < 3.00% | Met |
| **Pipeline Latency** | **< 2.5 ms (P50)** / **< 6.8 ms (P95)** | < 20.0 ms | Met |
| **Terminal Refresh Rate** | **30+ FPS** | ≥ 30 FPS | Met |

---

## Documentation & Deliverables

| Artifact | Path | Description |
| :--- | :--- | :--- |
| **Formal Project Report** | [PROJECT_REPORT.pdf](PROJECT_REPORT.pdf) | Full technical report, math formulations & results |
| **Executive Presentation** | [AetherHound_Presentation.pptx](presentation/AetherHound_Presentation.pptx) | 12-slide widescreen review deck |
| **Operational Acceptance** | [OPERATIONAL_ACCEPTANCE.md](docs/OPERATIONAL_ACCEPTANCE.md) | Multi-modal coverage matrix & SLA sign-off |
| **System Architecture** | [ARCHITECTURE.md](docs/ARCHITECTURE.md) | SIGINT pipeline design & data flow |
| **Hardware & Pi Specs** | [HARDWARE_SPECS.md](docs/HARDWARE_SPECS.md) | Raspberry Pi 5, HackRF/RTL-SDR & ReSpeaker specs |
| **DSP & ML Specs** | [DSP_PIPELINE.md](docs/DSP_PIPELINE.md) / [ML_MODEL.md](docs/ML_MODEL.md) | Filter transfer functions & Autoencoder layers |
| **Deployment Guide** | [DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md) | Air-gapped installation & Linux `systemd` service |
| **Work Distribution** | [WORK_DISTRIBUTION.md](WORK_DISTRIBUTION.md) | 4-week engineering milestone plan |

---

## Author & License

- **Author:** Bharanidharan D (`bharani2246@gmail.com`)
- **Role:** Security Admin Associate L1 Intern — Cyber Security (`ITS/CS/1193`)
- **Organization:** Infotact Solutions
- **License:** Proprietary — All Rights Reserved by Infotact Solutions.
