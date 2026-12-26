"""
Lightweight zero-window Japanese/Chinese TTS player.
- Japanese: Fish Audio API (`s3-pro-free` by default, reads `.env`) with permanent local MP3 cache.
- Automatic silent fallback to `edge-tts` if Fish Audio is unconfigured, offline, or rate-limited.
- Chinese: `edge-tts`.
- Playback via Windows `winmm.dll`, linearly following Live2DViewerEX's voice volume & mute toggle.
"""

import asyncio
import ctypes
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

import edge_tts

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "voice_cache")
ENV_FILE = os.path.join(BASE_DIR, ".env")
os.makedirs(CACHE_DIR, exist_ok=True)

JP_VOICE = "ja-JP-NanamiNeural"
JP_PITCH = "+4Hz"
CN_VOICE = "zh-CN-XiaoxiaoNeural"
CN_PITCH = "+2Hz"

FISH_TTS_URL = "https://api.fish.audio/v1/tts"
FISH_DEFAULT_MODEL = "s3-pro-free"

_play_lock = threading.Lock()
_TTS_MUTEX_NAME = "Local\\AntigravityRemTtsMutex"
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_WAIT_TIMEOUT_MS = 30000


def _load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if os.path.exists(ENV_FILE):
        try:
            with open(ENV_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
        except Exception:
            pass
    for k in ("FISH_API_KEY", "FISH_REFERENCE_ID", "FISH_MODEL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def has_japanese_kana(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u309f\u30a0-\u30ff]", text))


def get_cache_path(text: str, voice: str, pitch: str) -> str:
    h = hashlib.md5(f"{voice}|{pitch}|{text}".encode("utf-8")).hexdigest()[:16]
    return os.path.join(CACHE_DIR, f"{h}.mp3")


def get_fish_cache_path(text: str, ref_id: str, model: str) -> str:
    h = hashlib.md5(f"fish|{model}|{ref_id}|{text}".encode("utf-8")).hexdigest()[:16]
    return os.path.join(CACHE_DIR, f"fish_{ref_id[:8]}_{h}.mp3")


def _synth_fish_audio(text: str, out_path: str, api_key: str, ref_id: str, model: str) -> None:
    body = json.dumps(
        {
            "text": text,
            "reference_id": ref_id,
            "format": "mp3",
            "normalize": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        FISH_TTS_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "model": model,
            "User-Agent": "AntigravityRemPet/1.0",
        },
    )
    tmp_path = f"{out_path}.tmp"
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read()
    if len(data) < 512:
        raise RuntimeError(f"Fish Audio returned unexpected short payload ({len(data)} bytes)")
    with open(tmp_path, "wb") as f:
        f.write(data)
    os.replace(tmp_path, out_path)


async def _synth_edge_async(text: str, out_path: str, voice: str, pitch: str) -> None:
    comm = edge_tts.Communicate(text, voice=voice, pitch=pitch)
    await comm.save(out_path)


def _log_tts(msg: str) -> None:
    try:
        log_path = os.path.join(BASE_DIR, "tts.log")
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def ensure_audio(text: str, force_jp: bool = False) -> str:
    is_jp = force_jp or has_japanese_kana(text)
    if is_jp:
        env = _load_env()
        api_key = env.get("FISH_API_KEY", "")
        ref_id = env.get("FISH_REFERENCE_ID", "")
        model = env.get("FISH_MODEL", FISH_DEFAULT_MODEL) or FISH_DEFAULT_MODEL
        if api_key and ref_id:
            fish_path = get_fish_cache_path(text, ref_id, model)
            if os.path.exists(fish_path) and os.path.getsize(fish_path) >= 512:
                return fish_path
            last_err = None
            for attempt in range(2):
                try:
                    _synth_fish_audio(text, fish_path, api_key, ref_id, model)
                    return fish_path
                except Exception as exc:
                    last_err = exc
                    if attempt == 0:
                        time.sleep(0.4)
            _log_tts(f"fish_fallback_to_edge model={model} err={type(last_err).__name__}: {last_err}")

    voice = JP_VOICE if is_jp else CN_VOICE
    pitch = JP_PITCH if is_jp else CN_PITCH
    edge_text = re.sub(r"\[[^\]]*\]|</?[^>]+>", "", text).strip() or text
    out_path = get_cache_path(edge_text, voice, pitch)
    if not os.path.exists(out_path) or os.path.getsize(out_path) < 100:
        asyncio.run(_synth_edge_async(edge_text, out_path, voice, pitch))
    return out_path


def _get_lw_mixer_volume() -> float:
    """Read lw.exe (Live2DViewerEX) volume & mute state from Windows Audio Mixer."""
    try:
        from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume

        for s in AudioUtilities.GetAllSessions():
            if s.Process and s.Process.name().lower() == "lw.exe":
                vol_ctl = s._ctl.QueryInterface(ISimpleAudioVolume)
                if vol_ctl.GetMute():
                    return 0.0
                return max(0.0, min(1.0, float(vol_ctl.GetMasterVolume())))
    except Exception:
        pass
    return 1.0


def get_live2d_voice_volume() -> float:
    """Read effective voice volume (0.0~1.0) synced with Live2DViewerEX.
    Multiplies:
      1. Top-level Live2DViewerEX voice switch (`voice`) & `voiceVolume`
      2. Active model or globalModelSetting `voiceVolume`
      3. Windows Audio Mixer volume & mute state for `lw.exe`
    Still ignores built-in `voiceEnable` flag so native model tap sounds can be
    muted without silencing Fish Audio / edge-tts speech.
    """
    p = r"C:\Program Files (x86)\Steam\steamapps\common\Live2DViewerEX\bin\save\setting.dat"
    setting_vol = 1.0
    try:
        with open(p, "rb") as f:
            raw = f.read()
        k = raw[0] ^ ord("{")
        obj = json.loads(bytes(b ^ k for b in raw).decode("utf-8", "replace"))
        if int(obj.get("voice", 1)) == 0:
            return 0.0
        top_vol = max(0.0, min(1.0, float(obj.get("voiceVolume", 1.0))))
        gms = obj.get("globalModelSetting") or {}
        ms_list = obj.get("modelSettings") or []
        ms = ms_list[0] if ms_list else {}
        target = gms if ms.get("useGlobalSetting", True) else ms
        model_vol = max(0.0, min(1.0, float(target.get("voiceVolume", 1.0))))
        setting_vol = top_vol * model_vol
    except Exception:
        setting_vol = 1.0

    mixer_vol = _get_lw_mixer_volume()
    return max(0.0, min(1.0, setting_vol * mixer_vol))


def play_mp3_blocking(path: str) -> None:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
    kernel32.ReleaseMutex.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    winmm = ctypes.windll.winmm
    alias = "rem_tts_audio"
    eff_vol = get_live2d_voice_volume()
    vol = int(1000 * eff_vol)  # 1:1 follows Live2DViewerEX voice sliders & lw.exe mixer
    if vol <= 0:
        return

    with _play_lock:
        hmutex = kernel32.CreateMutexW(None, False, _TTS_MUTEX_NAME)
        acquired = False
        try:
            if hmutex:
                wait_rc = kernel32.WaitForSingleObject(hmutex, _WAIT_TIMEOUT_MS)
                if wait_rc not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
                    return
                acquired = True
            winmm.mciSendStringW(f"close {alias}", None, 0, 0)
            rc = winmm.mciSendStringW(f'open "{path}" type mpegvideo alias {alias}', None, 0, 0)
            if rc != 0:
                return
            try:
                winmm.mciSendStringW(f"setaudio {alias} volume to {vol}", None, 0, 0)
                winmm.mciSendStringW(f"play {alias} wait", None, 0, 0)
            finally:
                winmm.mciSendStringW(f"close {alias}", None, 0, 0)
        finally:
            if acquired and hmutex:
                kernel32.ReleaseMutex(hmutex)
            if hmutex:
                kernel32.CloseHandle(hmutex)


def speak(text: str, force_jp: bool = False, blocking: bool = False) -> None:
    if not text.strip():
        return

    def _run() -> None:
        try:
            mp3_path = ensure_audio(text, force_jp=force_jp)
            play_mp3_blocking(mp3_path)
        except Exception:
            pass

    if blocking:
        _run()
    else:
        threading.Thread(target=_run, daemon=True).start()
