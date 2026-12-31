"""
Central configuration.

Nothing personal is hard-coded here any more:
  * secrets (API keys, e-mail password) come from the .env file
  * user preferences (model, voice, city, music folder ...) live in the SQLite
    database and can be changed at runtime by voice/text command or from the
    Settings tab, e.g. "switch to Claude", "set my city to Pune",
    "set music folder to D:\\Songs", "speak faster".

A typing mistake in .env never stops the app from starting: the default is used
instead and the problem is listed in CONFIG_WARNINGS (shown by `--check`).
"""

from __future__ import annotations

import os
import platform
import re
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is in requirements
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"
_SHELL_VARIABLES = frozenset(os.environ)          # these always win over .env
# RADHEYA_SKIP_DOTENV keeps the test-suite independent of the developer's own .env.
if load_dotenv and not os.getenv("RADHEYA_SKIP_DOTENV"):
    load_dotenv(ENV_FILE)


def reload_api_keys() -> None:
    """Pick up keys and model names added to .env while the app runs. Other values need a restart."""
    if load_dotenv is None or os.getenv("RADHEYA_SKIP_DOTENV"):
        return
    from dotenv import dotenv_values

    for key, value in dotenv_values(ENV_FILE).items():
        if key.endswith(("_API_KEY", "_MODEL")) and key not in _SHELL_VARIABLES:
            os.environ[key] = value or ""


APP_NAME = "Voice-Controlled PC Assistant"
APP_VERSION = "2.3.0"

CONFIG_WARNINGS: list[str] = []


# --------------------------------------------------------------------------- #
#  Reading environment variables safely
# --------------------------------------------------------------------------- #
def env(key: str, default: str = "") -> str:
    value = (os.getenv(key) or "").strip()
    if not value or value.startswith("#"):   # empty, or a stray inline comment from .env
        return default
    return value


def _env_number(key: str, default, cast, lo=None, hi=None):
    raw = env(key)
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        CONFIG_WARNINGS.append(f"{key}={raw!r} is not a number; using {default}.")
        return default
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        CONFIG_WARNINGS.append(f"{key}={raw} is outside {lo}-{hi}; using {default}.")
        return default
    return value


def env_int(key: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    return _env_number(key, default, lambda v: int(float(v)), lo, hi)


def env_float(key: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
    return _env_number(key, default, float, lo, hi)


TRUE_WORDS = frozenset({"true", "on", "yes", "y", "1", "enable", "enabled"})
FALSE_WORDS = frozenset({"false", "off", "no", "n", "0", "disable", "disabled"})


def env_bool(key: str, default: bool) -> bool:
    raw = env(key).lower()
    if not raw:
        return default
    if raw in TRUE_WORDS:
        return True
    if raw in FALSE_WORDS:
        return False
    CONFIG_WARNINGS.append(f"{key}={raw!r} should be true or false; using {str(default).lower()}.")
    return default


# --------------------------------------------------------------------------- #
#  Folders
# --------------------------------------------------------------------------- #
DATA_DIR = Path(env("RADHEYA_DATA_DIR", str(BASE_DIR / "data"))).expanduser()
DB_PATH = DATA_DIR / "assistant.db"
LOG_DIR = DATA_DIR / "logs"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
for _d in (DATA_DIR, LOG_DIR, SCREENSHOT_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError as _e:
        raise SystemExit(f"Cannot create the data folder {_d}: {_e}. "
                         "Set RADHEYA_DATA_DIR to a folder this user can write to.") from _e

OS_NAME = platform.system()  # "Windows", "Darwin", "Linux"
IS_WINDOWS = OS_NAME == "Windows"
IS_MAC = OS_NAME == "Darwin"


# --------------------------------------------------------------------------- #
#  LLM providers
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProviderSpec:
    name: str            # internal id used in commands/settings
    label: str           # display name
    kind: str            # "openai" (Chat Completions), "responses" (OpenAI), "anthropic", "gemini"
    base_url: str
    key_env: str         # env var holding the API key ("" = no key needed)
    model_env: str       # env var that can override the default model
    default_model: str
    local: bool = False  # runs on this machine
    aliases: tuple = ()  # words the user may say for this provider
    backup_env: str = ""       # env var naming the backup model ("none" switches it off)
    backup_model: str = ""     # used when the main model is overloaded or too slow


_OPENAI_BASE = env("OPENAI_BASE_URL", "https://api.openai.com/v1")
_CUSTOM_BASE = env("CUSTOM_LLM_BASE_URL")

# Every entry below is just a description of *where* a model lives. Which one
# is used is chosen at runtime ("use gemini", "switch to local model").
PROVIDERS: dict[str, ProviderSpec] = {
    p.name: p
    for p in [
        # OpenAI recommends the Responses API for tool calling. A different OPENAI_BASE_URL
        # is a proxy or compatible server, and those speak Chat Completions.
        ProviderSpec("openai", "OpenAI (GPT)", "responses" if "api.openai.com" in _OPENAI_BASE else "openai",
                     _OPENAI_BASE, "OPENAI_API_KEY", "OPENAI_MODEL", "gpt-5.5",
                     aliases=("openai", "open ai", "gpt", "chatgpt", "chat gpt")),
        ProviderSpec("anthropic", "Anthropic (Claude)", "anthropic", "https://api.anthropic.com/v1",
                     "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "claude-sonnet-5-5",
                     aliases=("claude", "anthropic")),
        ProviderSpec("gemini", "Google Gemini", "gemini",
                     "https://generativelanguage.googleapis.com/v1beta",
                     "GEMINI_API_KEY", "GEMINI_MODEL", "gemini-flash-latest",
                     aliases=("gemini", "google gemini", "bard"),
                     backup_env="GEMINI_FALLBACK_MODEL", backup_model="gemini-flash-lite-latest"),
        ProviderSpec("ollama", "Ollama (local: Qwen, Llama, Kimi...)", "openai",
                     env("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/").removesuffix("/v1") + "/v1",
                     "", "OLLAMA_MODEL", "qwen3", local=True,
                     aliases=("ollama", "local", "local model", "offline model", "qwen local", "llama")),
        ProviderSpec("lmstudio", "LM Studio (local)", "openai",
                     env("LMSTUDIO_BASE_URL", "http://localhost:1234/v1"),
                     "", "LMSTUDIO_MODEL", "local-model", local=True,
                     aliases=("lm studio", "lmstudio")),
        ProviderSpec("kimi", "Moonshot Kimi", "openai",
                     env("KIMI_BASE_URL", "https://api.moonshot.ai/v1"),
                     "KIMI_API_KEY", "KIMI_MODEL", "kimi-k3.1-pro",
                     aliases=("kimi", "moonshot")),
        ProviderSpec("qwen", "Alibaba Qwen (DashScope)", "openai",
                     env("QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
                     "QWEN_API_KEY", "QWEN_MODEL", "qwen-plus",
                     aliases=("qwen", "alibaba", "tongyi")),
        ProviderSpec("deepseek", "DeepSeek", "openai", env("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                     "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "deepseek-flash",
                     aliases=("deepseek", "deep seek")),
        ProviderSpec("groq", "Groq", "openai", "https://api.groq.com/openai/v1",
                     "GROQ_API_KEY", "GROQ_MODEL", "openai/gpt-oss-120b",
                     aliases=("groq",)),
        ProviderSpec("openrouter", "OpenRouter (any model)", "openai", "https://openrouter.ai/api/v1",
                     "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "openrouter/auto",
                     aliases=("openrouter", "open router")),
        # Only offered when CUSTOM_LLM_BASE_URL is set; "" keeps us from talking to
        # whatever other web server happens to run on this PC.
        ProviderSpec("custom", "Custom OpenAI-compatible", "openai", _CUSTOM_BASE,
                     "CUSTOM_LLM_API_KEY", "CUSTOM_LLM_MODEL", "default",
                     local=not env("CUSTOM_LLM_API_KEY"), aliases=("custom", "custom model")),
    ]
}


def provider_api_key(spec: ProviderSpec) -> str:
    return env(spec.key_env) if spec.key_env else ""


def provider_default_model(spec: ProviderSpec) -> str:
    return env(spec.model_env, spec.default_model)


def provider_backup_model(spec: ProviderSpec) -> str:
    """Model to use when the main one is overloaded, or "" when there is none."""
    name = env(spec.backup_env, spec.backup_model) if spec.backup_env else spec.backup_model
    return "" if name.lower() in ("none", "off", "false") else name


def resolve_provider_name(text: str) -> str | None:
    """'claude' → anthropic, 'gpt' → openai, 'local model' → ollama ..."""
    t = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if t in PROVIDERS:
        return t
    best = None
    for spec in PROVIDERS.values():
        for alias in spec.aliases:
            if re.search(rf"\b{re.escape(alias)}\b", t) and (best is None or len(alias) > best[1]):
                best = (spec.name, len(alias))
    return best[0] if best else None


# --------------------------------------------------------------------------- #
#  Runtime settings (defaults). Stored overrides live in the DB "settings" table.
#  The type of the default decides how a stored value is converted.
# --------------------------------------------------------------------------- #
DEFAULT_SETTINGS: dict[str, object] = {
    # identity
    "assistant_name": env("ASSISTANT_NAME", "Radheya"),
    "user_name": env("USER_NAME", ""),
    # brain
    "provider": resolve_provider_name(env("DEFAULT_PROVIDER", "auto")) or "auto",   # "auto" = first one configured
    "fallback_order": env("FALLBACK_ORDER", "anthropic,openai,gemini,ollama,kimi,qwen,deepseek,groq,openrouter"),
    "routing_mode": env("ROUTING_MODE", "hybrid").lower(),  # hybrid | llm | rules
    "history_turns": env_int("HISTORY_TURNS", 12, 0, 100),
    "max_tool_rounds": 8,
    # voice output
    "voice_enabled": env_bool("VOICE_ENABLED", True),
    "tts_engine": env("TTS_ENGINE", "pyttsx3").lower(),     # pyttsx3 (offline) | edge (neural, online)
    "tts_rate": env_int("TTS_RATE", 175, 80, 320),
    "tts_volume": env_float("TTS_VOLUME", 1.0, 0.0, 1.0),
    "tts_voice": env("TTS_VOICE", "female"),        # "female", "male" or part of a voice name
    "edge_voice": env("EDGE_VOICE", "en-IN-NeerjaNeural"),
    "max_spoken_chars": env_int("MAX_SPOKEN_CHARS", 700, 50, 20000),
    # voice input
    "stt_engine": env("STT_ENGINE", "google").lower(),      # google (online) | whisper_local (offline)
    "stt_language": env("STT_LANGUAGE", "en-IN"),
    "whisper_model": env("WHISPER_MODEL", "base.en"),
    "wake_word": env("WAKE_WORD", ""),              # e.g. "radheya"; empty = no wake word
    "follow_up_seconds": env_int("FOLLOW_UP_SECONDS", 20, 0, 600),
    "listen_on_start": env_bool("LISTEN_ON_START", False),
    # behaviour
    "confirm_sensitive": env_bool("CONFIRM_SENSITIVE", True),
    # services
    "default_city": env("DEFAULT_CITY", ""),
    "weather_units": env("WEATHER_UNITS", "metric").lower(),   # metric (°C, km/h) | imperial (°F, mph)
    "news_country": env("NEWS_COUNTRY", "in"),
    "whatsapp_country_code": env("WHATSAPP_COUNTRY_CODE", "91"),
    "music_dir": env("MUSIC_DIR", str(Path.home() / "Music")),
    "theme": env("THEME", "dark").lower(),
}

# Settings a user may change by voice/text ("set <key> to <value>").
USER_EDITABLE_SETTINGS = {
    "assistant_name": "Name the assistant answers to",
    "user_name": "What the assistant calls you",
    "provider": "Active AI provider (or 'auto')",
    "fallback_order": "Comma-separated providers to try if the active one fails",
    "routing_mode": "hybrid = fast rules + AI, llm = AI decides everything, rules = offline only",
    "history_turns": "How many past messages are sent to the AI as context",
    "voice_enabled": "Speak replies aloud (true/false)",
    "tts_engine": "pyttsx3 (offline) or edge (natural online voices)",
    "tts_rate": "Speaking speed in words per minute (80-320)",
    "tts_volume": "Speech volume 0.0 - 1.0",
    "tts_voice": "female / male / part of an installed voice name",
    "edge_voice": "Edge neural voice, e.g. en-IN-NeerjaNeural, en-US-GuyNeural",
    "max_spoken_chars": "Longer replies are shown in full but only partly read aloud",
    "stt_engine": "google (online) or whisper_local (offline, needs faster-whisper)",
    "stt_language": "Speech recognition language, e.g. en-IN, en-US, hi-IN",
    "wake_word": "Word that activates hands-free listening; empty to disable",
    "follow_up_seconds": "Seconds after a reply when no wake word is needed",
    "listen_on_start": "Start hands-free listening when the app opens",
    "confirm_sensitive": "Ask before e-mails, shutdowns, deletions (true/false)",
    "default_city": "City used for weather when none is said",
    "weather_units": "Weather units: metric (°C, km/h) or imperial (°F, mph)",
    "news_country": "Two-letter country code for headlines, e.g. in, us, gb",
    "whatsapp_country_code": "Default WhatsApp country calling code, e.g. 91, 1, 44",
    "music_dir": "Folder with your music files",
    "theme": "dark or light",
}

SETTING_CHOICES: dict[str, tuple[str, ...]] = {
    "routing_mode": ("hybrid", "llm", "rules"),
    "tts_engine": ("pyttsx3", "edge"),
    "stt_engine": ("google", "whisper_local"),
    "theme": ("dark", "light"),
    "weather_units": ("metric", "imperial"),
}
SETTING_RANGES: dict[str, tuple[float, float]] = {
    "history_turns": (0, 100),
    "tts_rate": (80, 320),
    "tts_volume": (0.0, 1.0),
    "max_spoken_chars": (50, 20000),
    "follow_up_seconds": (0, 600),
}
for _key, _choices in SETTING_CHOICES.items():
    if DEFAULT_SETTINGS[_key] not in _choices:
        CONFIG_WARNINGS.append(f"{_key.upper()}={DEFAULT_SETTINGS[_key]!r} should be one of "
                               f"{', '.join(_choices)}; using {_choices[0]}.")
        DEFAULT_SETTINGS[_key] = _choices[0]


def coerce_setting(key: str, value):
    """Turn user input into the right type. Raises ValueError with a message for people."""
    base = DEFAULT_SETTINGS.get(key)
    text = str(value).strip()
    if key in SETTING_CHOICES:
        choice = text.lower().replace(" ", "_")
        if choice not in SETTING_CHOICES[key]:
            raise ValueError(f"choose one of: {', '.join(SETTING_CHOICES[key])}")
        return choice
    if key == "provider":
        if text.lower() in ("", "auto", "automatic", "default"):
            return "auto"
        name = resolve_provider_name(text)
        if not name:
            raise ValueError(f"choose auto or one of: {', '.join(PROVIDERS)}")
        return name
    if key == "fallback_order":
        names = [resolve_provider_name(p) for p in text.split(",") if p.strip()]
        if not names or None in names:
            raise ValueError(f"use names from: {', '.join(PROVIDERS)}")
        return ",".join(dict.fromkeys(names))
    if isinstance(base, bool):
        low = text.lower()
        if low in TRUE_WORDS:
            return True
        if low in FALSE_WORDS:
            return False
        raise ValueError("use true or false")
    if isinstance(base, (int, float)):
        try:
            number = float(text.rstrip("%"))
        except ValueError:
            raise ValueError("enter a number") from None
        if key == "tts_volume" and number > 1:       # "80" or "80%" means 0.8
            number /= 100
        lo, hi = SETTING_RANGES.get(key, (float("-inf"), float("inf")))
        if not lo <= number <= hi:
            raise ValueError(f"must be between {lo:g} and {hi:g}")
        return int(number) if isinstance(base, int) else round(number, 3)
    if key == "assistant_name" and not text:
        raise ValueError("the assistant needs a name")
    if key == "whatsapp_country_code":
        code = re.sub(r"\D", "", text)
        if not 1 <= len(code) <= 3:
            raise ValueError("enter a calling code with 1 to 3 digits, e.g. 91, 1, 44")
        return code
    return text


# Email (secrets only from .env)
EMAIL_ADDRESS = env("EMAIL_ADDRESS")
EMAIL_APP_PASSWORD = env("EMAIL_APP_PASSWORD")
SMTP_HOST = env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = env_int("SMTP_PORT", 587, 1, 65535)
IMAP_HOST = env("IMAP_HOST", "imap.gmail.com")
IMAP_PORT = env_int("IMAP_PORT", 993, 1, 65535)

# Optional service keys (everything has a free no-key fallback)
OPENWEATHER_API_KEY = env("OPENWEATHER_API_KEY")
NEWS_API_KEY = env("NEWS_API_KEY")

HTTP_TIMEOUT = env_int("HTTP_TIMEOUT", 60, 5, 600)
# If the main model has not answered after this many seconds, its backup model is
# asked as well and the first answer wins. 0 switches that off.
LLM_BACKUP_AFTER = env_float("LLM_BACKUP_AFTER", 8.0, 0, 300)
# Web pages on private addresses (router, NAS, cloud metadata) are refused unless allowed.
ALLOW_PRIVATE_URLS = env_bool("RADHEYA_ALLOW_PRIVATE_URLS", False)

# --------------------------------------------------------------------------- #
#  Web server (python main.py --serve, and the Docker image)
# --------------------------------------------------------------------------- #
SERVER_HOST = env("RADHEYA_HOST", "127.0.0.1")
SERVER_PORT = env_int("RADHEYA_PORT", 8080, 1, 65535)
SERVER_AUTH_TOKEN = env("RADHEYA_AUTH_TOKEN")
# Extra origins allowed to call the API, e.g. https://radheya.example.com (behind a proxy).
SERVER_ALLOWED_ORIGINS = tuple(o.strip().rstrip("/") for o in env("RADHEYA_ALLOWED_ORIGINS").split(",") if o.strip())
SERVER_PC_CONTROL = env_bool("RADHEYA_ENABLE_PC_CONTROL", False)
