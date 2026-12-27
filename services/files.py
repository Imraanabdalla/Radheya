"""Find, open, create and (safely) delete files and folders."""

from __future__ import annotations

import os
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from config.settings import BASE_DIR, IS_WINDOWS

HOME = Path.home()
SEARCH_FOLDERS = ["Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"]
SKIP_DIRS = {"node_modules", "__pycache__", "appdata", "venv", "site-packages", "$recycle.bin", "windows", "program files",
             "program files (x86)", "programdata", "system volume information", "recovery"}
IS_JUNCTION = getattr(os.DirEntry, "is_junction", None)       # new in Python 3.12

# Where Windows keeps the real location (these folders are often moved to OneDrive).
_REGISTRY_NAMES = {"Desktop": "Desktop", "Documents": "Personal", "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
                   "Pictures": "My Pictures", "Music": "My Music", "Videos": "My Video"}


def known_folder(name: str) -> Path:
    """'Downloads' → the user's real Downloads folder. 'home' → the user's folder."""
    if name.lower() == "home":
        return HOME
    if IS_WINDOWS and name in _REGISTRY_NAMES:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                path = Path(os.path.expandvars(winreg.QueryValueEx(key, _REGISTRY_NAMES[name])[0]))
            if path.is_dir():
                return path
        except OSError:
            pass
    return HOME / name


def resolve_folder(name: str, default: str = "Documents") -> Path:
    """'downloads', 'my documents folder', 'C:\\work' or 'projects' → a full path (which may not exist)."""
    text = re.sub(r"^(?:the|my)\s+|\s+folder$", "", (name or "").strip().strip('"'), flags=re.I) or default
    known = next((k for k in (*SEARCH_FOLDERS, "home") if k.lower() == text.lower()), None)
    if known:
        return known_folder(known)
    path = Path(os.path.expandvars(os.path.expanduser(text)))
    if path.is_absolute():
        return path
    first, *rest = path.parts                           # "Documents/work"
    known = next((k for k in SEARCH_FOLDERS if k.lower() == first.lower()), None)
    return known_folder(known).joinpath(*rest) if known else HOME / path


def safe_name(name: str) -> str:
    """A file name Windows accepts, that can't point into another folder."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".").strip()
    if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name, flags=re.I):
        name = "_" + name
    stem, dot, ext = name.rpartition(".")
    return (f"{stem[:110]}.{ext[:10]}" if dot and stem else name[:120]) or "Untitled"


def _walk(root: Path, deadline: float):
    """Files and folders under root, nearest first, until the time is up."""
    queue = deque([root])
    while queue and time.time() < deadline:
        try:
            with os.scandir(queue.popleft()) as entries:
                for e in entries:
                    if e.name.startswith((".", "$")):
                        continue
                    is_dir = e.is_dir(follow_symlinks=False)
                    if is_dir and e.name.lower() not in SKIP_DIRS and not (IS_JUNCTION and IS_JUNCTION(e)):
                        queue.append(Path(e.path))
                    yield e, is_dir
        except OSError:
            continue


def find_files(name: str, extension: str = "", folder: str = "", limit: int = 10, time_budget: float = 6.0) -> list[Path]:
    """Files and folders whose name contains all the words ("budget 2026" finds "2026-Budget.xlsx")."""
    words = re.findall(r"\w+", name.lower().replace("_", " "))
    ext = extension.lower().strip().lstrip(".")
    if not words and not ext:
        return []
    deadline = time.time() + time_budget
    if folder:
        roots = [resolve_folder(folder)]
    else:
        roots = [known_folder(f) for f in SEARCH_FOLDERS] + [HOME]
        if IS_WINDOWS:                                  # many people keep their work on a second drive
            roots += [Path(f"{d}:\\") for d in "DEFGH" if os.path.isdir(f"{d}:\\") and _is_fixed_drive(f"{d}:\\")]
    found: dict[str, tuple[bool, float]] = {}
    for root in roots:
        if len(found) >= limit and root in (HOME, *roots[len(SEARCH_FOLDERS) + 1:]):
            break                                       # enough from the usual places
        for entry, is_dir in _walk(root, deadline):
            low = entry.name.lower()
            stem, _, suffix = low.rpartition(".")
            if (ext and (is_dir or suffix != ext)) or not all(w in low for w in words):
                continue
            try:
                exact = low == name.lower().strip() or (stem or low) == name.lower().strip()
                found.setdefault(entry.path, (exact, entry.stat().st_mtime))
            except OSError:
                continue
    best = sorted(found.items(), key=lambda item: (not item[1][0], -item[1][1]))
    return [Path(p) for p, _ in best[:limit]]


def _is_fixed_drive(root: str) -> bool:
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(root) == 3


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def recent_files(folder: str = "Downloads", limit: int = 8) -> list[Path]:
    root = resolve_folder(folder, "Downloads")
    if not root.is_dir():
        return []
    files = [p for p in root.iterdir() if p.is_file() and p.name.lower() != "desktop.ini"]
    return sorted(files, key=_mtime, reverse=True)[:limit]


def _size(n: int) -> str:
    return f"{n / 1024:.0f} KB" if n < 1024 ** 2 else f"{n / 1024 ** 2:.1f} MB" if n < 1024 ** 3 else f"{n / 1024 ** 3:.1f} GB"


def describe(paths: list[Path]) -> str:
    lines = []
    for i, p in enumerate(paths, 1):
        try:
            st = p.stat()
            info = f"{datetime.fromtimestamp(st.st_mtime):%d %b %Y %H:%M}" + ("" if p.is_dir() else f", {_size(st.st_size)}")
        except OSError:
            info = "not available"
        lines.append(f"{i}. {p.name} — {p.parent} ({info})")
    return "\n".join(lines)


def create_folder(name: str, location: str = "Desktop") -> tuple[Path, bool]:
    """Returns (path, created?); created is False when it was there already."""
    p = resolve_folder(location, "Desktop") / safe_name(name)
    existed = p.is_dir()
    p.mkdir(parents=True, exist_ok=True)
    return p, not existed


def write_text_file(name: str, content: str, location: str = "Documents") -> Path:
    """Never overwrites: a second 'notes.txt' becomes 'notes (2).txt'."""
    base = resolve_folder(location)
    base.mkdir(parents=True, exist_ok=True)
    name = safe_name(name)
    if not Path(name).suffix:
        name += ".txt"
    p, n = base / name, 2
    while True:
        try:
            with open(p, "x", encoding="utf-8") as f:
                f.write(content)
            return p
        except FileExistsError:
            p = base / f"{Path(name).stem} ({n}){Path(name).suffix}"
            n += 1


def why_not_delete(path: Path) -> str:
    """'' if the path may go to the Recycle Bin, else the reason it may not."""
    if not path.exists():
        return f"{path} doesn't exist."
    p = path.resolve()
    important = [HOME, BASE_DIR, *(known_folder(f) for f in SEARCH_FOLDERS)]
    if p == Path(p.anchor) or any(p == i or p in i.parents for i in important):
        return f"I won't delete {p}. That is an important folder."
    if IS_WINDOWS:
        system = [Path(os.environ[v]).resolve() for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
                  if os.environ.get(v)]
        if any(p == s or s in p.parents for s in system):
            return f"I won't delete {p}. It belongs to Windows or an installed program."
        if not _is_fixed_drive(p.anchor):
            return "That drive has no Recycle Bin, so the file would be gone for good. Please delete it yourself."
    return ""


def delete_to_recycle_bin(path: str) -> str:
    p = Path(os.path.expandvars(os.path.expanduser(path)))
    reason = why_not_delete(p)
    if reason:
        return reason
    try:
        from send2trash import send2trash
    except ImportError:
        return "Install 'send2trash' so I can safely move files to the Recycle Bin."
    send2trash(str(p))
    return f"Moved {p.name} to the Recycle Bin."
