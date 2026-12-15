"""Unit and integration tests for autoclicker.cdp_client."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest
from typing import Any
from unittest.mock import patch

from autoclicker import cdp_client
from autoclicker.cdp_client import (
    CDPClient,
    CDPInputBackend,
    CDPTarget,
    SimpleWebSocket,
    launch_debug_browser,
    list_cdp_targets,
)
from autoclicker.engine import ExecutionEngine
from autoclicker.models import ActionType, ClickStep, LoopConfig

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _encode_server_ws_frame(opcode: int, payload: bytes) -> bytes:
    """Encode an unmasked server-to-client RFC 6455 frame."""
    first = 0x80 | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", first, length)
    elif length <= 0xFFFF:
        header = struct.pack("!BBH", first, 126, length)
    else:
        header = struct.pack("!BBQ", first, 127, length)
    return header + payload


def _read_exact(sock: socket.socket, buf: bytearray, n: int) -> bytes:
    """Read exactly n bytes from buffer/socket."""
    while len(buf) < n:
        chunk = sock.recv(max(4096, n - len(buf)))
        if not chunk:
            raise EOFError("Client closed")
        buf.extend(chunk)
    out = bytes(buf[:n])
    del buf[:n]
    return out


class _MockCDPServer:
    """Pure-stdlib mock HTTP (/json/list) + RFC 6455 WebSocket CDP server."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port: int = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self.commands: list[dict[str, Any]] = []
        self.pongs_received: list[bytes] = []
        self._lock = threading.Lock()
        self._client_socks: list[socket.socket] = []
        self.picker_state: dict[str, Any] = {
            "status": "done",
            "points": [[120, 240], [340, 480]],
        }
        self.viewport_info: dict[str, Any] = {
            "width": 1280,
            "height": 720,
            "dpr": 1.25,
            "url": "https://example.test/app",
            "title": "หน้าทดสอบระบบ",
        }
        self.dom_down_result: dict[str, Any] = {"ok": True, "tag": "BUTTON"}
        self.dom_up_result: dict[str, Any] = {"ok": True, "tag": "BUTTON"}
        self.send_initial_ping = False
        self.hang_input_events = False
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/devtools/page/1"

    def _accept_loop(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self._client_socks.append(conn)
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        buf = bytearray()
        try:
            conn.settimeout(5.0)
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf.extend(chunk)
            sep = buf.index(b"\r\n\r\n") + 4
            raw_hdr = bytes(buf[:sep]).decode("latin-1")
            del buf[:sep]

            lines = raw_hdr.split("\r\n")
            req_line = lines[0] if lines else ""
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if req_line.startswith("GET /json/list"):
                targets = [
                    {
                        "id": "page-1",
                        "type": "page",
                        "title": "หน้าทดสอบระบบ",
                        "url": "https://example.test/app",
                        "webSocketDebuggerUrl": self.ws_url,
                    },
                    {
                        "id": "bg-1",
                        "type": "background_page",
                        "title": "Extension BG",
                        "url": "chrome-extension://abc/bg.html",
                        "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/page/bg",
                    },
                ]
                body = json.dumps(targets).encode("utf-8")
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii") + body
                conn.sendall(resp)
                return

            if req_line.startswith("GET /devtools/page/") and headers.get("upgrade", "").lower() == "websocket":
                sec_key = headers.get("sec-websocket-key", "")
                accept = base64.b64encode(
                    hashlib.sha1((sec_key + _WS_GUID).encode("ascii")).digest()
                ).decode("ascii")
                handshake = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
                conn.sendall(handshake)

                if self.send_initial_ping:
                    conn.sendall(_encode_server_ws_frame(0x9, b"ping-check"))

                conn.settimeout(None)
                while not self._stop.is_set():
                    head = _read_exact(conn, buf, 2)
                    b1, b2 = head[0], head[1]
                    opcode = b1 & 0x0F
                    masked = bool(b2 & 0x80)
                    length = b2 & 0x7F
                    if length == 126:
                        length = struct.unpack("!H", _read_exact(conn, buf, 2))[0]
                    elif length == 127:
                        length = struct.unpack("!Q", _read_exact(conn, buf, 8))[0]
                    mask = _read_exact(conn, buf, 4) if masked else b""
                    payload = _read_exact(conn, buf, length)
                    if masked:
                        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

                    if opcode == 0x8:
                        break
                    if opcode == 0xA:
                        with self._lock:
                            self.pongs_received.append(payload)
                        continue
                    if opcode == 0x9:
                        conn.sendall(_encode_server_ws_frame(0xA, payload))
                        continue
                    if opcode == 0x1:
                        cmd = json.loads(payload.decode("utf-8"))
                        with self._lock:
                            self.commands.append(cmd)
                        # Send an unsolicited CDP event before the reply to test correlation
                        event_frame = json.dumps(
                            {"method": "Page.frameNavigated", "params": {"padding": "x" * 160}}
                        ).encode("utf-8")
                        conn.sendall(_encode_server_ws_frame(0x1, event_frame))

                        result: dict[str, Any] = {}
                        method = cmd.get("method", "")
                        if self.hang_input_events and method.startswith("Input."):
                            continue
                        params = cmd.get("params", {}) or {}
                        if method == "Runtime.evaluate":
                            expr = str(params.get("expression", ""))
                            if expr.startswith("window.__ac_picker_state"):
                                result = {
                                    "result": {
                                        "type": "object",
                                        "value": self.picker_state,
                                    }
                                }
                            elif "devicePixelRatio" in expr and "innerWidth" in expr:
                                result = {
                                    "result": {
                                        "type": "object",
                                        "value": self.viewport_info,
                                    }
                                }
                            elif "const ctx = window.__ac_dom_last_target" in expr:
                                result = {
                                    "result": {
                                        "type": "object",
                                        "value": self.dom_up_result,
                                    }
                                }
                            elif "window.__ac_dom_last_target =" in expr:
                                result = {
                                    "result": {
                                        "type": "object",
                                        "value": self.dom_down_result,
                                    }
                                }
                            else:
                                result = {"result": {"type": "boolean", "value": True}}

                        reply = json.dumps({"id": cmd["id"], "result": result}).encode("utf-8")
                        conn.sendall(_encode_server_ws_frame(0x1, reply))
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except Exception:
            pass
        with self._lock:
            socks = list(self._client_socks)
            self._client_socks.clear()
        for s in socks:
            try:
                s.close()
            except Exception:
                pass


class TestCDPClientAndBackend(unittest.TestCase):
    """Tests for CDP target discovery, RFC 6455 WebSocket, CDPClient, and CDPInputBackend."""

    def setUp(self) -> None:
        self.server = _MockCDPServer()

    def tearDown(self) -> None:
        self.server.close()

    def test_list_cdp_targets_filters_page_targets(self) -> None:
        targets = list_cdp_targets(port=self.server.port)
        self.assertEqual(len(targets), 1)
        self.assertIsInstance(targets[0], CDPTarget)
        self.assertEqual(targets[0].title, "หน้าทดสอบระบบ")
        self.assertEqual(targets[0].ws_url, self.server.ws_url)
        self.assertIn("หน้าทดสอบระบบ", targets[0].display_label())

    def test_websocket_ping_pong_and_event_correlation(self) -> None:
        self.server.send_initial_ping = True
        client = CDPClient(self.server.ws_url)
        try:
            res = client.send_command("Runtime.evaluate", {"expression": "1+1"})
            self.assertEqual(res.get("result", {}).get("value"), True)
            deadline = time.monotonic() + 1.0
            while not self.server.pongs_received and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(self.server.pongs_received, [b"ping-check"])
        finally:
            client.close()

    def test_cdp_input_backend_mouse_keyboard_and_unicode(self) -> None:
        backend = CDPInputBackend()
        backend.connect(self.server.ws_url, title="Test Tab", url="https://example.test")
        self.assertTrue(backend.is_connected)
        self.assertEqual(backend.get_cursor_pos(), (0, 0))

        try:
            # Double click
            backend.click_mouse(150, 220, button="left", double=True)
            # Hold with early stop
            stop_ev = threading.Event()
            threading.Timer(0.05, stop_ev.set).start()
            t0 = time.monotonic()
            backend.click_mouse(10, 20, button="right", hold_ms=3000, stop_event=stop_ev)
            self.assertLess(time.monotonic() - t0, 0.5)

            # Key combo
            backend.press_key_combo("ctrl+c")
            with self.assertRaises(ValueError):
                backend.press_key_combo("not_a_real_key_name")

            # Unicode / Thai text + newline
            backend.type_text("กข\nA", char_delay_ms=0)

            methods = [c["method"] for c in self.server.commands]
            self.assertIn("Input.dispatchMouseEvent", methods)
            self.assertIn("Input.dispatchKeyEvent", methods)
            self.assertIn("Input.insertText", methods)

            inserted = "".join(
                c["params"]["text"]
                for c in self.server.commands
                if c["method"] == "Input.insertText"
            )
            self.assertEqual(inserted, "กขA")

            double_clicks = [
                c["params"]
                for c in self.server.commands
                if c["method"] == "Input.dispatchMouseEvent"
                and c["params"].get("clickCount") == 2
            ]
            self.assertEqual(len(double_clicks), 2)  # press + release for clickCount=2
        finally:
            backend.disconnect()
            self.assertFalse(backend.is_connected)

    def test_in_page_picker_and_pins(self) -> None:
        backend = CDPInputBackend()
        backend.connect(self.server.ws_url, title="Tab", url="https://example.test")
        try:
            backend.start_in_page_picker(mode="multi", existing_points=[(10, 20)])
            state = backend.poll_in_page_picker()
            self.assertIsNotNone(state)
            self.assertEqual(state["status"], "done")
            self.assertEqual(state["points"], [[120, 240], [340, 480]])
            backend.cancel_in_page_picker()

            steps = [
                ClickStep(name="s1", action=ActionType.LEFT_CLICK, x=50, y=60, enabled=True),
                ClickStep(name="s2", action=ActionType.WAIT, enabled=True),
            ]
            backend.update_in_page_pins(steps, active_index=0)
            backend.clear_in_page_pins()

            evals = [
                c["params"]["expression"]
                for c in self.server.commands
                if c["method"] == "Runtime.evaluate"
            ]
            self.assertTrue(any("__ac_web_picker" in e for e in evals))
            self.assertTrue(any("__ac_web_pins" in e for e in evals))
        finally:
            backend.disconnect()

    def test_execution_engine_with_cdp_backend(self) -> None:
        backend = CDPInputBackend()
        backend.connect(self.server.ws_url, title="Game", url="https://example.test")
        done_event = threading.Event()
        finished_info: list[tuple[int, str]] = []

        engine = ExecutionEngine(
            backend=backend,
            on_finished=lambda loops, reason: (
                finished_info.append((loops, reason)),
                done_event.set(),
            ),
        )
        steps = [
            ClickStep(action=ActionType.LEFT_CLICK, x=111, y=222, delay_ms=10),
            ClickStep(action=ActionType.KEY_PRESS, key_value="space", delay_ms=10),
            ClickStep(action=ActionType.TYPE_TEXT, key_value="ไทย", delay_ms=10),
        ]
        try:
            started = engine.start(
                steps, LoopConfig(loop_count=2, loop_delay_ms=10, start_delay_s=0.0)
            )
            self.assertTrue(started)
            self.assertTrue(done_event.wait(timeout=3.0))
            self.assertEqual(finished_info[0][0], 2)

            mouse_presses = [
                c["params"]
                for c in self.server.commands
                if c["method"] == "Input.dispatchMouseEvent"
                and c["params"].get("type") == "mousePressed"
            ]
            self.assertEqual(len(mouse_presses), 2)
            self.assertEqual((mouse_presses[0]["x"], mouse_presses[0]["y"]), (111.0, 222.0))
        finally:
            backend.disconnect()

    def test_auto_dom_fallback_on_cdp_input_timeout(self) -> None:
        self.server.hang_input_events = True
        logs: list[str] = []
        backend = CDPInputBackend(on_log=logs.append, cdp_input_timeout=0.15)
        backend.connect(self.server.ws_url, title="Hidden Tab", url="https://example.test")
        try:
            # First click hits CDPTimeoutError after 0.15s and falls back to DOM Runtime.evaluate
            backend.click_mouse(200, 300, button="left")
            self.assertEqual(len(logs), 1)
            self.assertIn("DOM", logs[0])

            # Subsequent clicks, key presses, and Thai text typing go straight to DOM without waiting
            t0 = time.monotonic()
            backend.click_mouse(210, 310, button="right")
            backend.press_key_combo("ctrl+enter")
            backend.type_text("ทดสอบ", char_delay_ms=0)
            self.assertLess(time.monotonic() - t0, 0.4)
            self.assertEqual(len(logs), 1)

            eval_exprs = [
                c["params"]["expression"]
                for c in self.server.commands
                if c["method"] == "Runtime.evaluate"
            ]
            self.assertTrue(any("elementFromPoint" in expr for expr in eval_exprs))
            self.assertTrue(any("contextmenu" in expr for expr in eval_exprs))
            self.assertTrue(any("KeyboardEvent" in expr for expr in eval_exprs))
            self.assertTrue(any("HTMLInputElement" in expr for expr in eval_exprs))
        finally:
            backend.disconnect()

    def test_launch_debug_browser_includes_anti_occlusion_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "chrome.exe"
            fake_exe.write_bytes(b"")
            with patch.object(cdp_client, "find_chromium_executable", return_value=fake_exe), patch.object(
                cdp_client.subprocess, "Popen"
            ) as mock_popen:
                ok, msg = launch_debug_browser(port=9225, user_data_dir=Path(tmp) / "profile")

        self.assertTrue(ok, msg)
        mock_popen.assert_called_once()
        launched_args = mock_popen.call_args[0][0]
        self.assertIn("--remote-debugging-port=9225", launched_args)
        self.assertIn("--disable-background-timer-throttling", launched_args)
        self.assertIn("--disable-backgrounding-occluded-windows", launched_args)
        self.assertIn("--disable-renderer-backgrounding", launched_args)
        self.assertIn("--disable-features=CalculateNativeWinOcclusion", launched_args)

    def test_get_viewport_info(self) -> None:
        backend = CDPInputBackend()
        backend.connect(self.server.ws_url, title="Tab", url="https://example.test/app")
        try:
            info = backend.get_viewport_info()
            self.assertEqual(info["width"], 1280)
            self.assertEqual(info["height"], 720)
            self.assertAlmostEqual(info["dpr"], 1.25)
            self.assertEqual(info["url"], "https://example.test/app")
            self.assertEqual(info["title"], "หน้าทดสอบระบบ")
        finally:
            backend.disconnect()

    def test_input_mode_properties_and_dispatch_behavior(self) -> None:
        self.server.hang_input_events = True
        logs: list[str] = []
        backend = CDPInputBackend(on_log=logs.append, input_mode="dom", cdp_input_timeout=0.1)
        self.assertEqual(backend.input_mode, "dom")
        self.assertFalse(backend.using_dom_fallback)

        with self.assertRaises(ValueError):
            backend.set_input_mode("invalid_mode")

        backend.connect(self.server.ws_url, title="Tab", url="https://example.test")
        try:
            # Explicit 'dom' mode uses Runtime.evaluate without Input.* timeout
            t0 = time.monotonic()
            backend.click_mouse(50, 60, button="left")
            self.assertLess(time.monotonic() - t0, 0.3)
            self.assertFalse(backend.using_dom_fallback)
            self.assertFalse(any(c["method"].startswith("Input.") for c in self.server.commands))

            # Explicit 'cdp' mode must not fall back to DOM on timeout
            backend.set_input_mode("cdp")
            self.assertEqual(backend.input_mode, "cdp")
            self.assertFalse(backend.using_dom_fallback)

            # Back to 'auto' mode: timeout triggers using_dom_fallback=True
            backend.set_input_mode("auto")
            self.assertEqual(backend.input_mode, "auto")
            backend.click_mouse(70, 80, button="left")
            self.assertTrue(backend.using_dom_fallback)

            # Switching away from auto resets using_dom_fallback
            backend.set_input_mode("dom")
            self.assertFalse(backend.using_dom_fallback)
        finally:
            backend.disconnect()

    def test_dom_click_warnings_dedup_shadow_dom_iframe_and_canvas(self) -> None:
        logs: list[str] = []
        backend = CDPInputBackend(on_log=logs.append, input_mode="dom", show_click_ripple=False)
        backend.connect(self.server.ws_url, title="Tab", url="https://example.test")
        try:
            # 1. out_of_viewport warning deduplicated until reconnect
            self.server.dom_down_result = {
                "ok": False,
                "reason": "out_of_viewport",
                "viewport": [1280, 720],
            }
            backend.click_mouse(1500, 900)
            backend.click_mouse(1600, 950)
            out_logs = [m for m in logs if "อยู่นอกหน้าเว็บ" in m]
            self.assertEqual(len(out_logs), 1)
            self.assertIn("1280x720", out_logs[0])

            # 2. cross_origin_iframe warning deduplicated
            self.server.dom_down_result = {"ok": False, "reason": "cross_origin_iframe"}
            backend.click_mouse(100, 100)
            backend.click_mouse(105, 105)
            iframe_logs = [m for m in logs if "iframe" in m]
            self.assertEqual(len(iframe_logs), 1)

            # Reconnect clears _warned_dom_reasons
            backend.connect(self.server.ws_url, title="Tab", url="https://example.test")
            backend.click_mouse(100, 100)
            self.assertEqual(len([m for m in logs if "iframe" in m]), 2)

            # 3. Successful DOM click verifies Shadow DOM, iframe, and CANVAS coordinate-preserving JS
            self.server.commands.clear()
            self.server.dom_down_result = {"ok": True, "tag": "CANVAS"}
            self.server.dom_up_result = {"ok": True, "tag": "CANVAS"}
            backend.click_mouse(222, 333, button="left")

            evals = [
                c["params"]["expression"]
                for c in self.server.commands
                if c["method"] == "Runtime.evaluate"
            ]
            self.assertTrue(any("el.shadowRoot.elementFromPoint(cx, cy)" in e for e in evals))
            self.assertTrue(any("el.contentDocument" in e and "getBoundingClientRect" in e for e in evals))
            self.assertTrue(any("cx < 0 || cy < 0 || cx >= win.innerWidth || cy >= win.innerHeight" in e for e in evals))
            up_exprs = [e for e in evals if "const ctx = window.__ac_dom_last_target" in e]
            self.assertEqual(len(up_exprs), 1)
            self.assertIn("tagName !== 'CANVAS'", up_exprs[0])
            self.assertIn("new win.MouseEvent('click', upOpts)", up_exprs[0])
            self.assertIn("screenX: cx", up_exprs[0])
            self.assertIn("screenY: cy", up_exprs[0])
        finally:
            backend.disconnect()

    def test_show_click_ripple_toggle_for_cdp_and_dom(self) -> None:
        backend = CDPInputBackend(input_mode="cdp", show_click_ripple=True)
        backend.connect(self.server.ws_url, title="Tab", url="https://example.test")
        try:
            # Native CDP click injects ripple when show_click_ripple=True
            backend.click_mouse(100, 150)
            evals = [
                c["params"]["expression"]
                for c in self.server.commands
                if c["method"] == "Runtime.evaluate"
            ]
            self.assertTrue(any("pointer-events:none" in e and "#22D3EE" in e for e in evals))

            # DOM click injects ripple when show_click_ripple=True
            self.server.commands.clear()
            backend.set_input_mode("dom")
            backend.click_mouse(200, 250)
            evals_dom = [
                c["params"]["expression"]
                for c in self.server.commands
                if c["method"] == "Runtime.evaluate"
            ]
            self.assertTrue(any("pointer-events:none" in e and "#22D3EE" in e for e in evals_dom))

            # Disabling show_click_ripple skips ripple injection
            self.server.commands.clear()
            backend.show_click_ripple = False
            backend.set_input_mode("cdp")
            backend.click_mouse(300, 350)
            evals_off = [
                c["params"]["expression"]
                for c in self.server.commands
                if c["method"] == "Runtime.evaluate"
            ]
            self.assertFalse(any("#22D3EE" in e for e in evals_off))
        finally:
            backend.disconnect()


if __name__ == "__main__":
    unittest.main()
