"""
Send speech bubble, motion, or expression to Live2DViewerEX via ExAPI (ws://127.0.0.1:10086/api).
Pure Python standard library (zero external dependencies).

Usage:
  python rem_say.py "搞定了，去测一下"
  python rem_say.py "别摸鱼了" --duration 4000 --motion TapBody --index 0
"""

import argparse
import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import socket
import struct
import sys
import time


APP_PORT_FILE = os.environ.get("LIVE2D_APP_PORT_FILE", r"C:\Program Files (x86)\Steam\steamapps\common\Live2DViewerEX\bin\app_port")
AUTOSAVE_FILE = r"C:\Program Files (x86)\Steam\steamapps\common\Live2DViewerEX\bin\save\autosave.dat"
PET_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pet_config.json")
DEFAULT_SHOW_POS = (1100.0, -120.0)


def get_current_model_id() -> str:
    try:
        with open(AUTOSAVE_FILE, "rb") as f:
            raw = f.read()
        key = raw[0] ^ ord("{")
        obj = json.loads(bytes(b ^ key for b in raw).decode("utf-8"))
        chars = obj.get("charDatas") or []
        if chars:
            return str(chars[0].get("workshopFileId") or "default")
    except Exception:
        pass
    return "default"


def load_show_pos() -> tuple[float, float]:
    model_id = get_current_model_id()
    try:
        with open(PET_CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        models = cfg.get("models") or {}
        if model_id in models:
            x, y = models[model_id]
            return float(x), float(y)
        if "default" in models:
            x, y = models["default"]
            return float(x), float(y)
    except Exception:
        pass
    return DEFAULT_SHOW_POS


def save_show_pos(x: float, y: float) -> str:
    model_id = get_current_model_id()
    cfg: dict = {"models": {}}
    try:
        with open(PET_CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        pass
    cfg.setdefault("models", {})[model_id] = [round(float(x), 1), round(float(y), 1)]
    with open(PET_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    return model_id


def is_antigravity_foreground() -> bool:
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return False
        try:
            buf = ctypes.create_unicode_buffer(260)
            size = wt.DWORD(260)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower() == "antigravity.exe"
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass
    return True


def ws_send_json(host: str, port: int, path: str, payloads: list[dict]) -> None:
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    handshake = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    )

    with socket.create_connection((host, port), timeout=2.0) as sock:
        sock.sendall(handshake.encode("ascii"))
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(1024)
            if not chunk:
                raise RuntimeError("WebSocket handshake failed: connection closed")
            resp += chunk
        if b"101 " not in resp.split(b"\r\n", 1)[0]:
            raise RuntimeError(f"WebSocket handshake rejected: {resp.decode('utf-8', 'ignore')}")

        for idx, obj in enumerate(payloads, start=1):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            length = len(data)
            header = bytearray([0x81])  # FIN + text frame
            if length < 126:
                header.append(0x80 | length)
            elif length < 65536:
                header.append(0x80 | 126)
                header.extend(struct.pack("!H", length))
            else:
                header.append(0x80 | 127)
                header.extend(struct.pack("!Q", length))
            mask = os.urandom(4)
            header.extend(mask)
            masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            sock.sendall(bytes(header) + masked)


def ws_recv_frame(sock: socket.socket) -> tuple[int, bytes] | None:
    hdr = b""
    while len(hdr) < 2:
        chunk = sock.recv(2 - len(hdr))
        if not chunk:
            return None
        hdr += chunk
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        ext = sock.recv(2)
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = sock.recv(8)
        length = struct.unpack("!Q", ext)[0]
    mask_key = sock.recv(4) if masked else b""
    payload = bytearray()
    while len(payload) < length:
        chunk = sock.recv(length - len(payload))
        if not chunk:
            return None
        payload.extend(chunk)
    if masked:
        payload = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return opcode, bytes(payload)


def _extract_esp_text(text: str) -> str:
    # ESP GB2312 font renders Chinese crisply; prefer parenthetical Chinese line if present.
    t = text.replace("\\n", "\n").strip()
    if "\n" in t:
        tail = t.split("\n", 1)[1].strip()
        if tail.startswith("（") and tail.endswith("）"):
            tail = tail[1:-1].strip()
        elif tail.startswith("(") and tail.endswith(")"):
            tail = tail[1:-1].strip()
        if tail:
            return tail[:72]
    return t.replace("\n", " ")[:72]


def sync_bubble_to_esp(text: str, duration_ms: int = 12000) -> None:
    if os.environ.get("REM_ESP_SYNC", "1") == "0":
        return
    esp_text = _extract_esp_text(text)
    if not esp_text:
        return
    payload = json.dumps(
        {"rem_say": esp_text, "dur": max(2000, min(60000, int(duration_ms)))},
        ensure_ascii=False,
    )

    # 1. Wi-Fi HTTP sync if ESP32_IP is set
    esp_ip = os.environ.get("ESP32_IP", "").strip()
    if esp_ip:
        try:
            import urllib.request

            req = urllib.request.Request(
                f"http://{esp_ip}/api/pc_stats",
                data=payload.encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.2):
                return
        except Exception:
            pass

    # 2. USB serial auto-detect (ESP32-S3 VID=0x303A)
    try:
        import serial
        import serial.tools.list_ports

        port = None
        for p in serial.tools.list_ports.comports():
            if p.vid == 0x303A:
                port = p.device
                break
        if not port:
            return
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = 115200
        ser.timeout = 0.5
        ser.write_timeout = 0.5
        ser.dtr = False
        ser.rts = False
        ser.open()
        try:
            time.sleep(0.08)
            ser.write((payload + "\n").encode("utf-8"))
            ser.flush()
            time.sleep(0.05)
        finally:
            ser.close()
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Control Live2DViewerEX Rem via ExAPI")
    parser.add_argument("text", nargs="?", default="", help="Text bubble to show")
    parser.add_argument("--duration", type=int, default=15000, help="Bubble duration in ms (default 15000)")
    parser.add_argument("--model", type=int, default=0, help="Model index (default 0)")
    parser.add_argument("--motion", default="", help="Motion group (e.g. TapBody, Idle)")
    parser.add_argument("--index", type=int, default=0, help="Motion index")
    parser.add_argument("--exp", default="", help="Expression name")
    parser.add_argument("--port", type=int, default=0, help="ExAPI port (auto-detect from app_port if 0)")
    parser.add_argument("--peek", action="store_true", help="Temporarily show pet if hidden (unless gaming)")
    parser.add_argument("--quiet", action="store_true", help="Disable TTS voice for this message")
    parser.add_argument("--speak", action="store_true", help="(Default on) Speak text aloud via edge-tts")
    parser.add_argument("--say", default="", help="Optional separate TTS text (e.g. Japanese line)")
    args = parser.parse_args()
    if args.text:
        args.text = args.text.replace("\\n", "\n")

    if args.port <= 0:
        app_port_file = os.environ.get("LIVE2D_APP_PORT_FILE", r"C:\Program Files (x86)\Steam\steamapps\common\Live2DViewerEX\bin\app_port")
        try:
            with open(app_port_file, "r", encoding="utf-8") as f:
                args.port = int(f.read().strip())
        except Exception:
            args.port = 10086

    if not args.peek and not is_antigravity_foreground():
        return

    # Pre-synthesize/fetch audio BEFORE peeking & showing bubble so bubble and voice start in exact sync
    tts_text = ""
    mp3_path = ""
    if not args.quiet:
        tts_text = args.say
        if not tts_text and args.text:
            # Strip trailing parenthetical translation line like "\n（中文）"
            tts_text = args.text.split("\n", 1)[0].strip()
        if tts_text:
            try:
                from tts_player import ensure_audio
                mp3_path = ensure_audio(tts_text)
            except Exception:
                mp3_path = ""

    if args.peek:
        peek_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "peek_until.txt")
        with open(peek_file, "w", encoding="utf-8") as f:
            f.write(str(time.time() + (args.duration / 1000.0) + 0.5))
        sx, sy = load_show_pos()
        try:
            ws_send_json(
                "127.0.0.1",
                args.port,
                "/api",
                [{"msg": 13400, "msgId": 0, "data": {"id": 0, "posX": sx, "posY": sy}}],
            )
            time.sleep(0.18)
        except Exception as exc:
            print(f"ExAPI unreachable on port {args.port}: {exc}", file=sys.stderr)
            sys.exit(1)

    payloads: list[dict] = []
    if args.text:
        payloads.append(
            {
                "msg": 11000,
                "msgId": 1,
                "data": {"id": args.model, "text": args.text, "duration": args.duration},
            }
        )
    if args.motion:
        payloads.append(
            {
                "msg": 13200,
                "msgId": 2,
                "data": {"id": args.model, "group": args.motion, "index": args.index},
            }
        )
    if args.exp:
        payloads.append(
            {
                "msg": 13300,
                "msgId": 3,
                "data": {"id": args.model, "name": args.exp},
            }
        )

    if not payloads:
        print("Nothing to send.")
        return

    try:
        ws_send_json("127.0.0.1", args.port, "/api", payloads)
    except Exception as exc:
        print(f"ExAPI unreachable on port {args.port}: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.text:
        sync_bubble_to_esp(args.text, args.duration)

    if tts_text:
        last_say_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_say.txt")
        def _mark_last_say() -> None:
            try:
                with open(last_say_file, "w", encoding="utf-8") as f:
                    f.write(str(time.time()))
            except Exception:
                pass
        _mark_last_say()
        if mp3_path:
            from tts_player import play_mp3_blocking
            play_mp3_blocking(mp3_path)
        else:
            from tts_player import speak
            speak(tts_text, blocking=True)
        _mark_last_say()


if __name__ == "__main__":
    main()
