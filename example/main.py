#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TCP JSON client for kws/asr/llm/melotts pipeline.

Added features:
- Set WM8960 speaker volume on startup via amixer (set_wm8960_volume_stable("121"))
- Integrate WhisPlayBoard button detection:
  when button is pressed, send {"action":"trigger"} to the actual KWS work_id returned by server.
"""

import argparse
import json
import socket
import threading
import uuid
import subprocess
import sys
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, List

# ---------- Display (WhisPlayScroller wrapper) ----------
try:
    from WhisPlayUtils import WhisPlayScroller
except Exception:
    WhisPlayScroller = None

# ---------- Optional: WhisPlayBoard button ----------
try:
    sys.path.append(os.path.abspath("../Driver"))
    from WhisPlay import WhisPlayBoard
except Exception:
    WhisPlayBoard = None


# ---------- Audio volume helper ----------
def set_wm8960_volume_stable(volume_level: str):
    """
    Set the 'Speaker' volume for the wm8960 sound card using amixer.

    Args:
        volume_level: e.g. "90%" or "121"
    """
    card_name = "wm8960soundcard"
    control_name = "Speaker"
    device_arg = f"hw:{card_name}"
    command = ["amixer", "-D", device_arg, "sset", control_name, volume_level]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
        print(f"INFO: Set '{control_name}' volume to {volume_level} on card '{card_name}'.")
    except subprocess.CalledProcessError as e:
        print("ERROR: Failed to execute amixer.", file=sys.stderr)
        print(f"Command: {' '.join(command)}", file=sys.stderr)
        print(f"Return Code: {e.returncode}", file=sys.stderr)
        print(f"Error Output:\n{e.stderr}", file=sys.stderr)
    except FileNotFoundError:
        print("ERROR: 'amixer' not found. Please install it and ensure it is in PATH.", file=sys.stderr)


class ScreenDisplay:
    """
    Keeps a single scroller instance and updates content by re-displaying.
    If WhisPlayScroller is not available, falls back to console printing.
    """

    def __init__(self, font_path="AliBaBa_PuHuiTi_R_38.ttf", font_size=24):
        self.font_path = font_path
        self.font_size = font_size
        self._lock = threading.Lock()
        self._content = ""
        self._scroller = None
        if WhisPlayScroller is not None:
            self._scroller = WhisPlayScroller(font_path=self.font_path, font_size=self.font_size)

    def clear(self):
        with self._lock:
            self._content = ""
        self.render()

    def set_text(self, text: str):
        with self._lock:
            self._content = text
        self.render()

    def append(self, text: str):
        if not text:
            return
        with self._lock:
            self._content += text
        self.render()

    def append_line(self, text: str):
        if text is None:
            return
        with self._lock:
            if self._content and not self._content.endswith("\n"):
                self._content += "\n"
            self._content += text
        self.render()

    def get(self) -> str:
        with self._lock:
            return self._content

    def render(self):
        content = self.get()
        if self._scroller is None:
            # Minimal console "refresh"
            print("\n===== SCREEN =====")
            print(content)
            print("==================\n")
            return

        # Re-display. loop=False to avoid blocking; adjust if your API differs.
        try:
            self._scroller.display_content(
                text=content,
                sticker_path="",
                speed=2,
                loop=False,
            )
        except Exception as e:
            print(f"[display] render error: {e}\n{content}")

    def close(self):
        if self._scroller is not None:
            try:
                self._scroller.close()
            except Exception:
                pass


# ---------- TCP JSON client ----------
class TcpJsonClient:
    """
    Assumes server responses are newline-delimited JSON (NDJSON).
    """

    def __init__(self, host="127.0.0.1", port=10001, timeout=60.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock: Optional[socket.socket] = None
        self._rx_buf = b""
        self._lock = threading.Lock()

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock.settimeout(self.timeout)

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def send_json(self, payload: Dict[str, Any]):
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            assert self.sock is not None, "Socket not connected"
            self.sock.sendall(data)

    def _recv_some(self) -> bytes:
        assert self.sock is not None, "Socket not connected"
        return self.sock.recv(4096)

    def recv_json(self) -> Dict[str, Any]:
        """
        Receive exactly one JSON object (newline-delimited).
        """
        while True:
            if b"\n" in self._rx_buf:
                line, self._rx_buf = self._rx_buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                return json.loads(line.decode("utf-8", errors="replace"))
            chunk = self._recv_some()
            if not chunk:
                raise ConnectionError("Server closed connection")
            self._rx_buf += chunk

    def recv_json_stream(self):
        """
        Generator yielding JSON objects as they arrive (newline-delimited).
        """
        while True:
            yield self.recv_json()


# ---------- Protocol helpers ----------
def new_request_id() -> str:
    return str(uuid.uuid4())


def assert_ok(resp: Dict[str, Any]):
    err = resp.get("error") or {}
    code = err.get("code", 0)
    msg = err.get("message", "")
    if code != 0:
        raise RuntimeError(f"Server error code={code}, message={msg}")


def make_setup_kws(kws_text="小明小明") -> Dict[str, Any]:
    return {
        "request_id": new_request_id(),
        "work_id": "kws",
        "action": "setup",
        "object": "kws.setup",
        "data": {
            "model": "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01",
            "response_format": "kws.bool",
            "input": "sys.pcm",
            "enoutput": True,
            "kws": kws_text,
            "enwake_audio": True,
        },
    }


def make_setup_asr(kws_work_id: str) -> Dict[str, Any]:
    return {
        "request_id": new_request_id(),
        "work_id": "asr",
        "action": "setup",
        "object": "asr.setup",
        "data": {
            "model": "sense-voice-small-10s-axcl",
            "response_format": "asr.utf-8.stream",
            "input": [kws_work_id, "sys.pcm"],
            "enoutput": True,
        },
    }


def make_setup_llm(kws_work_id: str, asr_work_id: str) -> Dict[str, Any]:
    return {
        "request_id": new_request_id(),
        "work_id": "llm",
        "action": "setup",
        "object": "llm.setup",
        "data": {
            "model": "qwen2.5-HA-0.5B-ctx-axcl",
            "response_format": "llm.utf-8.stream",
            "input": [kws_work_id, asr_work_id],
            "enoutput": True,
            "max_token_len": 256,
            "prompt": "You are a knowledgeable assistant capable of answering various questions and providing information.",
        },
    }


def make_setup_melotts(kws_work_id: str, llm_work_id: str) -> Dict[str, Any]:
    return {
        "request_id": new_request_id(),
        "work_id": "melotts",
        "action": "setup",
        "object": "melotts.setup",
        "data": {
            "model": "melotts-zh-cn-axcl",
            "response_format": "sys.pcm",
            "input": [kws_work_id, llm_work_id],
            "enoutput": False,
        },
    }


def make_exit(work_id: str) -> Dict[str, Any]:
    return {
        "request_id": new_request_id(),
        "work_id": work_id,
        "action": "exit",
    }


def make_trigger(work_id: str) -> Dict[str, Any]:
    """
    Trigger the already-setup KWS unit by its actual server returned work_id.
    """
    return {
        "request_id": new_request_id(),
        "work_id": work_id,
        "action": "trigger",
    }


@dataclass
class WorkIds:
    kws: Optional[str] = None
    asr: Optional[str] = None
    llm: Optional[str] = None
    melotts: Optional[str] = None
    all_created: List[str] = field(default_factory=list)

    def add(self, wid: Optional[str]):
        if wid and wid not in self.all_created:
            self.all_created.append(wid)


# ---------- Main app ----------
class App:
    def __init__(self, host: str, port: int, kws_text: str, volume: str = "121", enable_board: bool = True):
        self.client = TcpJsonClient(host, port)
        self.display = ScreenDisplay()
        self.workids = WorkIds()
        self.kws_text = kws_text

        # Text composition state
        self._asr_text = ""
        self._llm_text = ""

        # Set audio volume on startup
        if volume:
            set_wm8960_volume_stable(volume)

        # Init WhisPlayBoard and register button callback (optional)
        self.board = None
        if enable_board and WhisPlayBoard is not None:
            try:
                self.board = WhisPlayBoard()
                self.board.on_button_press(self.on_button_pressed)
                print("INFO: WhisPlayBoard initialized; button callback registered.")
            except Exception as e:
                print(f"WARNING: WhisPlayBoard init failed: {e}")
                self.board = None

    def on_button_pressed(self):
        """
        Button callback: send a trigger action to the actual KWS work_id.
        """
        wid = self.workids.kws
        if not wid:
            print("INFO: Button pressed but KWS work_id is not ready yet; ignoring.")
            return
        try:
            self.client.send_json(make_trigger(wid))
            print(f"INFO: Sent KWS trigger to work_id={wid}")
        except Exception as e:
            print(f"ERROR: Failed to send KWS trigger: {e}")

    def _refresh_screen(self):
        # LLM text is displayed after ASR text on a new line
        combined = self._asr_text
        if self._llm_text:
            if combined and not combined.endswith("\n"):
                combined += "\n"
            combined += self._llm_text
        self.display.set_text(combined)

    def setup_pipeline(self):
        # KWS setup
        self.client.send_json(make_setup_kws(self.kws_text))
        resp = self.client.recv_json()
        assert_ok(resp)
        self.workids.kws = resp.get("work_id")
        self.workids.add(self.workids.kws)

        # ASR setup
        self.client.send_json(make_setup_asr(self.workids.kws))
        resp = self.client.recv_json()
        assert_ok(resp)
        self.workids.asr = resp.get("work_id")
        self.workids.add(self.workids.asr)

        # LLM setup
        self.client.send_json(make_setup_llm(self.workids.kws, self.workids.asr))
        resp = self.client.recv_json()
        assert_ok(resp)
        self.workids.llm = resp.get("work_id")
        self.workids.add(self.workids.llm)

        # MeloTTS setup
        self.client.send_json(make_setup_melotts(self.workids.kws, self.workids.llm))
        resp = self.client.recv_json()
        assert_ok(resp)
        self.workids.melotts = resp.get("work_id")
        self.workids.add(self.workids.melotts)

        print("INFO: Pipeline initialized successfully.")
        print(f"INFO: kws={self.workids.kws}, asr={self.workids.asr}, llm={self.workids.llm}, melotts={self.workids.melotts}")

    def handle_message(self, msg: Dict[str, Any]):
        assert_ok(msg)
        obj = msg.get("object")
        data = msg.get("data")

        # KWS trigger event: {"object":"kws.bool","data":true}
        if obj == "kws.bool" and data is True:
            self._asr_text = ""
            self._llm_text = ""
            self.display.clear()
            return

        # ASR stream: {"object":"asr.utf-8.stream","data":{"delta":"...","finish":true/false}}
        if obj == "asr.utf-8.stream" and isinstance(data, dict):
            delta = data.get("delta", "")
            if delta:
                self._asr_text += delta
                self._refresh_screen()
            return

        # LLM stream: {"object":"llm.utf-8.stream","data":{"delta":"...","finish":...}}
        if obj == "llm.utf-8.stream" and isinstance(data, dict):
            delta = data.get("delta", "")
            if delta:
                self._llm_text += delta
                self._refresh_screen()
            return

        # Other messages can be logged if needed:
        # print("RX:", msg)

    def run(self):
        self.client.connect()
        try:
            self.setup_pipeline()
            for msg in self.client.recv_json_stream():
                self.handle_message(msg)
        finally:
            self.shutdown()

    def shutdown(self):
        # Best-effort exit for each created work_id (reverse order)
        for wid in reversed(self.workids.all_created):
            try:
                self.client.send_json(make_exit(wid))
            except Exception as e:
                print(f"[exit] failed to send exit for {wid}: {e}")

        # Cleanup board/display/socket
        try:
            if self.board is not None:
                try:
                    self.board.cleanup()
                except Exception:
                    pass
            self.display.close()
        finally:
            self.client.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=10001)
    ap.add_argument("--kws", default="小明小明", help="wake word text")
    ap.add_argument("--volume", default="121", help="wm8960 Speaker volume (e.g. 121 or 90%%)")
    ap.add_argument("--no-board", action="store_true", help="disable WhisPlayBoard button trigger")
    args = ap.parse_args()

    app = App(args.host, args.port, args.kws, volume=args.volume, enable_board=(not args.no_board))
    try:
        app.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()