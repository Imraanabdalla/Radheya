"""
Open / close applications without a hard-coded list.

On first use the assistant indexes everything that is installed:
  Windows: Start-menu shortcuts (.lnk/.url) + Store/UWP apps (Get-StartApps)
  macOS:   /Applications and ~/Applications
  Linux:   .desktop files
Names are matched fuzzily ("open vs code", "open whatsapp", "launch spotify").
Users can add their own shortcuts by command: "add app shortcut work as C:\\work\\run.bat".
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from config.settings import IS_MAC, IS_WINDOWS
from services import desktop, files
from utils.logger import get_logger

log = get_logger("apps")

# Built-in Windows tools that have no Start-menu shortcut (aliases, not a whitelist).
WINDOWS_BUILTINS = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe",
    "command prompt": "cmd.exe", "cmd": "cmd.exe", "terminal": "wt.exe", "powershell": "powershell.exe",
    "task manager": "taskmgr.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe",
    "control panel": "control.exe", "settings": "ms-settings:", "registry editor": "regedit.exe",
    "snipping tool": "snippingtool.exe", "device manager": "devmgmt.msc", "disk management": "diskmgmt.msc",
    "services": "services.msc", "event viewer": "eventvwr.msc", "character map": "charmap.exe",
    "on screen keyboard": "osk.exe", "magnifier": "magnify.exe", "wordpad": "write.exe",
    "camera": "microsoft.windows.camera:", "store": "ms-windows-store:", "microsoft store": "ms-windows-store:",
    "wifi settings": "ms-settings:network-wifi", "bluetooth settings": "ms-settings:bluetooth",
    "display settings": "ms-settings:display", "sound settings": "ms-settings:sound",
    "windows update": "ms-settings:windowsupdate", "clock": "ms-clock:", "alarms": "ms-clock:",
    "mail": "outlookmail:", "calendar": "outlookcal:", "photos": "ms-photos:",
}

WEBSITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google maps": "https://maps.google.com", "maps": "https://maps.google.com",
    "google calendar": "https://calendar.google.com", "google docs": "https://docs.google.com",
    "github": "https://github.com", "stack overflow": "https://stackoverflow.com", "stackoverflow": "https://stackoverflow.com",
    "linkedin": "https://www.linkedin.com", "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com",
    "twitter": "https://x.com", "x": "https://x.com", "reddit": "https://www.reddit.com",
    "whatsapp web": "https://web.whatsapp.com", "whatsapp": "https://web.whatsapp.com",
    "spotify": "https://open.spotify.com", "netflix": "https://www.netflix.com", "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com", "wikipedia": "https://www.wikipedia.org", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "gemini": "https://gemini.google.com", "spotify web": "https://open.spotify.com",
    "outlook": "https://outlook.live.com", "news": "https://news.google.com", "translate": "https://translate.google.com",
}

USER_FOLDERS = {
    "downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures",
    "photos folder": "Pictures", "music folder": "Music", "videos": "Videos", "home": "home",
}
_FILE_TYPES = set("pdf doc docx xls xlsx ppt pptx txt md csv rtf odt jpg jpeg png gif bmp svg mp3 wav mp4 mkv avi mov zip rar "
                  "7z exe msi bat ps1 json xml html htm log ini psd blend ipynb".split())

# Opening one of these runs code, so the user is asked first.
_PROGRAM_TYPES = set(".exe .com .bat .cmd .ps1 .vbs .vbe .js .jse .wsf .wsh .hta .msi .msp .msix .appx .scr .pif .cpl .msc .reg .lnk .url "
                     ".jar .py .pyw .sh .command .app .appimage .desktop".split())


def _expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path.strip())))


def is_program(path: str) -> bool:
    """Would opening this file run it? Judged by its type; it need not exist."""
    p = _expand(path)
    ending = os.path.splitext(p.name.rstrip(". "))[1].lower()       # Windows ignores dots and spaces at the end
    return ending in _PROGRAM_TYPES and (ending == ".app" or not p.is_dir())


def shortcut_may_run(target: str) -> bool:
    """Could a shortcut to this start a program? Unclear targets count as yes: Windows also finds setup.exe as "setup"."""
    target = target.strip()
    if re.match(r"https?://", target, re.I):
        return False
    if is_program(target) or re.match(r"[a-z][a-z0-9+.-]+:", target, re.I):         # "ms-settings:", "file:" ...
        return True
    p = _expand(target)
    return not p.is_dir() and not os.path.splitext(p.name.rstrip(". "))[1]


def _norm(name: str) -> str:
    n = name.lower()
    n = re.sub(r"\.(lnk|url|exe|app|desktop)$", "", n)
    n = re.sub(r"\(.*?\)|\b(app|application|the|my|program|software)\b", " ", n)
    n = re.sub(r"visual studio code|\bvs ?code\b", "vs code", n).replace("microsoft ", "ms ").replace("-", " ")
    return re.sub(r"\s+", " ", n).strip()


def _has_words(text: str, words: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text) is not None


class AppIndex:
    def __init__(self, memory):
        self.memory = memory
        self._apps: dict[str, str] = {}   # display name -> launch target
        self._ready = threading.Event()
        self._building = False

    def build_async(self) -> None:
        if not self._building:
            self._building = True
            threading.Thread(target=self.build, name="app-index", daemon=True).start()

    def build(self) -> None:
        apps: dict[str, str] = {}
        try:
            if IS_WINDOWS:
                apps.update(self._windows_start_menu())
                apps.update(self._windows_store_apps())
            elif IS_MAC:
                for root in ("/Applications", "/System/Applications", str(Path.home() / "Applications")):
                    for p in Path(root).glob("*.app"):
                        apps[p.stem] = str(p)
            else:
                for root in ("/usr/share/applications", str(Path.home() / ".local/share/applications"),
                             "/var/lib/snapd/desktop/applications", "/var/lib/flatpak/exports/share/applications"):
                    for p in Path(root).glob("*.desktop"):
                        name = p.stem
                        try:
                            m = re.search(r"^Name=(.+)$", p.read_text(errors="ignore"), re.M)
                            name = m.group(1) if m else name
                        except OSError:
                            pass
                        apps[name] = str(p)
        except Exception as e:  # noqa: BLE001
            log.warning("App index failed: %s", e)
        self._apps = apps
        self._ready.set()
        log.info("Indexed %d applications", len(apps))

    @staticmethod
    def _windows_start_menu() -> dict[str, str]:
        roots = [Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
                 Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs"]
        found = {}
        skip = re.compile(r"uninstall|readme|help|documentation|license|release notes|website", re.I)
        for root in roots:
            if root.exists():
                for p in root.rglob("*"):
                    if p.suffix.lower() in (".lnk", ".url") and not skip.search(p.stem):
                        found.setdefault(p.stem, str(p))
        return found

    @staticmethod
    def _windows_store_apps() -> dict[str, str]:
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                 "Get-StartApps | ForEach-Object { $_.Name + '|' + $_.AppID }"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=25,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            ).stdout
        except Exception:  # noqa: BLE001
            return {}
        apps = {}
        for line in out.splitlines():
            if "|" in line:
                name, appid = line.rsplit("|", 1)
                if name.strip() and appid.strip():
                    apps.setdefault(name.strip(), f"shell:AppsFolder\\{appid.strip()}")
        return apps

    # ------------------------------------------------------------- lookup
    def find(self, query: str) -> tuple[str, str, float] | None:
        """Return (display name, target, score) for the best match."""
        q = _norm(query)
        if not q:
            return None
        for name, target in self.memory.app_aliases().items():
            if _norm(name) == q:
                return query, target, 1.0
        builtin = WINDOWS_BUILTINS.get(q, "") if IS_WINDOWS else ""
        if builtin and (not builtin.endswith(".exe") or shutil.which(builtin)):     # WordPad is gone from Windows 11
            return q, builtin, 1.0
        self.build_async()
        self._ready.wait(timeout=30)
        best = None
        for name, target in self._apps.items():
            n = _norm(name)
            if not n:
                continue
            if n.replace(" ", "") == q.replace(" ", ""):
                score = 1.0
            elif _has_words(n, q):
                score = 0.9 - min(0.25, (len(n) - len(q)) / 100)
            elif len(q) >= 3 and n.startswith(q):
                score = 0.8
            else:
                score = SequenceMatcher(None, q, n).ratio() * 0.85
            if best is None or score > best[2]:
                best = (name, target, score)
        return best if best and best[2] >= 0.65 else None


class AppService:
    def __init__(self, memory, open_url: Callable[[str], object]):
        self.memory = memory
        self.open_url = open_url
        self.index = AppIndex(memory)

    @staticmethod
    def _launch(target: str) -> None:
        if IS_WINDOWS:
            if target.startswith("shell:AppsFolder"):
                subprocess.Popen(["explorer.exe", target])
            else:
                os.startfile(target)  # type: ignore[attr-defined]  # .exe, .lnk, .url, uri schemes, files
        elif IS_MAC:
            subprocess.Popen(["open", target] if target.endswith(".app") or "/" in target else ["open", "-a", target])
        else:
            if target.endswith(".desktop"):
                launcher = shutil.which("gtk-launch") or shutil.which("dex")
                if launcher:
                    subprocess.Popen([launcher, Path(target).stem])
                    return
            subprocess.Popen(["xdg-open", target] if ("/" in target or ":" in target) else [target])

    @staticmethod
    def _is_web(q: str) -> bool:
        """An address or domain; "resume.pdf" is a file, not a website."""
        looks_like_domain = re.fullmatch(r"[\w-]+(\.[\w-]+)*\.([a-z]{2,24})(:\d+)?(/\S*)?", q)
        return bool(re.match(r"^(https?://|www\.)", q) or (looks_like_domain and not AppService._is_file_name(q)))

    @staticmethod
    def _is_file_name(q: str) -> bool:
        return q.rpartition(".")[2] in _FILE_TYPES and "/" not in q

    @staticmethod
    def _is_file(q: str) -> bool:
        return AppService._is_file_name(q) or re.match(r"^([a-z]:[\\/]|~|/|\\\\)", q) is not None

    def program_file(self, name: str) -> str | None:
        """Full path of the program file that open(name) would run; None for installed apps, websites, folders and documents."""
        raw = name.strip().strip(".").strip()
        q = raw.lower()
        if self._is_web(q) or not self._is_file(q):
            return None
        path = _expand(raw)
        if not path.exists():
            found = [] if re.search(r"[\\/]", raw) else files.find_files(raw, limit=5)
            if len(found) != 1:
                return None
            path = Path(found[0])
        return str(path.absolute()) if is_program(str(path)) else None

    def open(self, name: str) -> str:
        raw = name.strip().strip(".").strip()
        q = raw.lower()
        if not q:
            return "Which app or website should I open?"
        if self._is_web(q):
            self.open_url(raw if q.startswith("http") else "https://" + raw)
            return f"Opening {raw}"
        # personal folders
        short = re.sub(r"^(?:my|the) ", "", q)
        folder = USER_FOLDERS.get(short) or USER_FOLDERS.get(short.replace(" folder", ""))
        if folder:
            return self.open_path(str(files.known_folder(folder)))
        if self._is_file(q):
            return self._open_file_named(raw)
        # installed apps
        match = self.index.find(q)
        wanted = re.sub(r" (?:website|site)$", "", q).replace(" ", "")
        site = next((url for name, url in WEBSITES.items() if name.replace(" ", "") == wanted), None)
        if match and (match[2] >= 0.85 or not site):
            disp, target, _ = match
            try:
                self._launch(target)
                return f"Opening {disp}"
            except Exception as e:  # noqa: BLE001
                return f"I found {disp} but couldn't start it: {e}"
        if site:
            self.open_url(site)
            return f"Opening {q.title()} in your browser"
        # last resort: something on PATH
        exe = shutil.which(q.replace(" ", "")) or ""
        if exe and (not IS_WINDOWS or exe.lower().endswith((".exe", ".bat", ".cmd", ".com"))):
            try:
                self._launch(exe)
                return f"Opening {q}"
            except OSError as e:
                log.info("%s on PATH can't be started: %s", exe, e)
        return (f"I couldn't find an app called '{raw}'. Say 'search {raw}' to look it up, "
                f"or 'add app shortcut {raw} as <path>' to teach me.")

    def _open_file_named(self, name: str) -> str:
        if os.path.exists(os.path.expandvars(os.path.expanduser(name))):
            return self.open_path(name)
        if re.search(r"[\\/]", name):
            return f"{name} doesn't exist."
        found = files.find_files(name, limit=5)
        if len(found) == 1:
            return self.open_path(str(found[0]))
        if not found:
            return f"I couldn't find a file called {name}."
        return f"I found {len(found)} files called {name}. Say 'find file {name}' to choose one."

    def open_path(self, path: str) -> str:
        p = Path(os.path.expandvars(os.path.expanduser(path)))
        if not p.exists():
            return f"{p} doesn't exist."
        if IS_WINDOWS:
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif IS_MAC:
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return f"Opened {p.name or p}"

    def close(self, name: str, force: bool = False) -> str:
        """Ask the app's windows to close. force also ends programs that have no window (or won't react)."""
        q = _norm(name)
        if not q:
            return "Which app should I close?"
        if IS_WINDOWS and not force:
            return self._close_windows(name, q)
        return self._end_processes(name, q, force)

    def _close_windows(self, name: str, q: str) -> str:
        found = self._best([(w, w.names) for w in desktop.windows()], q)
        if not found:
            if self._best([(w, w.names) for w in desktop.windows(include_own=True)], q):
                return f"I'm running inside {name}, so I'll leave it open."
            if self._matching_processes(q):
                return f"{name} has no open window, but it is running in the background. Say 'force close {name}' to end it."
            return f"{name} doesn't seem to be open."
        label = found[0].names[-1] if found[0].cls != "CabinetWClass" else "File Explorer"
        if not any([desktop.request_close(w) for w in found]):
            return f"Windows didn't let me close {label}. It may be running as administrator."
        deadline = time.time() + 2.5
        while time.time() < deadline and any(desktop.is_open(w) for w in found):
            time.sleep(0.1)
        if any(desktop.is_open(w) for w in found):
            return f"I asked {label} to close, but it is still open. It may be asking you to save your work."
        return f"Closed {label}."

    @staticmethod
    def _best(items: list[tuple], q: str) -> list:
        """Items with the best kind of match: the exact name, else the name as whole words."""
        named = [(item, [_norm(n) for n in names]) for item, names in items]
        joined = q.replace(" ", "")
        exact = [item for item, names in named                  # "edge" is "Microsoft Edge", not "Microsoft Edge WebView2"
                 if any(joined in (n.replace(" ", ""), re.sub(r"^(ms|google|mozilla|adobe) ", "", n).replace(" ", "")) for n in names)]
        return exact or [item for item, names in named if any(_has_words(n, q) for n in names)]

    def _matching_processes(self, q: str) -> list:
        import psutil

        protected = {"system", "registry", "explorer", "svchost", "csrss", "winlogon", "wininit", "smss", "lsass", "services",
                     "dwm", "fontdrvhost", "systemd", "init", "launchd", "sshd", "sudo", "bash", "zsh", "login", "kernel_task",
                     "windowserver", "loginwindow", "finder"}
        mine = desktop.own_pids()
        windows_dir = os.environ.get("SystemRoot", "C:\\Windows").lower() + os.sep
        items = []
        for p in psutil.process_iter(["pid", "name", "exe"]):
            stem = os.path.splitext(p.info["name"] or "")[0]
            if p.info["pid"] in mine or not stem or stem.lower() in protected:
                continue
            if IS_WINDOWS and _norm(stem) != q:                 # Windows' own services only by their exact name
                if not p.info["exe"] or p.info["exe"].lower().startswith(windows_dir):
                    continue
            names = [stem] + ([desktop.file_description(p.info["exe"] or "")] if IS_WINDOWS else [])
            items.append((p, [n for n in names if n]))
        return self._best(items, q)

    def matching_programs(self, name: str) -> list[str]:
        """File names of the running programs that force-closing `name` would end."""
        return sorted({p.info["name"] for p in self._matching_processes(_norm(name))})

    def _end_processes(self, name: str, q: str, force: bool) -> str:
        import psutil

        procs = self._matching_processes(q)
        if not procs:
            return f"{name} doesn't seem to be running."
        names = sorted({p.info["name"] for p in procs})
        if len(names) > 2:
            return f"'{name}' fits several programs: {', '.join(names[:6])}. Which one do you mean?"
        for p in procs:
            try:
                p.terminate()
            except psutil.Error as e:
                log.info("Could not end %s: %s", p.info["name"], e)
        _, alive = psutil.wait_procs(procs, timeout=3)
        if force:
            for p in alive:
                try:
                    p.kill()
                except psutil.Error:
                    pass
            _, alive = psutil.wait_procs(alive, timeout=2)
        if len(alive) == len(procs):
            return f"I wasn't allowed to close {', '.join(names)}."
        return f"Closed {', '.join(names)}."

    def list_running(self, limit: int = 15) -> str:
        import psutil

        seen = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            if p.info["name"] and p.info["memory_info"]:
                seen[p.info["name"]] = seen.get(p.info["name"], 0) + p.info["memory_info"].rss
        top = sorted(seen.items(), key=lambda x: x[1], reverse=True)[:limit]
        return "Top apps by memory:\n" + "\n".join(f"- {n}: {m / 1e6:.0f} MB" for n, m in top)
