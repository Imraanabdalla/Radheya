"""Local music player (any folder you choose by command) + system media keys."""

from __future__ import annotations

import os
import random
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path

from utils.logger import get_logger

log = get_logger("media")
AUDIO_EXT = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus")
MAX_SONGS = 5000


class MusicPlayer:
    def __init__(self, get_setting):
        self.get_setting = get_setting
        self.playlist: list[Path] = []
        self.index = -1
        self.paused = False
        self._mixer_ready = False
        self._stopped = True
        self._lock = threading.RLock()          # commands and the "next song" watcher share all of this
        self._watch: threading.Thread | None = None

    def _mixer(self):
        os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
        import pygame

        if not self._mixer_ready:
            pygame.mixer.init()
            self._mixer_ready = True
        return pygame.mixer

    def library(self) -> list[Path]:
        root = Path(os.path.expandvars(os.path.expanduser(str(self.get_setting("music_dir")))))
        files: list[Path] = []
        for dirpath, _, names in os.walk(root):
            files += [Path(dirpath) / n for n in names if n.lower().endswith(AUDIO_EXT)]
            if len(files) > MAX_SONGS:
                break
        return files

    @property
    def current(self) -> Path | None:
        return self.playlist[self.index] if 0 <= self.index < len(self.playlist) else None

    @property
    def loaded(self) -> bool:
        """A song is playing or paused, so "next" or "pause" can only be meant for the player."""
        return not self._stopped and self.current is not None

    def play(self, query: str = "", shuffle: bool = True) -> str:
        files = self.library()
        if not files:
            return (f"I found no music in {self.get_setting('music_dir')}. "
                    "Say 'set music folder to <path>' to point me to your songs.")
        with self._lock:
            if query:
                scored = sorted(((self._score(query.lower(), f), f) for f in files), key=lambda x: x[0], reverse=True)
                if scored[0][0] < 0.45:
                    return f"I couldn't find a song matching '{query}'. Try 'play {query} on YouTube'."
                limit = max(0.45, scored[0][0] - 0.1)
                matches = [f for s, f in scored if s >= limit]
                rest = [f for s, f in scored if s < limit]
                random.shuffle(rest)
                self.playlist = matches + rest
            else:
                self.playlist = files[:]
                if shuffle:
                    random.shuffle(self.playlist)
            self.index = 0
            return self._play_current()

    @staticmethod
    def _score(q: str, f: Path) -> float:
        stem = f.stem.lower()
        if q in stem:
            return 0.95
        return max(SequenceMatcher(None, q, stem).ratio(), 0.85 if q in str(f.parent).lower() else 0)

    def _play_current(self, step: int = 1) -> str:
        """Play the song at self.index; songs that can't be played are dropped and the next one is tried."""
        problem = "Nothing to play."
        while self.playlist:
            song = self.playlist[self.index]
            try:
                music = self._mixer().music
            except Exception as e:  # noqa: BLE001 - no speakers or headphones
                self._stopped = True
                return f"I can't play music: {e}"
            try:
                music.load(str(song))
                music.play()
            except Exception as e:  # noqa: BLE001 - broken or unsupported file
                log.warning("Cannot play %s: %s", song, e)
                problem = f"Couldn't play {song.name}: {e}"
                self.playlist.pop(self.index)
                if self.playlist:
                    self.index = (self.index if step > 0 else self.index - 1) % len(self.playlist)
                continue
            self.paused = self._stopped = False
            self._start_watching()
            return f"Playing {song.stem}"
        self._stopped = True
        return problem

    def control(self, action: str) -> str:
        with self._lock:
            return self._control(action.lower())

    def _control(self, action: str) -> str:
        if action in ("next", "previous"):
            if not self.playlist:
                return self.play() if action == "next" else "Nothing is playing."
            step = 1 if action == "next" else -1
            self.index = (self.index + step) % len(self.playlist)
            return self._play_current(step)
        if action == "resume" and not self.loaded:
            return self._play_current() if self.current else self.play()
        if action == "current":
            return f"Now playing {self.current.stem}" if self.loaded else "Nothing is playing."
        if not self.loaded:
            return "No music is playing."
        music = self._mixer().music
        if action == "pause":
            music.pause()
            self.paused = True
            return "Music paused."
        if action == "resume":
            if not self.paused:
                return "Music is already playing."
            music.unpause()
            self.paused = False
            return "Resuming music."
        if action == "stop":
            music.stop()
            self._stopped, self.paused = True, False
            return "Music stopped."
        return f"Unknown music action '{action}'."

    def _start_watching(self) -> None:
        if self._watch is None:
            self._watch = threading.Thread(target=self._auto_next, name="music-watch", daemon=True)
            self._watch.start()

    def _auto_next(self) -> None:
        while True:
            time.sleep(1.0)
            with self._lock:
                try:
                    if self.loaded and not self.paused and not self._mixer().music.get_busy():
                        self.index = (self.index + 1) % len(self.playlist)
                        self._play_current()
                except Exception as e:  # noqa: BLE001
                    log.warning("Could not start the next song: %s", e)


def media_key(action: str) -> str:
    """Control Spotify / YouTube / any player with the keyboard media keys."""
    import pyautogui

    key = {"play": "playpause", "pause": "playpause", "next": "nexttrack", "previous": "prevtrack"}.get(action.lower())
    if not key:
        return f"Unknown media action {action}."
    pyautogui.press(key)
    return f"Sent {action} to the active media player."
