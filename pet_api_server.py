"""
Lightweight local HTTP REST API for the Rem desktop pet (and optional ESP32-S3 sync).
Pure Python standard library (zero external dependencies).

Endpoints:
  GET  /status   -> health & API info
  POST /say      -> {"text": "表示文字", "say": "朗读日语", "duration": 12000, "motion": "Idle", "peek": true, "esp_ip": ""}
  POST /preset   -> {"event": "build_ok" | "build_fail" | "test_ok" | "done" | "break", "detail": ""}

Run:
  python pet_api_server.py
  python pet_api_server.py --port 18765
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REM_SAY_SCRIPT = os.path.join(BASE_DIR, "rem_say.py")

PRESETS = {
    "build_ok": (
        "ビルドが成功しました！\n（编译通过了，干得漂亮！）",
        "ビルドが成功しました！",
        "TapBody",
    ),
    "build_fail": (
        "エラーが出ました…確認しましょう\n（编译报错了，快去看一眼日志）",
        "エラーが出ました、確認しましょう",
        "Idle",
    ),
    "test_ok": (
        "テストが全部通りましたよ！\n（测试全部通过！）",
        "テストが全部通りましたよ！",
        "TapBody",
    ),
    "done": (
        "タスクが完了しました\n（任务已完成，可以验收了）",
        "タスクが完了しました",
        "Idle",
    ),
    "break": (
        "少し休憩しませんか？\n（连续写很久了，喝口水歇一下吧）",
        "少し休憩しませんか？",
        "Idle",
    ),
}


def forward_to_esp(esp_ip: str, text: str) -> None:
    if not esp_ip or not text:
        return
    try:
        clean = text.replace("\n", " ")[:120]
        url = f"http://{esp_ip}/api/quote?q={urllib.parse.quote(clean)}"
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, timeout=2.5):
            pass
    except Exception:
        pass


def trigger_rem_say(text: str, say: str = "", duration: int = 12000, motion: str = "Idle", peek: bool = True) -> None:
    cmd = [sys.executable, REM_SAY_SCRIPT, text, "--duration", str(int(duration)), "--motion", motion]
    if say:
        cmd.extend(["--say", say])
    if peek:
        cmd.append("--peek")
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(cmd, cwd=BASE_DIR, creationflags=creationflags)
    except Exception as e:
        print(f"[pet_api] rem_say error: {e}", file=sys.stderr)


class PetApiHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args) -> None:
        # Keep console quiet unless error
        return

    def do_OPTIONS(self) -> None:
        self._send_json(200, {"ok": True})

    def do_GET(self) -> None:
        if self.path.startswith("/status") or self.path.startswith("/health") or self.path == "/":
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "rem-pet-api",
                    "endpoints": ["GET /status", "POST /say", "POST /preset"],
                    "presets": list(PRESETS.keys()),
                },
            )
            return
        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            self._send_json(400, {"ok": False, "error": "invalid_json"})
            return

        esp_ip = str(data.get("esp_ip") or os.environ.get("ESP32_IP") or "").strip()

        if self.path.startswith("/say"):
            text = str(data.get("text") or "").strip()
            if not text:
                self._send_json(400, {"ok": False, "error": "missing_text"})
                return
            say = str(data.get("say") or "").strip()
            duration = int(data.get("duration") or 12000)
            motion = str(data.get("motion") or "Idle").strip()
            peek = bool(data.get("peek", True))

            threading.Thread(
                target=trigger_rem_say,
                args=(text, say, duration, motion, peek),
                daemon=True,
            ).start()
            if esp_ip:
                threading.Thread(target=forward_to_esp, args=(esp_ip, text), daemon=True).start()

            self._send_json(200, {"ok": True, "queued": True, "esp_forwarded": bool(esp_ip)})
            return

        if self.path.startswith("/preset"):
            event = str(data.get("event") or "done").strip()
            detail = str(data.get("detail") or "").strip()
            text, say, motion = PRESETS.get(event, PRESETS["done"])
            if detail:
                text = f"{text}\n{detail}"

            threading.Thread(
                target=trigger_rem_say,
                args=(text, say, 12000, motion, True),
                daemon=True,
            ).start()
            if esp_ip:
                threading.Thread(target=forward_to_esp, args=(esp_ip, text), daemon=True).start()

            self._send_json(200, {"ok": True, "event": event, "esp_forwarded": bool(esp_ip)})
            return

        self._send_json(404, {"ok": False, "error": "not_found"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Rem desktop pet local HTTP API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), PetApiHandler)
    print(f"Rem Pet API listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
