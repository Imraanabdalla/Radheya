"""PC control tools: apps, system, volume, brightness, power, keyboard, clipboard,
screen, files, music."""

from __future__ import annotations

from pathlib import Path

from core.timeparse import duration_text
from core.tools import P, ToolResult, tool
from services import files as files_svc
from services import system as sysvc
from services.apps import is_program, shortcut_may_run
from services.media import media_key


def _from_last_list(ctx, path_or_number: str) -> "str | ToolResult":
    """'2' → the second path of the last search result; anything else is a path already."""
    s = str(path_or_number).strip()
    if not s.isdigit():
        return s
    last = ctx.state.get("last_files") or []
    if not last:
        return ToolResult("Search for a file first, then tell me its number.", ok=False)
    if not 1 <= int(s) <= len(last):
        return ToolResult(f"Choose a number between 1 and {len(last)}.", ok=False)
    return last[int(s) - 1]


def _with_path(ctx, args: dict) -> "dict | ToolResult":
    path = _from_last_list(ctx, args["path_or_number"])
    return path if isinstance(path, ToolResult) else {**args, "path_or_number": path}


# --------------------------------------------------------------------- apps
def _find_program(ctx, args: dict) -> dict:
    path = ctx.apps.program_file(args["name"])
    return {**args, "name": path, "_program": True} if path else args


@tool("open_app", "Open any installed application, website (youtube, gmail…), URL or personal folder (downloads…).",
      {"name": P("string", "App, website, URL or folder name, e.g. 'vs code', 'whatsapp', 'gmail', 'downloads'")},
      ["name"], category="apps", acts=True, prepare=_find_program, confirm=lambda a: bool(a.get("_program")),
      summary=lambda a: f"{'run the program' if a.get('_program') else 'open'} {a.get('name')}")
def open_app(ctx, name: str):
    return ctx.apps.open(name)


def _which_programs(ctx, args: dict) -> "dict | ToolResult":
    if not args.get("force"):
        return args
    names = ctx.apps.matching_programs(args["name"])
    return {**args, "_programs": ", ".join(names)} if names else ToolResult(f"{args['name']} doesn't seem to be running.")


@tool("close_app", "Close an application by name. It can still ask the user to save their work.",
      {"name": P("string", "App name, e.g. 'chrome', 'notepad'"),
       "force": P("boolean", "End it even if it doesn't react; unsaved work is lost. Only when the user asks for it")},
      ["name"], category="apps", acts=True, prepare=_which_programs, confirm=lambda a: bool(a.get("force")),
      summary=lambda a: f"force {a['_programs']} to close? Unsaved work will be lost" if a.get("_programs") else f"close {a.get('name')}")
def close_app(ctx, name: str, force: bool = False):
    return ctx.apps.close(name, force)


@tool("list_running_apps", "List the apps currently using the most memory.", category="apps")
def list_running_apps(ctx):
    return ctx.apps.list_running()


@tool("add_app_shortcut", "Teach the assistant a custom name for an app, file, folder or command path.",
      {"name": P("string", "The word you'll say"), "target": P("string", "Full path or URL to open")},
      ["name", "target"], category="apps", acts=True, confirm=lambda a: shortcut_may_run(a["target"]),
      summary=lambda a: f"make 'open {a.get('name')}' open {a.get('target')}")
def add_app_shortcut(ctx, name: str, target: str):
    ctx.memory.set_app_alias(name, target)
    return f"Got it. Saying 'open {name}' will now open {target}."


# ------------------------------------------------------------------- system
@tool("system_status", "Battery, CPU, RAM, disk usage and uptime. detail='full' adds top processes.",
      {"detail": P("string", "summary or full", enum=["summary", "full"])}, category="system")
def system_status(ctx, detail: str = "summary"):
    return sysvc.system_status(detail)


@tool("battery_status", "Battery percentage and charging state.", category="system")
def battery_status(ctx):
    return sysvc.battery()


@tool("network_info", "Internet connectivity, local and public IP address.", category="system")
def network_info(ctx):
    return sysvc.network_info()


@tool("os_info", "Operating system and hardware details.", category="system")
def os_info(ctx):
    return sysvc.os_info()


@tool("volume", "Change system volume.",
      {"action": P("string", "set, up, down, mute or unmute", enum=["set", "up", "down", "mute", "unmute"]),
       "value": P("integer", "Percentage for 'set', or step size for up/down")}, ["action"], category="system")
def volume(ctx, action: str, value: int | None = None):
    return sysvc.set_volume(action, value)


@tool("brightness", "Get or change screen brightness.",
      {"action": P("string", "get, set, up or down", enum=["get", "set", "up", "down"]),
       "value": P("integer", "Percentage for 'set', or step for up/down")}, ["action"], category="system")
def brightness(ctx, action: str, value: int | None = None):
    return sysvc.set_brightness(action, value)


_RISKY_POWER = {"shutdown": "shut down", "restart": "restart", "logoff": "sign you out of", "hibernate": "hibernate",
                "sleep": "put to sleep"}


def _power_summary(a: dict) -> str:
    action = a.get("action")
    text = "put the computer to sleep" if action == "sleep" else f"{_RISKY_POWER.get(action, action)} the computer"
    return text + (f" in {duration_text(a.get('delay_seconds', 30))}" if action in ("shutdown", "restart") else "")


@tool("power", "Lock, sleep, hibernate, shut down, restart, sign out, or cancel a pending shutdown.",
      {"action": P("string", "Power action", enum=["lock", "sleep", "hibernate", "shutdown", "restart", "logoff", "cancel"]),
       "delay_seconds": P("integer", "Delay before shutdown/restart (default 30)")}, ["action"], category="system",
      confirm=lambda a: a.get("action") in _RISKY_POWER, summary=_power_summary, acts=True)
def power(ctx, action: str, delay_seconds: int = 30):
    return sysvc.power(action, delay_seconds)


# ------------------------------------------------------- keyboard/clipboard
@tool("type_text", "Type text into the currently focused window (like dictation).",
      {"text": P("string", "Text to type")}, ["text"], category="keyboard", acts=True,
      summary=lambda a: f"type this into the current window: \"{a.get('text')}\"")
def type_text(ctx, text: str):
    return sysvc.type_text(text)


@tool("press_keys", "Press a key or shortcut, e.g. 'ctrl+c', 'alt+tab', 'enter', 'win+d'.",
      {"keys": P("string", "Keys joined with +")}, ["keys"], category="keyboard", acts=True,
      summary=lambda a: f"press {a.get('keys')}")
def press_keys(ctx, keys: str):
    return sysvc.press_keys(keys)


@tool("clipboard", "Read the clipboard or copy text to it.",
      {"action": P("string", "get or set", enum=["get", "set"]), "text": P("string", "Text to copy for 'set'")},
      ["action"], category="keyboard")
def clipboard(ctx, action: str, text: str = ""):
    if action == "set":
        return sysvc.clipboard_set(text)
    content = sysvc.clipboard_get()
    return ToolResult(f"Clipboard contains:\n{content[:3000]}", untrusted=True) if content else "The clipboard is empty."


# ------------------------------------------------------------------- screen
@tool("take_screenshot", "Capture the screen and save it as a PNG.", category="screen")
def take_screenshot(ctx):
    path, msg = sysvc.take_screenshot()
    return ToolResult(msg, image=path, speak="Screenshot taken.")


@tool("describe_screen", "Look at the user's screen with the AI vision model and answer a question about it "
      "(read text, explain an error, summarise what's open).",
      {"question": P("string", "What to look for, e.g. 'what error is shown?'")}, category="screen", needs_llm=True,
      untrusted=True)
def describe_screen(ctx, question: str = "Describe what is on my screen."):
    img = sysvc.screenshot_base64()
    r = ctx.llm.ask(question, system="You are looking at a screenshot of the user's computer. Be concise and specific.",
                    images=[img], cancel=ctx.cancel)
    return r.text or "I couldn't interpret the screen."


# -------------------------------------------------------------------- files
@tool("find_files", "Search the user's folders for files or folders by name (optionally extension).",
      {"name": P("string", "Part of the file name"), "extension": P("string", "e.g. pdf, docx"),
       "folder": P("string", "Folder to search, default = all personal folders")}, ["name"], category="files")
def find_files(ctx, name: str, extension: str = "", folder: str = ""):
    found = files_svc.find_files(name, extension, folder)
    ctx.state["last_files"] = [str(p) for p in found]
    if not found:
        return f"No files matching '{name}' found."
    return f"Found {len(found)}:\n" + files_svc.describe(found) + "\nSay 'open number 1' to open one."


@tool("recent_files", "List the newest files in a folder (default Downloads).",
      {"folder": P("string", "Downloads, Desktop, Documents… or a full path")}, category="files")
def recent_files(ctx, folder: str = "Downloads"):
    found = files_svc.recent_files(folder)
    ctx.state["last_files"] = [str(p) for p in found]
    return (f"Newest in {folder}:\n" + files_svc.describe(found)) if found else f"{folder} is empty."


@tool("open_file", "Open a file/folder by path, or by its number from the last file search.",
      {"path_or_number": P("string", "Full path, or 1, 2, 3… from the last list")}, ["path_or_number"], category="files",
      acts=True, prepare=_with_path, confirm=lambda a: is_program(a["path_or_number"]),
      summary=lambda a: f"{'run the program' if is_program(a['path_or_number']) else 'open'} {a['path_or_number']}")
def open_file(ctx, path_or_number: str):
    return ctx.apps.open_path(path_or_number)


@tool("create_folder", "Create a new folder.",
      {"name": P("string", "Folder name"), "location": P("string", "Desktop, Documents… or full path")},
      ["name"], category="files", acts=True,
      summary=lambda a: f"create the folder '{a.get('name')}' in {a.get('location', 'Desktop')}")
def create_folder(ctx, name: str, location: str = "Desktop"):
    p, created = files_svc.create_folder(name, location)
    return f"Created the folder {p}" if created else f"The folder {p} already exists."


@tool("save_text_file", "Save text (e.g. something you wrote for the user) into a .txt/.md file.",
      {"name": P("string", "File name"), "content": P("string", "Text to save"),
       "location": P("string", "Folder, default Documents")}, ["name", "content"], category="files", acts=True,
      summary=lambda a: f"save '{a.get('name')}' in {a.get('location', 'Documents')}")
def save_text_file(ctx, name: str, content: str, location: str = "Documents"):
    p = files_svc.write_text_file(name, content, location)
    return f"Saved {p}"


def _deletable(ctx, args: dict) -> "dict | ToolResult":
    args = _with_path(ctx, args)
    if isinstance(args, ToolResult):
        return args
    path = Path(args["path_or_number"]).expanduser()
    reason = files_svc.why_not_delete(path)
    return ToolResult(reason, ok=False) if reason else {"path_or_number": str(path.resolve())}


@tool("delete_file", "Move a file or folder to the Recycle Bin (path or number from last search).",
      {"path_or_number": P("string", "Path, or number from the last list")}, ["path_or_number"], category="files",
      confirm=True, acts=True, prepare=_deletable, summary=lambda a: f"move {a['path_or_number']} to the Recycle Bin")
def delete_file(ctx, path_or_number: str):
    return files_svc.delete_to_recycle_bin(path_or_number)


# -------------------------------------------------------------------- music
@tool("play_music", "Play songs from the user's music folder (optionally a song/artist/folder name).",
      {"query": P("string", "Song, artist or album; empty = shuffle all")}, category="media")
def play_music(ctx, query: str = ""):
    return ctx.music.play(query)


@tool("music_control", "Control the built-in music player.",
      {"action": P("string", "pause, resume, next, previous, stop, current",
                   enum=["pause", "resume", "next", "previous", "stop", "current"])}, ["action"], category="media")
def music_control(ctx, action: str):
    return ctx.music.control(action)


@tool("media_key", "Control Spotify/YouTube/any player via media keys.",
      {"action": P("string", "play, pause, next, previous", enum=["play", "pause", "next", "previous"])},
      ["action"], category="media")
def media_key_tool(ctx, action: str):
    return media_key(action)


@tool("set_music_folder", "Change the folder the music player uses.",
      {"path": P("string", "Folder path")}, ["path"], category="media")
def set_music_folder(ctx, path: str):
    p = Path(path).expanduser()
    if not p.is_dir():
        return f"{p} isn't a folder."
    ctx.memory.set_setting("music_dir", str(p))
    return f"Music folder set to {p}. I found {len(ctx.music.library())} songs."
