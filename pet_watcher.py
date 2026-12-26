"""
Antigravity-only Live2DViewerEX visibility & quote watcher.
- Uses ExAPI (ws://127.0.0.1:<app_port>/api, msg 13400) to move Rem off-screen when
  Antigravity.exe is NOT in foreground, and move her back when Antigravity.exe IS focused.
- Supports temporary "--peek" pop-ups (via peek_until.txt) when a task finishes,
  EXCEPT when a fullscreen game (e.g. ZenlessZoneZero.exe) is in foreground.
- Hides small stray lw.exe auxiliary/floating-ball windows (<=250x250, e.g. 128x128 white square).
- Sends a Rem Japanese+Chinese anime quote every 5 minutes while Antigravity is focused.
- Single-instance safe via pet_watcher.pid.
"""

import ctypes
import ctypes.wintypes as wt
import json
import os
import random
import socket
import struct
import subprocess
import threading
import time

from rem_say import load_show_pos, save_show_pos, ws_recv_frame, ws_send_json
from tts_player import ensure_audio, speak

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

SW_HIDE = 0
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

TARGET_PROCESS = os.environ.get("PET_TARGET_PROCESS", "antigravity.exe").strip().lower()
KEEP_STATE_PROCESSES = {"lw.exe", "lwui.exe"}
GAME_PROCESSES = {"zenlesszonezero.exe", "starrail.exe", "yuanshen.exe", "client-win64-shipping.exe"}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PEEK_FILE = os.path.join(BASE_DIR, "peek_until.txt")
LAST_SAY_FILE = os.path.join(BASE_DIR, "last_say.txt")
PID_FILE = os.path.join(BASE_DIR, "pet_watcher.pid")
LOG_FILE = os.path.join(BASE_DIR, "watcher.log")
APP_PORT_FILE = os.environ.get("LIVE2D_APP_PORT_FILE", r"C:\Program Files (x86)\Steam\steamapps\common\Live2DViewerEX\bin\app_port")

# Position when visible (right blank space of Antigravity) vs hidden (far off-screen)
SHOW_POS_X = 1100.0
SHOW_POS_Y = -120.0
HIDE_POS_X = 9999.0
HIDE_POS_Y = 9999.0

QUOTE_INTERVAL_SEC = 300.0
QUOTES_FILE = os.path.join(BASE_DIR, "rem_quotes.json")
DEFAULT_QUOTES = [
    ("ここから始めましょう。一から――いいえ、ゼロから！", "从这里开始吧。从一……不，从零开始！"),
    ("鬼がかってますね。", "真是鬼神附体般的厉害呢。"),
]


def load_quotes() -> list[tuple[str, str]]:
    try:
        with open(QUOTES_FILE, "r", encoding="utf-8") as f:
            items = json.load(f)
        return [(str(a), str(b)) for a, b in items if len(a) > 0]
    except Exception:
        return DEFAULT_QUOTES


REM_QUOTES = load_quotes()


def log(msg: str) -> None:
    try:
        ts = time.strftime("%H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def get_exapi_port() -> int:
    try:
        with open(APP_PORT_FILE, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return 10086


def is_exapi_alive() -> bool:
    port = get_exapi_port()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except Exception:
        return False


def is_lw_running() -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq lw.exe", "/NH"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            text=True,
            errors="ignore",
        )
        return "lw.exe" in out.lower()
    except Exception:
        return False


def send_rem_position(visible: bool) -> None:
    port = get_exapi_port()
    if visible:
        x, y = load_show_pos()
    else:
        x, y = HIDE_POS_X, HIDE_POS_Y
    payload = [{"msg": 13400, "msgId": 20, "data": {"id": 0, "posX": x, "posY": y}}]
    try:
        ws_send_json("127.0.0.1", port, "/api", payload)
        log(f"set_pos visible={visible} ({x}, {y})")
    except Exception as exc:
        log(f"set_pos failed: {exc}")


def send_rem_quote(delay_sec: float = 0.0) -> None:
    jp, cn = random.choice(REM_QUOTES)
    text = f"{jp}\n（{cn}）"
    port = get_exapi_port()

    def _do() -> None:
        if delay_sec > 0:
            time.sleep(delay_sec)
        payloads = [
            {"msg": 11000, "msgId": 10, "data": {"id": 0, "text": text, "duration": 15000}},
        ]
        try:
            ws_send_json("127.0.0.1", port, "/api", payloads)
            try:
                with open(LAST_SAY_FILE, "w", encoding="utf-8") as f:
                    f.write(str(time.time()))
            except Exception:
                pass
            speak(jp, force_jp=True)
        except Exception:
            pass

    if delay_sec > 0:
        threading.Thread(target=_do, daemon=True).start()
    else:
        _do()


def ensure_single_instance() -> None:
    if os.path.exists(PID_FILE):
        try:
            old_pid = int(open(PID_FILE, "r", encoding="utf-8").read().strip())
            if old_pid != os.getpid():
                subprocess.run(["taskkill", "/F", "/PID", str(old_pid)], capture_output=True)
        except Exception:
            pass
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def get_process_name_by_pid(pid: int) -> str:
    if not pid:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wt.DWORD(260)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def get_foreground_process_name() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return get_process_name_by_pid(pid.value)


def is_peek_active() -> bool:
    if not os.path.exists(PEEK_FILE):
        return False
    try:
        with open(PEEK_FILE, "r", encoding="utf-8") as f:
            ts = float(f.read().strip())
        return time.time() < ts
    except Exception:
        return False


def hide_stray_white_square(bring_overlay_top: bool | None = None) -> None:
    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if get_process_name_by_pid(pid.value) == "lw.exe":
            rect = wt.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if 50 < w <= 250 and 50 < h <= 250 and user32.IsWindowVisible(hwnd):
                    user32.ShowWindow(hwnd, SW_HIDE)
                elif bring_overlay_top is not None and w > 500 and h > 500 and user32.IsWindowVisible(hwnd):
                    z = HWND_TOPMOST if bring_overlay_top else HWND_NOTOPMOST
                    user32.SetWindowPos(hwnd, z, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        return True

    user32.EnumWindows(enum_cb, 0)


def send_ws_frame(sock: socket.socket, opcode: int, data: bytes) -> None:
    length = len(data)
    header = bytearray([0x80 | opcode])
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


def input_trigger_listener() -> None:
    """Trigger Rem quote+TTS on Left single-click over Rem (bottom-right area) or Alt+R,
    and Alt+P to pin the current mouse position as the fixed spot for the active model."""
    VK_LBUTTON = 0x01
    VK_MENU = 0x12
    VK_R = 0x52
    VK_P = 0x50
    last_trigger = 0.0
    last_pin = 0.0
    prev_l = False
    l_down_time = 0.0
    l_down_pos = (0, 0)
    prev_alt_r = False
    prev_alt_p = False

    while True:
        fg = get_foreground_process_name()
        if fg == TARGET_PROCESS or fg in KEEP_STATE_PROCESSES:
            now = time.time()
            l_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
            alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
            alt_r_down = alt_down and bool(user32.GetAsyncKeyState(VK_R) & 0x8000)
            alt_p_down = alt_down and bool(user32.GetAsyncKeyState(VK_P) & 0x8000)

            triggered = False
            if l_down and not prev_l:
                pt = wt.POINT()
                if user32.GetCursorPos(ctypes.byref(pt)):
                    l_down_time = now
                    l_down_pos = (pt.x, pt.y)
            elif not l_down and prev_l:
                pt = wt.POINT()
                if user32.GetCursorPos(ctypes.byref(pt)):
                    dt = now - l_down_time
                    dist = abs(pt.x - l_down_pos[0]) + abs(pt.y - l_down_pos[1])
                    # Tight hitbox centered dynamically around Rem's pinned spot (ignore drags & wide UI clicks)
                    sx, sy = load_show_pos()
                    sw = user32.GetSystemMetrics(0)
                    sh = user32.GetSystemMetrics(1)
                    cx = sw / 2.0 + sx
                    cy = sh / 2.0 - sy
                    # Cover full Rem body from head up to feet at bottom edge of screen
                    x_min, x_max = int(cx - 175), int(min(sw, cx + 175))
                    y_min, y_max = int(max(0, cy - 280)), int(sh)
                    in_rem_box = (x_min <= pt.x <= x_max) and (y_min <= pt.y <= y_max)
                    if dt < 0.35 and dist < 14 and in_rem_box:
                        triggered = True
                        log(f"click_trigger pos=({pt.x},{pt.y}) box=({x_min}..{x_max},{y_min}..{y_max}) fg={fg}")
            if fg == TARGET_PROCESS and alt_r_down and not prev_alt_r:
                triggered = True
                log("hotkey_trigger Alt+R")

            if triggered and (now - last_trigger > 1.2):
                last_trigger = now
                # Small delay so our ExAPI quote bubble always overwrites any native click bubble
                send_rem_quote(delay_sec=0.18)

            if fg == TARGET_PROCESS and alt_p_down and not prev_alt_p and (now - last_pin > 1.0):
                last_pin = now
                pt = wt.POINT()
                if user32.GetCursorPos(ctypes.byref(pt)):
                    sw = user32.GetSystemMetrics(0)
                    sh = user32.GetSystemMetrics(1)
                    nx = round(pt.x - sw / 2.0, 1)
                    ny = round(sh / 2.0 - pt.y, 1)
                    mid = save_show_pos(nx, ny)
                    send_rem_position(True)
                    try:
                        ws_send_json(
                            "127.0.0.1",
                            get_exapi_port(),
                            "/api",
                            [{"msg": 11000, "msgId": 25, "data": {"id": 0, "text": f"位置已固定 ({nx}, {ny})\n[模型 {mid}]", "duration": 4000}}],
                        )
                    except Exception:
                        pass
                    log(f"Pinned model {mid} pos=({nx}, {ny})")

            prev_l = l_down
            prev_alt_r = alt_r_down
            prev_alt_p = alt_p_down
        else:
            prev_l = False
            prev_alt_r = False
            prev_alt_p = False
        time.sleep(0.03)


def main() -> None:
    ensure_single_instance()
    try:
        open(LOG_FILE, "w", encoding="utf-8").close()
    except Exception:
        pass
    log(f"Watcher started (pid={os.getpid()}), loaded {len(REM_QUOTES)} quotes")

    threading.Thread(target=input_trigger_listener, daemon=True).start()

    last_visible: bool | None = None
    last_launch_attempt = 0.0
    last_resync = 0.0
    last_port = get_exapi_port()

    try:
        while True:
            fg = get_foreground_process_name()
            cur_port = get_exapi_port()
            if cur_port != last_port:
                last_port = cur_port
                last_visible = None

            if fg == TARGET_PROCESS and not is_exapi_alive() and not is_lw_running():
                now = time.time()
                if now - last_launch_attempt > 60.0:
                    os.startfile("steam://rungameid/616720")
                    last_launch_attempt = now
                    log("Launched Live2DViewerEX via Steam")

            # Task-finished --peek always pops Rem out (even over fullscreen games), then hides again
            if is_peek_active():
                want_visible = True
            elif fg in GAME_PROCESSES:
                want_visible = False
            elif fg == TARGET_PROCESS:
                want_visible = True
            elif fg in KEEP_STATE_PROCESSES:
                want_visible = last_visible if last_visible is not None else True
            else:
                want_visible = False

            now = time.time()
            if want_visible != last_visible:
                send_rem_position(want_visible)
                hide_stray_white_square(bring_overlay_top=want_visible)
                last_visible = want_visible
                last_resync = now
            elif want_visible and (now - last_resync > 5.0):
                send_rem_position(True)
                hide_stray_white_square(bring_overlay_top=True)
                last_resync = now

            time.sleep(0.25)
    except KeyboardInterrupt:
        log("Watcher stopped.")


if __name__ == "__main__":
    main()
