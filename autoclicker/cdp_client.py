"""Pure-stdlib Chrome DevTools Protocol (CDP) WebSocket client and input backend."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse
import urllib.request

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

_MODIFIER_FLAGS: dict[str, int] = {
    "alt": 1,
    "ctrl": 2,
    "control": 2,
    "win": 4,
    "meta": 4,
    "super": 4,
    "shift": 8,
}

_MODIFIER_KEY_INFO: dict[str, tuple[str, str, int]] = {
    "alt": ("Alt", "AltLeft", 18),
    "ctrl": ("Control", "ControlLeft", 17),
    "control": ("Control", "ControlLeft", 17),
    "win": ("Meta", "MetaLeft", 91),
    "meta": ("Meta", "MetaLeft", 91),
    "super": ("Meta", "MetaLeft", 91),
    "shift": ("Shift", "ShiftLeft", 16),
}

_NAMED_KEYS: dict[str, tuple[str, str, int, str]] = {
    "space": (" ", "Space", 32, " "),
    "enter": ("Enter", "Enter", 13, "\r"),
    "return": ("Enter", "Enter", 13, "\r"),
    "esc": ("Escape", "Escape", 27, ""),
    "escape": ("Escape", "Escape", 27, ""),
    "tab": ("Tab", "Tab", 9, "\t"),
    "backspace": ("Backspace", "Backspace", 8, ""),
    "delete": ("Delete", "Delete", 46, ""),
    "del": ("Delete", "Delete", 46, ""),
    "insert": ("Insert", "Insert", 45, ""),
    "home": ("Home", "Home", 36, ""),
    "end": ("End", "End", 35, ""),
    "pageup": ("PageUp", "PageUp", 33, ""),
    "pgup": ("PageUp", "PageUp", 33, ""),
    "pagedown": ("PageDown", "PageDown", 34, ""),
    "pgdn": ("PageDown", "PageDown", 34, ""),
    "up": ("ArrowUp", "ArrowUp", 38, ""),
    "down": ("ArrowDown", "ArrowDown", 40, ""),
    "left": ("ArrowLeft", "ArrowLeft", 37, ""),
    "right": ("ArrowRight", "ArrowRight", 39, ""),
}

for _f in range(1, 25):
    _NAMED_KEYS[f"f{_f}"] = (f"F{_f}", f"F{_f}", 111 + _f, "")

_PUNCTUATION_KEYS: dict[str, tuple[str, str, int]] = {
    "-": ("-", "Minus", 189),
    "=": ("=", "Equal", 187),
    "[": ("[", "BracketLeft", 219),
    "]": ("]", "BracketRight", 221),
    ";": (";", "Semicolon", 186),
    "'": ("'", "Quote", 222),
    ",": (",", "Comma", 188),
    ".": (".", "Period", 190),
    "/": ("/", "Slash", 191),
    "\\": ("\\", "Backslash", 220),
    "`": ("`", "Backquote", 192),
}


@dataclass
class CDPTarget:
    """Represents a debuggable Chrome/Edge page target exposed by /json/list."""

    target_id: str
    title: str
    url: str
    ws_url: str
    target_type: str = "page"

    def display_label(self, max_len: int = 64) -> str:
        """Return a concise human-readable label for UI dropdowns."""
        title = (self.title or "").strip() or "(ไม่มีชื่อแท็บ)"
        url = (self.url or "").strip()
        label = f"{title} — {url}" if url else title
        if max_len > 3 and len(label) > max_len:
            return f"{label[: max_len - 3]}..."
        return label


def find_chromium_executable() -> Path | None:
    """Locate Google Chrome or Microsoft Edge executable on Windows."""
    for exe_name in ("chrome.exe", "chrome", "msedge.exe", "msedge"):
        found = shutil.which(exe_name)
        if found:
            path = Path(found)
            if path.is_file():
                return path

    roots = [
        os.environ.get("PROGRAMFILES", ""),
        os.environ.get("PROGRAMFILES(X86)", ""),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    rel_candidates = (
        Path("Google/Chrome/Application/chrome.exe"),
        Path("Microsoft/Edge/Application/msedge.exe"),
        Path("Chromium/Application/chrome.exe"),
    )
    for root in roots:
        if not root:
            continue
        base = Path(root)
        for rel in rel_candidates:
            candidate = base / rel
            if candidate.is_file():
                return candidate
    return None


def launch_debug_browser(
    port: int = 9222,
    user_data_dir: Path | str | None = None,
    start_url: str = "about:blank",
) -> tuple[bool, str]:
    """Launch Chrome or Edge with remote debugging enabled and a dedicated profile dir."""
    exe = find_chromium_executable()
    if exe is None:
        return (
            False,
            "ไม่พบ Google Chrome หรือ Microsoft Edge ในเครื่อง กรุณาเปิดด้วยตนเองพร้อม --remote-debugging-port",
        )

    valid_port = max(1, min(65535, int(port)))
    if user_data_dir is None:
        profile_dir = Path(__file__).resolve().parent.parent / "chrome_profile"
    else:
        profile_dir = Path(user_data_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    args = [
        str(exe),
        f"--remote-debugging-port={valid_port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-features=CalculateNativeWinOcclusion",
        start_url or "about:blank",
    ]
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )

    try:
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
    except OSError as exc:
        return (False, f"ไม่สามารถเปิดเบราว์เซอร์ได้: {exc}")

    return (True, f"เปิด {exe.name} บนพอร์ต {valid_port} แล้ว")


def list_cdp_targets(
    host: str = "127.0.0.1",
    port: int = 9222,
    timeout: float = 2.0,
) -> list[CDPTarget]:
    """Fetch open page targets from a Chromium remote debugging endpoint."""
    url = f"http://{host}:{int(port)}/json/list"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with opener.open(req, timeout=timeout) as resp:
        payload = resp.read().decode("utf-8", errors="replace")

    raw_items = json.loads(payload)
    targets: list[CDPTarget] = []
    if not isinstance(raw_items, list):
        return targets

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        target_type = str(item.get("type", ""))
        ws_url = str(item.get("webSocketDebuggerUrl", "") or "").strip()
        if target_type != "page" or not ws_url:
            continue
        targets.append(
            CDPTarget(
                target_id=str(item.get("id", "")),
                title=str(item.get("title", "")),
                url=str(item.get("url", "")),
                ws_url=ws_url,
                target_type=target_type,
            )
        )
    return targets


class SimpleWebSocket:
    """Minimal RFC 6455 WebSocket client implemented purely with Python stdlib."""

    def __init__(self, ws_url: str, timeout: float = 5.0) -> None:
        """Connect to ws:// URL and complete the HTTP/1.1 WebSocket upgrade handshake."""
        parsed = urlparse(ws_url)
        if parsed.scheme.lower() != "ws":
            raise ValueError(f"Unsupported WebSocket scheme: {parsed.scheme!r}")
        host = parsed.hostname
        if not host:
            raise ValueError(f"Invalid WebSocket URL (missing host): {ws_url!r}")
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(None)
        self._send_lock = threading.Lock()
        self._recv_buf = bytearray()
        self._closed = False

        try:
            self._perform_handshake(host, port, parsed.netloc or host, path, timeout)
        except Exception:
            self.close()
            raise

    def _perform_handshake(
        self,
        host: str,
        port: int,
        netloc: str,
        path: str,
        timeout: float,
    ) -> None:
        """Send HTTP Upgrade request and validate 101 Switching Protocols response."""
        key_bytes = os.urandom(16)
        sec_key = base64.b64encode(key_bytes).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((sec_key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")

        host_header = netloc if ":" in netloc else f"{host}:{port}"
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        ).encode("ascii")

        self._sock.settimeout(timeout)
        self._sock.sendall(request)

        header_buf = bytearray()
        while b"\r\n\r\n" not in header_buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket handshake closed before response headers")
            header_buf.extend(chunk)
            if len(header_buf) > 65536:
                raise ConnectionError("WebSocket handshake headers too large")

        sep_idx = header_buf.index(b"\r\n\r\n") + 4
        raw_headers = bytes(header_buf[:sep_idx]).decode("latin-1")
        leftover = header_buf[sep_idx:]
        if leftover:
            self._recv_buf.extend(leftover)

        lines = raw_headers.split("\r\n")
        status_line = lines[0] if lines else ""
        if " 101 " not in status_line and not status_line.endswith(" 101"):
            raise ConnectionError(f"WebSocket handshake failed: {status_line}")

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        accept_val = headers.get("sec-websocket-accept", "")
        if accept_val != expected_accept:
            raise ConnectionError(
                f"Invalid Sec-WebSocket-Accept header: {accept_val!r} != {expected_accept!r}"
            )
        self._sock.settimeout(None)

    def _read_exact(self, length: int, timeout: float | None = None) -> bytes:
        """Read exactly `length` bytes using internal buffer first, then socket."""
        if length == 0:
            return b""
        while len(self._recv_buf) < length:
            self._sock.settimeout(timeout)
            chunk = self._sock.recv(max(4096, length - len(self._recv_buf)))
            if not chunk:
                raise EOFError("WebSocket connection closed")
            self._recv_buf.extend(chunk)
        data = bytes(self._recv_buf[:length])
        del self._recv_buf[:length]
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        """Encode and send a masked RFC 6455 frame."""
        with self._send_lock:
            if self._closed:
                raise ConnectionError("WebSocket is closed")
            first_byte = 0x80 | (opcode & 0x0F)
            length = len(payload)
            if length < 126:
                header = struct.pack("!BB", first_byte, 0x80 | length)
            elif length <= 0xFFFF:
                header = struct.pack("!BBH", first_byte, 0x80 | 126, length)
            else:
                header = struct.pack("!BBQ", first_byte, 0x80 | 127, length)

            mask = os.urandom(4)
            masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            self._sock.sendall(header + mask + masked)

    def send_text(self, text: str) -> None:
        """Send a UTF-8 text message as a masked WebSocket frame."""
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_message(self, timeout: float | None = None) -> str | None:
        """Receive next complete text message, automatically replying to Ping frames."""
        fragments: list[bytes] = []
        message_opcode: int | None = None

        while True:
            try:
                head = self._read_exact(2, timeout=timeout)
            except EOFError:
                self._closed = True
                return None
            except OSError:
                if self._closed:
                    return None
                raise

            b1, b2 = head[0], head[1]
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            payload_len = b2 & 0x7F

            if payload_len == 126:
                payload_len = struct.unpack("!H", self._read_exact(2, timeout=timeout))[0]
            elif payload_len == 127:
                payload_len = struct.unpack("!Q", self._read_exact(8, timeout=timeout))[0]

            mask_key = self._read_exact(4, timeout=timeout) if masked else b""
            payload = self._read_exact(payload_len, timeout=timeout)
            if masked:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                self._closed = True
                try:
                    self._send_frame(0x8, b"")
                except Exception:
                    pass
                return None
            if opcode == 0x9:  # Ping -> masked Pong
                try:
                    self._send_frame(0xA, payload)
                except Exception:
                    return None
                continue
            if opcode == 0xA:  # Pong
                continue

            if opcode == 0x0:
                if message_opcode is None:
                    continue
                fragments.append(payload)
            else:
                message_opcode = opcode
                fragments = [payload]

            if fin:
                full_payload = b"".join(fragments)
                fragments.clear()
                if message_opcode == 0x1:
                    return full_payload.decode("utf-8", errors="replace")
                message_opcode = None

    def close(self) -> None:
        """Best-effort send Close frame and close the underlying TCP socket."""
        if not self._closed:
            try:
                self._send_frame(0x8, b"")
            except Exception:
                pass
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


class CDPTimeoutError(RuntimeError):
    """Raised when a CDP command exceeds its response timeout."""


class CDPClient:
    """Thread-safe Chrome DevTools Protocol client over SimpleWebSocket."""

    def __init__(self, ws_url: str, connect_timeout: float = 5.0) -> None:
        """Open a CDP WebSocket session and start the background response reader."""
        self.ws_url = ws_url
        self._ws = SimpleWebSocket(ws_url, timeout=connect_timeout)
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._closed = False
        self._reader = threading.Thread(
            target=self._reader_loop,
            name="CDPReaderThread",
            daemon=True,
        )
        self._reader.start()

    @property
    def is_connected(self) -> bool:
        """Return True while the WebSocket session remains open."""
        with self._lock:
            return not self._closed

    def _fail_all_pending(self, reason: str) -> None:
        """Wake all pending command waiters with a connection error."""
        with self._lock:
            self._closed = True
            pending_items = list(self._pending.values())
            self._pending.clear()
        for event, box in pending_items:
            box["error"] = RuntimeError(reason)
            event.set()

    def _reader_loop(self) -> None:
        """Read incoming JSON frames and dispatch replies to waiting callers."""
        disconnect_reason = "การเชื่อมต่อ CDP ถูกปิด"
        try:
            while True:
                raw = self._ws.recv_message()
                if raw is None:
                    break
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                cmd_id = msg.get("id")
                if cmd_id is None:
                    continue
                with self._lock:
                    slot = self._pending.pop(int(cmd_id), None)
                if slot is not None:
                    event, box = slot
                    box["response"] = msg
                    event.set()
        except Exception as exc:
            disconnect_reason = f"การเชื่อมต่อ CDP ขาดหาย: {exc}"
        finally:
            self._fail_all_pending(disconnect_reason)

    def send_command(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Send a CDP command and wait synchronously for its response dictionary."""
        event = threading.Event()
        box: dict[str, Any] = {}
        with self._lock:
            if self._closed:
                raise RuntimeError("ยังไม่ได้เชื่อมต่อกับแท็บ Chrome/Edge")
            cmd_id = self._next_id
            self._next_id += 1
            self._pending[cmd_id] = (event, box)

        payload: dict[str, Any] = {"id": cmd_id, "method": method}
        if params is not None:
            payload["params"] = params

        try:
            self._ws.send_text(json.dumps(payload))
        except Exception as exc:
            with self._lock:
                self._pending.pop(cmd_id, None)
            self._fail_all_pending(f"ส่งคำสั่ง CDP ไม่สำเร็จ: {exc}")
            raise RuntimeError(f"ส่งคำสั่ง CDP ไม่สำเร็จ: {exc}") from exc

        if not event.wait(timeout=timeout):
            with self._lock:
                self._pending.pop(cmd_id, None)
            raise CDPTimeoutError(f"คำสั่ง CDP '{method}' หมดเวลา ({timeout:.1f} วินาที)")

        if "error" in box:
            raise box["error"]

        response = box.get("response", {})
        if "error" in response:
            err_info = response["error"]
            err_msg = (
                err_info.get("message", str(err_info))
                if isinstance(err_info, dict)
                else str(err_info)
            )
            raise RuntimeError(f"CDP error ({method}): {err_msg}")

        result = response.get("result", {})
        return result if isinstance(result, dict) else {}

    def close(self) -> None:
        """Close the CDP WebSocket connection and fail any pending waiters."""
        self._fail_all_pending("ปิดการเชื่อมต่อ CDP แล้ว")
        self._ws.close()


def _resolve_cdp_key_token(token: str) -> tuple[str, str, int, str]:
    """Resolve a non-modifier key token to (key, code, windowsVirtualKeyCode, text)."""
    lowered = token.strip().lower()
    if lowered in _NAMED_KEYS:
        return _NAMED_KEYS[lowered]
    if lowered in _PUNCTUATION_KEYS:
        key, code, vk = _PUNCTUATION_KEYS[lowered]
        return (key, code, vk, key)
    if len(lowered) == 1:
        ch = lowered
        if "a" <= ch <= "z":
            upper = ch.upper()
            return (ch, f"Key{upper}", ord(upper), ch)
        if "0" <= ch <= "9":
            return (ch, f"Digit{ch}", ord(ch), ch)
    raise ValueError(f"Unknown key token: {token!r}")


def _parse_cdp_combo(combo: str) -> tuple[int, list[str], tuple[str, str, int, str]]:
    """Parse a key combo string into (modifiers_mask, modifier_tokens, main_key_info)."""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("Key combo cannot be empty")

    mod_mask = 0
    mod_tokens: list[str] = []
    main_tokens: list[str] = []

    for part in parts:
        if part in _MODIFIER_FLAGS:
            mod_mask |= _MODIFIER_FLAGS[part]
            if part not in mod_tokens:
                mod_tokens.append(part)
        else:
            main_tokens.append(part)

    if len(main_tokens) == 1:
        main_info = _resolve_cdp_key_token(main_tokens[0])
    elif not main_tokens and len(mod_tokens) == 1:
        mod = mod_tokens[0]
        k, c, vk = _MODIFIER_KEY_INFO[mod]
        main_info = (k, c, vk, "")
        mod_tokens = []
        mod_mask = 0
    else:
        raise ValueError(f"Invalid key combo: {combo!r}")

    return (mod_mask, mod_tokens, main_info)


class CDPInputBackend:
    """ExecutionEngine-compatible InputBackend sending events directly to a Chrome/Edge tab."""

    _WAIT_SLICE_S: float = 0.03

    def __init__(
        self,
        on_log: Callable[[str], None] | None = None,
        input_mode: str = "auto",
        cdp_input_timeout: float = 1.5,
        show_click_ripple: bool = True,
    ) -> None:
        """Initialize a disconnected CDPInputBackend."""
        self._lock = threading.RLock()
        self._client: CDPClient | None = None
        self._ws_url: str = ""
        self._target_title: str = ""
        self._target_url: str = ""
        self._on_log = on_log
        self._input_mode = input_mode if input_mode in {"auto", "cdp", "dom"} else "auto"
        self._cdp_input_timeout = max(0.05, float(cdp_input_timeout))
        self._fallback_to_dom = False
        self.show_click_ripple: bool = bool(show_click_ripple)
        self._warned_dom_reasons: set[str] = set()

    def set_log_callback(self, on_log: Callable[[str], None] | None) -> None:
        """Update the callback used to emit background fallback diagnostics."""
        with self._lock:
            self._on_log = on_log

    @property
    def input_mode(self) -> str:
        """Return the configured input dispatch mode ('auto', 'cdp', or 'dom')."""
        with self._lock:
            return self._input_mode

    @property
    def using_dom_fallback(self) -> bool:
        """Return True when 'auto' mode has fallen back to DOM dispatch."""
        with self._lock:
            return bool(self._fallback_to_dom)

    def set_input_mode(self, mode: str) -> None:
        """Set input dispatch mode: 'auto', 'cdp', or 'dom'."""
        if mode not in {"auto", "cdp", "dom"}:
            raise ValueError(f"Unsupported CDP input mode: {mode!r}")
        with self._lock:
            self._input_mode = mode
            if mode != "auto":
                self._fallback_to_dom = False

    @property
    def is_connected(self) -> bool:
        """Return True when an active CDPClient session is connected."""
        with self._lock:
            return self._client is not None and self._client.is_connected

    @property
    def ws_url(self) -> str:
        """Return the connected WebSocket debugger URL."""
        with self._lock:
            return self._ws_url

    @property
    def target_title(self) -> str:
        """Return the title of the connected page target."""
        with self._lock:
            return self._target_title

    @property
    def target_url(self) -> str:
        """Return the URL of the connected page target."""
        with self._lock:
            return self._target_url

    def connect(self, ws_url: str, title: str = "", url: str = "") -> None:
        """Connect to a Chromium page WebSocket debugger URL."""
        client = CDPClient(ws_url)
        with self._lock:
            old = self._client
            self._client = client
            self._ws_url = ws_url
            self._target_title = title
            self._target_url = url
            self._fallback_to_dom = False
            self._warned_dom_reasons.clear()
        if old is not None:
            old.close()
        try:
            client.send_command(
                "Emulation.setFocusEmulationEnabled",
                {"enabled": True},
                timeout=1.0,
            )
        except Exception:
            pass

    def disconnect(self) -> None:
        """Disconnect the active CDP session if open."""
        with self._lock:
            old = self._client
            self._client = None
            self._ws_url = ""
            self._target_title = ""
            self._target_url = ""
            self._fallback_to_dom = False
            self._warned_dom_reasons.clear()
        if old is not None:
            old.close()

    def _require_client(self) -> CDPClient:
        """Return the active CDPClient or raise RuntimeError if disconnected."""
        with self._lock:
            client = self._client
        if client is None or not client.is_connected:
            raise RuntimeError("ยังไม่ได้เชื่อมต่อกับแท็บ Chrome/Edge")
        return client

    def _emit_log(self, message: str) -> None:
        """Invoke the optional log callback safely."""
        with self._lock:
            cb = self._on_log
        if cb is not None:
            try:
                cb(message)
            except Exception:
                pass

    def _should_use_dom(self) -> bool:
        """Return True if actions should dispatch via DOM Runtime.evaluate."""
        with self._lock:
            if self._input_mode == "dom":
                return True
            return self._input_mode == "auto" and self._fallback_to_dom

    def _effective_input_timeout(self) -> float:
        """Return timeout in seconds for native CDP Input.* commands."""
        with self._lock:
            return self._cdp_input_timeout if self._input_mode == "auto" else 5.0

    def _activate_dom_fallback(self, method: str) -> None:
        """Switch to DOM input fallback once when Chromium throttles background Input.*."""
        should_log = False
        with self._lock:
            if self._input_mode != "auto":
                return
            if not self._fallback_to_dom:
                self._fallback_to_dom = True
                should_log = True
        if should_log:
            self._emit_log(
                f"แท็บเบราว์เซอร์ถูกซ่อน/พักการทำงาน ({method} หมดเวลา) — สลับไปโหมดคลิกผ่าน DOM พื้นหลังอัตโนมัติ"
            )

    @staticmethod
    def _sleep_interruptible(
        duration_s: float,
        stop_event: threading.Event | None = None,
    ) -> bool:
        """Sleep up to duration_s in short slices; return False if interrupted."""
        remaining = max(0.0, float(duration_s))
        while remaining > 0.0:
            if stop_event is not None and stop_event.is_set():
                return False
            slice_s = min(CDPInputBackend._WAIT_SLICE_S, remaining)
            t0 = time.monotonic()
            if stop_event is not None:
                if stop_event.wait(timeout=slice_s):
                    return False
            else:
                time.sleep(slice_s)
            remaining = max(0.0, remaining - (time.monotonic() - t0))
        return not (stop_event is not None and stop_event.is_set())

    def get_cursor_pos(self) -> tuple[int, int]:
        """Return (0, 0) since background CDP mode does not track the desktop cursor."""
        return (0, 0)

    def get_viewport_info(self) -> dict[str, Any]:
        """Query viewport dimensions, DPR, URL, and title from the connected page."""
        client = self._require_client()
        js = """(() => ({
  width: Number(window.innerWidth) || 0,
  height: Number(window.innerHeight) || 0,
  dpr: Number(window.devicePixelRatio) || 1,
  url: String(location.href || ''),
  title: String(document.title || '')
}))();"""
        res = client.send_command(
            "Runtime.evaluate",
            {"expression": js, "returnByValue": True},
        )
        raw = res.get("result", {}).get("value") if isinstance(res.get("result"), dict) else None
        info = raw if isinstance(raw, dict) else {}
        return {
            "width": int(info.get("width", 0) or 0),
            "height": int(info.get("height", 0) or 0),
            "dpr": float(info.get("dpr", 1.0) or 1.0),
            "url": str(info.get("url", "") or ""),
            "title": str(info.get("title", "") or ""),
        }

    def _show_click_ripple(self, x: int, y: int) -> None:
        """Best-effort 350ms pointer-events-none cyan ripple ring at (x, y) in the page."""
        try:
            client = self._require_client()
            js = f"""(() => {{
  const host = document.body || document.documentElement;
  if (!host) return false;
  const ring = document.createElement('div');
  ring.style.cssText = 'position:fixed;left:{int(x)}px;top:{int(y)}px;width:14px;height:14px;margin-left:-7px;margin-top:-7px;border-radius:50%;border:2px solid #22D3EE;background:rgba(34,211,238,0.18);box-shadow:0 0 8px rgba(34,211,238,0.6);pointer-events:none;z-index:2147483647;transform:scale(0.5);opacity:0.95;transition:transform 0.35s ease-out, opacity 0.35s ease-out;';
  host.appendChild(ring);
  void ring.offsetWidth;
  ring.style.transform = 'scale(2.5)';
  ring.style.opacity = '0';
  setTimeout(() => {{
    if (ring.parentNode) ring.parentNode.removeChild(ring);
  }}, 350);
  return true;
}})();"""
            client.send_command(
                "Runtime.evaluate",
                {"expression": js, "returnByValue": True},
                timeout=0.5,
            )
        except Exception:
            pass

    def _warn_dom_reason_once(
        self,
        reason: str,
        x: int,
        y: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Emit a deduplicated Thai diagnostic log for DOM click failures."""
        with self._lock:
            if reason in self._warned_dom_reasons:
                return
            self._warned_dom_reasons.add(reason)

        if reason == "out_of_viewport":
            vp = (details or {}).get("viewport")
            vp_str = f"{vp[0]}x{vp[1]}" if isinstance(vp, list) and len(vp) == 2 else "?"
            self._emit_log(
                f"คำเตือน: พิกัด ({x}, {y}) อยู่นอกหน้าเว็บ ({vp_str}) — กรุณาใช้ '+ เลือก 1 จุดบนเว็บ' เพื่อเลือกพิกัดใหม่"
            )
        elif reason == "cross_origin_iframe":
            self._emit_log(
                f"คำเตือน: พิกัด ({x}, {y}) อยู่ภายใน iframe ข้ามโดเมน (Cross-Origin) โหมด DOM ไม่สามารถเข้าถึงได้ กรุณาใช้โหมด 'CDP แท้ (isTrusted)'"
            )
        elif reason == "no_element":
            self._emit_log(
                f"คำเตือน: ไม่พบองค์ประกอบบนหน้าเว็บที่พิกัด ({x}, {y}) สำหรับโหมดคลิกผ่าน DOM"
            )

    def bring_to_front(self) -> None:
        """Focus the connected browser tab via Page.bringToFront."""
        client = self._require_client()
        client.send_command("Page.bringToFront")

    def click_mouse(
        self,
        x: int,
        y: int,
        button: str = "left",
        double: bool = False,
        hold_ms: int = 0,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Dispatch background mouse move/press/release events in the connected tab."""
        btn = button.lower().strip()
        button_mask_map = {"left": 1, "right": 2, "middle": 4}
        if btn not in button_mask_map:
            raise ValueError(f"Unsupported mouse button: {button!r}")

        if self._should_use_dom():
            self._dom_click_mouse(x, y, btn, double=double, hold_ms=hold_ms, stop_event=stop_event)
            return

        client = self._require_client()
        buttons_mask = button_mask_map[btn]
        px = float(x)
        py = float(y)
        cmd_timeout = self._effective_input_timeout()

        try:
            client.send_command(
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": px, "y": py, "button": "none", "buttons": 0},
                timeout=cmd_timeout,
            )
            client.send_command(
                "Input.dispatchMouseEvent",
                {
                    "type": "mousePressed",
                    "x": px,
                    "y": py,
                    "button": btn,
                    "buttons": buttons_mask,
                    "clickCount": 1,
                },
                timeout=cmd_timeout,
            )

            if hold_ms > 0:
                self._sleep_interruptible(hold_ms / 1000.0, stop_event=stop_event)

            client.send_command(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseReleased",
                    "x": px,
                    "y": py,
                    "button": btn,
                    "buttons": 0,
                    "clickCount": 1,
                },
                timeout=cmd_timeout,
            )

            if double and not (stop_event is not None and stop_event.is_set()):
                client.send_command(
                    "Input.dispatchMouseEvent",
                    {
                        "type": "mousePressed",
                        "x": px,
                        "y": py,
                        "button": btn,
                        "buttons": buttons_mask,
                        "clickCount": 2,
                    },
                    timeout=cmd_timeout,
                )
                client.send_command(
                    "Input.dispatchMouseEvent",
                    {
                        "type": "mouseReleased",
                        "x": px,
                        "y": py,
                        "button": btn,
                        "buttons": 0,
                        "clickCount": 2,
                    },
                    timeout=cmd_timeout,
                )
            if self.show_click_ripple:
                self._show_click_ripple(x, y)
        except CDPTimeoutError:
            if self._input_mode != "auto":
                raise
            self._activate_dom_fallback("Input.dispatchMouseEvent")
            self._dom_click_mouse(x, y, btn, double=double, hold_ms=hold_ms, stop_event=stop_event)

    def _dom_click_mouse(
        self,
        x: int,
        y: int,
        button: str,
        double: bool = False,
        hold_ms: int = 0,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Fallback background click using DOM Runtime.evaluate (works even when tab is hidden)."""
        client = self._require_client()
        btn_code = {"left": 0, "middle": 1, "right": 2}[button]
        buttons_mask = {"left": 1, "right": 2, "middle": 4}[button]

        down_js = f"""(() => {{
  let doc = document;
  let win = window;
  let cx = {int(x)};
  let cy = {int(y)};
  if (cx < 0 || cy < 0 || cx >= win.innerWidth || cy >= win.innerHeight) {{
    return {{ ok: false, reason: 'out_of_viewport', viewport: [win.innerWidth, win.innerHeight] }};
  }}
  let el = doc.elementFromPoint(cx, cy);
  let guard = 0;
  while (el && guard++ < 32) {{
    if (el.shadowRoot) {{
      const inner = el.shadowRoot.elementFromPoint(cx, cy);
      if (inner && inner !== el) {{
        el = inner;
        continue;
      }}
    }}
    if ((el.tagName || '').toUpperCase() === 'IFRAME') {{
      let childDoc = null;
      try {{
        childDoc = el.contentDocument;
      }} catch (e) {{
        return {{ ok: false, reason: 'cross_origin_iframe' }};
      }}
      if (!childDoc) {{
        return {{ ok: false, reason: 'cross_origin_iframe' }};
      }}
      const rect = el.getBoundingClientRect();
      cx = cx - rect.left;
      cy = cy - rect.top;
      win = el.contentWindow || win;
      doc = childDoc;
      el = doc.elementFromPoint(cx, cy);
      continue;
    }}
    break;
  }}
  if (!el) {{
    return {{ ok: false, reason: 'no_element', viewport: [window.innerWidth, window.innerHeight] }};
  }}
  if (typeof el.focus === 'function') {{
    try {{ el.focus({{ preventScroll: true }}); }} catch (e) {{}}
  }}
  const base = {{
    bubbles: true,
    cancelable: true,
    composed: true,
    view: win,
    clientX: cx,
    clientY: cy,
    screenX: cx,
    screenY: cy,
    button: {btn_code},
    buttons: {buttons_mask},
    detail: 1
  }};
  for (const type of ['pointerover', 'mouseover', 'pointerenter', 'mouseenter']) {{
    try {{
      const Ctor = type.startsWith('pointer') && win.PointerEvent ? win.PointerEvent : win.MouseEvent;
      el.dispatchEvent(new Ctor(type, {{ ...base, pointerId: 1, pointerType: 'mouse' }}));
    }} catch (e) {{}}
  }}
  for (const type of ['pointerdown', 'mousedown']) {{
    const Ctor = type.startsWith('pointer') && win.PointerEvent ? win.PointerEvent : win.MouseEvent;
    el.dispatchEvent(new Ctor(type, {{ ...base, pointerId: 1, pointerType: 'mouse' }}));
  }}
  window.__ac_dom_last_target = {{ el, win, cx, cy }};
  return {{ ok: true, tag: (el.tagName || '').toUpperCase() }};
}})();"""
        down_res = client.send_command("Runtime.evaluate", {"expression": down_js, "returnByValue": True})
        down_val = (
            down_res.get("result", {}).get("value")
            if isinstance(down_res.get("result"), dict)
            else None
        )
        if isinstance(down_val, dict) and not down_val.get("ok", False):
            reason = str(down_val.get("reason", "no_element"))
            self._warn_dom_reason_once(reason, x, y, down_val)
            return

        if hold_ms > 0:
            self._sleep_interruptible(hold_ms / 1000.0, stop_event=stop_event)

        up_js = f"""(() => {{
  const ctx = window.__ac_dom_last_target;
  window.__ac_dom_last_target = null;
  if (!ctx || !ctx.el) return {{ ok: false, reason: 'no_element' }};
  const {{ el, win, cx, cy }} = ctx;
  const isDouble = {str(bool(double)).lower()};
  const btn = {btn_code};
  const tagName = (el.tagName || '').toUpperCase();
  const upOpts = {{
    bubbles: true,
    cancelable: true,
    composed: true,
    view: win,
    clientX: cx,
    clientY: cy,
    screenX: cx,
    screenY: cy,
    button: btn,
    buttons: 0,
    detail: 1
  }};
  for (const type of ['pointerup', 'mouseup']) {{
    const Ctor = type.startsWith('pointer') && win.PointerEvent ? win.PointerEvent : win.MouseEvent;
    el.dispatchEvent(new Ctor(type, {{ ...upOpts, pointerId: 1, pointerType: 'mouse' }}));
  }}
  if (btn === 0) {{
    if (!isDouble) {{
      if (tagName !== 'CANVAS' && typeof el.click === 'function') {{
        el.click();
      }} else {{
        el.dispatchEvent(new win.MouseEvent('click', upOpts));
      }}
    }} else {{
      el.dispatchEvent(new win.MouseEvent('click', upOpts));
      el.dispatchEvent(new win.MouseEvent('mousedown', {{ ...upOpts, buttons: 1, detail: 2 }}));
      el.dispatchEvent(new win.MouseEvent('mouseup', {{ ...upOpts, buttons: 0, detail: 2 }}));
      el.dispatchEvent(new win.MouseEvent('click', {{ ...upOpts, detail: 2 }}));
      el.dispatchEvent(new win.MouseEvent('dblclick', {{ ...upOpts, detail: 2 }}));
    }}
  }} else if (btn === 2) {{
    el.dispatchEvent(new win.MouseEvent('contextmenu', upOpts));
  }} else if (btn === 1) {{
    el.dispatchEvent(new win.MouseEvent('auxclick', upOpts));
  }}
  return {{ ok: true, tag: tagName }};
}})();"""
        up_res = client.send_command("Runtime.evaluate", {"expression": up_js, "returnByValue": True})
        up_val = (
            up_res.get("result", {}).get("value")
            if isinstance(up_res.get("result"), dict)
            else None
        )
        if isinstance(up_val, dict) and up_val.get("ok") and self.show_click_ripple:
            self._show_click_ripple(x, y)

    def press_key_combo(self, combo: str) -> None:
        """Dispatch key down and key up events for a key or modifier combo via CDP."""
        mod_mask, mod_tokens, (key, code, vk, text) = _parse_cdp_combo(combo)
        if self._should_use_dom():
            self._dom_press_key_combo(mod_mask, key, code, vk)
            return

        client = self._require_client()
        cmd_timeout = self._effective_input_timeout()

        active_mods = 0
        pressed_mods: list[tuple[str, str, int, int]] = []
        try:
            for mod in mod_tokens:
                flag = _MODIFIER_FLAGS[mod]
                active_mods |= flag
                mk, mc, mvk = _MODIFIER_KEY_INFO[mod]
                client.send_command(
                    "Input.dispatchKeyEvent",
                    {
                        "type": "rawKeyDown",
                        "modifiers": active_mods,
                        "key": mk,
                        "code": mc,
                        "windowsVirtualKeyCode": mvk,
                        "nativeVirtualKeyCode": mvk,
                    },
                    timeout=cmd_timeout,
                )
                pressed_mods.append((mk, mc, mvk, flag))

            has_non_shift_mod = bool(mod_mask & ~8)
            send_text = text if (text and not has_non_shift_mod) else ""
            if send_text and (mod_mask & 8) and "a" <= send_text <= "z":
                send_text = send_text.upper()
                key_to_send = send_text
            else:
                key_to_send = key

            down_params: dict[str, Any] = {
                "type": "keyDown" if send_text else "rawKeyDown",
                "modifiers": mod_mask,
                "key": key_to_send,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
            }
            if send_text:
                down_params["text"] = send_text
                down_params["unmodifiedText"] = text

            client.send_command("Input.dispatchKeyEvent", down_params, timeout=cmd_timeout)
            client.send_command(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "modifiers": mod_mask,
                    "key": key_to_send,
                    "code": code,
                    "windowsVirtualKeyCode": vk,
                    "nativeVirtualKeyCode": vk,
                },
                timeout=cmd_timeout,
            )

            for mk, mc, mvk, flag in reversed(pressed_mods):
                active_mods &= ~flag
                client.send_command(
                    "Input.dispatchKeyEvent",
                    {
                        "type": "keyUp",
                        "modifiers": active_mods,
                        "key": mk,
                        "code": mc,
                        "windowsVirtualKeyCode": mvk,
                        "nativeVirtualKeyCode": mvk,
                    },
                    timeout=cmd_timeout,
                )
        except CDPTimeoutError:
            if self._input_mode != "auto":
                raise
            self._activate_dom_fallback("Input.dispatchKeyEvent")
            self._dom_press_key_combo(mod_mask, key, code, vk)

    def _dom_press_key_combo(self, mod_mask: int, key: str, code: str, vk: int) -> None:
        """Fallback key press via DOM KeyboardEvent on the active element."""
        client = self._require_client()
        key_json = json.dumps(key)
        code_json = json.dumps(code)
        alt_key = str(bool(mod_mask & 1)).lower()
        ctrl_key = str(bool(mod_mask & 2)).lower()
        meta_key = str(bool(mod_mask & 4)).lower()
        shift_key = str(bool(mod_mask & 8)).lower()
        js = f"""(() => {{
  const target = document.activeElement || document.body || document.documentElement;
  if (!target) return false;
  const opts = {{
    bubbles: true,
    cancelable: true,
    composed: true,
    key: {key_json},
    code: {code_json},
    keyCode: {int(vk)},
    which: {int(vk)},
    altKey: {alt_key},
    ctrlKey: {ctrl_key},
    metaKey: {meta_key},
    shiftKey: {shift_key}
  }};
  target.dispatchEvent(new KeyboardEvent('keydown', opts));
  target.dispatchEvent(new KeyboardEvent('keyup', opts));
  return true;
}})();"""
        client.send_command("Runtime.evaluate", {"expression": js, "returnByValue": True})

    def type_text(
        self,
        text: str,
        char_delay_ms: int = 5,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Insert Unicode/Thai text directly into the active element in the connected tab."""
        if not text:
            return
        if self._should_use_dom():
            self._dom_type_text(text, char_delay_ms=char_delay_ms, stop_event=stop_event)
            return

        client = self._require_client()
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        delay_s = max(0, int(char_delay_ms)) / 1000.0
        cmd_timeout = self._effective_input_timeout()

        try:
            for idx, ch in enumerate(normalized):
                if stop_event is not None and stop_event.is_set():
                    break
                if ch == "\n":
                    client.send_command(
                        "Input.dispatchKeyEvent",
                        {
                            "type": "rawKeyDown",
                            "key": "Enter",
                            "code": "Enter",
                            "windowsVirtualKeyCode": 13,
                            "nativeVirtualKeyCode": 13,
                            "text": "\r",
                        },
                        timeout=cmd_timeout,
                    )
                    client.send_command(
                        "Input.dispatchKeyEvent",
                        {
                            "type": "keyUp",
                            "key": "Enter",
                            "code": "Enter",
                            "windowsVirtualKeyCode": 13,
                            "nativeVirtualKeyCode": 13,
                        },
                        timeout=cmd_timeout,
                    )
                else:
                    client.send_command(
                        "Input.insertText",
                        {"text": ch},
                        timeout=cmd_timeout,
                    )

                if delay_s > 0.0 and idx < len(normalized) - 1:
                    if not self._sleep_interruptible(delay_s, stop_event=stop_event):
                        break
        except CDPTimeoutError:
            if self._input_mode != "auto":
                raise
            self._activate_dom_fallback("Input.insertText")
            remaining_text = normalized[idx:]
            if remaining_text:
                self._dom_type_text(
                    remaining_text, char_delay_ms=char_delay_ms, stop_event=stop_event
                )

    def _dom_type_text(
        self,
        text: str,
        char_delay_ms: int = 5,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Fallback Unicode text insertion via DOM value setters / execCommand."""
        client = self._require_client()
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        delay_s = max(0, int(char_delay_ms)) / 1000.0
        chunks = [normalized] if delay_s == 0.0 else list(normalized)

        for idx, chunk in enumerate(chunks):
            if stop_event is not None and stop_event.is_set():
                break
            chunk_json = json.dumps(chunk)
            js = f"""(() => {{
  const el = document.activeElement;
  if (!el) return false;
  const txt = {chunk_json};
  const tag = (el.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA') {{
    const start = typeof el.selectionStart === 'number' ? el.selectionStart : el.value.length;
    const end = typeof el.selectionEnd === 'number' ? el.selectionEnd : el.value.length;
    const nextVal = el.value.slice(0, start) + txt + el.value.slice(end);
    const proto = tag === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) {{
      desc.set.call(el, nextVal);
    }} else {{
      el.value = nextVal;
    }}
    try {{
      el.setSelectionRange(start + txt.length, start + txt.length);
    }} catch (e) {{}}
    el.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: txt, inputType: 'insertText' }}));
    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    return true;
  }}
  if (el.isContentEditable) {{
    document.execCommand('insertText', false, txt);
    return true;
  }}
  return false;
}})();"""
            client.send_command("Runtime.evaluate", {"expression": js, "returnByValue": True})
            if delay_s > 0.0 and idx < len(chunks) - 1:
                if not self._sleep_interruptible(delay_s, stop_event=stop_event):
                    break

    def start_in_page_picker(
        self,
        mode: str = "single",
        existing_points: list[tuple[int, int]] | None = None,
    ) -> None:
        """Inject an interactive full-viewport coordinate picker overlay into the page."""
        client = self._require_client()
        picker_mode = "multi" if mode == "multi" else "single"
        existing_json = json.dumps([[int(px), int(py)] for px, py in (existing_points or [])])
        mode_json = json.dumps(picker_mode)

        js = f"""(() => {{
  const old = document.getElementById('__ac_web_picker');
  if (old) old.remove();
  if (window.__ac_picker_cleanup) {{
    try {{ window.__ac_picker_cleanup(); }} catch (e) {{}}
  }}

  const mode = {mode_json};
  const existing = {existing_json};
  const state = {{ status: 'picking', points: [] }};
  window.__ac_picker_state = state;

  const host = document.body || document.documentElement;
  if (!host) return false;

  const root = document.createElement('div');
  root.id = '__ac_web_picker';
  root.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:rgba(15,23,42,0.28);cursor:crosshair;user-select:none;font-family:Segoe UI,Tahoma,sans-serif;';

  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('width', '100%');
  svg.setAttribute('height', '100%');
  svg.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none;';

  const vLine = document.createElementNS(svgNS, 'line');
  vLine.setAttribute('stroke', '#38BDF8');
  vLine.setAttribute('stroke-width', '1');
  vLine.setAttribute('stroke-dasharray', '4,4');

  const hLine = document.createElementNS(svgNS, 'line');
  hLine.setAttribute('stroke', '#38BDF8');
  hLine.setAttribute('stroke-width', '1');
  hLine.setAttribute('stroke-dasharray', '4,4');

  const pathLine = document.createElementNS(svgNS, 'polyline');
  pathLine.setAttribute('fill', 'none');
  pathLine.setAttribute('stroke', '#38BDF8');
  pathLine.setAttribute('stroke-width', '1.5');
  pathLine.setAttribute('stroke-dasharray', '5,4');

  const pinsGroup = document.createElementNS(svgNS, 'g');
  svg.appendChild(pathLine);
  svg.appendChild(vLine);
  svg.appendChild(hLine);
  svg.appendChild(pinsGroup);
  root.appendChild(svg);

  const hud = document.createElement('div');
  hud.style.cssText = 'position:fixed;top:14px;left:50%;transform:translateX(-50%);background:#0F172A;color:#F8FAFC;border:1px solid #38BDF8;border-radius:10px;padding:8px 14px;font-size:13px;box-shadow:0 6px 20px rgba(0,0,0,0.45);pointer-events:none;white-space:nowrap;';
  root.appendChild(hud);

  const updateHud = (x, y) => {{
    const hint = mode === 'single'
      ? 'คลิกซ้ายเพื่อเลือกจุด | Esc ยกเลิก'
      : `คลิกซ้ายเพิ่มจุด (เลือกแล้ว ${{state.points.length}}) | Backspace/Ctrl+Z ย้อนกลับ | คลิกขวา/Enter เสร็จสิ้น | Esc ยกเลิก`;
    hud.textContent = `พิกัดเว็บ X:${{x}}, Y:${{y}}  —  ${{hint}}`;
  }};

  const renderPins = () => {{
    while (pinsGroup.firstChild) pinsGroup.removeChild(pinsGroup.firstChild);
    const drawPin = (px, py, label, bg, border, opacity) => {{
      const g = document.createElementNS(svgNS, 'g');
      g.setAttribute('opacity', String(opacity));
      const c = document.createElementNS(svgNS, 'circle');
      c.setAttribute('cx', String(px));
      c.setAttribute('cy', String(py));
      c.setAttribute('r', '11');
      c.setAttribute('fill', bg);
      c.setAttribute('stroke', border);
      c.setAttribute('stroke-width', '2');
      const t = document.createElementNS(svgNS, 'text');
      t.setAttribute('x', String(px));
      t.setAttribute('y', String(py + 4));
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('fill', '#FFFFFF');
      t.setAttribute('font-size', '11');
      t.setAttribute('font-weight', 'bold');
      t.textContent = String(label);
      g.appendChild(c);
      g.appendChild(t);
      pinsGroup.appendChild(g);
    }};
    existing.forEach((pt, i) => drawPin(pt[0], pt[1], i + 1, '#334155', '#94A3B8', 0.65));
    state.points.forEach((pt, i) => drawPin(pt[0], pt[1], i + 1, '#0284C7', '#E0F2FE', 1.0));
    pathLine.setAttribute('points', state.points.map(p => `${{p[0]}},${{p[1]}}`).join(' '));
  }};

  const cleanup = () => {{
    window.removeEventListener('keydown', onKeyDown, true);
    window.removeEventListener('mousemove', onMouseMove, true);
    window.removeEventListener('mousedown', onMouseDown, true);
    window.removeEventListener('contextmenu', onContextMenu, true);
    if (root.parentNode) root.parentNode.removeChild(root);
    window.__ac_picker_cleanup = null;
  }};
  window.__ac_picker_cleanup = cleanup;

  const finish = (status) => {{
    state.status = status;
    cleanup();
  }};

  const onMouseMove = (e) => {{
    const x = Math.round(e.clientX);
    const y = Math.round(e.clientY);
    vLine.setAttribute('x1', String(x));
    vLine.setAttribute('x2', String(x));
    vLine.setAttribute('y1', '0');
    vLine.setAttribute('y2', String(window.innerHeight));
    hLine.setAttribute('x1', '0');
    hLine.setAttribute('x2', String(window.innerWidth));
    hLine.setAttribute('y1', String(y));
    hLine.setAttribute('y2', String(y));
    updateHud(x, y);
  }};

  const onMouseDown = (e) => {{
    e.preventDefault();
    e.stopPropagation();
    if (e.button === 0) {{
      const x = Math.round(e.clientX);
      const y = Math.round(e.clientY);
      state.points.push([x, y]);
      if (mode === 'single') {{
        finish('done');
      }} else {{
        renderPins();
        updateHud(x, y);
      }}
    }} else if (e.button === 2 && mode === 'multi') {{
      finish(state.points.length > 0 ? 'done' : 'cancelled');
    }}
  }};

  const onContextMenu = (e) => {{
    e.preventDefault();
    e.stopPropagation();
  }};

  const onKeyDown = (e) => {{
    e.preventDefault();
    e.stopPropagation();
    if (e.key === 'Escape') {{
      finish('cancelled');
    }} else if (e.key === 'Enter' && mode === 'multi') {{
      finish(state.points.length > 0 ? 'done' : 'cancelled');
    }} else if (mode === 'multi' && (e.key === 'Backspace' || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z'))) {{
      state.points.pop();
      renderPins();
      updateHud(0, 0);
    }}
  }};

  renderPins();
  updateHud(0, 0);
  window.addEventListener('keydown', onKeyDown, true);
  window.addEventListener('mousemove', onMouseMove, true);
  window.addEventListener('mousedown', onMouseDown, true);
  window.addEventListener('contextmenu', onContextMenu, true);
  host.appendChild(root);
  return true;
}})();"""
        client.send_command(
            "Runtime.evaluate",
            {"expression": js, "returnByValue": True},
        )

    def poll_in_page_picker(self) -> dict[str, Any] | None:
        """Read current status and picked points from window.__ac_picker_state."""
        client = self._require_client()
        res = client.send_command(
            "Runtime.evaluate",
            {"expression": "window.__ac_picker_state || null", "returnByValue": True},
        )
        result_obj = res.get("result", {})
        if isinstance(result_obj, dict):
            val = result_obj.get("value")
            if isinstance(val, dict):
                return val
        return None

    def cancel_in_page_picker(self) -> None:
        """Remove any active in-page picker overlay from the connected tab."""
        if not self.is_connected:
            return
        client = self._require_client()
        js = """(() => {
  if (window.__ac_picker_cleanup) {
    try { window.__ac_picker_cleanup(); } catch (e) {}
  }
  const el = document.getElementById('__ac_web_picker');
  if (el && el.parentNode) el.parentNode.removeChild(el);
  window.__ac_picker_state = null;
})();"""
        client.send_command("Runtime.evaluate", {"expression": js, "returnByValue": True})

    def update_in_page_pins(self, steps: list[Any], active_index: int = -1) -> None:
        """Render click-through numbered pin markers inside the connected web page."""
        client = self._require_client()
        pins: list[dict[str, Any]] = []
        for idx, step in enumerate(steps):
            action = getattr(step, "action", None)
            is_mouse = bool(getattr(action, "is_mouse", False))
            if not getattr(step, "enabled", True) or not is_mouse:
                continue
            pins.append(
                {
                    "num": idx + 1,
                    "x": int(getattr(step, "x", 0)),
                    "y": int(getattr(step, "y", 0)),
                    "active": idx == active_index,
                }
            )
        pins_json = json.dumps(pins)
        js = f"""(() => {{
  const pins = {pins_json};
  const host = document.body || document.documentElement;
  if (!host) return;
  let root = document.getElementById('__ac_web_pins');
  if (!root) {{
    root = document.createElement('div');
    root.id = '__ac_web_pins';
    root.style.cssText = 'position:fixed;inset:0;z-index:2147483646;pointer-events:none;overflow:hidden;';
    host.appendChild(root);
  }}
  while (root.firstChild) root.removeChild(root.firstChild);
  for (const p of pins) {{
    const el = document.createElement('div');
    const bg = p.active ? '#10B981' : '#0284C7';
    const border = p.active ? '#ECFDF5' : '#E0F2FE';
    const size = p.active ? 26 : 22;
    el.style.cssText = `position:fixed;left:${{p.x}}px;top:${{p.y}}px;width:${{size}}px;height:${{size}}px;margin-left:-${{size/2}}px;margin-top:-${{size/2}}px;border-radius:50%;background:${{bg}};border:2px solid ${{border}};color:#FFFFFF;font-family:Segoe UI,sans-serif;font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 8px rgba(0,0,0,0.45);pointer-events:none;`;
    el.textContent = String(p.num);
    root.appendChild(el);
  }}
}})();"""
        client.send_command("Runtime.evaluate", {"expression": js, "returnByValue": True})

    def clear_in_page_pins(self) -> None:
        """Remove rendered pin markers from the connected web page."""
        if not self.is_connected:
            return
        client = self._require_client()
        js = """(() => {
  const el = document.getElementById('__ac_web_pins');
  if (el && el.parentNode) el.parentNode.removeChild(el);
})();"""
        client.send_command("Runtime.evaluate", {"expression": js, "returnByValue": True})
