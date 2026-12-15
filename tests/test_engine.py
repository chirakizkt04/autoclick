"""Unit tests for autoclicker.engine using a mock InputBackend."""

from __future__ import annotations

import random
import threading
import time
import unittest
from dataclasses import dataclass
from typing import Any

from autoclicker.engine import EngineProgress, EngineState, ExecutionEngine
from autoclicker.models import ActionType, ClickStep, LoopConfig


@dataclass
class RecordedCall:
    method: str
    args: dict[str, Any]
    timestamp: float


class MockInputBackend:
    """Thread-safe mock backend recording all dispatched input actions."""

    def __init__(self, raise_on_click: bool = False) -> None:
        self.calls: list[RecordedCall] = []
        self.lock = threading.Lock()
        self.raise_on_click = raise_on_click

    def click_mouse(
        self,
        x: int,
        y: int,
        button: str = "left",
        double: bool = False,
        hold_ms: int = 0,
        stop_event: threading.Event | None = None,
    ) -> None:
        with self.lock:
            self.calls.append(
                RecordedCall(
                    method="click_mouse",
                    args={"x": x, "y": y, "button": button, "double": double, "hold_ms": hold_ms},
                    timestamp=time.perf_counter(),
                )
            )
        if self.raise_on_click:
            raise RuntimeError("Simulated backend failure")
        if hold_ms > 0 and stop_event is not None:
            stop_event.wait(hold_ms / 1000.0)

    def press_key_combo(self, combo: str) -> None:
        with self.lock:
            self.calls.append(
                RecordedCall(
                    method="press_key_combo",
                    args={"combo": combo},
                    timestamp=time.perf_counter(),
                )
            )

    def type_text(self, text: str, char_delay_ms: int = 5, stop_event: threading.Event | None = None) -> None:
        with self.lock:
            self.calls.append(
                RecordedCall(
                    method="type_text",
                    args={"text": text},
                    timestamp=time.perf_counter(),
                )
            )

    def get_cursor_pos(self) -> tuple[int, int]:
        return (0, 0)


class TestExecutionEngine(unittest.TestCase):
    """Tests for ExecutionEngine scheduling, state transitions, jitter, and stop latency."""

    def _run_and_wait(
        self,
        engine: ExecutionEngine,
        steps: list[ClickStep],
        loop_config: LoopConfig,
        timeout: float = 5.0,
    ) -> tuple[threading.Event, list[tuple[int, str]]]:
        done_event = threading.Event()
        finished_results: list[tuple[int, str]] = []

        def on_finished(loops: int, reason: str) -> None:
            finished_results.append((loops, reason))
            done_event.set()

        engine._on_finished = on_finished  # fallback if caller passed none
        started = engine.start(steps, loop_config)
        self.assertTrue(started)
        self.assertTrue(done_event.wait(timeout), "Engine did not finish within timeout")
        return done_event, finished_results

    def test_start_rejects_no_enabled_steps(self) -> None:
        backend = MockInputBackend()
        engine = ExecutionEngine(backend=backend)
        disabled = [ClickStep(action=ActionType.LEFT_CLICK, enabled=False)]
        self.assertFalse(engine.start(disabled, LoopConfig()))
        self.assertFalse(engine.start([], LoopConfig()))
        self.assertEqual(engine.state, EngineState.IDLE)

    def test_multi_step_order_disabled_skip_repeat_and_action_dispatch(self) -> None:
        backend = MockInputBackend()
        done_event = threading.Event()
        finished: list[tuple[int, str]] = []

        engine = ExecutionEngine(
            backend=backend,
            on_finished=lambda loops, reason: (finished.append((loops, reason)), done_event.set()),
            rng=random.Random(42),
        )

        steps = [
            ClickStep(action=ActionType.LEFT_CLICK, x=10, y=20, delay_ms=0, repeat_count=2),
            ClickStep(action=ActionType.RIGHT_CLICK, x=99, y=99, enabled=False, delay_ms=0),
            ClickStep(action=ActionType.HOLD_LEFT, x=30, y=40, hold_ms=10, delay_ms=0),
            ClickStep(action=ActionType.KEY_PRESS, key_value="Ctrl+C", delay_ms=0),
            ClickStep(action=ActionType.TYPE_TEXT, key_value="Hello", delay_ms=0),
            ClickStep(action=ActionType.WAIT, delay_ms=10),
            ClickStep(action=ActionType.DOUBLE_CLICK, x=50, y=60, delay_ms=0),
            ClickStep(action=ActionType.MIDDLE_CLICK, x=70, y=80, delay_ms=0),
        ]
        loop_cfg = LoopConfig(loop_count=2, loop_delay_ms=0, start_delay_s=0.0)
        self.assertTrue(engine.start(steps, loop_cfg))
        self.assertTrue(done_event.wait(5.0))

        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0][0], 2)
        self.assertEqual(engine.state, EngineState.IDLE)

        # Per loop: 2 left + 1 hold + 1 key + 1 type + 1 double + 1 middle = 7 backend calls -> 14 total
        self.assertEqual(len(backend.calls), 14)
        first_loop_methods = [c.method for c in backend.calls[:7]]
        self.assertEqual(
            first_loop_methods,
            [
                "click_mouse",
                "click_mouse",
                "click_mouse",
                "press_key_combo",
                "type_text",
                "click_mouse",
                "click_mouse",
            ],
        )
        self.assertEqual(backend.calls[0].args["x"], 10)
        self.assertEqual(backend.calls[1].args["x"], 10)
        self.assertEqual(backend.calls[2].args["hold_ms"], 10)
        self.assertEqual(backend.calls[3].args["combo"], "Ctrl+C")
        self.assertEqual(backend.calls[4].args["text"], "Hello")
        self.assertTrue(backend.calls[5].args["double"])
        self.assertEqual(backend.calls[6].args["button"], "middle")

    def test_infinite_loop_and_pause_resume_and_stop(self) -> None:
        backend = MockInputBackend()
        done_event = threading.Event()
        finished: list[tuple[int, str]] = []
        engine = ExecutionEngine(
            backend=backend,
            on_finished=lambda loops, reason: (finished.append((loops, reason)), done_event.set()),
        )

        steps = [ClickStep(action=ActionType.LEFT_CLICK, x=1, y=2, delay_ms=20)]
        loop_cfg = LoopConfig(loop_count=0, loop_delay_ms=10, start_delay_s=0.0)
        self.assertTrue(engine.start(steps, loop_cfg))

        # Wait for at least 2 clicks
        deadline = time.perf_counter() + 2.0
        while len(backend.calls) < 2 and time.perf_counter() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(len(backend.calls), 2)

        # Pause and verify clicks stop accumulating
        engine.pause()
        time.sleep(0.06)
        self.assertTrue(engine.is_paused)
        count_while_paused = len(backend.calls)
        time.sleep(0.12)
        self.assertEqual(len(backend.calls), count_while_paused)

        # Resume and verify clicks resume
        engine.resume()
        time.sleep(0.1)
        self.assertFalse(engine.is_paused)
        self.assertGreater(len(backend.calls), count_while_paused)

        engine.stop(emergency=False)
        self.assertTrue(done_event.wait(2.0))
        self.assertEqual(len(finished), 1)
        self.assertEqual(engine.state, EngineState.IDLE)

    def test_emergency_stop_latency_during_long_wait(self) -> None:
        backend = MockInputBackend()
        done_event = threading.Event()
        finished: list[tuple[int, str]] = []
        engine = ExecutionEngine(
            backend=backend,
            on_finished=lambda loops, reason: (finished.append((loops, reason)), done_event.set()),
        )

        steps = [ClickStep(action=ActionType.WAIT, delay_ms=5000)]
        loop_cfg = LoopConfig(loop_count=1, loop_delay_ms=0, start_delay_s=0.0)
        self.assertTrue(engine.start(steps, loop_cfg))
        time.sleep(0.08)

        t0 = time.perf_counter()
        engine.stop(emergency=True)
        self.assertTrue(done_event.wait(1.0))
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.3)
        self.assertEqual(len(finished), 1)
        self.assertEqual(engine.state, EngineState.IDLE)

    def test_jitter_helpers_and_bounds(self) -> None:
        rng = random.Random(123)
        for _ in range(200):
            d = ExecutionEngine.compute_delay_ms(500, 120, rng)
            self.assertTrue(380 <= d <= 620)
            d_clamped = ExecutionEngine.compute_delay_ms(50, 200, rng)
            self.assertTrue(0 <= d_clamped <= 250)

            px, py = ExecutionEngine.compute_point(100, 200, 15, rng)
            self.assertTrue(85 <= px <= 115)
            self.assertTrue(185 <= py <= 215)

        backend = MockInputBackend()
        done_event = threading.Event()
        engine = ExecutionEngine(
            backend=backend,
            on_finished=lambda _l, _r: done_event.set(),
            rng=random.Random(7),
        )
        steps = [ClickStep(action=ActionType.LEFT_CLICK, x=500, y=500, pos_jitter_px=10, delay_ms=0, repeat_count=20)]
        engine.start(steps, LoopConfig(loop_count=1, loop_delay_ms=0, start_delay_s=0.0))
        self.assertTrue(done_event.wait(2.0))
        xs = [c.args["x"] for c in backend.calls]
        ys = [c.args["y"] for c in backend.calls]
        self.assertTrue(all(490 <= x <= 510 for x in xs))
        self.assertTrue(all(490 <= y <= 510 for y in ys))
        self.assertGreater(len(set(xs)), 1)

    def test_run_single_step_and_on_finished_on_error(self) -> None:
        backend = MockInputBackend()
        logs: list[str] = []
        engine = ExecutionEngine(
            backend=backend,
            on_log=lambda msg: logs.append(msg),
        )
        step = ClickStep(action=ActionType.RIGHT_CLICK, x=111, y=222, delay_ms=0)
        engine.run_single_step(step)
        deadline = time.perf_counter() + 2.0
        while len(backend.calls) < 1 and time.perf_counter() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(backend.calls[0].args["button"], "right")
        self.assertEqual(backend.calls[0].args["x"], 111)
        self.assertEqual(backend.calls[0].args["y"], 222)
        if engine._single_thread is not None:
            engine._single_thread.join(timeout=1.0)
        self.assertTrue(any("ทดสอบ" in m for m in logs))

        # Even if backend raises, on_finished MUST still be called and state returns to IDLE
        failing_backend = MockInputBackend(raise_on_click=True)
        err_done = threading.Event()
        err_finished: list[tuple[int, str]] = []
        err_engine = ExecutionEngine(
            backend=failing_backend,
            on_finished=lambda loops, reason: (err_finished.append((loops, reason)), err_done.set()),
        )
        err_engine.start(
            [ClickStep(action=ActionType.LEFT_CLICK, x=10, y=10, delay_ms=0)],
            LoopConfig(loop_count=1, loop_delay_ms=0, start_delay_s=0.0),
        )
        self.assertTrue(err_done.wait(2.0))
        self.assertEqual(len(err_finished), 1)
        self.assertEqual(err_engine.state, EngineState.IDLE)


if __name__ == "__main__":
    unittest.main()
