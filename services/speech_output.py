"""
Interruptible text-to-speech.

Speech runs in a separate worker *process*. That is the only reliable way to
stop pyttsx3/SAPI (or a playing audio file) instantly on Windows: when the
user says "stop", presses Esc or clicks Stop, the worker is terminated and a
fresh one is started for the next sentence.

Engines:
  pyttsx3 – offline, uses Windows SAPI / macOS NSSpeech / espeak
  edge    – Microsoft neural voices via edge-tts (online, very natural,
            e.g. en-IN-NeerjaNeural). Falls back to pyttsx3 if offline.
Hindi and Marathi replies use a Hindi voice, because English voices skip them silently.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from utils.logger import get_logger

log = get_logger("tts")


# ----------------------------------------------------------- worker process
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")
_HINDI_VOICES = ("hemant", "kalpana", "hi-in", "hindi", "marathi", "mr-in")


def _is_hindi(text: str) -> bool:
    return len(_DEVANAGARI.findall(text)) > len(re.findall(r"[A-Za-z]", text))


def _pick_voice(engine, wanted: str):
    try:
        voices = engine.getProperty("voices") or []
    except Exception:  # noqa: BLE001
        return
    wanted = (wanted or "").lower()
    if not voices or not wanted:
        return
    female_hints = ("female", "zira", "hazel", "heera", "susan", "samantha", "victoria", "karen", "veena", "kalpana")
    male_hints = ("male", "david", "mark", "ravi", "george", "alex", "daniel", "fred")
    for v in voices:
        name = f"{v.name} {getattr(v, 'id', '')}".lower()
        if wanted == "female" and any(h in name for h in female_hints) and "male" not in name.replace("female", ""):
            engine.setProperty("voice", v.id)
            return
        if wanted == "male" and any(h in name for h in male_hints) and "female" not in name:
            engine.setProperty("voice", v.id)
            return
        if wanted not in ("female", "male") and wanted in name:
            engine.setProperty("voice", v.id)
            return
    if wanted == "female" and len(voices) > 1:
        engine.setProperty("voice", voices[1].id)


def _pick_hindi_voice(engine) -> bool:
    for v in engine.getProperty("voices") or []:
        if any(h in f"{v.name} {getattr(v, 'id', '')}".lower() for h in _HINDI_VOICES):
            engine.setProperty("voice", v.id)
            return True
    return False


def _new_engine():
    """
    A fresh pyttsx3 engine for every sentence. pyttsx3 keeps its first engine and hands it out
    again, but on Windows that engine stays silent after its first runAndWait().
    """
    import pyttsx3  # imported in the worker only

    getattr(pyttsx3, "_activeEngines", {}).clear()
    return pyttsx3.init()


def _speak_pyttsx3(text: str, opts: dict) -> None:
    engine = _new_engine()
    engine.setProperty("rate", int(opts.get("rate", 175)))
    engine.setProperty("volume", float(opts.get("volume", 1.0)))
    if _is_hindi(text):
        if not _pick_hindi_voice(engine) and not opts.get("tried_edge") and _speak_edge(text, opts):
            return
    else:
        _pick_voice(engine, opts.get("voice", ""))
    engine.say(text)
    engine.runAndWait()


def split_sentences(text: str, size: int = 280) -> list[str]:
    """Pieces that end at a sentence, so that long texts start to play right away."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?।:;])\s+|\n+", text):
        while len(sentence) > size * 2:                  # a "sentence" without any full stop
            cut = sentence.rfind(" ", 0, size * 2)
            cut = cut if cut > 0 else size * 2
            pieces, current = [*pieces, *([current] if current else []), sentence[:cut]], ""
            sentence = sentence[cut:].strip()
        if current and len(current) + len(sentence) > size:
            pieces.append(current)
            current = ""
        current = f"{current} {sentence}".strip()
    return pieces + ([current] if current else [])


def _edge_voice(text: str, opts: dict) -> str:
    voice = opts.get("edge_voice") or "en-IN-NeerjaNeural"
    if _is_hindi(text) and not voice.startswith(("hi-", "mr-")):
        return "hi-IN-MadhurNeural" if opts.get("voice") == "male" else "hi-IN-SwaraNeural"
    return voice


def _speak_edge(text: str, opts: dict) -> bool:
    """False if nothing could be played (no internet ...), so the caller can use the offline voice."""
    opts["tried_edge"] = True
    try:
        import asyncio

        import edge_tts
        import pygame
    except ImportError:
        return False
    pct = int(round((int(opts.get("rate", 175)) - 175) / 175 * 100))
    pieces, played = split_sentences(text), 0

    with ThreadPoolExecutor(1) as pool:
        def download(i: int) -> str:
            path = os.path.join(opts["folder"], f"{i}.mp3")
            asyncio.run(edge_tts.Communicate(pieces[i], _edge_voice(text, opts), rate=f"{pct:+d}%").save(path))
            return path

        try:
            waiting = pool.submit(download, 0)
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.set_volume(float(opts.get("volume", 1.0)))
            for i in range(len(pieces)):
                path = waiting.result(timeout=20)
                if i + 1 < len(pieces):
                    waiting = pool.submit(download, i + 1)          # fetch the next piece while this one plays
                pygame.mixer.music.load(path)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)
                pygame.mixer.music.unload()
                os.remove(path)
                played += 1
        except Exception:  # noqa: BLE001 - no internet, no such voice ...
            pass
    if 0 < played < len(pieces):                                    # go on where the online voice stopped
        _speak_pyttsx3(" ".join(pieces[played:]), opts)
    return played > 0


def tts_worker(jobs, events) -> None:
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
    while True:
        job = jobs.get()
        if job is None:
            break
        job_id, text, opts = job
        try:
            if opts.get("engine") != "edge" or not _speak_edge(text, opts):
                _speak_pyttsx3(text, opts)
        except Exception as e:  # noqa: BLE001
            events.put(("error", job_id, f"{e.__class__.__name__}: {e}"))
        events.put(("done", job_id, ""))


# -------------------------------------------------------------- controller
class Speaker:
    def __init__(self, get_setting: Callable[[str], object], on_state: Callable[[bool], None] | None = None,
                 worker: Callable = tts_worker, on_error: Callable[[str], None] | None = None):
        self.get_setting = get_setting
        self._worker = worker
        self.on_state = on_state or (lambda speaking: None)
        self.on_error = on_error or (lambda text: None)
        self._ctx = mp.get_context("spawn")
        self._lock = threading.RLock()
        self._proc = None
        self._jobs = None
        self._events = None
        self._waiting: dict[int, str] = {}      # job id → text, for everything not finished yet
        self._job_counter = 0
        self._finished_at = 0.0
        self.last_text = ""                     # what the microphone may have heard from the speakers
        self._folder = ""                       # audio files; removed here because stop() kills the worker
        self._complained = False
        self._closed = False
        self._monitor: threading.Thread | None = None

    # ------------------------------------------------------------------ api
    @property
    def is_speaking(self) -> bool:
        return bool(self._waiting)

    def spoke_since(self, moment: float) -> bool:
        """Was the voice still audible at any time after `moment` (time.time())?"""
        return self.is_speaking or self._finished_at > moment

    def warm_up(self) -> None:
        """Start the worker early so the first reply is spoken without delay."""
        threading.Thread(target=self._ensure_worker, daemon=True).start()

    def speak(self, text: str, interrupt: bool = True) -> None:
        if not text or not text.strip() or self._closed:
            return
        if interrupt:
            self.stop()
        with self._lock:
            self._ensure_worker()
            self._job_counter += 1
            first = not self._waiting
            self._waiting[self._job_counter] = text
            self.last_text = text if first else f"{self.last_text} {text}"[-4000:]
            opts = {
                "engine": str(self.get_setting("tts_engine")),
                "rate": self.get_setting("tts_rate"),
                "volume": self.get_setting("tts_volume"),
                "voice": self.get_setting("tts_voice"),
                "edge_voice": self.get_setting("edge_voice"),
                "folder": self._folder,
            }
            self._jobs.put((self._job_counter, text, opts))
        if first:
            self.on_state(True)

    def stop(self) -> bool:
        """Stop speaking immediately. Returns True if something was being spoken."""
        with self._lock:
            was = self.is_speaking
            if was and self._proc is not None:
                try:
                    self._proc.terminate()
                    self._proc.join(timeout=1.5)
                    if self._proc.is_alive() and hasattr(self._proc, "kill"):
                        self._proc.kill()
                except Exception as e:  # noqa: BLE001
                    log.warning("Could not stop TTS worker: %s", e)
                self._proc = None
                self._jobs = None
                self._events = None
                self._remove_folder()
            self._waiting.clear()
            if was:
                self._finished_at = time.time()
        if was:
            self.on_state(False)
            if not self._closed:
                self.warm_up()                  # ready for the next sentence
        return was

    def shutdown(self) -> None:
        self._closed = True
        self.stop()
        with self._lock:
            if self._proc is not None:
                try:
                    self._jobs.put(None)
                    self._proc.join(timeout=1)
                    if self._proc.is_alive():
                        self._proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
                self._proc = None
            self._remove_folder()

    # ------------------------------------------------------------- internals
    def _remove_folder(self) -> None:
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = ""

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._closed or (self._proc is not None and self._proc.is_alive()):
                return
            if self._monitor is None:
                self._monitor = threading.Thread(target=self._monitor_loop, name="tts-monitor", daemon=True)
                self._monitor.start()
            self._folder = self._folder or tempfile.mkdtemp(prefix="radheya_tts_")
            self._jobs = self._ctx.Queue()
            self._events = self._ctx.Queue()
            self._proc = self._ctx.Process(target=self._worker, args=(self._jobs, self._events),
                                           name="tts-worker", daemon=True)
            self._proc.start()

    def _monitor_loop(self) -> None:
        while not self._closed:
            events = self._events
            if events is None:
                time.sleep(0.1)
                continue
            try:
                kind, job_id, info = events.get(timeout=0.2)
            except queue.Empty:
                with self._lock:                # did the worker crash while speaking?
                    crashed = self.is_speaking and self._proc is not None and not self._proc.is_alive()
                    if crashed:
                        self._proc = None
                        self._waiting.clear()
                        self._finished_at = time.time()
                if crashed:
                    self._complain("the speech engine stopped unexpectedly")
                    self.on_state(False)
                continue
            except (EOFError, OSError, ValueError, TypeError):
                time.sleep(0.1)
                continue
            if kind == "error":
                self._complain(info)
            elif kind == "done":
                with self._lock:                # a job that was stopped is not waited for any more
                    finished = self._waiting.pop(job_id, None) is not None and not self._waiting
                    if finished:
                        self._finished_at = time.time()
                if finished:
                    self.on_state(False)

    def _complain(self, why: str) -> None:
        log.error("TTS error: %s", why)
        if not self._complained:                # once is enough; the replies are on screen anyway
            self._complained = True
            self.on_error(f"I can't speak right now ({why}). My replies are still shown as text.")


def list_system_voices() -> list[str]:
    """Names of installed pyttsx3 voices (runs in a short-lived process)."""
    import subprocess

    code = "import pyttsx3\ne=pyttsx3.init()\nprint('\\n'.join(v.name for v in e.getProperty('voices')))"
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
        return [line for line in out.stdout.splitlines() if line.strip()]
    except Exception:  # noqa: BLE001
        return []
