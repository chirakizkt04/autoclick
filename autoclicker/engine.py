"""Thread-safe automation execution engine with pause and emergency stop."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import random
import threading
import time
from typing import Any, Callable

from autoclicker.models import ActionType, ClickStep, LoopConfig


class EngineState(str, Enum):
    """Lifecycle states of ExecutionEngine."""

    IDLE = "idle"
    COUNTDOWN = "countdown"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"


@dataclass
class EngineProgress:
    """Snapshot of current execution progress emitted to UI observers."""

    state: EngineState
    current_loop: int = 0
    total_loops: int = 0
    step_index: int = -1
    step_id: str = ""
    step_repeat: int = 0
    step_repeat_total: int = 0
    countdown_remaining: float = 0.0
    elapsed_s: float = 0.0
    message: str = ""


class ExecutionEngine:
    """Runs step sequences in a background thread with interruptible timing."""

    _WAIT_SLICE_S: float = 0.03

    def __init__(
        self,
        backend: Any | None = None,
        on_progress: Callable[[EngineProgress], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        on_finished: Callable[[int, str], None] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        """Initialize the execution engine with optional backend and callbacks."""
        self._backend = backend
        self._on_progress = on_progress
        self._on_log = on_log
        self._on_finished = on_finished
        self._rng = rng if rng is not None else random.Random()

        self._lock = threading.RLock()
        self._state: EngineState = EngineState.IDLE
        self._pre_pause_state: EngineState = EngineState.RUNNING
        self._stop_event = threading.Event()
        self._pause_gate = threading.Event()
        self._pause_gate.set()
        self._worker: threading.Thread | None = None
        self._single_thread: threading.Thread | None = None
        self._emergency_requested: bool = False
        self._run_started_at: float = 0.0
        self._last_progress = EngineProgress(state=EngineState.IDLE)

    @property
    def state(self) -> EngineState:
        """Return the current engine state."""
        with self._lock:
            return self._state

    @property
    def is_running(self) -> bool:
        """Return True while engine is counting down, running, paused, or stopping."""
        with self._lock:
            return self._state in {
                EngineState.COUNTDOWN,
                EngineState.RUNNING,
                EngineState.PAUSED,
                EngineState.STOPPING,
            }

    @property
    def is_paused(self) -> bool:
        """Return True when execution is currently paused."""
        with self._lock:
            return self._state == EngineState.PAUSED

    @staticmethod
    def compute_delay_ms(base_ms: int, jitter_ms: int, rng: random.Random) -> int:
        """Compute a randomized delay in ms clamped to >= 0."""
        base = max(0, int(base_ms))
        jitter = max(0, int(jitter_ms))
        if jitter == 0:
            return base
        return max(0, base + rng.randint(-jitter, jitter))

    @staticmethod
    def compute_point(
        x: int,
        y: int,
        pos_jitter_px: int,
        rng: random.Random,
    ) -> tuple[int, int]:
        """Compute a randomized (x, y) coordinate within +/- pos_jitter_px."""
        jitter = max(0, int(pos_jitter_px))
        if jitter == 0:
            return (int(x), int(y))
        return (
            int(x) + rng.randint(-jitter, jitter),
            int(y) + rng.randint(-jitter, jitter),
        )

    def set_backend(self, backend: Any | None) -> None:
        """Swap the active input backend while the engine is idle."""
        with self._lock:
            if self.is_running:
                raise RuntimeError("ไม่สามารถเปลี่ยนโหมดการทำงานขณะกำลังรันอยู่ได้")
            self._backend = backend

    def _get_backend(self) -> Any:
        """Return injected backend or lazily instantiate Win32InputBackend."""
        if self._backend is None:
            from autoclicker.win32_input import Win32InputBackend

            self._backend = Win32InputBackend()
        return self._backend

    def _emit_log(self, message: str) -> None:
        """Invoke on_log callback safely."""
        if self._on_log is not None:
            try:
                self._on_log(message)
            except Exception:
                pass

    def _emit_progress(self, progress: EngineProgress) -> None:
        """Store last progress and invoke on_progress callback safely."""
        with self._lock:
            self._last_progress = progress
        if self._on_progress is not None:
            try:
                self._on_progress(progress)
            except Exception:
                pass

    def _elapsed_s(self) -> float:
        """Return elapsed seconds since the current run started."""
        if self._run_started_at <= 0.0:
            return 0.0
        return max(0.0, time.monotonic() - self._run_started_at)

    def start(self, steps: list[ClickStep], loop_config: LoopConfig) -> bool:
        """Snapshot steps/config and start execution in a daemon thread."""
        with self._lock:
            if self.is_running:
                return False

            snap_steps = [ClickStep.from_dict(step.to_dict()) for step in steps]
            if not any(step.enabled for step in snap_steps):
                return False

            snap_loop = LoopConfig.from_dict(loop_config.to_dict())

            self._stop_event.clear()
            self._pause_gate.set()
            self._emergency_requested = False
            self._run_started_at = time.monotonic()

            initial_state = (
                EngineState.COUNTDOWN
                if snap_loop.start_delay_s > 0.0
                else EngineState.RUNNING
            )
            self._state = initial_state
            self._pre_pause_state = initial_state

            self._worker = threading.Thread(
                target=self._run_loop,
                args=(snap_steps, snap_loop),
                name="ExecutionEngineWorker",
                daemon=True,
            )
            self._worker.start()
            return True

    def pause(self) -> None:
        """Pause active execution or countdown."""
        progress: EngineProgress | None = None
        with self._lock:
            if self._state not in {EngineState.COUNTDOWN, EngineState.RUNNING}:
                return
            self._pre_pause_state = self._state
            self._pause_gate.clear()
            self._state = EngineState.PAUSED
            prev = self._last_progress
            progress = EngineProgress(
                state=EngineState.PAUSED,
                current_loop=prev.current_loop,
                total_loops=prev.total_loops,
                step_index=prev.step_index,
                step_id=prev.step_id,
                step_repeat=prev.step_repeat,
                step_repeat_total=prev.step_repeat_total,
                countdown_remaining=prev.countdown_remaining,
                elapsed_s=self._elapsed_s(),
                message="พักการทำงานชั่วคราว",
            )
        self._emit_log("พักการทำงานชั่วคราว")
        if progress is not None:
            self._emit_progress(progress)

    def resume(self) -> None:
        """Resume a paused execution."""
        progress: EngineProgress | None = None
        with self._lock:
            if self._state != EngineState.PAUSED:
                return
            restored_state = (
                self._pre_pause_state
                if self._pre_pause_state in {EngineState.COUNTDOWN, EngineState.RUNNING}
                else EngineState.RUNNING
            )
            self._state = restored_state
            self._pause_gate.set()
            prev = self._last_progress
            progress = EngineProgress(
                state=restored_state,
                current_loop=prev.current_loop,
                total_loops=prev.total_loops,
                step_index=prev.step_index,
                step_id=prev.step_id,
                step_repeat=prev.step_repeat,
                step_repeat_total=prev.step_repeat_total,
                countdown_remaining=prev.countdown_remaining,
                elapsed_s=self._elapsed_s(),
                message="กลับมาทำงานต่อ",
            )
        self._emit_log("กลับมาทำงานต่อ")
        if progress is not None:
            self._emit_progress(progress)

    def toggle_pause(self) -> None:
        """Toggle between paused and active states."""
        with self._lock:
            if self._state == EngineState.PAUSED:
                self.resume()
            elif self._state in {EngineState.COUNTDOWN, EngineState.RUNNING}:
                self.pause()

    def stop(self, emergency: bool = False) -> None:
        """Request stop (normal or emergency) and unblock any waits immediately."""
        progress: EngineProgress | None = None
        with self._lock:
            if not self.is_running:
                return
            if emergency:
                self._emergency_requested = True
            if self._state != EngineState.STOPPING:
                self._state = EngineState.STOPPING
            self._stop_event.set()
            self._pause_gate.set()
            prev = self._last_progress
            msg = "กำลังหยุดฉุกเฉิน..." if emergency else "กำลังหยุดการทำงาน..."
            progress = EngineProgress(
                state=EngineState.STOPPING,
                current_loop=prev.current_loop,
                total_loops=prev.total_loops,
                step_index=prev.step_index,
                step_id=prev.step_id,
                step_repeat=prev.step_repeat,
                step_repeat_total=prev.step_repeat_total,
                countdown_remaining=0.0,
                elapsed_s=self._elapsed_s(),
                message=msg,
            )
        if progress is not None:
            self._emit_progress(progress)

    def run_single_step(self, step: ClickStep) -> None:
        """Execute a single step once in a daemon thread for testing."""
        snap = ClickStep.from_dict(step.to_dict())

        def _worker() -> None:
            try:
                backend = self._get_backend()
                self._emit_log(f"ทดสอบขั้น: {snap.summary_th()}")
                local_stop = threading.Event()
                self._execute_action(backend, snap, local_stop)
                self._emit_log(f"ทดสอบขั้นสำเร็จ: {snap.summary_th()}")
            except Exception as exc:
                self._emit_log(f"ทดสอบขั้นล้มเหลว: {exc}")

        self._single_thread = threading.Thread(
            target=_worker,
            name="ExecutionEngineSingleStep",
            daemon=True,
        )
        self._single_thread.start()

    def _wait_if_paused(self) -> bool:
        """Block while paused; return False if stop was requested."""
        while not self._pause_gate.is_set():
            if self._stop_event.is_set():
                return False
            self._pause_gate.wait(timeout=self._WAIT_SLICE_S)
        return not self._stop_event.is_set()

    def _wait_interruptible(
        self,
        duration_s: float,
        on_tick: Callable[[float], None] | None = None,
    ) -> bool:
        """Wait for duration_s in small slices, respecting pause and stop."""
        remaining = max(0.0, float(duration_s))
        if remaining == 0.0:
            return self._wait_if_paused()

        last_tick_at = 0.0
        while remaining > 0.0:
            if not self._wait_if_paused():
                return False

            slice_s = min(self._WAIT_SLICE_S, remaining)
            t0 = time.monotonic()
            if self._stop_event.wait(timeout=slice_s):
                return False
            elapsed_slice = time.monotonic() - t0
            remaining = max(0.0, remaining - elapsed_slice)

            if on_tick is not None:
                now = time.monotonic()
                if remaining <= 0.0 or (now - last_tick_at) >= 0.1:
                    last_tick_at = now
                    on_tick(remaining)

        return not self._stop_event.is_set()

    def _execute_action(
        self,
        backend: Any,
        step: ClickStep,
        stop_event: threading.Event,
    ) -> None:
        """Dispatch a single step's action to the input backend."""
        action = step.action
        if action == ActionType.WAIT:
            return

        if action.is_mouse:
            px, py = self.compute_point(step.x, step.y, step.pos_jitter_px, self._rng)
            if action == ActionType.LEFT_CLICK:
                backend.click_mouse(
                    px, py, button="left", double=False, hold_ms=0, stop_event=stop_event
                )
            elif action == ActionType.RIGHT_CLICK:
                backend.click_mouse(
                    px, py, button="right", double=False, hold_ms=0, stop_event=stop_event
                )
            elif action == ActionType.MIDDLE_CLICK:
                backend.click_mouse(
                    px, py, button="middle", double=False, hold_ms=0, stop_event=stop_event
                )
            elif action == ActionType.DOUBLE_CLICK:
                backend.click_mouse(
                    px, py, button="left", double=True, hold_ms=0, stop_event=stop_event
                )
            elif action == ActionType.HOLD_LEFT:
                backend.click_mouse(
                    px,
                    py,
                    button="left",
                    double=False,
                    hold_ms=step.hold_ms,
                    stop_event=stop_event,
                )
            return

        if action == ActionType.KEY_PRESS:
            combo = step.key_value.strip()
            if combo:
                backend.press_key_combo(combo)
            return

        if action == ActionType.TYPE_TEXT:
            if step.key_value:
                backend.type_text(step.key_value, stop_event=stop_event)

    def _run_loop(self, steps: list[ClickStep], loop_config: LoopConfig) -> None:
        """Main worker loop executing countdown, loops, steps, and cleanup."""
        completed_loops = 0
        total_loops = loop_config.loop_count
        reason_th = "ทำงานครบตามจำนวนรอบที่กำหนด"

        try:
            backend = self._get_backend()

            if loop_config.start_delay_s > 0.0:
                self._emit_log(f"นับถอยหลังก่อนเริ่ม {loop_config.start_delay_s:.1f} วินาที")
                self._emit_progress(
                    EngineProgress(
                        state=EngineState.COUNTDOWN,
                        current_loop=0,
                        total_loops=total_loops,
                        countdown_remaining=loop_config.start_delay_s,
                        elapsed_s=self._elapsed_s(),
                        message=f"เริ่มใน {loop_config.start_delay_s:.1f} วินาที",
                    )
                )

                def _countdown_tick(rem: float) -> None:
                    cur_state = self.state
                    if cur_state == EngineState.STOPPING:
                        return
                    self._emit_progress(
                        EngineProgress(
                            state=cur_state,
                            current_loop=0,
                            total_loops=total_loops,
                            countdown_remaining=rem,
                            elapsed_s=self._elapsed_s(),
                            message=f"เริ่มใน {rem:.1f} วินาที",
                        )
                    )

                if not self._wait_interruptible(loop_config.start_delay_s, on_tick=_countdown_tick):
                    reason_th = (
                        "หยุดฉุกเฉินโดยผู้ใช้"
                        if self._emergency_requested
                        else "หยุดการทำงานโดยผู้ใช้"
                    )
                    return

            with self._lock:
                if self._stop_event.is_set():
                    reason_th = (
                        "หยุดฉุกเฉินโดยผู้ใช้"
                        if self._emergency_requested
                        else "หยุดการทำงานโดยผู้ใช้"
                    )
                    return
                self._state = EngineState.RUNNING
                self._pre_pause_state = EngineState.RUNNING

            self._emit_log("เริ่มการทำงานอัตโนมัติ")
            loop_num = 0
            while total_loops == 0 or loop_num < total_loops:
                if not self._wait_if_paused():
                    break
                loop_num += 1

                for step_index, step in enumerate(steps):
                    if not step.enabled:
                        continue
                    if not self._wait_if_paused():
                        break

                    repeat_total = max(1, step.repeat_count)
                    for rep in range(1, repeat_total + 1):
                        if not self._wait_if_paused():
                            break

                        if self.state == EngineState.RUNNING:
                            self._emit_progress(
                                EngineProgress(
                                    state=EngineState.RUNNING,
                                    current_loop=loop_num,
                                    total_loops=total_loops,
                                    step_index=step_index,
                                    step_id=step.id,
                                    step_repeat=rep,
                                    step_repeat_total=repeat_total,
                                    elapsed_s=self._elapsed_s(),
                                    message=step.summary_th(),
                                )
                            )

                        self._execute_action(backend, step, self._stop_event)
                        if self._stop_event.is_set():
                            break

                        delay_ms = self.compute_delay_ms(
                            step.delay_ms, step.jitter_ms, self._rng
                        )
                        if delay_ms > 0:
                            if not self._wait_interruptible(delay_ms / 1000.0):
                                break

                    if self._stop_event.is_set():
                        break

                if self._stop_event.is_set():
                    break

                completed_loops = loop_num

                if total_loops == 0 or loop_num < total_loops:
                    loop_delay_ms = self.compute_delay_ms(
                        loop_config.loop_delay_ms,
                        loop_config.loop_jitter_ms,
                        self._rng,
                    )
                    if loop_delay_ms > 0:
                        if not self._wait_interruptible(loop_delay_ms / 1000.0):
                            break

            if self._stop_event.is_set():
                reason_th = (
                    "หยุดฉุกเฉินโดยผู้ใช้"
                    if self._emergency_requested
                    else "หยุดการทำงานโดยผู้ใช้"
                )
        except Exception as exc:
            reason_th = f"เกิดข้อผิดพลาด: {exc}"
            self._emit_log(reason_th)
        finally:
            elapsed = self._elapsed_s()
            with self._lock:
                self._state = EngineState.IDLE
                self._pause_gate.set()
                self._stop_event.clear()

            self._emit_log(f"สิ้นสุดการทำงาน: {reason_th} (ครบ {completed_loops} รอบ)")
            self._emit_progress(
                EngineProgress(
                    state=EngineState.IDLE,
                    current_loop=completed_loops,
                    total_loops=total_loops,
                    step_index=-1,
                    step_id="",
                    elapsed_s=elapsed,
                    message=reason_th,
                )
            )
            if self._on_finished is not None:
                try:
                    self._on_finished(completed_loops, reason_th)
                except Exception:
                    pass
