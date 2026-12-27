"""Text helpers: understanding short answers, cleaning replies for speech, light markdown as HTML."""

from __future__ import annotations

import html
import re

_STOP_WORDS = {
    "stop", "stop it", "stop speaking", "stop talking", "stop reading", "be quiet", "quiet",
    "shut up", "silence", "enough", "that's enough", "thats enough", "ok stop", "okay stop",
    "cancel", "pause", "hold on", "wait", "stop stop", "never mind", "nevermind", "shush",
    "chup", "chup raho", "ruko", "bas", "bas karo",
}


def normalize(text: str) -> str:
    t = (text or "").strip().lower()
    t = re.sub(r"[“”]", '"', t)
    t = re.sub(r"[‘’]", "'", t)
    t = re.sub(r"[.!?]+$", "", t)
    return re.sub(r"\s+", " ", t).strip()


def is_stop_command(text: str, wake_word: str = "") -> bool:
    """True for short utterances that mean 'stop speaking / reading'."""
    t = normalize(text)
    if wake_word:
        t = re.sub(rf"^(hey\s+|ok\s+|okay\s+)?{_wake_pattern(wake_word)}[\s,]*", "", t).strip()
    t = re.sub(r"\b(please|now|ji|yaar)\b", "", t).strip()
    t = re.sub(r"\s+", " ", t)
    if t in _STOP_WORDS:
        return True
    return bool(re.fullmatch(r"(please\s+)?(stop|quiet|silence)(\s+(speaking|talking|reading|it|that|now|please))*", t))


# ------------------------------------------------------------------ yes / no
# A confirmation protects e-mails, shutdowns and deletions, so "yes" must be the *whole*
# answer. "Okay, never mind" or "send it to Rahul instead" may start like a yes but isn't one.
_YES_WORDS = {
    "yes", "yeah", "yep", "yup", "ya", "yah", "sure", "ok", "okay", "confirm", "confirmed", "proceed", "correct",
    "right", "affirmative", "absolutely", "definitely", "certainly",
    "haan", "han", "haa", "ha", "haanji", "ji", "theek", "thik", "bilkul", "ho", "hoy",
    "हाँ", "हां", "हा", "जी", "ठीक", "बिल्कुल", "हो", "होय",
}
_YES_PHRASES = ("do it", "do that", "go ahead", "go for it", "send", "please do", "of course", "kar do", "bhej do",
                "karo", "कर दो", "भेज दो", "करो")
_NO_WORDS = {
    "no", "nope", "nah", "not", "don't", "dont", "never", "nevermind", "cancel", "stop", "abort", "wait", "skip",
    "nahi", "nahin", "mat", "nako", "ruko", "नहीं", "मत", "नको", "रुको",
}
_NO_PHRASES = ("hold on", "forget it", "forget that", "leave it", "rehne do", "रहने दो")
_FILLER = {
    "please", "now", "just", "it", "this", "that", "the", "and", "then", "but", "do", "go", "for", "ahead", "send",
    "of", "course", "mind", "hold", "on", "forget", "leave", "email", "e-mail", "mail", "message", "thanks", "thank",
    "you", "hai", "kar", "karo", "bhej", "rehne", "है", "कर", "करो", "दो", "भेज", "रहने", "um", "uh", "oh",
}


def yes_or_no(text: str) -> bool | None:
    """True = clearly yes, False = clearly no, None = something else (a new or changed request)."""
    t = re.sub(r"[!\"#$%&()*+,./:;<=>?@\[\\\]^_`{|}~।॥…–—]", " ", normalize(text))      # (\w would split Hindi words)
    words = t.split()
    if not words or len(words) > 8:
        return None
    if any(w not in _YES_WORDS and w not in _NO_WORDS and w not in _FILLER for w in words):
        return None
    padded = f" {' '.join(words)} "
    if any(w in _NO_WORDS for w in words) or any(f" {p} " in padded for p in _NO_PHRASES):
        return False
    if any(w in _YES_WORDS for w in words) or any(f" {p} " in padded for p in _YES_PHRASES):
        return True
    return None


# ----------------------------------------------------------------- wake word
# Speech recognition has several spellings for this name. ("Radha", "Radhika" and the greeting "Radhe" stay out.)
_HEARD_AS = {"radheya": ("radheya", "radheyaa", "radhaya", "radhya", "radhea", "radhe ya", "राधेय", "राधेया")}


def _wake_pattern(wake_word: str) -> str:
    """Regular expression for the wake word, including spellings it is often heard as."""
    word = " ".join(wake_word.lower().split())
    spellings = sorted({word, *_HEARD_AS.get(word, ())}, key=len, reverse=True)
    return rf"(?:{'|'.join(map(re.escape, spellings))})(?!\w)"


_GREETING = r"(?:(?:hey|hi|hello|ok|okay|oh|uh|um|so|and|dear)[\s,]+)*"


def strip_wake_word(text: str, wake_word: str) -> tuple[bool, str]:
    """
    Return (was the assistant addressed?, text without the wake word).
    Only the start or the end counts: "radheya, open chrome" / "open chrome, radheya".
    """
    if not wake_word:
        return True, text
    word = _wake_pattern(wake_word)
    m = re.match(rf"\s*{_GREETING}{word}[\s,!.:?-]*", text, re.I)
    if m:
        return True, text[m.end():].strip()
    m = re.search(rf"[\s,]+{word}[\s,!.?]*$", text, re.I)
    if m:
        return True, text[: m.start()].strip()
    return False, text


# -------------------------------------------------------------------- speech
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U00002300-\U000023FF"
    "\U000025A0-\U000025FF\U0000FE0F\U0000200D\U000020E3]+")


def clean_for_speech(text: str, max_chars: int = 700) -> str:
    """Strip markdown/code/urls/emoji so TTS sounds natural, and trim long replies."""
    if not text:
        return ""
    t = re.sub(r"```.*?(```|$)", " (code shown on screen) ", text, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", t)
    t = re.sub(r"https?://\S+", "link on screen", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*\|.*\|\s*$", "", t, flags=re.M)  # tables
    # Only markers around words are formatting; "5 * 3" and "file_name" keep theirs.
    t = re.sub(r"(\*\*|__|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", t, flags=re.S)
    t = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"\1", t)
    t = re.sub(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])", r"\1", t)
    t = _EMOJI_RE.sub(" ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t).strip()
    t = re.sub(r"([.!?:;,])\n", r"\1 ", t).replace("\n", ". ")
    t = re.sub(r"(\.\s*){2,}", ". ", t).strip()
    if max_chars and len(t) > max_chars:
        cut = t[:max_chars]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), cut.rfind("। "))
        t = (cut[: end + 1] if end > max_chars * 0.5 else cut.rsplit(" ", 1)[0]) + " The rest is on screen."
    return t


# ---------------------------------------------------------------------- html
def md_to_html(text: str, code_bg: str = "#0d1117", code_fg: str = "#e6edf3", inline_bg: str = "#30363d") -> str:
    """Very small markdown → HTML for chat bubbles (safe: escapes first)."""
    if not text:
        return ""
    blocks = re.split(r"(```.*?(?:```|$))", text, flags=re.S)
    out = []
    for block in blocks:
        if block.startswith("```"):
            code = re.sub(r"^```[\w+#.-]*\n?", "", block).removesuffix("```").rstrip("\n")
            out.append(f"<pre style='background:{code_bg};color:{code_fg};padding:8px;border-radius:6px;"
                       f"white-space:pre-wrap;'>{html.escape(code)}</pre>")
            continue
        b = html.escape(block).strip("\n") if len(blocks) > 1 else html.escape(block)     # no gap around code
        b = re.sub(r"`([^`\n]+)`", rf"<code style='background:{inline_bg};padding:1px 4px;border-radius:4px;'>\1</code>", b)
        b = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", b)
        b = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", b)
        b = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<a href='\2'>\1</a>", b)
        b = re.sub(r"(?<!['\">])(https?://[^\s<]+[^\s<.,;:!?)])", r"<a href='\1'>\1</a>", b)
        b = re.sub(r"^\s{0,3}#{1,6}\s+(.+)$", r"<b>\1</b>", b, flags=re.M)
        b = re.sub(r"^\s*[-*•]\s+(.+)$", r"&nbsp;&nbsp;• \1", b, flags=re.M)
        b = b.replace("\n", "<br>")
        out.append(b)
    return "".join(out)
