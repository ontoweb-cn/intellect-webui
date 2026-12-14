"""RustAgentBridge — JSON-RPC over stdio proxy for intellect-agent-rust.

Provides a thin async-compatible wrapper around the ``intellect-agent-rust``
subprocess, exposing synchronous RPC calls (``call``) and streaming RPC
(``start_streaming``) with event-to-SSE conversion.

Usage::

    bridge = RustAgentBridge()
    bridge.start()
    ping = bridge.call("ping", {})
    # ... use the bridge ...
    bridge.stop()

Environment variables:
    RUST_AGENT_BINARY      — Path to intellect-agent-rust binary
                             (default: ``intellect-agent-rust`` on PATH; legacy ``intellect-team-rust``
                             alias accepted as fallback until 2027-06-09)
    RUST_AGENT_STARTUP_S   — Max seconds to wait for ready event (default: 15)
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────────

_RUST_AGENT_BINARY_ENV = "RUST_AGENT_BINARY"
_DEFAULT_BINARY = "intellect-agent-rust"
# 兼容别名（同一产物，D-22 2026-12-14 起 webui 优先新名）：旧 webui 版本/
# 旧包仅有旧名时回退解析；别名随包发布至 2027-06-09 后移除。
_LEGACY_BINARY = "intellect-team-rust"
_STARTUP_TIMEOUT_S = int(os.environ.get("RUST_AGENT_STARTUP_S", "15"))
_READY_TIMEOUT_S = int(os.environ.get("RUST_AGENT_READY_TIMEOUT_S", "30"))

# ── Python-agent binary (方案 A) ──────────────────────────────────────
# The compiled `intellect-agent` binary (Nuitka) exposes run_agent:main.
# When launched with INTELLECT_AGENT_BRIDGE=stdio it runs the stdio
# JSON-RPC service (mirroring intellect-agent-rust's protocol) instead of
# the one-shot CLI.  WebUI drives it with the same bridge semantics.
_PYTHON_AGENT_BINARY_ENV = "PYTHON_AGENT_BINARY"
_DEFAULT_PYTHON_AGENT_BINARY = "intellect-agent"
_PYTHON_AGENT_BRIDGE_ENV = "INTELLECT_AGENT_BRIDGE"

# SSE event type mapping: Rust stdout JSON type → WebUI SSE type.
# Frontend (messages.js) expects these exact SSE event types: token,
# reasonong, tool, tool_complete, done, error.
_RUST_TO_SSE_TYPE = {
    "message.delta": "token",
    "reasoning.delta": "reasoning",
    "tool.start": "tool",
    "tool.progress": "tool_progress",
    "tool.complete": "tool_complete",
    "message.complete": "done",
    "error": "error",
}

# Field remapping for Rust → SSE conversion.
# Frontend (messages.js) expects these specific field names for each event type.
_RUST_TO_SSE_FIELDS = {
    "message.delta": {"text": "text"},
    "reasoning.delta": {"text": "text"},
    "tool.start": {"tool_id": "tid", "name": "name", "args": "args", "preview": "preview"},
    "tool.progress": {"tool_id": "tid", "preview": "preview"},
    "tool.complete": {"tool_id": "tid", "name": "name", "result": "result", "duration_s": "duration"},
    "message.complete": {"text": "text", "usage": "usage"},
    "error": {  # keep all fields, just rename the type
    },
}


def _resolve_binary_path(binary_name: str = _DEFAULT_BINARY, env_var: str = _RUST_AGENT_BINARY_ENV) -> str:
    """Resolve an agent stdio bridge binary path.

    Order: environment override → PATH lookup → default name.

    Deliberately no sibling-checkout probing: repos are independent
    (separation plan D7), so a build tree that happens to sit next to the WebUI
    must not silently become the runtime dependency.
    """
    explicit = os.environ.get(env_var, "").strip()
    if explicit:
        return explicit

    # Search PATH. 名字优先序（D-22）：新名在任意 PATH 目录命中即用，
    # 兼容别名仅在所有目录都无新名时回退（直至 2027-06-09）。
    candidates = [binary_name]
    if binary_name == _DEFAULT_BINARY:
        candidates.append(_LEGACY_BINARY)
    for name in candidates:
        for dir_candidate in os.environ.get("PATH", "").split(os.pathsep):
            candidate = Path(dir_candidate) / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)

    return binary_name  # trust the system PATH


def _resolve_python_agent_binary() -> str:
    """Resolve the compiled ``intellect-agent`` binary for the python backend.

    Order:
      1. ``PYTHON_AGENT_BINARY`` env override
      2. ``INTELLECT_WEBUI_AGENT_DIR/bin/intellect-agent``
      3. ``INTELLECT_HOME/intellect-agent/bin/intellect-agent`` (helm seed layout)
      4. sibling team build tree
      5. PATH lookup
      6. default name
    """
    explicit = os.environ.get(_PYTHON_AGENT_BINARY_ENV, "").strip()
    if explicit:
        return explicit

    candidates: list[Path] = []

    agent_dir_env = os.environ.get("INTELLECT_WEBUI_AGENT_DIR", "").strip()
    if agent_dir_env:
        candidates.append(Path(agent_dir_env).expanduser().resolve() / "bin" / _DEFAULT_PYTHON_AGENT_BINARY)

    try:
        from api.config import get_intellect_home, _AGENT_DIR
    except Exception:
        _AGENT_DIR = None
        get_intellect_home = None

    if _AGENT_DIR is not None:
        candidates.append(Path(_AGENT_DIR) / "bin" / _DEFAULT_PYTHON_AGENT_BINARY)
        candidates.append(Path(_AGENT_DIR) / _DEFAULT_PYTHON_AGENT_BINARY)

    if get_intellect_home is not None:
        try:
            home = get_intellect_home()
            candidates.append(Path(home) / "intellect-agent" / "bin" / _DEFAULT_PYTHON_AGENT_BINARY)
        except Exception:
            pass

    # 4. No sibling dist probing (separation plan D7): the WebUI must not pick
    #    up whatever release tarball happens to sit next to it.

    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)

    return _resolve_binary_path(_DEFAULT_PYTHON_AGENT_BINARY, _PYTHON_AGENT_BINARY_ENV)


def _to_sse_event(raw: dict) -> dict:
    """Convert a Rust stdout JSON event to a WebUI-compatible SSE dict.

    Falls back to identity when the event type is unknown so forward-
    compatible fields are not silently dropped.
    """
    raw_type = raw.get("type", "")
    sse_type = _RUST_TO_SSE_TYPE.get(raw_type)

    if sse_type is None:
        return raw  # pass through unknown types

    result = {"type": sse_type}
    field_map = _RUST_TO_SSE_FIELDS.get(raw_type, {})

    # error: flatten code and message
    if raw_type == "error":
        result["message"] = raw.get("message", "unknown error")
        if "code" in raw:
            result["code"] = raw["code"]
        return result

    # message.complete: flatten usage sub-object; pass through session.
    if raw_type == "message.complete":
        result["text"] = raw.get("text", "")
        if "session" in raw:
            result["session"] = raw["session"]
        usage = raw.get("usage", {})
        if isinstance(usage, dict):
            result["input_tokens"] = usage.get("input", 0)
            result["output_tokens"] = usage.get("output", 0)
            result["reasoning_tokens"] = usage.get("reasoning", 0)
        return result

    # Standard field remapping
    for rust_field, sse_field in field_map.items():
        if rust_field in raw:
            result[sse_field] = raw[rust_field]

    return result


# ── Bridge class ───────────────────────────────────────────────────────────────


class RustAgentBridge:
    """JSON-RPC over stdio proxy for the ``intellect-agent-rust`` subprocess.

    Manages the subprocess lifecycle, sends JSON-RPC requests via stdin,
    and reads responses / streaming events from stdout.

    Thread-safe: all RPC calls acquire ``_lock``; streaming callbacks fire
    on a dedicated background reader thread.
    """

    def __init__(self):
        self._binary = _resolve_binary_path()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._seq = 0
        self._ready = threading.Event()
        self._stderr_lines: list[str] = []
        self._stopped = False
        self._clarify_handler: callable | None = None

    def set_clarify_handler(self, handler: callable) -> None:
        """Set a handler for clarify_request events.

        The handler is called from the reader thread when a
        ``clarify_request`` event arrives on stdout.  It receives
        (clarify_id, question, choices) and must return the user's
        answer as a string.  The return value is written back to
        the Rust subprocess's stdin as a ``clarify_response``.
        """
        self._clarify_handler = handler

    # ── Lifecycle ──────────────────────────────────────────────────────

    def start(self, extra_env: dict[str, str] | None = None) -> None:
        """Launch the Rust subprocess and wait for the ``ready`` event.

        *extra_env* — additional environment variables merged into the
        subprocess environment (e.g. resolved API credentials).  These
        take precedence over inherited env vars but do not affect the
        parent Python process.
        """
        if self._proc is not None and self._proc.poll() is None:
            logger.info("RustAgentBridge: already running")
            return

        logger.info("RustAgentBridge: starting binary=%s", self._binary)
        sys.stderr.write(f"[RustAgentBridge] starting binary={self._binary}\n")
        sys.stderr.flush()
        self._stopped = False
        self._stderr_lines = []
        self._ready.clear()

        # Build subprocess environment: inherit parent + extra overrides.
        proc_env = os.environ.copy()
        if extra_env:
            proc_env.update(extra_env)

        try:
            self._proc = subprocess.Popen(
                [self._binary],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=proc_env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,  # line-buffered
            )
        except FileNotFoundError:
            logger.error(
                "RustAgentBridge: binary not found: %s. "
                "Set %s or ensure it is on PATH.",
                self._binary, _RUST_AGENT_BINARY_ENV,
            )
            raise RuntimeError(
                f"agent binary not found: '{self._binary}'. "
                f"Set {_RUST_AGENT_BINARY_ENV} or ensure it is on PATH."
            ) from None
        except OSError as e:
            logger.error("RustAgentBridge: failed to launch %s: %s", self._binary, e)
            raise RuntimeError(
                f"Failed to launch agent binary: {e}"
            ) from None

        # Stderr drainer (best-effort logging)
        stderr_thread = threading.Thread(
            target=self._drain_stderr,
            name="rust-agent-stderr",
            daemon=True,
        )
        stderr_thread.start()

        # Wait for the `ready` event line from stdout
        ready_line = self._proc.stdout.readline() if self._proc.stdout else ""
        if not ready_line:
            stderr_tail = "\n".join(self._stderr_lines[-10:])
            raise RuntimeError(
                f"RustAgentBridge: no ready line from binary. stderr tail:\n{stderr_tail}"
            )

        try:
            ready = json.loads(ready_line.strip())
            if ready.get("type") == "ready":
                logger.info(
                    "RustAgentBridge: ready (version=%s)",
                    ready.get("version", "?"),
                )
                self._ready.set()
            else:
                logger.warning(
                    "RustAgentBridge: unexpected first line: %s", ready_line.strip()
                )
        except json.JSONDecodeError:
            logger.warning(
                "RustAgentBridge: unparseable first line: %s", ready_line.strip()
            )

    def stop(self) -> None:
        """Terminate the Rust subprocess gracefully."""
        self._stopped = True
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return

        try:
            proc.terminate()
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.warning("RustAgentBridge: terminate timed out, killing")
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
        except Exception:
            pass
        finally:
            self._proc = None
            logger.info("RustAgentBridge: stopped")

    def restart(self) -> None:
        """Stop and re-start the subprocess."""
        self.stop()
        self.start()

    def cancel_streaming(self, session_id: str | None = None) -> None:
        """Send a cancel notification to abort the current streaming turn.

        The Rust handler looks up the cancel handle by *session_id*, so
        pass the session ID for the cancel to take effect.  When omitted
        the notification is still sent but the Rust side will return an
        ``invalid_params`` error.
        """
        if self._proc is None or self._proc.poll() is not None:
            return
        try:
            params: dict = {}
            if session_id:
                params["session_id"] = session_id
            req = json.dumps({
                "method": "cancel",
                "params": params,
            })
            with self._lock:
                if self._proc.stdin is not None:
                    self._proc.stdin.write(req + "\n")
                    self._proc.stdin.flush()
        except Exception:
            logger.debug("RustAgentBridge: cancel_streaming failed", exc_info=True)

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ── Stderr drainage ───────────────────────────────────────────────

    def _drain_stderr(self) -> None:
        """Background thread: read stderr lines into a bounded buffer."""
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            cleaned = line.rstrip("\n")
            if cleaned:
                self._stderr_lines.append(cleaned)
                self._stderr_lines = self._stderr_lines[-500:]
                logger.debug("[rust-agent-stderr] %s", cleaned)

    @property
    def stderr_tail(self) -> list[str]:
        return list(self._stderr_lines)

    # ── Synchronous RPC ───────────────────────────────────────────────

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict:
        """Send a JSON-RPC request and wait for the response.

        Returns the full response dict (with ``result`` or ``error`` key).
        Raises ``RuntimeError`` on subprocess failure.
        """
        self._ensure_alive()

        with self._lock:
            self._seq += 1
            req = json.dumps({
                "id": str(self._seq),
                "method": method,
                "params": params or {},
            })
            self._write_stdin(req)
            line = self._read_stdout_line()

        if line is None:
            raise RuntimeError(
                f"RustAgentBridge: no response for {method} "
                f"(stderr tail: {self._stderr_tail[-3:]})"
            )

        try:
            return json.loads(line)
        except json.JSONDecodeError as e:
            raise RuntimeError(
                f"RustAgentBridge: invalid JSON response for {method}: {line[:200]}"
            ) from e

    # ── Streaming RPC ─────────────────────────────────────────────────

    def start_streaming(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        on_event: Callable[[dict], None],
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Send a streaming JSON-RPC request.

        *on_event* is called for each event line received.
        *on_done* is called when the response line arrives.

        The caller is responsible for ensuring exclusive access to stdout
        during streaming (using with the lock or a dedicated transport).
        """
        self._ensure_alive()
        self._seq += 1
        req_id = str(self._seq)
        req = json.dumps({
            "id": req_id,
            "method": method,
            "params": params or {},
        })

        def _reader() -> None:
            try:
                while True:
                    line = self._read_stdout_line()
                    if line is None:
                        import sys as _sys
                        _sys.stderr.write("[RustAgentBridge] stream EOF (subprocess exited?)\n")
                        _sys.stderr.flush()
                        # Subprocess died before sending the response line.
                        # Call on_done so the streaming_done Event unblocks
                        # and the error path in _run_agent_streaming_rust
                        # can send terminal events to the frontend.
                        if on_done:
                            try:
                                on_done()
                            except Exception:
                                logger.exception("RustAgentBridge: on_done failed on EOF")
                        break

                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning(
                            "RustAgentBridge: unparseable stream line: %.200s", line
                        )
                        continue

                    # ── Clarify request interception ──────────────────
                    # The Rust agent sends a clarify_request when it needs
                    # user input.  We call the clarify handler (which
                    # blocks until the user responds), then write the
                    # response back to stdin so the agent can continue.
                    if msg.get("type") == "clarify_request" and self._clarify_handler:
                        try:
                            clarify_id = msg.get("clarify_id", "")
                            question = msg.get("question", "")
                            choices = msg.get("choices", [])
                            answer = self._clarify_handler(clarify_id, question, choices)
                            resp = json.dumps({
                                "type": "clarify_response",
                                "clarify_id": clarify_id,
                                "answer": answer or "",
                            })
                            self._write_stdin(resp)
                        except Exception:
                            logger.exception("RustAgentBridge: clarify_handler failed")
                        continue

                    # Event line (has "type" key, no "id")
                    if "type" in msg:
                        logger.debug(
                            "RustAgentBridge: event from stdout: type=%s",
                            msg.get("type", "?"),
                        )
                        try:
                            on_event(msg)
                        except Exception:
                            logger.exception("RustAgentBridge: on_event failed")
                        continue

                    # Response line (has "id" key) → streaming done
                    if msg.get("id") == req_id:
                        if msg.get("error"):
                            logger.warning(
                                "RustAgentBridge: stream error for %s: %s",
                                method, msg["error"].get("message", "unknown"),
                            )
                        if on_done:
                            try:
                                on_done()
                            except Exception:
                                logger.exception("RustAgentBridge: on_done failed")
                        return
            except Exception:
                logger.exception("RustAgentBridge: stream reader died")

        with self._lock:
            self._write_stdin(req)

        reader_thread = threading.Thread(
            target=_reader,
            name=f"rust-stream-{req_id}",
            daemon=True,
        )
        reader_thread.start()

    # ── Internal I/O ──────────────────────────────────────────────────

    def _ensure_alive(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            raise RuntimeError("RustAgentBridge: subprocess not running")

    def _write_stdin(self, text: str) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write(text + "\n")
        self._proc.stdin.flush()

    def _read_stdout_line(self) -> str | None:
        assert self._proc and self._proc.stdout
        line = self._proc.stdout.readline()
        return line.rstrip("\n") if line else None

    # ── Convenience ───────────────────────────────────────────────────

    def get_result(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call method and return just the ``result`` dict.

        Raises ``RuntimeError`` on JSON-RPC error responses.
        """
        resp = self.call(method, params)
        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(
                f"JSON-RPC error (code={err.get('code')}): {err.get('message', 'unknown')}"
            )
        result = resp.get("result", {})
        assert isinstance(result, dict)
        return result


# ── Python-agent bridge (方案 A) ────────────────────────────────────────
# Same JSON-RPC-over-stdio protocol as RustAgentBridge, but drives the
# Nuitka-compiled `intellect-agent` binary in stdio service mode.  The
# compiled binary exposes run_agent:main; with INTELLECT_AGENT_BRIDGE=stdio
# it runs the bridge service (see intellect-team/run_agent.py) instead of
# the one-shot CLI.  Reuses every protocol helper from the base class.


class PythonAgentBridge(RustAgentBridge):
    """JSON-RPC over stdio proxy for the compiled ``intellect-agent`` binary.

    Functionally identical to :class:`RustAgentBridge` — same line-delimited
    JSON-RPC and streaming-event protocol — but resolves and launches the
    Python agent binary and sets ``INTELLECT_AGENT_BRIDGE=stdio`` so the
    compiled binary enters bridge service mode.
    """

    def __init__(self):
        super().__init__()
        self._binary = _resolve_python_agent_binary()

    def start(self, extra_env: dict[str, str] | None = None) -> None:
        # Force stdio bridge service mode on the compiled binary.
        merged = dict(extra_env or {})
        merged.setdefault(_PYTHON_AGENT_BRIDGE_ENV, "stdio")
        super().start(extra_env=merged)

    @property
    def binary(self) -> str:
        return self._binary
