"""Windows.Graphics.Capture spike: frames per second and CPU use over a fixed run.

Phase 1 gate: 10 fps capture under 5% CPU. Frames are counted and dropped; nothing is saved, logged or
sent anywhere (INV-8, INV-9). Run in Watch-only mode on the dev PC:

    uv run python -m updraft_host.capture.spike --seconds 30 --unmasked-ok

INV-8 caveat: this captures the whole monitor with NO never-capture masking or redaction. It is safe only
because frames never leave `on_frame_arrived`. Do not pass a `make_capture` or callback that keeps, saves or
forwards a frame, and do not import this module from production code.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import IO, Any, Protocol, cast

GATE_FPS = 9.0
GATE_MACHINE_CPU_PCT = 5.0


class ControlLike(Protocol):
    def stop(self) -> None: ...
    def wait(self) -> None: ...


class CaptureLike(Protocol):
    def event(self, handler: Callable[..., Any]) -> Callable[..., Any]: ...
    def start_free_threaded(self) -> ControlLike: ...


@dataclass(frozen=True)
class SecondSample:
    second: int
    frames: int
    fps: float
    process_cpu_pct: float  # 100 = one full core
    machine_cpu_pct: float  # share of all logical cores


@dataclass(frozen=True)
class SpikeReport:
    duration_s: float
    total_frames: int
    mean_fps: float
    min_fps: float
    max_fps: float
    mean_process_cpu_pct: float
    mean_machine_cpu_pct: float
    cpu_count: int
    min_update_interval_ms: int | None
    verdict: str
    note: str


class FrameMeter:
    """Counts frames from the capture thread and turns clock deltas into per-second samples."""

    def __init__(self, clock: Callable[[], float], cpu_clock: Callable[[], float], cpu_count: int) -> None:
        self._clock = clock
        self._cpu_clock = cpu_clock
        self._cpu_count = max(cpu_count, 1)
        self._lock = threading.Lock()
        self._frames = 0
        self._last_frames = 0
        self._last_time = clock()
        self._last_cpu = cpu_clock()
        self._second = 0

    def on_frame(self) -> None:
        with self._lock:
            self._frames += 1

    def tick(self) -> SecondSample:
        now = self._clock()
        cpu = self._cpu_clock()
        with self._lock:
            frames = self._frames - self._last_frames
            self._last_frames = self._frames
        wall = max(now - self._last_time, 1e-9)
        process_pct = (cpu - self._last_cpu) / wall * 100.0
        self._last_time = now
        self._last_cpu = cpu
        self._second += 1
        return SecondSample(
            second=self._second,
            frames=frames,
            fps=frames / wall,
            process_cpu_pct=process_pct,
            machine_cpu_pct=process_pct / self._cpu_count,
        )


def _windows_capture(interval_ms: int | None, monitor_index: int | None) -> CaptureLike:
    from windows_capture import WindowsCapture  # Windows-only, imported lazily so tests run anywhere

    return cast(
        "CaptureLike",
        WindowsCapture(
            cursor_capture=False, minimum_update_interval=interval_ms, monitor_index=monitor_index
        ),
    )


def _verdict(mean_fps: float, machine_cpu_pct: float, early_close: bool) -> tuple[str, str]:
    notes: list[str] = []
    if early_close:
        notes.append("capture closed early.")
    if mean_fps < GATE_FPS:
        notes.append(
            "Windows only delivers a frame when pixels change, so the screen was probably static "
            "(or the update interval is above 100 ms). Re-run with something moving, such as a video."
        )
        return "INCONCLUSIVE_LOW_FPS", " ".join(notes)
    if machine_cpu_pct >= GATE_MACHINE_CPU_PCT:
        return "FAIL_CPU", " ".join(notes)
    return "PASS", " ".join(notes)


def run_spike(
    seconds: float = 30.0,
    *,
    interval_ms: int | None = 100,
    monitor_index: int | None = None,
    touch_pixels: bool = False,
    make_capture: Callable[[int | None, int | None], CaptureLike] = _windows_capture,
    clock: Callable[[], float] = time.monotonic,
    cpu_clock: Callable[[], float] = time.process_time,
    sleep: Callable[[float], None] = time.sleep,
    cpu_count: int | None = None,
    on_sample: Callable[[SecondSample], None] | None = None,
) -> SpikeReport:
    capture = make_capture(interval_ms, monitor_index)
    meter = FrameMeter(clock, cpu_clock, cpu_count or os.cpu_count() or 1)
    closed = threading.Event()

    def on_frame_arrived(frame: Any, control: Any) -> None:
        meter.on_frame()
        if touch_pixels:
            # Cheap strided read, about what the frame gate will do per frame.
            frame.frame_buffer[::16, ::16, 0].sum()

    def on_closed() -> None:
        closed.set()

    capture.event(on_frame_arrived)
    capture.event(on_closed)

    samples: list[SecondSample] = []
    start = clock()
    cpu_start = cpu_clock()
    control = capture.start_free_threaded()
    try:
        while clock() - start < seconds and not closed.is_set():
            sleep(1.0)
            sample = meter.tick()
            samples.append(sample)
            if on_sample is not None:
                on_sample(sample)
    finally:
        if not closed.is_set():
            control.stop()
        control.wait()

    wall = max(clock() - start, 1e-9)
    total_frames = sum(s.frames for s in samples)
    mean_fps = total_frames / wall
    process_pct = (cpu_clock() - cpu_start) / wall * 100.0
    cores = max(cpu_count or os.cpu_count() or 1, 1)
    verdict, note = _verdict(mean_fps, process_pct / cores, closed.is_set())
    return SpikeReport(
        duration_s=wall,
        total_frames=total_frames,
        mean_fps=mean_fps,
        min_fps=min((s.fps for s in samples), default=0.0),
        max_fps=max((s.fps for s in samples), default=0.0),
        mean_process_cpu_pct=process_pct,
        mean_machine_cpu_pct=process_pct / cores,
        cpu_count=cores,
        min_update_interval_ms=interval_ms,
        verdict=verdict,
        note=note,
    )


def main(argv: list[str] | None = None, *, runner: Callable[..., SpikeReport] = run_spike) -> int:
    parser = argparse.ArgumentParser(description="WGC capture spike: fps and CPU for a fixed duration.")
    parser.add_argument("--seconds", type=float, default=30.0)
    parser.add_argument(
        "--interval-ms", type=int, default=100, help="minimum update interval; 100 = 10 fps cap"
    )
    parser.add_argument("--monitor", type=int, default=None, help="monitor index; default is the primary")
    parser.add_argument("--touch-pixels", action="store_true", help="read a strided slice of every frame")
    parser.add_argument("--out", default=None, help="also append the JSONL lines to this file")
    parser.add_argument(
        "--unmasked-ok",
        action="store_true",
        help="confirm you closed password managers and other private apps (no never-capture masking here)",
    )
    args = parser.parse_args(argv)

    if not args.unmasked_ok:
        print(
            "Refusing to run: this spike captures the whole monitor with no never-capture masking (INV-8). "
            "Close password managers and other private apps, then re-run with --unmasked-ok.",
            file=sys.stderr,
        )
        return 2

    out: IO[str] | None = None
    if args.out:
        try:
            out = open(args.out, "a", encoding="utf-8")
        except OSError as exc:
            print(f"cannot open --out file: {type(exc).__name__}", file=sys.stderr)
            return 2

    def write(record: dict[str, Any]) -> None:
        nonlocal out
        line = json.dumps(record)
        print(line, flush=True)
        if out is not None:
            try:
                out.write(line + "\n")
                out.flush()
            except OSError:
                print("--out file stopped accepting writes; continuing on stdout only", file=sys.stderr)
                out = None

    try:
        report = runner(
            args.seconds,
            interval_ms=args.interval_ms,
            monitor_index=args.monitor,
            touch_pixels=args.touch_pixels,
            on_sample=lambda s: write({"event": "sample", **asdict(s)}),
        )
    except (OSError, RuntimeError) as exc:
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        write({"event": "error", "type": type(exc).__name__, "code": code})
        return 1
    else:
        write({"event": "report", **asdict(report)})
        return 0
    finally:
        if out is not None:
            out.close()


if __name__ == "__main__":
    sys.exit(main())
