from __future__ import annotations

import gc
import json
import os
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from updraft_host.capture.spike import FrameMeter, SpikeReport, main, run_spike


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.cpu = 0.0

    def monotonic(self) -> float:
        return self.now

    def process_time(self) -> float:
        return self.cpu


class FakeControl:
    def __init__(self) -> None:
        self.stopped = False
        self.waited = False

    def stop(self) -> None:
        self.stopped = True

    def wait(self) -> None:
        self.waited = True


class FakeCapture:
    """Stands in for windows_capture.WindowsCapture; no desktop needed."""

    def __init__(self) -> None:
        self.frame_handler: Callable[..., Any] | None = None
        self.closed_handler: Callable[..., Any] | None = None
        self.control = FakeControl()

    def event(self, handler: Callable[..., Any]) -> Callable[..., Any]:
        if handler.__name__ == "on_frame_arrived":
            self.frame_handler = handler
        elif handler.__name__ == "on_closed":
            self.closed_handler = handler
        return handler

    def start_free_threaded(self) -> FakeControl:
        return self.control


def _run(
    seconds: float,
    *,
    frames_per_second: int,
    cpu_per_second: float,
    cpu_count: int = 8,
    close_after: int | None = None,
    sleep_raises_at: int | None = None,
    frame_factory: Callable[[], Any] = object,
    touch_pixels: bool = False,
) -> tuple[SpikeReport, FakeCapture]:
    clock = FakeClock()
    capture = FakeCapture()
    ticks = {"n": 0}

    def sleep(_: float) -> None:
        ticks["n"] += 1
        if sleep_raises_at is not None and ticks["n"] == sleep_raises_at:
            raise KeyboardInterrupt
        if capture.frame_handler is not None:
            for _i in range(frames_per_second):
                capture.frame_handler(frame_factory(), capture.control)
        if close_after is not None and ticks["n"] == close_after and capture.closed_handler is not None:
            capture.closed_handler()
        clock.now += 1.0
        clock.cpu += cpu_per_second

    report = run_spike(
        seconds,
        interval_ms=100,
        make_capture=lambda interval, monitor: capture,
        clock=clock.monotonic,
        cpu_clock=clock.process_time,
        sleep=sleep,
        cpu_count=cpu_count,
        touch_pixels=touch_pixels,
    )
    return report, capture


def test_meter_converts_cpu_seconds_to_percent_of_core_and_machine() -> None:
    clock = FakeClock()
    meter = FrameMeter(clock.monotonic, clock.process_time, cpu_count=8)
    for _ in range(10):
        meter.on_frame()
    clock.now = 1.0
    clock.cpu = 0.05
    sample = meter.tick()
    assert sample.frames == 10
    assert sample.fps == pytest.approx(10.0)
    assert sample.process_cpu_pct == pytest.approx(5.0)
    assert sample.machine_cpu_pct == pytest.approx(0.625)


def test_ten_fps_at_low_cpu_passes_the_gate() -> None:
    report, capture = _run(30, frames_per_second=10, cpu_per_second=0.2)
    assert report.total_frames == 300
    assert report.mean_fps == pytest.approx(10.0)
    assert report.mean_machine_cpu_pct == pytest.approx(2.5)
    assert report.verdict == "PASS"
    assert capture.control.stopped and capture.control.waited


def test_high_cpu_at_ten_fps_fails_the_cpu_gate() -> None:
    report, _ = _run(10, frames_per_second=10, cpu_per_second=0.8)
    assert report.verdict == "FAIL_CPU"
    assert report.mean_machine_cpu_pct == pytest.approx(10.0)


def test_static_screen_is_inconclusive_not_a_pass() -> None:
    report, _ = _run(5, frames_per_second=0, cpu_per_second=0.01)
    assert report.total_frames == 0
    assert report.verdict == "INCONCLUSIVE_LOW_FPS"
    assert "static" in report.note


def test_interrupt_still_stops_the_capture_thread() -> None:
    clock = FakeClock()
    capture = FakeCapture()

    def sleep(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_spike(
            30,
            make_capture=lambda interval, monitor: capture,
            clock=clock.monotonic,
            cpu_clock=clock.process_time,
            sleep=sleep,
            cpu_count=8,
        )
    assert capture.control.stopped


def test_early_close_is_reported_and_ends_the_run() -> None:
    report, _ = _run(30, frames_per_second=10, cpu_per_second=0.1, close_after=3)
    assert report.duration_s == pytest.approx(3.0)
    assert "closed early" in report.note


@pytest.mark.safety
def test_inv8_frames_are_dropped_not_retained() -> None:
    class Frame:
        pass

    refs: list[weakref.ref[Frame]] = []

    def make() -> Frame:
        frame = Frame()
        refs.append(weakref.ref(frame))
        return frame

    _run(3, frames_per_second=5, cpu_per_second=0.1, frame_factory=make)
    gc.collect()
    assert len(refs) == 15
    assert all(r() is None for r in refs)


@pytest.mark.safety
def test_inv8_report_holds_only_plain_numbers_and_text() -> None:
    report, _ = _run(3, frames_per_second=5, cpu_per_second=0.1)
    for value in vars(report).values():
        assert isinstance(value, int | float | str | bool | type(None))


def test_cli_prints_one_json_line_per_event(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeClock()
    capture = FakeCapture()

    def sleep(_: float) -> None:
        assert capture.frame_handler is not None
        for _i in range(10):
            capture.frame_handler(object(), capture.control)
        clock.now += 1.0
        clock.cpu += 0.1

    def runner(seconds: float, **kwargs: Any) -> SpikeReport:
        return run_spike(
            seconds,
            make_capture=lambda interval, monitor: capture,
            clock=clock.monotonic,
            cpu_clock=clock.process_time,
            sleep=sleep,
            cpu_count=8,
            on_sample=kwargs["on_sample"],
            interval_ms=kwargs["interval_ms"],
            monitor_index=kwargs["monitor_index"],
            touch_pixels=kwargs["touch_pixels"],
        )

    code = main(["--seconds", "3", "--unmasked-ok"], runner=runner)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert code == 0
    assert [line["event"] for line in lines] == ["sample", "sample", "sample", "report"]
    assert lines[-1]["verdict"] == "PASS"


def test_cli_defaults_match_the_phase_1_spike_brief() -> None:
    seen: dict[str, Any] = {}

    def runner(seconds: float, **kwargs: Any) -> SpikeReport:
        seen["seconds"] = seconds
        seen.update(kwargs)
        return SpikeReport(
            duration_s=seconds,
            total_frames=300,
            mean_fps=10.0,
            min_fps=10.0,
            max_fps=10.0,
            mean_process_cpu_pct=1.0,
            mean_machine_cpu_pct=0.1,
            cpu_count=8,
            min_update_interval_ms=kwargs["interval_ms"],
            verdict="PASS",
            note="",
        )

    assert main(["--unmasked-ok"], runner=runner) == 0
    assert seen["seconds"] == 30
    assert seen["interval_ms"] == 100
    assert seen["monitor_index"] is None
    assert seen["touch_pixels"] is False


@pytest.mark.safety
def test_inv8_touch_pixels_frames_are_not_retained() -> None:
    class PixelFrame:
        def __init__(self) -> None:
            self.frame_buffer = np.zeros((64, 64, 4), dtype=np.uint8)

    refs: list[weakref.ref[PixelFrame]] = []

    def make() -> PixelFrame:
        frame = PixelFrame()
        refs.append(weakref.ref(frame))
        return frame

    report, _ = _run(2, frames_per_second=4, cpu_per_second=0.1, frame_factory=make, touch_pixels=True)
    gc.collect()
    assert len(refs) == 8
    assert all(r() is None for r in refs)
    assert "array" not in json.dumps(vars(report))


@pytest.mark.safety
def test_inv8_cli_refuses_to_run_without_the_unmasked_flag(capsys: pytest.CaptureFixture[str]) -> None:
    called: list[bool] = []

    def runner(seconds: float, **kwargs: Any) -> SpikeReport:
        called.append(True)
        raise AssertionError("must not run")

    assert main([], runner=runner) == 2
    assert not called
    assert "never-capture" in capsys.readouterr().err


@pytest.mark.safety
def test_inv9_error_record_has_type_and_code_but_no_message(capsys: pytest.CaptureFixture[str]) -> None:
    def runner(seconds: float, **kwargs: Any) -> SpikeReport:
        raise RuntimeError(r"failed for C:\Users\someone\secret.txt")

    assert main(["--unmasked-ok"], runner=runner) == 1
    out = capsys.readouterr().out
    record = json.loads(out.splitlines()[-1])
    assert record == {"event": "error", "type": "RuntimeError", "code": None}
    assert "someone" not in out


def test_out_file_receives_the_same_lines_as_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def runner(seconds: float, **kwargs: Any) -> SpikeReport:
        return run_spike(
            seconds,
            make_capture=lambda interval, monitor: FakeCapture(),
            clock=FakeClock().monotonic,
            cpu_clock=FakeClock().process_time,
            sleep=lambda _: None,
            cpu_count=4,
            interval_ms=100,
            on_sample=kwargs["on_sample"],
        )

    target = tmp_path / "spike.jsonl"
    assert main(["--seconds", "0", "--unmasked-ok", "--out", str(target)], runner=runner) == 0
    assert target.read_text(encoding="utf-8").splitlines() == capsys.readouterr().out.splitlines()


def test_unwritable_out_path_exits_2_before_capturing(tmp_path: Path) -> None:
    def runner(seconds: float, **kwargs: Any) -> SpikeReport:
        raise AssertionError("must not run")

    missing_dir = tmp_path / "no-such-dir" / "spike.jsonl"
    assert main(["--unmasked-ok", "--out", str(missing_dir)], runner=runner) == 2


@pytest.mark.desktop
@pytest.mark.skipif(
    not os.environ.get("UPDRAFT_DESKTOP"), reason="needs an interactive desktop; set UPDRAFT_DESKTOP=1"
)
def test_real_capture_runs_for_three_seconds() -> None:
    report = run_spike(3, interval_ms=100)
    assert report.duration_s >= 2.5
    assert report.mean_machine_cpu_pct >= 0
