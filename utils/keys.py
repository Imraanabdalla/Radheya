"""Names of keyboard keys, the way people say them. No dependencies, so the router can use it too."""

from __future__ import annotations

import re

MODIFIERS = {"ctrl", "alt", "shift", "win", "command", "option"}
_ALIASES = {
    "control": "ctrl", "windows": "win", "window": "win", "escape": "esc", "return": "enter", "del": "delete",
    "ins": "insert", "page up": "pageup", "page down": "pagedown", "space bar": "space", "spacebar": "space",
    "back space": "backspace", "cmd": "command", "print screen": "printscreen", "prtsc": "printscreen",
    "caps lock": "capslock", "num lock": "numlock", "up arrow": "up", "down arrow": "down", "left arrow": "left",
    "right arrow": "right", "arrow up": "up", "arrow down": "down", "arrow left": "left", "arrow right": "right",
    "volume up": "volumeup", "volume down": "volumedown", "play pause": "playpause", "next track": "nexttrack",
    "previous track": "prevtrack", "full stop": ".", "comma": ",", "slash": "/", "minus": "-",
}
_NAMED = {
    "enter", "esc", "tab", "space", "backspace", "delete", "insert", "home", "end", "pageup", "pagedown", "up", "down",
    "left", "right", "printscreen", "capslock", "numlock", "scrolllock", "pause", "volumeup", "volumedown",
    "volumemute", "playpause", "nexttrack", "prevtrack", "apps", *(f"f{i}" for i in range(1, 25)),
}
_KEYS = MODIFIERS | _NAMED | set("abcdefghijklmnopqrstuvwxyz0123456789`-=[]\\;',./+*!@#$%^&()?")
_TIMES = {"once": 1, "twice": 2, "thrice": 3, "two": 2, "three": 3, "four": 4, "five": 5}


def parse_keys(text: str) -> tuple[list[str], int] | None:
    """'control shift t' → (['ctrl', 'shift', 't'], 1), 'tab 3 times' → (['tab'], 3). None if any part is not a key."""
    t = re.sub(r"\s+", " ", (text or "").lower()).strip()
    times = 1
    m = re.search(r"\s+(?:(once|twice|thrice)|(\d{1,2}|two|three|four|five) times)$", t)
    if m:
        word = m.group(1) or m.group(2)
        times = min(20, max(1, int(word) if word.isdigit() else _TIMES[word]))
        t = t[: m.start()]
    t = re.sub(r"\+\s*\+$", "+ plus", t)                       # "ctrl++"
    for spoken in sorted(_ALIASES, key=len, reverse=True):
        t = re.sub(rf"(?<![a-z]){re.escape(spoken)}(?![a-z])", lambda _m, k=_ALIASES[spoken]: k, t)
    parts = [p for p in re.split(r"\s*\+\s*|\s+and\s+|\s+|(?<=[a-z0-9])-(?=[a-z0-9])", t) if p]
    keys = ["+" if p == "plus" else p for p in parts]
    return (keys, times) if keys and all(k in _KEYS for k in keys) else None
