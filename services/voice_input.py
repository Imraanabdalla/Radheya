"""
Microphone input: push-to-talk (one phrase) or hands-free continuous listening
with optional wake word. Keeps listening while the assistant speaks so the user
can interrupt with "stop" (barge-in). Use headphones for the best barge-in.
"""

from __future__ import annotations

import io
import queue
import threading
import time
from typing import Callable

from utils.logger import get_logger

log = get_logger("stt")

try:
    import speech_recognition as sr
except ImportError:  # pragma: no cover
    sr = None

PAUSE = 0.8                     # silence that ends a phrase
RETRIES = 5                     # the microphone was unplugged, or the PC just woke up


class Listener:
    def __init__(self, get_setting: Callable[[str], object],
                 on_text: Callable[[str, bool], None],
                 on_state: Callable[[str], None],
                 spoke_since: Callable[[float], bool]):
        self.get_setting = get_setting
        self.on_text = on_text            # (text, was the assistant speaking meanwhile?)
        self.on_state = on_state          # "listening" | "recognizing" | "idle" | "error:<msg>"
        self.spoke_since = spoke_since    # was the assistant's own voice audible after this moment?
        self._session: threading.Event | None = None      # set it to end hands-free listening
        self._once_lock = threading.Lock()
        self._whisper = None
        self._last_error = 0.0

    @property
    def continuous(self) -> bool:
        return self._session is not None

    @property
    def capturing_once(self) -> bool:
        return self._once_lock.locked()

    @staticmethod
    def available() -> tuple[bool, str]:
        if sr is None:
            return False, "SpeechRecognition is not installed"
        try:
            audio = sr.Microphone.get_pyaudio().PyAudio()
            try:
                name = audio.get_default_input_device_info()["name"]
            finally:
                audio.terminate()
            return True, str(name)
        except OSError:
            return False, "No microphone found"
        except Exception as e:  # noqa: BLE001 - PyAudio missing etc.
            return False, f"Microphone unavailable: {e}"

    # ---------------------------------------------------------- continuous
    def start(self) -> None:
        if self._session is not None:
            return
        ok, why = self.available()
        if not ok:
            self.on_state(f"error:{why}")
            return
        self._session = stop = threading.Event()
        phrases: queue.Queue = queue.Queue(maxsize=8)
        # Two threads, so that nothing said while a phrase is being recognized gets lost.
        threading.Thread(target=self._capture_loop, args=(stop, phrases), name="listener", daemon=True).start()
        threading.Thread(target=self._recognize_loop, args=(stop, phrases), name="recognizer", daemon=True).start()

    def stop(self) -> None:
        if self._session is not None:
            self._session.set()
            self._session = None
            self.on_state("idle")

    def _capture_loop(self, stop: threading.Event, phrases: queue.Queue) -> None:
        failures = 0
        while not stop.is_set():
            try:
                r = self._new_recognizer()
                with sr.Microphone() as source:
                    r.adjust_for_ambient_noise(source, duration=0.8)
                    if stop.is_set():
                        break
                    self.on_state("listening")
                    failures = 0
                    while not stop.is_set():
                        try:
                            audio = r.listen(source, timeout=1, phrase_time_limit=15)
                        except sr.WaitTimeoutError:
                            continue
                        try:
                            phrases.put_nowait((r, audio, self._overlapped(audio)))
                        except queue.Full:
                            log.warning("Too many phrases at once, one was dropped")
            except Exception as e:  # noqa: BLE001
                failures += 1
                log.error("Microphone problem (%d): %s", failures, e)
                if failures > RETRIES:
                    if self._session is stop:
                        self._session = None
                    stop.set()
                    self.on_state(f"error:The microphone stopped working: {e}")
                    break
                stop.wait(min(2 * failures, 8))
        phrases.put(None)

    def _recognize_loop(self, stop: threading.Event, phrases: queue.Queue) -> None:
        while (item := phrases.get()) is not None:
            if stop.is_set():
                continue
            r, audio, overlapped = item
            self.on_state("recognizing")
            text = self._recognize(r, audio)
            if stop.is_set():
                continue
            self.on_state("listening")
            if text:
                self.on_text(text, overlapped)

    def _overlapped(self, audio) -> bool:
        """Was the assistant talking while this phrase was recorded?"""
        seconds = len(audio.frame_data) / (audio.sample_rate * audio.sample_width)
        return self.spoke_since(time.time() - seconds - PAUSE / 2)

    # ------------------------------------------------------- push-to-talk
    def listen_once(self) -> None:
        if self.continuous:     # hands-free already on, nothing extra to do
            return
        threading.Thread(target=self._once, name="listen-once", daemon=True).start()

    def _once(self) -> None:
        if not self._once_lock.acquire(blocking=False):
            return
        text = ""
        try:
            ok, why = self.available()
            if not ok:
                self.on_state(f"error:{why}")
                return
            r = self._new_recognizer()
            with sr.Microphone() as source:
                r.adjust_for_ambient_noise(source, duration=0.4)
                self.on_state("listening")
                try:
                    audio = r.listen(source, timeout=7, phrase_time_limit=20)
                except sr.WaitTimeoutError:
                    self.on_state("idle")
                    return
            self.on_state("recognizing")
            text = self._recognize(r, audio)
            self.on_state("idle")
        except Exception as e:  # noqa: BLE001
            log.error("listen_once failed: %s", e)
            self.on_state(f"error:{e}")
        finally:
            self._once_lock.release()
        if text:
            self.on_text(text, False)       # the user pressed the button, so this is meant for us

    # ---------------------------------------------------------- recognize
    @staticmethod
    def _new_recognizer():
        r = sr.Recognizer()
        r.dynamic_energy_threshold = True
        r.pause_threshold = PAUSE
        r.non_speaking_duration = 0.4
        r.operation_timeout = 12
        return r

    def _error(self, text: str) -> None:
        if time.time() - self._last_error > 20:        # not once per phrase
            self._last_error = time.time()
            self.on_state(f"error:{text}")

    def _recognize(self, r, audio) -> str:
        engine = str(self.get_setting("stt_engine"))
        lang = str(self.get_setting("stt_language") or "en-IN")
        try:
            if engine == "whisper_local":
                return self._recognize_whisper(audio, lang)
            return r.recognize_google(audio, language=lang).strip()
        except sr.UnknownValueError:
            return ""
        except (sr.RequestError, OSError) as e:
            log.warning("Speech service error: %s", e)
            self._error("The speech service can't be reached. Check your internet connection, or switch the "
                        "speech-to-text engine to whisper_local in Settings.")
        except ImportError:
            self._error("The offline speech engine isn't installed. Run: pip install faster-whisper")
        except Exception as e:  # noqa: BLE001
            log.exception("Recognition failed")
            self._error(f"I couldn't understand the recording: {e}")
        return ""

    def _recognize_whisper(self, audio, lang: str) -> str:
        if self._whisper is None:
            from faster_whisper import WhisperModel  # optional dependency

            self._whisper = WhisperModel(str(self.get_setting("whisper_model")), device="cpu", compute_type="int8")
        wav = io.BytesIO(audio.get_wav_data(convert_rate=16000))
        segments, _ = self._whisper.transcribe(wav, language=lang.split("-")[0], beam_size=1, vad_filter=True)
        return " ".join(s.text for s in segments).strip()
