"""
AetherHound Real-Time Terminal Monitoring Interface
Full-screen live telemetry display built with Rich.
Presents dual-channel RF & Acoustic SIGINT surveillance, anomaly indicators,
and keyboard controls.
"""

import os
import argparse
import select
import sys
import time
try:
    import termios
    import tty
except ImportError:
    termios = None
    tty = None
from typing import Literal, Optional
import numpy as np
import soundfile as sf

from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from aetherhound.core.realtime_engine import EngineTelemetry, RealtimeEngine
from aetherhound.hardware.config import HardwareConfig
from aetherhound.hardware.rf_capture import IQSampleWindow
from aetherhound.hardware.acoustic_capture import AudioChunk


class LiveMonitorInterface:
    """
    Continuous Rich terminal dashboard for AetherHound.
    Renders live sensor health, FFT spectrum telemetry, acoustic features,
    and alert event tables.
    """

    def __init__(
        self,
        engine: RealtimeEngine,
        refresh_rate_hz: float = 30.0,
        operating_mode: Literal["DEMO", "FILE", "HARDWARE"] = "DEMO",
        signal_type: Literal["ACOUSTIC", "RF"] = "RF",
        input_path: Optional[str] = None,
        detector_type: str = "numpy_baseline",
        model_dir: str = "data/models/anomaly",
    ):
        self.engine = engine
        self.refresh_rate_hz = refresh_rate_hz
        self.current_fps = 0.0
        self._spectrum_cache_processed = None
        self._spectrum_cache = None
        self._waterfall_panel_cache_key = None
        self._waterfall_panel_cache = None
        self._waterfall_panel_cache_metrics = None
        self._layout_cache = None
        self._footer_panel_cache = None
        self._events_panel_cache_key = None
        self._events_panel_cache = None
        self.performance_metrics = {
            "frames": 0,
            "elapsed_seconds": 0.0,
            "average_fps": 0.0,
            "minimum_interval_fps": 0.0,
            "p95_render_ms": 0.0,
            "cpu_percent_avg": 0.0,
            "memory_mb_peak": 0.0,
            "waterfall_rows": 0,
            "waterfall_bins": 0,
            "waterfall_finite": False,
        }
        self.console = Console()
        self._is_running = False
        self.operating_mode = operating_mode
        self.signal_type = signal_type
        self.input_path = input_path
        self.detector_type = detector_type
        self.model_dir = model_dir
        self.detector = None
        self._load_detector()

    def _load_detector(self) -> None:
        try:
            if self.detector_type == "pytorch_autoencoder":
                from aetherhound.detection.anomaly_detector import PyTorchAutoencoderDetector
                self.detector = PyTorchAutoencoderDetector.load(self.model_dir)
            else:
                from aetherhound.detection.anomaly_detector import NumPyAnomalyDetector
                self.detector = NumPyAnomalyDetector.load(self.model_dir)
        except (FileNotFoundError, RuntimeError, ValueError):
            self.detector = None

    def build_layout(self, tel: EngineTelemetry) -> Layout:
        """Construct the Rich terminal layout tree."""
        if self._layout_cache is None:
            layout = Layout()
            layout.split_column(
                Layout(name="header", size=3),
                Layout(name="body", ratio=2),
                Layout(name="detection_status", size=7),
                Layout(name="spectrum", size=7),
                Layout(name="waterfall", size=10),
                Layout(name="events", size=8),
                Layout(name="footer", size=3),
            )
            layout["body"].split_row(
                Layout(name="rf_monitor", ratio=1),
                Layout(name="acoustic_monitor", ratio=1),
            )
            self._layout_cache = layout
        else:
            layout = self._layout_cache

        baseline_model_status = (
            f"{self.detector_type}: TRAINED"
            if self.detector is not None
            else f"{self.detector_type}: NOT TRAINED"
        )

        # 1. Header
        paused_tag = " [bold red][PAUSED][/bold red]" if tel.is_paused else ""
        header_text = Text.from_markup(
            f"[bold cyan]AETHERHOUND[/bold cyan] â€“ [bold white]LIVE DSP WATERFALL[/bold white]{paused_tag} "
            f"[dim]| Mode: {self.operating_mode} | Signal: {self.signal_type} | "
            f"Uptime: {tel.uptime_sec:.1f}s | FPS: {self.current_fps:.1f} | {time.strftime('%Y-%m-%d %H:%M:%S')}[/dim]"
        )
        layout["header"].update(Panel(header_text, style="blue"))

        # 2. RF Monitoring Panel
        rf_color = "green" if tel.rf_status == "NORMAL" else "bold red"
        rf_table = Table(box=None, show_header=False, expand=True)
        rf_conn_str = "[bold green]CONNECTED[/bold green]" if tel.rf_connected else "[bold yellow]DISCONNECTED (Synthetic)[/bold yellow]"
        rf_table.add_row("Status:", rf_conn_str)
        rf_table.add_row("Center Frequency:", f"{tel.rf_center_freq_hz / 1e6:.3f} MHz")
        rf_table.add_row("Sample Rate:", f"{tel.rf_sample_rate_hz / 1e6:.3f} Msps")
        rf_table.add_row("Noise Floor:", f"{tel.rf_noise_floor_db:.1f} dBFS")
        rf_table.add_row("Peak Power:", f"{tel.rf_peak_power_db:.1f} dBFS")
        rf_table.add_row("Peak Frequency:", f"{tel.rf_peak_freq_hz / 1e6:.3f} MHz")
        rf_table.add_row("DSP Latency:", f"{tel.rf_processing_latency_ms:.1f} ms")
        rf_table.add_row("Queue / Dropped:", f"{tel.rf_queue_fill} / {tel.rf_dropped_windows}")

        layout["rf_monitor"].update(
            Panel(rf_table, title="[bold cyan]RF MONITORING (SDR-01)[/bold cyan]", border_style="cyan")
        )

        # 3. Acoustic Monitoring Panel
        mic_table = Table(box=None, show_header=False, expand=True)
        mic_conn_str = "[bold green]CONNECTED[/bold green]" if tel.mic_connected else "[bold yellow]DISCONNECTED (Synthetic)[/bold yellow]"
        mic_table.add_row("Status:", mic_conn_str)
        mic_table.add_row("Sample Rate:", f"{tel.acoustic_sample_rate_hz} Hz")
        mic_table.add_row("RMS Energy:", f"{tel.acoustic_rms_energy:.5f}")
        mic_table.add_row("Dominant Freq:", f"{tel.acoustic_dominant_freq_hz:.1f} Hz")
        mic_table.add_row("DSP Latency:", f"{tel.acoustic_processing_latency_ms:.1f} ms")
        mic_table.add_row("Queue / Dropped:", f"{tel.acoustic_queue_fill} / {tel.acoustic_dropped_chunks}")
        mic_table.add_row("Chunks Processed:", str(tel.acoustic_chunks_processed))

        layout["acoustic_monitor"].update(
            Panel(mic_table, title="[bold green]ACOUSTIC MONITORING (MIC-01)[/bold green]", border_style="green")
        )

        # 4. Detection Status Panel
        det_table = Table(box=None, show_header=False, expand=True)
        rf_alert_str = f"[{rf_color}]{tel.rf_status}[/{rf_color}]"
        ac_alert_str = "[bold red]SUSPICIOUS[/bold red]" if tel.acoustic_status == "SUSPICIOUS" else "[green]NORMAL[/green]"
        morse_alert_str = "[bold red blink]PATTERN DETECTED (SOS)![/bold red blink]" if tel.morse_status == "PATTERN DETECTED" else "[dim]NO PATTERN[/dim]"

        det_table.add_row("[bold]RF CHANNEL:[/bold]", rf_alert_str, "[bold]ACOUSTIC:[/bold]", ac_alert_str)
        det_table.add_row("[bold]MORSE:[/bold]", morse_alert_str, "[bold]ML BASELINE:[/bold]", baseline_model_status)
        if tel.anomaly_score is not None and tel.anomaly_threshold is not None:
            det_table.add_row("[bold]ML SCORE:[/bold]", f"{tel.anomaly_score:.4f} / {tel.anomaly_threshold:.4f}", "[bold]ML STATUS:[/bold]", tel.anomaly_status)
        det_table.add_row("[dim]TARGET:[/dim]", "[dim]SOS (... --- ...)[/dim]", "[dim]THREAT:[/dim]", "[dim]CPU Fan PWM[/dim]")

        layout["detection_status"].update(
            Panel(det_table, title="[bold magenta]DETECTION STATUS[/bold magenta]", border_style="magenta")
        )

        spectrum_panel = self._build_spectrum_panel(tel)
        layout["spectrum"].update(spectrum_panel)
        layout["waterfall"].update(self._build_waterfall_panel())

        # 5. Events panel: rebuild only when event data changes.
        recent_events = list(tel.recent_events)[-4:] if tel.recent_events else []
        if recent_events:
            events_key = tuple(
                (
                    ev.get("timestamp", "-"),
                    ev.get("sensor", "-"),
                    ev.get("event", "-"),
                    ev.get("evidence", "-"),
                )
                for ev in recent_events
            )
        else:
            # Refresh the idle timestamp once per second, not on every frame.
            events_key = ("idle", int(time.time()))

        if events_key != self._events_panel_cache_key:
            event_table = Table(box=None, expand=True)
            event_table.add_column("Timestamp (UTC)", style="cyan", min_width=24, no_wrap=True)
            event_table.add_column("Sensor", style="yellow", width=10)
            event_table.add_column("Event", style="bold white", width=34)
            event_table.add_column("Evidence & Telemetry", style="dim")

            if recent_events:
                for ev in recent_events:
                    event_table.add_row(
                        ev.get("timestamp", "-"),
                        ev.get("sensor", "-"),
                        ev.get("event", "-"),
                        ev.get("evidence", "-"),
                    )
            else:
                event_table.add_row(
                    time.strftime("%H:%M:%S"),
                    "SYSTEM",
                    "Acquisition Active",
                    "Baseline ambient signals within statistical threshold bounds",
                )

            self._events_panel_cache = Panel(
                event_table,
                title="[bold]RECENT COVERT CHANNEL EVENTS[/bold]",
                border_style="white",
            )
            self._events_panel_cache_key = events_key

        layout["events"].update(self._events_panel_cache)

        # 6. Static controls footer: construct once and reuse.
        if self._footer_panel_cache is None:
            footer_text = Text.from_markup(
                "[bold white]CONTROLS:[/bold white] "
                "[bold cyan]S[/bold cyan] = Start  |  "
                "[bold yellow]P[/bold yellow] = Pause  |  "
                "[bold green]R[/bold green] = Resume  |  "
                "[bold red]X[/bold red] = Stop  |  "
                "[bold cyan]A[/bold cyan] = Acoustic  |  "
                "[bold yellow]F[/bold yellow] = RF  |  "
                "[bold magenta]Q[/bold magenta] = Quit"
            )
            self._footer_panel_cache = Panel(footer_text, style="dim")

        layout["footer"].update(self._footer_panel_cache)

        return layout

    def _build_spectrum_panel(self, tel: EngineTelemetry) -> Panel:
        if self.signal_type == "RF":
            processed = self.engine.rf_processor.latest_processed
            if processed is not None:
                freqs = processed.frequencies_hz
                spectrum = processed.spectrum_db
            else:
                freqs = np.array([0.0])
                spectrum = np.array([-120.0])
            status = tel.rf_status
            peak_freq = tel.rf_peak_freq_hz
            peak_power = tel.rf_peak_power_db
            filter_text = (
                f"FIR LOW-PASS {self.engine.config.rf.rf_filter_cutoff_hz / 1e3:.1f} kHz "
                f"| taps {self.engine.config.rf.rf_filter_taps}"
            )
        else:
            processed = self.engine.acoustic_processor.latest_processed
            if processed is not None:
                if self._spectrum_cache_processed is not processed:
                    filtered = processed.filtered_samples
                    window = np.hanning(len(filtered))
                    freqs_cached = np.fft.rfftfreq(
                        len(filtered),
                        d=1.0 / max(1, processed.sample_rate_hz),
                    )
                    spectrum_cached = 20.0 * np.log10(
                        np.maximum(
                            np.abs(np.fft.rfft(filtered * window)),
                            1e-12,
                        )
                    )
                    peak_idx_cached = int(np.argmax(spectrum_cached)) if len(spectrum_cached) else 0
                    self._spectrum_cache = (freqs_cached, spectrum_cached, peak_idx_cached)
                    self._spectrum_cache_processed = processed

                freqs, spectrum, peak_idx = self._spectrum_cache
                peak_freq = float(freqs[peak_idx]) if len(freqs) else 0.0
                peak_power = float(spectrum[peak_idx]) if len(spectrum) else -120.0
            else:
                freqs = np.array([0.0])
                spectrum = np.array([-120.0])
                peak_freq = 0.0
                peak_power = -120.0
            status = tel.acoustic_status
            filter_text = "FIR LOW-PASS 8.0 kHz + 50 Hz-8 kHz bandpass"

        width = max(20, min(100, self.console.size.width - 8))
        bins = np.linspace(0, len(spectrum) - 1, width).astype(int) if len(spectrum) else np.array([0])
        sampled = spectrum[bins] if len(spectrum) else np.array([-120.0])
        low = max(-120.0, float(np.min(sampled)))
        high = max(low + 1.0, float(np.max(sampled)))
        chars = " .:-=+*#%@"
        line = "".join(
            chars[int(np.clip((value - low) / (high - low) * (len(chars) - 1), 0, len(chars) - 1))]
            for value in sampled
        )
        table = Table(box=None, show_header=False, expand=True)
        table.add_row("Spectrum:", line)
        table.add_row(
            "Peak:",
            f"{peak_freq / 1e3 if self.signal_type == 'RF' else peak_freq:.1f}"
            f"{' kHz offset' if self.signal_type == 'RF' else ' Hz'} "
            f"{peak_power:.1f} dB",
        )
        table.add_row("Status:", f"{status} | Latency: "
            f"{tel.rf_processing_latency_ms if self.signal_type == 'RF' else tel.acoustic_processing_latency_ms:.2f} ms")
        table.add_row("Filter:", filter_text)
        table.add_row(
            "Processing:",
            f"{'PYTHON NumPy/SciPy fallback' if self.operating_mode == 'DEMO' or self.operating_mode == 'FILE' else 'RF/acoustic engine'} "
            f"| frames: {tel.rf_windows_processed if self.signal_type == 'RF' else tel.acoustic_chunks_processed}",
        )
        return Panel(table, title="[bold yellow]CURRENT FREQUENCY SPECTRUM[/bold yellow]", border_style="yellow")

    def _build_waterfall_panel(self) -> Panel:
        processor = (
            self.engine.rf_processor
            if self.signal_type == "RF"
            else self.engine.acoustic_processor
        )
        waterfall = processor.waterfall if self.signal_type == "RF" else processor.spectrogram

        height = max(4, min(8, self.console.size.height // 8))
        width = max(20, min(100, self.console.size.width - 8))
        version = getattr(waterfall, "_version", None)
        cache_key = (
            id(waterfall),
            version,
            self.signal_type,
            height,
            width,
        )

        if (
            version is not None
            and cache_key == self._waterfall_panel_cache_key
            and self._waterfall_panel_cache is not None
        ):
            rows, bins, finite = self._waterfall_panel_cache_metrics
            self.performance_metrics["waterfall_rows"] = rows
            self.performance_metrics["waterfall_bins"] = bins
            self.performance_metrics["waterfall_finite"] = finite
            return self._waterfall_panel_cache

        matrix, _, _ = waterfall.get_waterfall_matrix()
        rows = int(matrix.shape[0])
        bins = int(matrix.shape[1])
        finite_matrix = bool(matrix.size > 0 and np.all(np.isfinite(matrix)))

        self.performance_metrics["waterfall_rows"] = rows
        self.performance_metrics["waterfall_bins"] = bins
        self.performance_metrics["waterfall_finite"] = finite_matrix

        if len(matrix) == 1 and not np.any(matrix):
            matrix = np.full((1, max(8, waterfall.num_bins)), -120.0)

        row_indices = np.linspace(0, matrix.shape[0] - 1, height).astype(int)
        bin_indices = np.linspace(0, matrix.shape[1] - 1, width).astype(int)
        data = matrix[np.ix_(row_indices, bin_indices)]

        finite = data[np.isfinite(data)]
        low = float(np.percentile(finite, 5)) if finite.size else -120.0
        high = float(np.percentile(finite, 95)) if finite.size else -40.0
        if high <= low:
            high = low + 1.0

        chars = " .:-=+*#%@"
        lines = []
        for row in data:
            lines.append("".join(
                chars[int(np.clip(
                    (float(value) - low) / (high - low) * (len(chars) - 1),
                    0,
                    len(chars) - 1,
                ))]
                for value in row
            ))

        panel = Panel(
            Text("\\n".join(reversed(lines)), style="cyan"),
            title="[bold cyan]ROLLING SPECTROGRAM WATERFALL (NEWEST ABOVE)[/bold cyan]",
            border_style="cyan",
        )

        if version is not None:
            self._waterfall_panel_cache_key = cache_key
            self._waterfall_panel_cache = panel
            self._waterfall_panel_cache_metrics = (rows, bins, finite_matrix)

        return panel

    def _load_file_frames(self, input_path: str):
        if input_path.lower().endswith(".wav"):
            data, sample_rate = sf.read(input_path, dtype="float32", always_2d=False)
            if data.ndim == 2:
                data = np.mean(data, axis=1)
            chunk_size = self.engine.config.acoustic.chunk_size
            frames = []
            for index, offset in enumerate(range(0, len(data), chunk_size), start=1):
                chunk = data[offset:offset + chunk_size]
                if len(chunk) < 2:
                    continue
                frames.append(AudioChunk(
                    samples=chunk.astype(np.float32),
                    timestamp=time.time(),
                    sample_rate_hz=int(sample_rate),
                    channels=1,
                    is_synthetic=False,
                    chunk_id=index,
                    source_type="RECORDED_HARDWARE",
                ))
            self.signal_type = "ACOUSTIC"
            return frames

        data = np.load(input_path, allow_pickle=False)
        if data.ndim != 1:
            raise ValueError("Evidence .npy files must contain a one-dimensional sample array")
        chunk_size = min(self.engine.config.rf.samples_per_window, len(data))
        if chunk_size < 2:
            raise ValueError("Evidence file contains too few samples")
        frames = []
        for index, offset in enumerate(range(0, len(data), chunk_size), start=1):
            chunk = data[offset:offset + chunk_size]
            if len(chunk) < 2:
                continue
            frames.append(IQSampleWindow(
                samples=np.asarray(chunk),
                timestamp=time.time(),
                center_freq_hz=self.engine.config.rf.center_freq_hz,
                sample_rate_hz=self.engine.config.rf.sample_rate_hz,
                is_synthetic=False,
                window_id=index,
                source_type="RECORDED_HARDWARE",
            ))
        self.signal_type = "RF"
        return frames

    def run(self, max_seconds: Optional[float] = None) -> None:
        """Run the live terminal interface loop."""
        self._is_running = True
        file_frames = []
        if self.operating_mode == "FILE" and self.input_path:
            file_frames = self._load_file_frames(self.input_path)
        else:
            self.engine.start()
        file_index = 0

        is_tty = sys.stdin.isatty()
        old_settings = None
        if is_tty and termios is not None and tty is not None:
            try:
                old_settings = termios.tcgetattr(sys.stdin)
                tty.setcbreak(sys.stdin.fileno())
            except Exception:
                is_tty = False

        start_time = time.monotonic()
        frame_count = 0
        fps_window_start = time.perf_counter()
        from collections import deque
        frame_intervals = deque(maxlen=6000)
        render_durations = deque(maxlen=6000)
        cpu_samples = deque(maxlen=600)
        total_rendered_frames = 0
        memory_peak_mb = 0.0
        last_resource_sample = 0.0
        previous_frame_start = None

        try:
            try:
                import psutil
                process = psutil.Process()
                process.cpu_percent(interval=None)
            except Exception:
                process = None
            with Live(
                self.build_layout(self.engine.get_telemetry()),
                refresh_per_second=self.refresh_rate_hz,
                auto_refresh=False,
                screen=True,
            ) as live:
                while self._is_running:
                    # Check timeout if specified
                    if max_seconds and (time.monotonic() - start_time) >= max_seconds:
                        break

                    # Process non-blocking keyboard input
                    if is_tty and termios is not None and tty is not None and select.select([sys.stdin], [], [], 0.0)[0]:
                        try:
                            char = sys.stdin.read(1).upper()
                            if char == "Q" or char == "X":
                                self.engine.stop()
                                break
                            elif char == "P":
                                self.engine.pause()
                            elif char == "R":
                                self.engine.resume()
                            elif char == "S":
                                if not self.engine.is_running:
                                    self.engine.start()
                            elif char == "A":
                                self.signal_type = "ACOUSTIC"
                            elif char == "F":
                                self.signal_type = "RF"
                        except Exception:
                            pass

                    if self.operating_mode == "FILE" and file_frames:
                        if file_index < len(file_frames):
                            frame = file_frames[file_index]
                            if self.signal_type == "RF":
                                self.engine.process_external_rf_window(frame)
                            else:
                                self.engine.process_external_acoustic_chunk(frame)
                            file_index += 1
                        else:
                            file_index = 0

                    # Update terminal display and measure actual render-loop FPS
                    frame_start = time.perf_counter()
                    if previous_frame_start is not None:
                        interval = frame_start - previous_frame_start
                        if interval > 0:
                            frame_intervals.append(interval)
                    previous_frame_start = frame_start

                    tel = self.engine.get_telemetry()
                    live.update(self.build_layout(tel), refresh=True)

                    render_elapsed = time.perf_counter() - frame_start
                    render_durations.append(render_elapsed)
                    total_rendered_frames += 1
                    frame_count += 1

                    fps_elapsed = time.perf_counter() - fps_window_start
                    if fps_elapsed >= 1.0:
                        self.current_fps = frame_count / fps_elapsed
                        frame_count = 0
                        fps_window_start = time.perf_counter()

                    if process is not None and (time.monotonic() - last_resource_sample) >= 1.0:
                        try:
                            cpu_samples.append(process.cpu_percent(interval=None))
                            memory_peak_mb = max(
                                memory_peak_mb,
                                process.memory_info().rss / (1024 * 1024),
                            )
                        except Exception:
                            pass
                        last_resource_sample = time.monotonic()

                    frame_elapsed = time.perf_counter() - frame_start
                    target_interval = 1.0 / max(1.0, self.refresh_rate_hz)
                    remaining = target_interval - frame_elapsed
                    if remaining > 0:
                        time.sleep(remaining)

        except KeyboardInterrupt:
            self.console.print("[bold yellow]Shutdown requested. Cleaning up...[/bold yellow]")
        finally:
            elapsed_total = max(0.0, time.monotonic() - start_time)

            intervals = np.asarray(frame_intervals, dtype=float)
            renders = np.asarray(render_durations, dtype=float)
            self.performance_metrics.update({
                "frames": total_rendered_frames,
                "elapsed_seconds": round(elapsed_total, 3),
                "average_fps": round(
                    total_rendered_frames / elapsed_total, 2
                ) if elapsed_total > 0 else 0.0,
                "minimum_interval_fps": round(
                    1.0 / float(np.max(intervals)), 2
                ) if intervals.size and np.max(intervals) > 0 else 0.0,
                "p95_render_ms": round(
                    float(np.percentile(renders, 95)) * 1000, 2
                ) if renders.size else 0.0,
                "cpu_percent_avg": round(
                    float(np.mean(cpu_samples)), 2
                ) if cpu_samples else 0.0,
                "memory_mb_peak": round(memory_peak_mb, 2),
            })

            try:
                if is_tty and old_settings:
                    termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old_settings)
            except Exception:
                pass
            finally:
                try:
                    self.engine.stop()
                finally:
                    self._is_running = False

            self.console.print("\\n[bold cyan]AETHERHOUND PERFORMANCE REPORT[/bold cyan]")
            for key, value in self.performance_metrics.items():
                self.console.print(f"{key}: {value}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AetherHound live spectrum and waterfall monitor")
    parser.add_argument("--mode", choices=("demo", "file", "hardware"), default="demo")
    parser.add_argument("--signal", choices=("acoustic", "rf"), default="rf")
    parser.add_argument("--input", dest="input_path", help="WAV or NPY evidence file for file mode")
    parser.add_argument("--refresh", type=float, default=30.0)
    parser.add_argument("--seconds", type=float, default=None)
    parser.add_argument("--detector", choices=("numpy_baseline", "pytorch_autoencoder"), default="numpy_baseline")
    parser.add_argument("--model-dir", default="data/models/anomaly")
    args = parser.parse_args()

    cfg = HardwareConfig()
    if args.mode == "demo":
        engine = RealtimeEngine(
            config=cfg,
            synthetic_rf=True,
            synthetic_audio=True,
        )
        operating_mode = "DEMO"
    elif args.mode == "file":
        if not args.input_path:
            parser.error("--input is required when --mode file")
        engine = RealtimeEngine(config=cfg, synthetic_rf=False, synthetic_audio=False)
        operating_mode = "FILE"
    else:
        from aetherhound.hardware.device_check import run_diagnostics
        diag = run_diagnostics(cfg)
        engine = RealtimeEngine(
            config=cfg,
            synthetic_rf=not diag.sdr_device.connected,
            synthetic_audio=not diag.mic_device.connected,
        )
        operating_mode = "HARDWARE"

    monitor = LiveMonitorInterface(
        engine,
        refresh_rate_hz=args.refresh,
        operating_mode=operating_mode,
        signal_type=args.signal.upper(),
        input_path=args.input_path,
        detector_type=args.detector,
        model_dir=args.model_dir,
    )
    print("Launching AetherHound Live Terminal Monitor...")
    monitor.run(max_seconds=args.seconds)




