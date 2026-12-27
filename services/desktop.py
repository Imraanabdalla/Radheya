"""
Open windows on the user's desktop (Windows only; elsewhere the lists are empty).

Used to close an app the polite way (like clicking its X, so it can still ask to save),
and to type into the window the user was working in instead of the assistant's own.
"""

from __future__ import annotations

import ctypes
import os
import time
from dataclasses import dataclass
from functools import lru_cache

from config.settings import IS_WINDOWS
from utils.logger import get_logger

log = get_logger("desktop")

_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"}
_STORE_FRAME = "ApplicationFrameWindow"      # Store apps share one host process; only the title tells them apart
_EXPLORER_FOLDER = "CabinetWClass"


@dataclass
class Window:
    handle: int
    pid: int
    title: str
    cls: str
    exe: str            # full path, "" if Windows won't tell

    @property
    def names(self) -> list[str]:
        """What a person might call this window's app."""
        if self.cls == _STORE_FRAME:
            return [self.title]
        if self.cls == _EXPLORER_FOLDER:
            return ["File Explorer", "Explorer", self.title]
        stem = os.path.splitext(os.path.basename(self.exe))[0]
        return [n for n in (stem, file_description(self.exe)) if n]


@lru_cache(maxsize=256)
def file_description(path: str) -> str:
    """The product name inside an .exe: 'Code.exe' → 'Visual Studio Code'."""
    if not path:
        return ""
    try:
        import win32api

        lang, page = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
        return win32api.GetFileVersionInfo(path, rf"\StringFileInfo\{lang:04x}{page:04x}\FileDescription") or ""
    except Exception:  # noqa: BLE001 - many programs have no version information
        return ""


def own_pids() -> set[int]:
    """This program, its helper processes and whatever started it (the terminal window)."""
    import psutil

    me = psutil.Process()
    pids = {me.pid}
    try:                                          # apps the assistant opened are children too, but not "own"
        pids |= {c.pid for c in me.children(recursive=True) if c.name().lower() == me.name().lower()}
        pids |= {p.pid for p in me.parents() if (p.name() or "").lower() not in ("explorer.exe", "services.exe")}
    except psutil.Error:
        pass
    return pids


def _is_cloaked(handle: int) -> bool:
    """Suspended Store apps keep a "visible" window that nobody can see."""
    value = ctypes.c_int(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(handle), 14, ctypes.byref(value), ctypes.sizeof(value))
    return value.value != 0


def windows(include_own: bool = False) -> list[Window]:
    """Visible top-level windows, front to back."""
    if not IS_WINDOWS:
        return []
    import psutil
    import win32gui
    import win32process

    handles: list[int] = []
    win32gui.EnumWindows(lambda h, _: handles.append(h) or True, None)
    mine = set() if include_own else own_pids()
    found = []
    for h in handles:
        try:
            title = win32gui.GetWindowText(h)
            cls = win32gui.GetClassName(h)
            if not title or not win32gui.IsWindowVisible(h) or cls in _SHELL_CLASSES:
                continue
            pid = win32process.GetWindowThreadProcessId(h)[1]
            if pid in mine or (cls == _STORE_FRAME and _is_cloaked(h)):
                continue
            exe = psutil.Process(pid).exe()
        except (psutil.Error, OSError):
            exe = ""
        except Exception:  # noqa: BLE001 - the window closed while we were looking
            continue
        if os.path.basename(exe).lower() == "explorer.exe" and cls != _EXPLORER_FOLDER:
            continue
        found.append(Window(h, pid, title, cls, exe))
    return found


def request_close(window: Window) -> bool:
    import win32con
    import win32gui

    try:
        win32gui.PostMessage(window.handle, win32con.WM_CLOSE, 0, 0)
        return True
    except Exception as e:  # noqa: BLE001 - e.g. a program running as administrator
        log.info("Could not close %s: %s", window.title, e)
        return False


def is_open(window: Window) -> bool:
    import win32gui

    return bool(win32gui.IsWindow(window.handle) and win32gui.IsWindowVisible(window.handle))


def focus_users_window() -> str | None:
    """
    Make sure keystrokes reach the user's window, not the assistant's.
    Returns its title, or None when there is no other window.
    """
    if not IS_WINDOWS:
        return ""
    import win32con
    import win32gui
    import win32process

    front = win32gui.GetForegroundWindow()
    if front and win32process.GetWindowThreadProcessId(front)[1] not in own_pids():
        return win32gui.GetWindowText(front) or "the current window"
    target = next((w for w in windows() if not win32gui.IsIconic(w.handle)
                   and not win32gui.GetWindowLong(w.handle, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW), None)
    if target is None:
        return None
    try:
        win32gui.SetForegroundWindow(target.handle)
    except Exception as e:  # noqa: BLE001 - Windows may refuse to change the focus
        log.info("Could not focus %s: %s", target.title, e)
    time.sleep(0.3)
    return target.title if win32gui.GetForegroundWindow() == target.handle else None
