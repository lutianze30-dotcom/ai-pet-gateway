"""
Antigravity Stop-hook fallback for Rem desktop pet.
Every time a turn finishes (foreground or background, chat or tool call),
if rem_say.py did not already speak within the last 35 seconds,
rotates through 8 gentle Rem completion lines (cached locally via Fish Audio).
"""

import json
import os
import random
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LAST_SAY_FILE = os.path.join(BASE_DIR, "last_say.txt")
LAST_IDX_FILE = os.path.join(BASE_DIR, "last_done_idx.txt")
REM_SAY = os.path.join(BASE_DIR, "rem_say.py")
COOLDOWN_SEC = 35.0

DONE_LINES = [
    ("終わりましたよ、りくさん。", "搞定啦，东云陆。"),
    ("お待たせしました、りくさん。もう大丈夫ですよ。", "久等啦，东云陆，已经弄好了哦。"),
    ("返事が届いていますよ、りくさん。見てみてくださいね。", "回复来了哦，东云陆，快来看看吧。"),
    ("はい、できましたよ。いつでも確認できます。", "好啦，弄完了，随时可以查看。"),
    ("りくさん、準備が整いましたよ。", "东云陆，这边已经准备好啦。"),
    ("ふう、片付きましたね。お疲れさまです、りくさん。", "呼，搞定了呢。辛苦啦，东云陆。"),
    ("お呼びですよ、りくさん。確認をお願いしますね。", "喊你呢，东云陆，麻烦看一下哦。"),
    ("新しいお返事ですよ、りくさん。ゆっくりどうぞ。", "有新回复哦，东云陆，慢慢看就好。"),
]


def pick_line() -> tuple[str, str]:
    last_idx = -1
    try:
        if os.path.exists(LAST_IDX_FILE):
            last_idx = int(open(LAST_IDX_FILE, "r", encoding="utf-8").read().strip())
    except Exception:
        pass
    choices = [i for i in range(len(DONE_LINES)) if i != last_idx]
    idx = random.choice(choices) if choices else 0
    try:
        with open(LAST_IDX_FILE, "w", encoding="utf-8") as f:
            f.write(str(idx))
    except Exception:
        pass
    return DONE_LINES[idx]


def spoke_recently() -> bool:
    if not os.path.exists(LAST_SAY_FILE):
        return False
    try:
        with open(LAST_SAY_FILE, "r", encoding="utf-8") as f:
            ts = float(f.read().strip())
        return (time.time() - ts) < COOLDOWN_SEC
    except Exception:
        return False


def main() -> None:
    payload = {}
    try:
        raw = sys.stdin.read()
        if raw and raw.strip():
            payload = json.loads(raw)
    except Exception:
        pass

    # Always satisfy Antigravity hook JSON contract immediately
    print("{}", flush=True)

    if payload.get("terminationReason") == "USER_CANCELED":
        return
    if payload.get("fullyIdle") is False:
        return
    if spoke_recently():
        return

    jp, cn = pick_line()
    bubble = f"{jp}\n（{cn}）"

    try:
        subprocess.Popen(
            [
                sys.executable,
                REM_SAY,
                bubble,
                "--say",
                jp,
                "--peek",
            ],
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


if __name__ == "__main__":
    main()
