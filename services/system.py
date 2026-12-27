"""System information and control: status, volume, brightness, power, network,
clipboard, keyboard, screenshots."""

from __future__ import annotations

import base64
import ctypes
import io
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import requests

from config.settings import IS_MAC, IS_WINDOWS, SCREENSHOT_DIR
from services.desktop import focus_users_window
from utils.keys import MODIFIERS, parse_keys
from utils.logger import get_logger

log = get_logger("system")
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


def _run(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)


# ------------------------------------------------------------------ status
def system_status(detail: str = "summary") -> str:
    import psutil

    cpu = psutil.cpu_percent(interval=0.6)
    mem = psutil.virtual_memory()
    parts = [f"CPU {cpu:.0f}%", f"RAM {mem.percent:.0f}% used ({mem.used / 1e9:.1f} of {mem.total / 1e9:.1f} GB)"]
    try:
        bat = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        bat = None
    if bat:
        state = "charging" if bat.power_plugged else "on battery"
        left = ""
        if not bat.power_plugged and bat.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
            left = f", about {bat.secsleft // 3600}h {(bat.secsleft % 3600) // 60}m left"
        parts.insert(0, f"Battery {bat.percent:.0f}% ({state}{left})")
    root = os.environ.get("SystemDrive", "C:") + "\\" if IS_WINDOWS else "/"
    try:
        du = shutil.disk_usage(root)
        parts.append(f"Disk {root} {du.used / du.total * 100:.0f}% used, {du.free / 1e9:.0f} GB free")
    except OSError:
        pass
    up = timedelta(seconds=int(time.time() - psutil.boot_time()))
    parts.append(f"up for {up.days}d {up.seconds // 3600}h {(up.seconds % 3600) // 60}m")
    text = ". ".join(parts) + "."
    if detail == "full":
        procs = [p.info for p in psutil.process_iter(["name", "memory_percent"]) if p.info["name"] and p.info["memory_percent"]]
        top = sorted(procs, key=lambda x: x["memory_percent"], reverse=True)[:5]
        text += "\nTop memory users: " + ", ".join(f"{p['name']} ({p['memory_percent']:.1f}%)" for p in top)
    return text


def battery() -> str:
    import psutil

    bat = psutil.sensors_battery()
    if not bat:
        return "This computer doesn't report a battery."
    state = "not charging" if not bat.power_plugged else "fully charged" if bat.percent >= 99 else "charging"
    return f"Battery is at {bat.percent:.0f}% and {state}."


def network_info() -> str:
    hostname = socket.gethostname()
    local_ip = "unknown"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    try:
        public = requests.get("https://api.ipify.org", timeout=5).text.strip()
        online = "You're online"
    except requests.RequestException:
        public, online = "unavailable", "No internet connection"
    return f"{online}. Computer name {hostname}, local IP {local_ip}, public IP {public}."


def os_info() -> str:
    import psutil

    return (f"{platform.system()} {platform.release()} ({platform.version()}), {platform.machine()}, "
            f"{psutil.cpu_count(logical=True)} logical CPUs, Python {platform.python_version()}.")


# ------------------------------------------------------------------ volume
# Windows' audio objects only work in a thread that has signed in to COM. Every request
# runs in a new thread, so all volume calls go to this one instead.
def _audio_thread_ready() -> None:
    if IS_WINDOWS:
        import comtypes

        comtypes.CoInitialize()


_AUDIO = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audio", initializer=_audio_thread_ready)


def _win_volume_iface():
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    speakers = AudioUtilities.GetSpeakers()          # asked every time: headphones may have been plugged in
    if hasattr(speakers, "EndpointVolume"):          # pycaw >= 2024
        return speakers.EndpointVolume
    iface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioEndpointVolume))


def get_volume() -> int | None:
    return _AUDIO.submit(_get_volume).result(timeout=15)


def set_volume(action: str, value: int | None = None) -> str:
    """action: set | up | down | mute | unmute"""
    if action == "set" and value is None:
        return "What level should I set the volume to?"
    return _AUDIO.submit(_set_volume, action.lower(), value).result(timeout=15)


def _get_volume() -> int | None:
    try:
        if IS_WINDOWS:
            return round(_win_volume_iface().GetMasterVolumeLevelScalar() * 100)
        if IS_MAC:
            return int(_run(["osascript", "-e", "output volume of (get volume settings)"]).stdout.strip())
        out = _run(["amixer", "get", "Master"]).stdout
        m = re.search(r"\[(\d+)%\]", out)
        return int(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        return None


def _set_volume(action: str, value: int | None) -> str:
    step = value if value and action in ("up", "down") else 10
    try:
        if IS_WINDOWS:
            try:
                vol = _win_volume_iface()
                if action == "mute":
                    vol.SetMute(1, None)
                    return "Muted."
                if action == "unmute":
                    vol.SetMute(0, None)
                    return "Unmuted."
                cur = vol.GetMasterVolumeLevelScalar() * 100
                new = value if action == "set" else cur + (step if action == "up" else -step)
                new = max(0, min(100, float(new or 0)))
                vol.SetMute(0, None)
                vol.SetMasterVolumeLevelScalar(new / 100, None)
                return f"Volume set to {new:.0f}%."
            except ImportError:
                import pyautogui

                key = {"up": "volumeup", "down": "volumedown", "mute": "volumemute", "unmute": "volumemute"}.get(action)
                if not key:
                    return "Install pycaw to set an exact volume level."
                pyautogui.press(key, presses=1 if action in ("mute", "unmute") else max(1, step // 2))
                return f"Volume {action}."
        if IS_MAC:
            if action in ("mute", "unmute"):
                _run(["osascript", "-e", f"set volume output muted {'true' if action == 'mute' else 'false'}"])
                return f"{action.title()}d."
            cur = _get_volume() or 50
            new = value if action == "set" else cur + (step if action == "up" else -step)
            new = max(0, min(100, int(new)))
            _run(["osascript", "-e", f"set volume output volume {new}"])
            return f"Volume set to {new}%."
        # Linux
        if action in ("mute", "unmute"):
            _run(["amixer", "-q", "set", "Master", "mute" if action == "mute" else "unmute"])
            return f"{action.title()}d."
        arg = f"{value}%" if action == "set" else f"{step}%{'+' if action == 'up' else '-'}"
        _run(["amixer", "-q", "set", "Master", arg])
        return f"Volume now {_get_volume()}%."
    except Exception as e:  # noqa: BLE001
        return f"Couldn't change the volume: {e}"


# -------------------------------------------------------------- brightness
def set_brightness(action: str, value: int | None = None) -> str:
    try:
        import screen_brightness_control as sbc
    except ImportError:
        return "Brightness control needs the 'screen-brightness-control' package."
    try:
        cur = sbc.get_brightness(display=0)
        cur = cur[0] if isinstance(cur, list) else cur
        if action == "get":
            return f"Brightness is {cur}%."
        if action == "set" and value is None:
            return "What level should I set the brightness to?"
        step = value if value and action in ("up", "down") else 10
        new = value if action == "set" else cur + (step if action == "up" else -step)
        new = max(5, min(100, int(new)))             # 0 is a black screen on some laptops
        sbc.set_brightness(new)
        return f"Brightness set to {new}%."
    except Exception as e:  # noqa: BLE001
        return f"Couldn't change brightness (external monitors may not support it): {e}"


# ------------------------------------------------------------------- power
def _windows_sleep_mode() -> str:
    """'s3' = classic sleep, 'modern' = sleeps when the screen turns off, '' = can't sleep."""
    caps = (ctypes.c_ubyte * 76)()                   # SYSTEM_POWER_CAPABILITIES
    if not ctypes.windll.powrprof.GetPwrCapabilities(ctypes.byref(caps)):
        return ""
    if caps[3] or caps[4] or caps[5]:                # SystemS1, SystemS2, SystemS3
        return "s3"
    return "modern" if caps[18] else ""              # AoAc


def _windows_sleep(mode: str) -> None:
    if mode == "s3":
        ctypes.windll.powrprof.SetSuspendState(0, 0, 0)
    else:                                            # WM_SYSCOMMAND, SC_MONITORPOWER, 2 = screen off
        ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)


def power(action: str, delay_seconds: int = 30) -> str:
    action = action.lower()
    d = str(max(0, min(24 * 3600, int(delay_seconds))))
    try:
        if IS_WINDOWS and action == "lock":
            return "Locking the computer." if ctypes.windll.user32.LockWorkStation() else "Windows didn't let me lock the computer."
        if IS_WINDOWS and action == "sleep":
            mode = _windows_sleep_mode()
            if not mode:
                return "This computer can't sleep. You can say 'hibernate' or 'shut down' instead."
            threading.Timer(3, _windows_sleep, args=(mode,)).start()        # after the reply has been shown
            return "Putting the computer to sleep."
        if IS_WINDOWS:
            cmds = {
                "hibernate": ["shutdown", "/h"],
                "shutdown": ["shutdown", "/s", "/t", d],
                "restart": ["shutdown", "/r", "/t", d],
                "logoff": ["shutdown", "/l"],
                "cancel": ["shutdown", "/a"],
            }
        elif IS_MAC:
            cmds = {
                "lock": ["pmset", "displaysleepnow"],
                "sleep": ["pmset", "sleepnow"],
                "shutdown": ["osascript", "-e", 'tell app "System Events" to shut down'],
                "restart": ["osascript", "-e", 'tell app "System Events" to restart'],
                "logoff": ["osascript", "-e", 'tell app "System Events" to log out'],
            }
        else:
            cmds = {
                "lock": ["loginctl", "lock-session"],
                "sleep": ["systemctl", "suspend"],
                "hibernate": ["systemctl", "hibernate"],
                "shutdown": ["shutdown", "-h", f"+{max(1, int(d) // 60)}"],
                "restart": ["shutdown", "-r", f"+{max(1, int(d) // 60)}"],
                "cancel": ["shutdown", "-c"],
            }
        if action not in cmds:
            return f"'{action}' isn't supported on this system."
        done = _run(cmds[action])
        if done.returncode == 1116:                  # Windows: ERROR_NO_SHUTDOWN_IN_PROGRESS
            return "No shutdown or restart was scheduled."
        if done.returncode:
            why = (done.stderr or done.stdout).strip() or f"error {done.returncode}"
            return f"The computer refused to {action}: {why}"
        msgs = {
            "lock": "Locking the computer.", "sleep": "Putting the computer to sleep.", "hibernate": "Hibernating.",
            "shutdown": f"Shutting down in {d} seconds. Say 'cancel shutdown' to stop it.",
            "restart": f"Restarting in {d} seconds. Say 'cancel shutdown' to stop it.",
            "logoff": "Signing out.", "cancel": "Cancelled the scheduled shutdown or restart.",
        }
        return msgs[action]
    except Exception as e:  # noqa: BLE001
        return f"Couldn't {action}: {e}"


# --------------------------------------------------------- clipboard / keys
def clipboard_get() -> str:
    import pyperclip

    return pyperclip.paste() or ""


def clipboard_set(text: str) -> str:
    import pyperclip

    pyperclip.copy(text)
    return "Copied to the clipboard."


def type_text(text: str) -> str:
    window = focus_users_window()                    # the assistant's own window usually has the focus
    if window is None:
        return "There's no window to type into. Click where the text should go and ask me again."
    import pyautogui

    time.sleep(0.2)
    if text.isascii():
        pyautogui.write(text, interval=0.01)
    else:  # unicode (Hindi etc.) → paste via clipboard
        import pyperclip

        old = pyperclip.paste()
        pyperclip.copy(text)
        pyautogui.hotkey("command" if IS_MAC else "ctrl", "v")
        time.sleep(0.5)                              # the app reads the clipboard a moment later
        if old:
            pyperclip.copy(old)
    return f"Typed: {text[:60]}{'…' if len(text) > 60 else ''}" + (f" (in {window[:40]})" if window else "")


# These work no matter which window is in front.
_GLOBAL_KEYS = {"win", "printscreen", "volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack",
                "capslock", "numlock", "scrolllock"}


def press_keys(keys: str) -> str:
    parsed = parse_keys(keys)
    if not parsed:
        return f"I don't know the key '{keys}'. Try 'enter', 'ctrl+c' or 'alt+tab'."
    parts, times = parsed
    if not _GLOBAL_KEYS & set(parts) and parts != ["alt", "tab"] and focus_users_window() is None:
        return "There's no other window to send the keys to."
    import pyautogui

    for _ in range(times):
        if len(parts) == 1:
            pyautogui.press(parts[0])
        elif parts[0] in MODIFIERS:
            pyautogui.hotkey(*parts)
        else:                                        # "down down enter": one after the other
            pyautogui.press(parts, interval=0.05)
    return f"Pressed {(' + ' if parts[0] in MODIFIERS else ', ').join(parts)}{f' {times} times' if times > 1 else ''}."


# --------------------------------------------------------------- screenshot
def _grab_screen():
    try:
        from PIL import ImageGrab

        return ImageGrab.grab(all_screens=True) if IS_WINDOWS else ImageGrab.grab()
    except Exception:  # noqa: BLE001
        import pyautogui

        return pyautogui.screenshot()


def _screenshots() -> list[Path]:
    """Newest first."""
    return sorted(Path(SCREENSHOT_DIR).glob("screenshot_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)


def take_screenshot() -> tuple[str, str]:
    """Returns (path, message)."""
    path = SCREENSHOT_DIR / f"screenshot_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
    _grab_screen().save(path)
    return str(path), f"Screenshot saved to {path}"


def screenshot_base64(max_side: int = 2000) -> str:
    """The screen as a PNG for a vision model. Nothing is stored on disk."""
    img = _grab_screen().convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def latest_screenshot() -> str | None:
    shots = _screenshots()
    return str(shots[0]) if shots else None
